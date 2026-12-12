from __future__ import annotations

import base64
import json
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

IMAGE_URL = "https://login.sina.com.cn/sso/qrcode/image"
CHECK_URL = "https://login.sina.com.cn/sso/qrcode/check"
LOGIN_URL = "https://login.sina.com.cn/sso/login.php"
WBSSO_LOGIN = "https://passport.weibo.com/wbsso/login"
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
logger = logging.getLogger(__name__)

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


def _format_cookie(values: dict[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in values.items())


def _is_weibo_domain(domain: str | None) -> bool:
    host = (domain or "").lstrip(".").lower()
    return host.endswith("weibo.com") or host.endswith("weibo.cn")


def _ok(payload: dict) -> bool:
    value = payload.get("ok")
    return value == 1 or value is True or str(value) == "1"


def _set_cookie_headers(response: httpx.Response) -> list[str]:
    headers = response.headers
    getter = getattr(headers, "get_list", None)
    if callable(getter):
        rows = getter("set-cookie")
        return [row for row in rows if row]
    raw = headers.get("set-cookie")
    return [raw] if raw else []


def _ingest_response(
    response: httpx.Response,
    weibo_jar: dict[str, str],
    all_jar: dict[str, str],
) -> None:
    """同时从 Set-Cookie 头和 cookie jar 吸入；只把 weibo 域 Cookie 记入 weibo_jar。"""
    host = (urlparse(str(response.url)).hostname or "").lower()
    for header in _set_cookie_headers(response):
        parts = [part.strip() for part in header.split(";")]
        if not parts or "=" not in parts[0]:
            continue
        name, value = parts[0].split("=", 1)
        domain = ""
        for part in parts[1:]:
            lower = part.lower()
            if lower.startswith("domain="):
                domain = part.split("=", 1)[1].strip()
                break
        all_jar[name] = value
        if _is_weibo_domain(domain) or (not domain and _is_weibo_domain(host)):
            weibo_jar[name] = value
    for cookie in response.cookies.jar:
        all_jar[cookie.name] = cookie.value
        if _is_weibo_domain(cookie.domain):
            weibo_jar[cookie.name] = cookie.value


def _pull_client_cookies(
    client: httpx.Client,
    weibo_jar: dict[str, str],
    all_jar: dict[str, str],
) -> None:
    for cookie in client.cookies.jar:
        all_jar[cookie.name] = cookie.value
        if _is_weibo_domain(cookie.domain):
            weibo_jar[cookie.name] = cookie.value


def _cookie_map(cookie: str) -> dict[str, str]:
    rows: dict[str, str] = {}
    for part in cookie.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        rows[name.strip()] = value
    return rows


def _append_query(url: str, **params: str) -> str:
    """把参数追加到已有 query 上。

    注意：httpx 的 get(url, params=...) 会整段替换 URL 原有 query，
    导致 wbsso 的 ticket/ssosavestate 丢失并返回 result:false。
    跨域 hop 必须用本函数拼 URL，再 get(完整URL)。
    """
    filtered = {key: value for key, value in params.items() if value}
    if not filtered:
        return url
    sep = "&" if "?" in url else "?"
    return url + sep + urlencode(filtered)


def _sso_get(sso: httpx.Client, url: str, **params: str) -> httpx.Response:
    return sso.get(_append_query(url, **params) if params else url)


def _parse_wbsso_user(text: str) -> tuple[str, str] | None:
    raw = (text or "").strip()
    payload: dict | None = None
    try:
        payload = parse_jsonp(raw)
    except QrLoginFailed:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                loaded = json.loads(match.group(0))
            except Exception:
                loaded = None
            if isinstance(loaded, dict):
                payload = loaded
    if not isinstance(payload, dict) or payload.get("result") is not True:
        return None
    info = payload.get("userinfo") if isinstance(payload.get("userinfo"), dict) else {}
    uid = str(info.get("uniqueid") or "")
    name = str(info.get("displayname") or "")
    if not uid:
        return None
    return uid, name


def _verify_cookie_string(cookie: str, *, uid: str | None = None) -> None:
    """用全新客户端只带 Cookie 头校验。

    注意：/ajax/getuserinfo 已下线（登录后反而返回「你访问的地址不存在」），
    改为首页未跳登录 + XSRF +（可选）profile/info。
    """
    with httpx.Client(timeout=30.0, follow_redirects=True) as verify:
        jar = _cookie_map(cookie)
        home = verify.get(
            "https://weibo.com/",
            headers={
                **BROWSER_HEADERS,
                "Cookie": cookie,
                "Accept": "text/html,application/xhtml+xml",
            },
        )
        _ingest_response(home, jar, jar)
        if "login.sina.com.cn" in str(home.url) or "/login.php" in str(home.url):
            raise QrLoginFailed("登录态未写入微博，请重新扫码")
        warmed = _format_cookie(jar)
        xsrf = jar.get("XSRF-TOKEN") or jar.get("XSRF_TOKEN") or ""
        if not xsrf:
            raise QrLoginFailed("未拿到发博凭证，请重新扫码")
        if uid:
            headers = {
                **BROWSER_HEADERS,
                "Cookie": warmed,
                "Accept": "application/json, text/plain, */*",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": f"https://weibo.com/u/{uid}",
                "X-XSRF-TOKEN": xsrf,
            }
            info = verify.get(
                "https://weibo.com/ajax/profile/info",
                params={"uid": uid},
                headers=headers,
            )
            try:
                payload = info.json()
            except Exception as exc:
                raise QrLoginFailed("登录态校验失败，请重新扫码") from exc
            if isinstance(payload, dict) and payload.get("ok") == -100:
                raise QrLoginFailed("登录态未生效，请重新扫码")
            if isinstance(payload, dict) and _ok(payload):
                return
        # 有 SUB/XSRF 且首页未跳登录，即可视为换票成功
        if jar.get("SUB") or jar.get("SUBP"):
            return
        raise QrLoginFailed("登录态未生效，请重新扫码")


def _decorate_sso_url(url: str, *, force_action: bool = False) -> str:
    lower = url.lower()
    need_action = force_action or "wbsso/login" in lower or "crossdomain" in lower
    extras: dict[str, str] = {}
    if need_action and "action=" not in lower:
        extras["action"] = "login"
    if "wbsso/login" in lower and "callback=" not in lower:
        extras["callback"] = _callback()
    return _append_query(url, **extras) if extras else url


def _plan_cross_domain_hops(urls: list[str]) -> list[str]:
    """返回最终可直接 GET 的完整 URL（已追加 action/callback，保留原 ticket）。"""
    cleaned = [raw for raw in urls if isinstance(raw, str) and raw]
    if not cleaned:
        return []
    if len(cleaned) < 3:
        return [_decorate_sso_url(raw) for raw in cleaned]

    first = cleaned[0].lower()
    # 列表已含 crossdomain：CSDN/现行扫码 —— [0]原样 [1]补 action [2+] wbsso 补 action/callback
    if "crossdomain" in first or "crossdomain" in cleaned[1].lower():
        plan = [cleaned[0]]
        plan.append(_decorate_sso_url(cleaned[1], force_action=True))
        plan.extend(_decorate_sso_url(raw) for raw in cleaned[2:])
        return plan
    # 首跳已是 wbsso
    if "wbsso/login" in first:
        return [_decorate_sso_url(raw) for raw in cleaned]
    # WeiboBot(miniblog)：[0]/action [1]原样 [2]补 action/callback
    plan = [
        _decorate_sso_url(cleaned[0], force_action=True),
        cleaned[1],
        _decorate_sso_url(cleaned[2]),
    ]
    plan.extend(_decorate_sso_url(raw) for raw in cleaned[3:])
    return plan


def _visit_cross_domain(
    sso: httpx.Client,
    urls: list,
    weibo_jar: dict[str, str],
    all_jar: dict[str, str],
) -> tuple[str, str] | None:
    plan = _plan_cross_domain_hops([raw for raw in urls if isinstance(raw, str)])
    wbsso_user: tuple[str, str] | None = None
    for index, url in enumerate(plan):
        # 绝不用 params=，避免 httpx 丢掉 URL 里的 ticket
        response = _sso_get(sso, url)
        _ingest_response(response, weibo_jar, all_jar)
        if "wbsso/login" in url:
            parsed = _parse_wbsso_user(response.text or "")
            if parsed:
                wbsso_user = parsed
        line = (
            f"hop[{index}] status={response.status_code} "
            f"set_cookie={bool(_set_cookie_headers(response))} "
            f"has_ticket={'ticket=' in url} "
            f"url={url[:160]} body={(response.text or '')[:160].replace(chr(10), ' ')}"
        )
        logger.info("weibo sso %s", line)
        try:
            with open("/tmp/weibo_sso_debug.log", "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
    return wbsso_user


def _hit_wbsso_from_ticket(
    sso: httpx.Client,
    urls: list,
    weibo_jar: dict[str, str],
    all_jar: dict[str, str],
) -> bool:
    """若 hop 后仍无 weibo SUB，按 ticket 重建 passport.weibo.com/wbsso/login。"""
    for raw in urls:
        if not isinstance(raw, str) or "ticket=" not in raw:
            continue
        query = parse_qs(urlparse(raw).query)
        ticket = (query.get("ticket") or [None])[0]
        state = (query.get("ssosavestate") or [None])[0]
        if not ticket:
            continue
        # 用追加方式拼 URL，保留 ticket（不可用 httpx params=）
        rebuilt = _append_query(
            WBSSO_LOGIN,
            ticket=ticket,
            callback="sinaSSOController.doCrossDomainCallBack",
            scriptId="ssoscript0",
            client="ssologin.js(v1.4.19)",
            _=str(int(time.time() * 1000)),
            action="login",
            **({"ssosavestate": state} if state else {}),
        )
        response = _sso_get(sso, rebuilt)
        _ingest_response(response, weibo_jar, all_jar)
        text = response.text or ""
        logger.info(
            "weibo wbsso rebuild status=%s body=%s",
            response.status_code,
            text[:200].replace("\n", " "),
        )
        if "uniqueid" in text or '"result":true' in text or '"result": true' in text:
            return True
        if weibo_jar.get("SUB") or weibo_jar.get("SUBP"):
            return True
    return bool(weibo_jar.get("SUB") or weibo_jar.get("SUBP"))


def _exchange_alt(client: httpx.Client, alt: str) -> str:
    # 独立客户端：不污染 / 不依赖共享 pan_http_client 的 cookie jar
    del client  # 显式不用调用方 client，避免假成功
    weibo_jar: dict[str, str] = {}
    all_jar: dict[str, str] = {}
    urls: list = []
    wbsso_user: tuple[str, str] | None = None
    with httpx.Client(
        headers=BROWSER_HEADERS, follow_redirects=True, timeout=60.0
    ) as sso:
        response = sso.get(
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
        )
        if response.status_code >= 400:
            raise QrLoginFailed("登录换票失败")
        _ingest_response(response, weibo_jar, all_jar)
        _pull_client_cookies(sso, weibo_jar, all_jar)
        try:
            payload = parse_jsonp(response.text)
        except QrLoginFailed:
            payload = {}
        if isinstance(payload, dict):
            retcode = str(payload.get("retcode", ""))
            if retcode not in {"", "0"}:
                logger.warning("weibo login.php retcode=%s body=%s", retcode, response.text[:300])
                raise QrLoginFailed("登录换票被拒绝，请重新扫码")
            raw_urls = payload.get("crossDomainUrlList")
            if isinstance(raw_urls, list):
                urls = raw_urls
        if urls:
            wbsso_user = _visit_cross_domain(sso, urls, weibo_jar, all_jar)
            _pull_client_cookies(sso, weibo_jar, all_jar)
        if not (weibo_jar.get("SUB") or weibo_jar.get("SUBP")) and urls:
            _hit_wbsso_from_ticket(sso, urls, weibo_jar, all_jar)
            _pull_client_cookies(sso, weibo_jar, all_jar)
        # 暖机拿 XSRF；请求必须显式带 Cookie，避免 jar 域匹配漏发
        export = dict(weibo_jar) if (weibo_jar.get("SUB") or weibo_jar.get("SUBP")) else dict(all_jar)
        if not (export.get("SUB") or export.get("SUBP")):
            domains = sorted(
                {
                    (c.domain or "")
                    for c in sso.cookies.jar
                }
            )
            logger.warning(
                "weibo sso missing SUB names=%s domains=%s urls=%s",
                list(all_jar),
                domains,
                urls,
            )
            raise QrLoginFailed("未拿到微博登录 Cookie")
        cookie = _format_cookie(export)
        for home_url in (
            "https://weibo.com/",
            "https://weibo.com/?tabtype=new",
        ):
            home = sso.get(
                home_url,
                headers={
                    **BROWSER_HEADERS,
                    "Cookie": cookie,
                    "Accept": "text/html,application/xhtml+xml",
                },
            )
            _ingest_response(home, weibo_jar, all_jar)
            if weibo_jar.get("SUB") or weibo_jar.get("SUBP"):
                export = dict(weibo_jar)
            cookie = _format_cookie(export)
        if weibo_jar.get("XSRF-TOKEN") or weibo_jar.get("XSRF_TOKEN"):
            export = dict(weibo_jar)
            cookie = _format_cookie(export)
    if "XSRF-TOKEN=" not in cookie and "XSRF_TOKEN=" not in cookie:
        raise QrLoginFailed("未拿到发博凭证，请重新扫码")
    uid = wbsso_user[0] if wbsso_user else None
    if wbsso_user:
        logger.info("weibo sso user uid=%s name=%s", wbsso_user[0], wbsso_user[1])
    _verify_cookie_string(cookie, uid=uid)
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
