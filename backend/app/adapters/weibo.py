from __future__ import annotations

import base64
import json
import re
from typing import Any

import httpx

HOME_URL = "https://weibo.com/"
UPDATE_URL = "https://weibo.com/ajax/statuses/update"
COMMENT_URL = "https://weibo.com/ajax/comments/create"
MOBILE_COMMENT_URL = "https://m.weibo.cn/api/comments/create"
UPLOAD_URL = (
    "https://picupload.weibo.com/interface/pic_upload.php"
    "?ori=1&data=base64&url=0&markpos=1&logo=&nick=0&marks=1&app=miniblog"
)
DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 "
    "Mobile/15E148 Safari/604.1"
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


def _merge_response_cookies(jar: dict[str, str], response) -> None:
    for item in getattr(getattr(response, "cookies", None), "jar", []) or []:
        jar[item.name] = item.value


def _profile_from_html(text: str) -> dict[str, str] | None:
    if not text:
        return None
    uid_match = re.search(r'"uid"\s*:\s*"?(\d{4,})"?', text)
    if uid_match is None:
        uid_match = re.search(r"\$CONFIG\s*\[\s*['\"]uid['\"]\s*\]\s*=\s*['\"]?(\d{4,})", text)
    if uid_match is None:
        return None
    name_match = re.search(r'"screen_name"\s*:\s*"(.*?)"', text)
    if name_match is None:
        name_match = re.search(
            r"\$CONFIG\s*\[\s*['\"]nick['\"]\s*\]\s*=\s*['\"](.*?)['\"]", text
        )
    avatar_match = re.search(r'"profile_image_url"\s*:\s*"(.*?)"', text)
    avatar = ""
    if avatar_match:
        avatar = avatar_match.group(1).replace("\\/", "/")
    return {
        "uid": uid_match.group(1),
        "screen_name": name_match.group(1) if name_match else uid_match.group(1),
        "avatar_url": avatar,
    }


def _profile_from_ajax(client, cookie: str, xsrf: str, uid: str) -> dict[str, str] | None:
    response = client.get(
        "https://weibo.com/ajax/profile/info",
        params={"uid": uid},
        headers=_headers(cookie, xsrf),
        follow_redirects=True,
    )
    try:
        payload = response.json()
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("ok") != 1:
        return None
    user = (payload.get("data") or {}).get("user") if isinstance(payload.get("data"), dict) else None
    if not isinstance(user, dict):
        return None
    got = str(user.get("id") or user.get("idstr") or "")
    if not got:
        return None
    return {
        "uid": got,
        "screen_name": str(user.get("screen_name") or got),
        "avatar_url": str(user.get("profile_image_url") or ""),
    }


def _profile_from_mobile_config(client, cookie: str) -> dict[str, str] | None:
    response = client.get(
        "https://m.weibo.cn/api/config",
        headers={
            "User-Agent": DESKTOP_UA,
            "Cookie": cookie,
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://m.weibo.cn/",
        },
        follow_redirects=True,
    )
    try:
        payload = response.json()
    except Exception:
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or not data.get("login"):
        return None
    uid = str(data.get("uid") or "")
    if not uid:
        return None
    return {
        "uid": uid,
        "screen_name": str(data.get("name") or data.get("st") or uid),
        "avatar_url": "",
    }


def _warm(client: httpx.Client, cookie: str) -> tuple[str, str]:
    """暖机拿 XSRF。不再请求已下线的 /ajax/getuserinfo。"""
    jar = _cookie_map(cookie)
    last_status = 200
    for url in (HOME_URL, "https://weibo.com/?tabtype=new"):
        response = client.get(
            url,
            headers={
                "User-Agent": DESKTOP_UA,
                "Cookie": _format_cookie(jar) if jar else cookie,
                "Accept": "text/html,application/xhtml+xml",
            },
            follow_redirects=True,
        )
        last_status = response.status_code
        if response.status_code in (401, 403):
            raise WeiboApiError("登录已失效，请重新扫码", expired=True)
        _merge_response_cookies(jar, response)
        if jar.get("XSRF-TOKEN") or jar.get("XSRF_TOKEN"):
            break
    if last_status in (401, 403):
        raise WeiboApiError("登录已失效，请重新扫码", expired=True)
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


def _fetch_profile_with(client, cookie: str, *, prefer_uid: str | None = None) -> dict[str, str]:
    warmed, xsrf = _warm(client, cookie)
    response = client.get(
        HOME_URL,
        headers={
            "User-Agent": DESKTOP_UA,
            "Cookie": warmed,
            "Accept": "text/html,application/xhtml+xml",
        },
        follow_redirects=True,
    )
    final_url = str(getattr(response, "url", "") or "")
    if "login.sina.com.cn" in final_url or "login.php" in final_url:
        raise WeiboApiError("登录已失效，请重新扫码", expired=True)
    _merge_response_cookies(_cookie_map(warmed), response)
    profile = _profile_from_html(response.text or "")
    if profile is None and prefer_uid:
        profile = _profile_from_ajax(client, warmed, xsrf, prefer_uid)
    if profile is None:
        profile = _profile_from_mobile_config(client, warmed)
    if profile is None:
        raise WeiboApiError("登录已失效，请重新扫码", expired=True)
    return profile


