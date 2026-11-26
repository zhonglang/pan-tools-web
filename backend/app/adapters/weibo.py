from __future__ import annotations

from typing import Any

import httpx

CONFIG_URL = "https://m.weibo.cn/api/config"
UPDATE_URL = "https://m.weibo.cn/api/statuses/update"
UPLOAD_PIC_URL = "https://m.weibo.cn/api/statuses/uploadPic"


class WeiboApiError(Exception):
    def __init__(self, message: str, *, expired: bool = False):
        super().__init__(message)
        self.expired = expired


def _headers(cookie: str) -> dict[str, str]:
    return {
        "Cookie": cookie,
        "Referer": "https://m.weibo.cn/",
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
        ),
        "X-Requested-With": "XMLHttpRequest",
    }


def _raise_mobile(payload: Any) -> None:
    if not isinstance(payload, dict):
        raise WeiboApiError("微博接口返回异常")
    if payload.get("ok") == 1 or payload.get("ok") is True:
        return
    message = str(
        payload.get("msg")
        or payload.get("message")
        or (payload.get("data") or {}).get("msg")
        or "微博接口错误"
    )
    expired = any(
        key in message
        for key in ("登录", "未登录", "login", "expired", "过期", "账号异常")
    ) or payload.get("ok") == -100
    raise WeiboApiError(message[:500], expired=expired)


def fetch_config(client: httpx.Client, cookie: str) -> dict[str, Any]:
    response = client.get(CONFIG_URL, headers=_headers(cookie))
    if response.status_code in (401, 403):
        raise WeiboApiError("登录已失效，请重新扫码", expired=True)
    payload = response.json()
    _raise_mobile(payload)
    data = payload.get("data")
    if not isinstance(data, dict) or not data.get("login"):
        raise WeiboApiError("登录已失效，请重新扫码", expired=True)
    return data


def fetch_profile(client: httpx.Client, cookie: str) -> dict[str, str]:
    data = fetch_config(client, cookie)
    uid = str(data.get("uid") or "")
    if not uid:
        raise WeiboApiError("未返回微博 UID")
    screen_name = str(data.get("screen_name") or data.get("name") or uid)
    avatar = data.get("profile_image_url") or data.get("avatar_hd") or data.get("avatar")
    return {
        "uid": uid,
        "screen_name": screen_name,
        "avatar_url": avatar if isinstance(avatar, str) else "",
    }


def upload_pic(
    client: httpx.Client, cookie: str, st: str, image_bytes: bytes, filename: str
) -> str:
    response = client.post(
        UPLOAD_PIC_URL,
        headers=_headers(cookie),
        data={"type": "json", "st": st},
        files={"pic": (filename, image_bytes)},
    )
    payload = response.json()
    _raise_mobile(payload)
    data = payload.get("data") or {}
    pic_id = data.get("pic_id") or data.get("picId") or payload.get("pic_id")
    if not isinstance(pic_id, str) or not pic_id:
        raise WeiboApiError("上传图片未返回 pic_id")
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
    config = fetch_config(client, cookie)
    st = str(config.get("st") or "")
    if not st:
        raise WeiboApiError("未拿到发博凭证，请重新扫码", expired=True)
    pic_ids: list[str] = []
    for name, raw in images[:9]:
        pic_ids.append(upload_pic(client, cookie, st, raw, name))
    data = {
        "content": body or "分享图片",
        "st": st,
    }
    if pic_ids:
        data["picId"] = ",".join(pic_ids)
    response = client.post(UPDATE_URL, headers=_headers(cookie), data=data)
    payload = response.json()
    _raise_mobile(payload)
    result = payload.get("data")
    if not isinstance(result, dict):
        result = payload
    return result
