from __future__ import annotations

import base64
import json
import re
from typing import Any

import httpx

HOME_URL = "https://weibo.com/"
UPDATE_URL = "https://weibo.com/ajax/statuses/update"
UPLOAD_URL = (
    "https://picupload.weibo.com/interface/pic_upload.php"
    "?ori=1&data=base64&url=0&markpos=1&logo=&nick=0&marks=1&app=miniblog"
)
DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


class WeiboApiError(Exception):
    def __init__(self, message: str, *, expired: bool = False):
        super().__init__(message)
        self.expired = expired


def _cookie_map(cookie: str) -> dict[str, str]:
    rows: dict[str, str] = {}
    for part in cookie.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        rows[name.strip()] = value
    return rows


def _format_cookie(values: dict[str, str]) -> str:
    return "; ".join(f"{name}={value}" for name, value in values.items())


def _warm(client: httpx.Client, cookie: str) -> tuple[str, str]:
    jar = _cookie_map(cookie)
    response = client.get(
        HOME_URL,
        headers={
            "User-Agent": DESKTOP_UA,
            "Cookie": cookie,
            "Accept": "text/html,application/xhtml+xml",
        },
        follow_redirects=True,
    )
    if response.status_code in (401, 403):
        raise WeiboApiError("登录已失效，请重新扫码", expired=True)
    for item in response.cookies.jar:
        jar[item.name] = item.value
    warmed = _format_cookie(jar)
    token = jar.get("XSRF-TOKEN") or jar.get("XSRF_TOKEN") or ""
    return warmed, token


def _headers(cookie: str, xsrf: str) -> dict[str, str]:
    headers = {
        "User-Agent": DESKTOP_UA,
        "Cookie": cookie,
        "Referer": "https://weibo.com/",
        "Origin": "https://weibo.com",
        "Accept": "application/json, text/plain, */*",
        "X-Requested-With": "XMLHttpRequest",
    }
    if xsrf:
        headers["X-XSRF-TOKEN"] = xsrf
    return headers


def _raise_ajax(payload: Any) -> None:
    if not isinstance(payload, dict):
        raise WeiboApiError("微博接口返回异常")
    if payload.get("ok") == 1 or payload.get("ok") is True:
        return
    message = str(payload.get("message") or payload.get("msg") or "微博接口错误")
    expired = any(
        key in message
        for key in ("登录", "未登录", "login", "expired", "过期", "账号异常", "先登录")
    )
    raise WeiboApiError(message[:500], expired=expired)


def fetch_profile(client: httpx.Client, cookie: str) -> dict[str, str]:
    warmed, _ = _warm(client, cookie)
    response = client.get(
        HOME_URL,
        headers={
            "User-Agent": DESKTOP_UA,
            "Cookie": warmed,
            "Accept": "text/html,application/xhtml+xml",
        },
        follow_redirects=True,
    )
    text = response.text or ""
    uid_match = re.search(r'"uid"\s*:\s*"?(\d{4,})"?', text)
    name_match = re.search(r'"screen_name"\s*:\s*"(.*?)"', text)
    if uid_match is None:
        raise WeiboApiError("登录已失效，请重新扫码", expired=True)
    uid = uid_match.group(1)
    screen_name = name_match.group(1) if name_match else uid
    avatar_match = re.search(r'"profile_image_url"\s*:\s*"(.*?)"', text)
    avatar = ""
    if avatar_match:
        avatar = avatar_match.group(1).replace("\\/", "/")
    return {
        "uid": uid,
        "screen_name": screen_name,
        "avatar_url": avatar,
    }


def _parse_json_payload(text: str) -> dict[str, Any]:
    start = text.find("{")
    if start < 0:
        raise WeiboApiError("微博接口返回异常")
    payload = json.loads(text[start:])
    if not isinstance(payload, dict):
        raise WeiboApiError("微博接口返回异常")
    return payload


def upload_pic(
    client: httpx.Client, cookie: str, xsrf: str, image_bytes: bytes, filename: str
) -> str:
    if not image_bytes:
        raise WeiboApiError("图片内容为空")
    lower = (filename or "").lower()
    mime = "image/jpeg"
    if lower.endswith(".png"):
        mime = "image/png"
    elif lower.endswith(".gif"):
        mime = "image/gif"
    # multipart/pic1 在当前账号下常返回 ret=-8；base64 接口稳定
    response = client.post(
        f"{UPLOAD_URL}&mime={mime.replace('/', '%2F')}",
        headers=_headers(cookie, xsrf),
        data={"b64_data": base64.b64encode(image_bytes).decode("ascii")},
    )
    try:
        payload = _parse_json_payload(response.text)
    except WeiboApiError:
        raise
    except Exception as exc:
        raise WeiboApiError("上传图片失败") from exc
    if payload.get("code") not in (None, "A00006", "A20001", 100000, "100000"):
        # A00006 成功；其余继续尝试从 pics 解析
        pass
    raw = ((payload.get("data") or {}) if isinstance(payload, dict) else {}).get("data")
    decoded: dict[str, Any] = {}
    if isinstance(raw, str) and raw:
        try:
            decoded = json.loads(base64.b64decode(raw).decode("utf-8"))
        except Exception:
            decoded = {}
    pics = decoded.get("pics") if isinstance(decoded, dict) else None
    if not isinstance(pics, dict):
        pics = (payload.get("data") or {}).get("pics") if isinstance(payload, dict) else None
    if not isinstance(pics, dict):
        raise WeiboApiError("上传图片未返回结果")
    first = next(iter(pics.values()), None)
    if not isinstance(first, dict):
        raise WeiboApiError("上传图片未返回结果")
    ret = first.get("ret")
    pic_id = first.get("pid") or first.get("pic_id") or first.get("picId")
    if ret not in (1, "1") or not isinstance(pic_id, str) or not pic_id:
        raise WeiboApiError("上传图片失败，请稍后重试或换一张图")
    return pic_id


def publish_status(
    client: httpx.Client,
    cookie: str,
    text: str,
    images: list[tuple[str, bytes]],
) -> dict[str, Any]:
    body = text.strip()
    if not body and not images:
        raise WeiboApiError("文案和图片不能同时为空")
    warmed, xsrf = _warm(client, cookie)
    if not xsrf:
        raise WeiboApiError("未拿到发博凭证，请重新扫码", expired=True)
    # 用首页再确认登录态
    profile = fetch_profile(client, warmed)
    if not profile.get("uid"):
        raise WeiboApiError("登录已失效，请重新扫码", expired=True)
    pic_ids: list[str] = []
    for name, raw in images[:9]:
        pic_ids.append(upload_pic(client, warmed, xsrf, raw, name))
    data = {"content": body or "分享图片", "visible": "0"}
    if pic_ids:
        data["pic_id"] = ",".join(pic_ids)
    response = client.post(
        UPDATE_URL,
        headers=_headers(warmed, xsrf),
        data=data,
    )
    if response.status_code >= 500:
        raise WeiboApiError("微博发博服务异常，请稍后重试")
    try:
        payload = response.json()
    except Exception as exc:
        raise WeiboApiError("微博发博返回异常") from exc
    _raise_ajax(payload)
    result = payload.get("data")
    if not isinstance(result, dict):
        result = payload
    if "idstr" not in result and result.get("id") is not None:
        result = {**result, "idstr": str(result.get("id"))}
    return result
