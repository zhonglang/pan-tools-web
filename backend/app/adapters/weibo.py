from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx

AUTHORIZE_URL = "https://api.weibo.com/oauth2/authorize"
TOKEN_URL = "https://api.weibo.com/oauth2/access_token"
USER_URL = "https://api.weibo.com/2/users/show.json"
UPDATE_URL = "https://api.weibo.com/2/statuses/update.json"
UPLOAD_URL = "https://upload.api.weibo.com/2/statuses/upload.json"
UPLOAD_PIC_URL = "https://api.weibo.com/2/statuses/upload_pic.json"
UPLOAD_URL_TEXT = "https://api.weibo.com/2/statuses/upload_url_text.json"


class WeiboApiError(Exception):
    def __init__(self, message: str, *, expired: bool = False):
        super().__init__(message)
        self.expired = expired


def build_authorize_url(app_key: str, redirect_uri: str, state: str) -> str:
    query = urlencode(
        {
            "client_id": app_key,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": state,
            "forcelogin": "false",
        }
    )
    return f"{AUTHORIZE_URL}?{query}"


def _raise_for_payload(payload: Any) -> None:
    if not isinstance(payload, dict):
        raise WeiboApiError("微博接口返回异常")
    if "error" in payload or "error_code" in payload:
        code = payload.get("error_code")
        message = str(payload.get("error") or payload.get("error_description") or "微博接口错误")
        expired = code in (21315, 21316, 21317, 21327, 21332) or "expired" in message.lower()
        raise WeiboApiError(message[:500], expired=expired)


def exchange_code(
    client: httpx.Client,
    *,
    app_key: str,
    app_secret: str,
    redirect_uri: str,
    code: str,
) -> dict[str, Any]:
    response = client.post(
        TOKEN_URL,
        data={
            "client_id": app_key,
            "client_secret": app_secret,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
        },
    )
    payload = response.json()
    _raise_for_payload(payload)
    token = payload.get("access_token")
    uid = payload.get("uid")
    expires_in = payload.get("expires_in")
    if not isinstance(token, str) or not token:
        raise WeiboApiError("未返回 access_token")
    if uid is None:
        raise WeiboApiError("未返回 uid")
    return {
        "access_token": token,
        "uid": str(uid),
        "expires_in": int(expires_in or 0),
    }


def fetch_user(client: httpx.Client, access_token: str, uid: str) -> dict[str, Any]:
    response = client.get(
        USER_URL, params={"access_token": access_token, "uid": uid}
    )
    payload = response.json()
    _raise_for_payload(payload)
    return payload


def update_status(
    client: httpx.Client,
    access_token: str,
    text: str,
    rip: str,
    *,
    longtext: bool = False,
) -> dict[str, Any]:
    data = {
        "access_token": access_token,
        "status": text,
        "rip": rip,
    }
    if longtext:
        data["is_longtext"] = "1"
    response = client.post(UPDATE_URL, data=data)
    payload = response.json()
    _raise_for_payload(payload)
    return payload


def upload_status(
    client: httpx.Client,
    access_token: str,
    text: str,
    rip: str,
    image_bytes: bytes,
    filename: str,
) -> dict[str, Any]:
    response = client.post(
        UPLOAD_URL,
        data={"access_token": access_token, "status": text, "rip": rip},
        files={"pic": (filename, image_bytes)},
    )
    payload = response.json()
    _raise_for_payload(payload)
    return payload


def upload_pic(
    client: httpx.Client,
    access_token: str,
    image_bytes: bytes,
    filename: str,
) -> str:
    response = client.post(
        UPLOAD_PIC_URL,
        data={"access_token": access_token},
        files={"pic": (filename, image_bytes)},
    )
    payload = response.json()
    _raise_for_payload(payload)
    pic_id = payload.get("pic_id")
    if not isinstance(pic_id, str) or not pic_id:
        raise WeiboApiError("上传图片未返回 pic_id")
    return pic_id


def upload_url_text(
    client: httpx.Client,
    access_token: str,
    text: str,
    rip: str,
    pic_ids: list[str],
) -> dict[str, Any]:
    response = client.post(
        UPLOAD_URL_TEXT,
        data={
            "access_token": access_token,
            "status": text,
            "rip": rip,
            "pic_id": ",".join(pic_ids),
        },
    )
    payload = response.json()
    _raise_for_payload(payload)
    return payload


def publish_status(
    client: httpx.Client,
    access_token: str,
    text: str,
    rip: str,
    images: list[tuple[str, bytes]],
) -> dict[str, Any]:
    body = text.strip()
    if not body and not images:
        raise WeiboApiError("文案和图片不能同时为空")
    longtext = len(body) > 140
    if not images:
        return update_status(
            client, access_token, body or "分享图片", rip, longtext=longtext
        )
    if len(images) == 1:
        name, raw = images[0]
        return upload_status(
            client, access_token, body or "分享图片", rip, raw, name
        )
    pic_ids = [
        upload_pic(client, access_token, raw, name) for name, raw in images[:9]
    ]
    return upload_url_text(
        client, access_token, body or "分享图片", rip, pic_ids
    )
