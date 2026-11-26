from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass

import httpx

IMAGE_URL = "https://login.sina.com.cn/sso/qrcode/image"
CHECK_URL = "https://login.sina.com.cn/sso/qrcode/check"
LOGIN_URL = "https://login.sina.com.cn/sso/login.php"
JSONP_RE = re.compile(r"^[^(]*\((.*)\)\s*;?\s*$", re.DOTALL)
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://weibo.com/",
    "Accept": "*/*",
}

# 扫码状态：50114001 未扫 / 50114002 已扫待确认 / 20000000 已确认
# 50114003/50114004/50114015 过期或异常（注意：50114003 不是成功）
RET_WAITING = 50114001
RET_SCANNED = 50114002
RET_OK = 20000000
RET_EXPIRED = {50114003, 50114004, 50114015}


class QrLoginFailed(Exception):
    pass


@dataclass
class StartedQr:
    qrid: str
    image: bytes
    content_type: str


@dataclass
class PolledQr:
    status: str  # waiting | scanned | ready | expired
    cookie: str | None = None


def parse_jsonp(text: str) -> dict:
    match = JSONP_RE.match(text.strip())
    if not match:
        raise QrLoginFailed("二维码接口返回异常")
    payload = json.loads(match.group(1))
    if not isinstance(payload, dict):
        raise QrLoginFailed("二维码接口返回异常")
    return payload


def _callback() -> str:
    return f"STK_{int(time.time() * 1000)}"


def _fetch_image(client: httpx.Client, image_field: str) -> tuple[bytes, str]:
    value = image_field.strip()
    if value.startswith("//"):
        value = "https:" + value
    if value.startswith("http://") or value.startswith("https://"):
        response = client.get(value, headers=BROWSER_HEADERS, follow_redirects=True)
        if response.status_code >= 400 or not response.content:
            raise QrLoginFailed("二维码图片下载失败")
        content_type = response.headers.get("content-type") or "image/png"
        return response.content, content_type.split(";", 1)[0].strip() or "image/png"
    raw = value.split(",", 1)[-1]
    try:
        image = base64.b64decode(raw)
    except Exception as exc:
        raise QrLoginFailed("二维码图片无效") from exc
    if len(image) < 64:
        raise QrLoginFailed("二维码图片无效")
    return image, "image/png"


def start_qr(client: httpx.Client) -> StartedQr:
    response = client.get(
        IMAGE_URL,
        params={"entry": "miniblog", "size": 180, "callback": _callback()},
        headers=BROWSER_HEADERS,
    )
    if response.status_code >= 400:
        raise QrLoginFailed("暂时无法打开微博登录")
    payload = parse_jsonp(response.text)
    data = payload.get("data") or {}
    qrid = data.get("qrid")
    if not isinstance(qrid, str) or not qrid:
        raise QrLoginFailed("未返回二维码")
    image_field = data.get("image") or data.get("imageurl") or data.get("url")
    if not isinstance(image_field, str) or not image_field:
        raise QrLoginFailed("未返回二维码图片")
    image, content_type = _fetch_image(client, image_field)
    return StartedQr(qrid, image, content_type)


def _cookie_header(response: httpx.Response, prior: dict[str, str]) -> dict[str, str]:
    merged = dict(prior)
    for cookie in response.cookies.jar:
        merged[cookie.name] = cookie.value
    return merged


def _format_cookie(values: dict[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in values.items())


def _exchange_alt(client: httpx.Client, alt: str) -> str:
    response = client.get(
        LOGIN_URL,
        params={
            "entry": "miniblog",
            "returntype": "TEXT",
            "crossdomain": "1",
            "cdult": "3",
            "domain": "weibo.com",
            "alt": alt,
            "savestate": "30",
            "callback": _callback(),
        },
        headers=BROWSER_HEADERS,
        follow_redirects=True,
    )
    if response.status_code >= 400:
        raise QrLoginFailed("登录换票失败")
    jar = _cookie_header(response, {})
    try:
        payload = parse_jsonp(response.text)
    except QrLoginFailed:
        payload = {}
    urls = payload.get("crossDomainUrlList") if isinstance(payload, dict) else None
    if isinstance(urls, list):
        for index, raw in enumerate(urls):
            if not isinstance(raw, str) or not raw:
                continue
            params = None
            if index in (0, 2) or "wbsso/login" in raw:
                params = {"action": "login", "callback": _callback()}
            hop = client.get(
                raw, headers=BROWSER_HEADERS, params=params, follow_redirects=True
            )
            jar = _cookie_header(hop, jar)
    home = client.get(
        "https://weibo.com/",
        headers={**BROWSER_HEADERS, "Cookie": _format_cookie(jar)},
        follow_redirects=True,
    )
    jar = _cookie_header(home, jar)
    cookie = _format_cookie(jar)
    if "SUB=" not in cookie and "SUBP=" not in cookie:
        raise QrLoginFailed("未拿到微博登录 Cookie")
    return cookie


def poll_qr(client: httpx.Client, qrid: str) -> PolledQr:
    response = client.get(
        CHECK_URL,
        params={"entry": "miniblog", "qrid": qrid, "callback": _callback()},
        headers=BROWSER_HEADERS,
    )
    if response.status_code >= 400:
        raise QrLoginFailed("扫码状态查询失败")
    payload = parse_jsonp(response.text)
    retcode = int(payload.get("retcode") or 0)
    if retcode == RET_WAITING:
        return PolledQr("waiting")
    if retcode == RET_SCANNED:
        return PolledQr("scanned")
    if retcode in RET_EXPIRED:
        return PolledQr("expired")
    if retcode != RET_OK:
        # 未知码先保持等待，避免误判过期
        return PolledQr("waiting")
    data = payload.get("data") or {}
    if isinstance(data, str):
        alt = data
    else:
        alt = data.get("alt") or data.get("url")
    if not isinstance(alt, str) or not alt:
        raise QrLoginFailed("扫码成功但未返回登录凭证")
    cookie = _exchange_alt(client, alt)
    return PolledQr("ready", cookie)
