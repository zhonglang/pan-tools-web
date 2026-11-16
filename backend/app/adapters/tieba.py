"""Baidu Tieba public author/post fetch (no login).

Endpoints used:
- Author: GET https://tieba.baidu.com/i/sys/user_json?un=...|id=...
- Posts:  GET https://tieba.baidu.com/home/get/getthread?id={portrait}&pn={n}&ie=utf-8
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
USER_JSON_URL = "https://tieba.baidu.com/i/sys/user_json"
GET_THREAD_URL = "https://tieba.baidu.com/home/get/getthread"
POST_SOFT_LIMIT = 500


class TiebaError(Exception):
    """User-facing Chinese message in str(error)."""


@dataclass
class TiebaAuthorInfo:
    tieba_uid: str
    name: str
    home_url: str
    avatar_url: str | None = None
    portrait: str | None = None


@dataclass
class TiebaPostInfo:
    tid: str
    title: str
    url: str
    view_count: int


def resolve_author_query(query: str) -> dict[str, str]:
    text = (query or "").strip()
    if not text:
        raise TiebaError("请输入贴吧主页链接、用户名或 UID")
    if re.fullmatch(r"\d+", text):
        return {"kind": "uid", "value": text}
    if text.startswith("http://") or text.startswith("https://"):
        parsed = urlparse(text)
        params = parse_qs(parsed.query)
        if "un" in params and params["un"]:
            return {"kind": "un", "value": unquote(params["un"][0])}
        if "id" in params and params["id"]:
            return {"kind": "id", "value": unquote(params["id"][0])}
        raise TiebaError("无法从链接解析贴吧作者")
    return {"kind": "un", "value": text}


def _decode_body(content: bytes) -> str:
    for encoding in ("utf-8", "gb18030", "gbk"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def _load_json(raw: str | bytes) -> Any:
    if isinstance(raw, bytes):
        text = _decode_body(raw)
    else:
        text = raw
    text = text.strip()
    if not text.startswith("{") and not text.startswith("["):
        raise TiebaError("贴吧返回异常，请稍后重试")
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise TiebaError("无法解析贴吧作者") from error


def _avatar_from_portrait(portrait: str | None) -> str | None:
    if not portrait:
        return None
    return f"https://gss0.bdstatic.com/6LZ1dD3d1sgCo2Kml5_Y_D3/sys/portrait/item/{portrait}"


def _home_url(*, portrait: str | None = None, un: str | None = None, uid: str | None = None) -> str:
    if portrait:
        return f"https://tieba.baidu.com/home/main?id={portrait}"
    if un:
        return f"https://tieba.baidu.com/home/main?un={un}"
    if uid:
        return f"https://tieba.baidu.com/home/main?id={uid}"
    return "https://tieba.baidu.com/"


def parse_author_payload(raw: str | bytes) -> TiebaAuthorInfo:
    data = _load_json(raw)
    if not isinstance(data, dict):
        raise TiebaError("无法解析贴吧作者")
    creator = data.get("creator") if isinstance(data.get("creator"), dict) else {}
    uid = creator.get("id") or data.get("id")
    if uid is None or str(uid).strip() == "":
        raise TiebaError("无效的贴吧用户")
    portrait = creator.get("portrait") or data.get("portrait")
    name = (
        creator.get("name_show")
        or creator.get("show_nickname")
        or creator.get("name")
        or data.get("raw_name")
        or str(uid)
    )
    name = str(name).strip() or str(uid)
    return TiebaAuthorInfo(
        tieba_uid=str(uid),
        name=name,
        home_url=_home_url(portrait=portrait if isinstance(portrait, str) else None),
        avatar_url=_avatar_from_portrait(portrait if isinstance(portrait, str) else None),
        portrait=portrait if isinstance(portrait, str) else None,
    )


def _as_int(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    text = str(value).strip().replace(",", "")
    if not text:
        return 0
    try:
        return int(float(text))
    except ValueError:
        return 0


def parse_posts_payload(raw: str | bytes) -> list[TiebaPostInfo]:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return []
    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    rows = payload.get("thread_list") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    posts: list[TiebaPostInfo] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        tid = row.get("thread_id") or row.get("tid") or row.get("id")
        if tid is None or str(tid).strip() == "":
            continue
        tid_text = str(tid).strip()
        title = str(row.get("title") or "").strip() or tid_text
        view_count = _as_int(row.get("view_num") or row.get("view_count") or row.get("pv"))
        posts.append(
            TiebaPostInfo(
                tid=tid_text,
                title=title,
                url=f"https://tieba.baidu.com/p/{tid_text}",
                view_count=view_count,
            )
        )
    return posts


def parse_posts_has_more(raw: str | bytes) -> bool:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return False
    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    if not isinstance(payload, dict):
        return False
    flag = payload.get("has_more")
    return flag in (1, "1", True)


def _request_headers() -> dict[str, str]:
    return {
        "User-Agent": DEFAULT_UA,
        "Referer": "https://tieba.baidu.com/",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
    }


def _get(client, url: str, params: dict[str, Any] | None = None) -> bytes:
    response = client.get(url, params=params, headers=_request_headers())
    status = getattr(response, "status_code", None)
    if status is not None and int(status) >= 400:
        raise TiebaError("贴吧请求失败，请稍后重试")
    content = getattr(response, "content", None)
    if content is None:
        text = getattr(response, "text", "") or ""
        content = text.encode("utf-8")
    return content


def resolve_author(client, query: str) -> TiebaAuthorInfo:
    parsed = resolve_author_query(query)
    params: dict[str, str]
    if parsed["kind"] == "uid":
        # user_json accepts numeric id via id= in some deployments; also try un fallback
        params = {"id": parsed["value"]}
        try:
            info = parse_author_payload(_get(client, USER_JSON_URL, params))
            return info
        except TiebaError:
            params = {"un": parsed["value"]}
    elif parsed["kind"] == "id":
        params = {"id": parsed["value"]}
    else:
        params = {"un": parsed["value"]}
    try:
        return parse_author_payload(_get(client, USER_JSON_URL, params))
    except TiebaError as error:
        raise TiebaError("无效的贴吧用户") from error


def iter_posts(
    client,
    author: TiebaAuthorInfo,
    *,
    limit: int = POST_SOFT_LIMIT,
    sleeper: Callable[[float], None] | None = None,
) -> list[TiebaPostInfo]:
    if limit <= 0:
        return []
    sleep = sleeper or time.sleep
    portrait = author.portrait
    if not portrait:
        # refresh portrait via uid/home resolve
        refreshed = resolve_author(client, author.tieba_uid)
        portrait = refreshed.portrait
        if portrait:
            author.portrait = portrait
            author.home_url = refreshed.home_url or author.home_url
            author.avatar_url = refreshed.avatar_url or author.avatar_url
            author.name = author.name or refreshed.name
    if not portrait:
        raise TiebaError("无法获取作者作品列表")
    collected: list[TiebaPostInfo] = []
    seen: set[str] = set()
    page = 1
    while len(collected) < limit:
        raw = _get(
            client,
            GET_THREAD_URL,
            {"id": portrait, "pn": page, "ie": "utf-8"},
        )
        batch = parse_posts_payload(raw)
        if not batch:
            break
        for post in batch:
            if post.tid in seen:
                continue
            seen.add(post.tid)
            collected.append(post)
            if len(collected) >= limit:
                break
        if len(collected) >= limit:
            break
        if not parse_posts_has_more(raw):
            break
        page += 1
        sleep(0.35)
    return collected[:limit]