def fetch_profile(
    client: httpx.Client, cookie: str, *, prefer_uid: str | None = None
) -> dict[str, str]:
    # 真实 httpx.Client 用隔离实例校验，避免共享 jar 假成功；测试 FakeClient 仍走原 client
    if isinstance(client, httpx.Client):
        with httpx.Client(timeout=30.0, follow_redirects=True) as verify:
            return _fetch_profile_with(verify, cookie, prefer_uid=prefer_uid)
    return _fetch_profile_with(client, cookie, prefer_uid=prefer_uid)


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


def _comment_via_desktop(
    client: httpx.Client, cookie: str, xsrf: str, mid: str, content: str
) -> dict[str, Any]:
    response = client.post(
        COMMENT_URL,
        headers=_headers(cookie, xsrf),
        data={"id": mid, "comment": content, "content": content},
    )
    if response.status_code >= 500:
        raise WeiboApiError("微博评论服务异常，请稍后重试")
    try:
        payload = response.json()
    except Exception as exc:
        raise WeiboApiError("微博评论返回异常") from exc
    _raise_ajax(payload)
    result = payload.get("data")
    if not isinstance(result, dict):
        result = payload if isinstance(payload, dict) else {}
    return result


def _comment_via_mobile(
    client: httpx.Client, cookie: str, mid: str, content: str
) -> dict[str, Any]:
    jar = _cookie_map(cookie)
    detail = client.get(
        f"https://m.weibo.cn/detail/{mid}",
        headers={
            "User-Agent": MOBILE_UA,
            "Cookie": _format_cookie(jar) if jar else cookie,
            "Accept": "text/html,application/xhtml+xml",
            "Referer": "https://m.weibo.cn/",
        },
        follow_redirects=True,
    )
    if detail.status_code in (401, 403):
        raise WeiboApiError("登录已失效，请重新扫码", expired=True)
    _merge_response_cookies(jar, detail)
    st = jar.get("XSRF-TOKEN") or jar.get("XSRF_TOKEN") or ""
    if not st:
        raise WeiboApiError("未拿到评论凭证，请重新扫码", expired=True)
    warmed = _format_cookie(jar)
    response = client.post(
        MOBILE_COMMENT_URL,
        headers={
            "User-Agent": MOBILE_UA,
            "Cookie": warmed,
            "Accept": "application/json, text/plain, */*",
            "Referer": f"https://m.weibo.cn/detail/{mid}",
            "Origin": "https://m.weibo.cn",
            "X-Requested-With": "XMLHttpRequest",
            "X-XSRF-TOKEN": st,
        },
        data={"content": content, "mid": mid, "st": st},
    )
    if response.status_code >= 500:
        raise WeiboApiError("微博评论服务异常，请稍后重试")
    try:
        payload = response.json()
    except Exception as exc:
        raise WeiboApiError("微博评论返回异常") from exc
    if not isinstance(payload, dict):
        raise WeiboApiError("微博评论返回异常")
    if payload.get("ok") == 1:
        data = payload.get("data")
        return data if isinstance(data, dict) else payload
    message = str(payload.get("msg") or payload.get("message") or "微博评论失败")
    expired = any(
        key in message
        for key in ("登录", "未登录", "login", "expired", "过期", "先登录")
    )
    raise WeiboApiError(message[:500], expired=expired)


def create_comment(
    client: httpx.Client, cookie: str, mid: str, content: str
) -> dict[str, Any]:
    body = (content or "").strip()
    status_id = str(mid or "").strip()
    if not body:
        raise WeiboApiError("评论内容不能为空")
    if not status_id:
        raise WeiboApiError("缺少微博 id，无法评论")
    warmed, xsrf = _warm(client, cookie)
    if not xsrf:
        raise WeiboApiError("未拿到评论凭证，请重新扫码", expired=True)
    try:
        result = _comment_via_desktop(client, warmed, xsrf, status_id, body)
    except WeiboApiError as error:
        if error.expired:
            raise
        result = _comment_via_mobile(client, warmed, status_id, body)
    comment_id = str(
        result.get("idstr")
        or result.get("id")
        or (
            (result.get("comment") or {}).get("idstr")
            if isinstance(result.get("comment"), dict)
            else ""
        )
        or (
            (result.get("comment") or {}).get("id")
            if isinstance(result.get("comment"), dict)
            else ""
        )
        or ""
    )
    if comment_id and "idstr" not in result:
        result = {**result, "idstr": comment_id}
    return result
