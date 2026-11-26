from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass

import httpx

IMAGE_URL = "https://login.sina.com.cn/sso/qrcode/image"
CHECK_URL = "https://login.sina.com.cn/sso/qrcode/check"
JSONP_RE = re.compile(r"^[^(]*\((.*)\)\s*;?\s*$", re.DOTALL)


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


def start_qr(client: httpx.Client) -> StartedQr:
    response = client.get(
        IMAGE_URL,
        params={"entry": "weibo", "size": 180, "callback": _callback()},
    )
    if response.status_code >= 400:
        raise QrLoginFailed("暂时无法打开微博登录")
    payload = parse_jsonp(response.text)
    data = payload.get("data") or {}
    qrid = data.get("qrid")
    image_b64 = data.get("image")
    if not isinstance(qrid, str) or not qrid:
        raise QrLoginFailed("未返回二维码")
    if isinstance(image_b64, str) and image_b64:
        raw = image_b64.split(",", 1)[-1]
        try:
            image = base64.b64decode(raw)
        except Exception as exc:
            raise QrLoginFailed("二维码图片无效") from exc
        return StartedQr(qrid, image, "image/png")
    image_url = data.get("imageurl") or data.get("url")
    if isinstance(image_url, str) and image_url:
        img = client.get(image_url)
        return StartedQr(
            qrid, img.content, img.headers.get("content-type") or "image/png"
        )
    raise QrLoginFailed("未返回二维码图片")


def _cookie_header(response: httpx.Response, prior: dict[str, str]) -> dict[str, str]:
    merged = dict(prior)
    for cookie in response.cookies.jar:
        merged[cookie.name] = cookie.value
    return merged


def _format_cookie(values: dict[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in values.items())


def poll_qr(client: httpx.Client, qrid: str) -> PolledQr:
    response = client.get(
        CHECK_URL,
        params={"entry": "weibo", "qrid": qrid, "callback": _callback()},
    )
    if response.status_code >= 400:
        raise QrLoginFailed("扫码状态查询失败")
    payload = parse_jsonp(response.text)
    retcode = int(payload.get("retcode") or 0)
    if retcode == 50114001:
        return PolledQr("waiting")
    if retcode == 50114002:
        return PolledQr("scanned")
    if retcode != 50114003:
        return PolledQr("expired")
    data = payload.get("data") or {}
    alt = data.get("url") or data.get("alt")
    if not isinstance(alt, str) or not alt:
        raise QrLoginFailed("扫码成功但未返回登录凭证")
    jar: dict[str, str] = {}
    follow = client.get(alt, follow_redirects=True)
    jar = _cookie_header(follow, jar)
    mobile = client.get(
        "https://m.weibo.cn/",
        headers={"Cookie": _format_cookie(jar)},
        follow_redirects=True,
    )
    jar = _cookie_header(mobile, jar)
    cookie = _format_cookie(jar)
    if "SUB=" not in cookie and "SUBP=" not in cookie:
        raise QrLoginFailed("未拿到微博登录 Cookie")
    return PolledQr("ready", cookie)
