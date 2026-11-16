"""Baidu Tieba public author/post fetch (no login).

Endpoints used:
- Author panel: GET https://tieba.baidu.com/home/get/panel?id=UID|portrait&ie=utf-8
                GET https://tieba.baidu.com/home/get/panel?un=USERNAME&ie=utf-8
- Author json:  GET https://tieba.baidu.com/i/sys/user_json?uid=UID|un=USERNAME|id=portrait
- Posts:        GET https://tieba.baidu.com/home/get/getthread?id={portrait}&pn={n}&ie=utf-8

Note: numeric UID must use `uid=` on user_json (not `id=`), or panel `id=UID`.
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
PANEL_URL = "https://tieba.baidu.com/home/get/panel"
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


def _is_masked_phone_name(text: str) -> bool:
    return bool(re.fullmatch(r"\d+\*+\d+", text))


def _pick_name(*candidates: Any, fallback: str) -> str:
    for value in candidates:
        text = str(value or "").strip()
        if text and not _is_masked_phone_name(text):
            return text
    return fallback


def parse_author_payload(raw: str | bytes) -> TiebaAuthorInfo:
    data = _load_json(raw)
    if not isinstance(data, dict):
        raise TiebaError("无法解析贴吧作者")
    creator = data.get("creator") if isinstance(data.get("creator"), dict) else {}
    uid = creator.get("id") or data.get("id")
    if uid is None or str(uid).strip() == "":
        raise TiebaError("无效的贴吧用户")
    portrait = creator.get("portrait") or data.get("portrait")
    portrait_text = portrait if isinstance(portrait, str) else None
    name = _pick_name(
        creator.get("name_show"),
        creator.get("show_nickname"),
        creator.get("name"),
        data.get("raw_name"),
        fallback=str(uid),
    )
    return TiebaAuthorInfo(
        tieba_uid=str(uid),
        name=name,
        home_url=_home_url(portrait=portrait_text, uid=str(uid)),
        avatar_url=_avatar_from_portrait(portrait_text),
        portrait=portrait_text,
    )


def parse_panel_payload(
    raw: str | bytes, *, tieba_uid: str | None = None
) -> TiebaAuthorInfo:
    data = _load_json(raw)
    if not isinstance(data, dict):
        raise TiebaError("无法解析贴吧作者")
    if data.get("no") not in (0, "0", None):
        raise TiebaError("无效的贴吧用户")
    payload = data.get("data")
    if not isinstance(payload, dict) or not payload:
        raise TiebaError("无效的贴吧用户")
    portrait = payload.get("portrait") or payload.get("portrait_h")
    portrait_text = portrait if isinstance(portrait, str) else None
    uid = str(tieba_uid or payload.get("id") or "").strip()
    if not uid and not portrait_text:
        raise TiebaError("无效的贴吧用户")
    if not uid:
        uid = portrait_text or ""
    name = _pick_name(
        payload.get("name_show"),
        payload.get("show_nickname"),
        payload.get("name"),
        fallback=uid,
    )
    return TiebaAuthorInfo(
        tieba_uid=uid,
        name=name,
        home_url=_home_url(portrait=portrait_text, uid=uid if uid.isdigit() else None),
        avatar_url=_avatar_from_portrait(portrait_text),
        portrait=portrait_text,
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


def _resolve_via_panel(client, params: dict[str, str], *, tieba_uid: str | None = None) -> TiebaAuthorInfo:
    return parse_panel_payload(
        _get(client, PANEL_URL, {**params, "ie": "utf-8"}),
        tieba_uid=tieba_uid,
    )


def _resolve_via_user_json(client, params: dict[str, str]) -> TiebaAuthorInfo:
    return parse_author_payload(_get(client, USER_JSON_URL, params))


def _enrich_name_from_portrait(client, info: TiebaAuthorInfo) -> TiebaAuthorInfo:
    """panel?id= only accepts portrait tokens — never numeric UID (returns unrelated user)."""
    if not info.portrait:
        return info
    try:
        panel = _resolve_via_panel(client, {"id": info.portrait}, tieba_uid=info.tieba_uid)
    except TiebaError:
        return info
    if panel.name and panel.name != info.tieba_uid:
        info.name = panel.name
    if panel.avatar_url:
        info.avatar_url = panel.avatar_url
    if panel.home_url:
        info.home_url = panel.home_url
    return info


def resolve_author(client, query: str) -> TiebaAuthorInfo:
    parsed = resolve_author_query(query)
    last_error: Exception | None = None

    if parsed["kind"] == "uid" or (
        parsed["kind"] == "id" and re.fullmatch(r"\d+", parsed["value"])
    ):
        # Numeric UID: ONLY user_json?uid= .
        # Do NOT call panel?id=<digits> — Tieba may return a different user.
        try:
            info = _resolve_via_user_json(client, {"uid": parsed["value"]})
            if info.tieba_uid != parsed["value"]:
                info.tieba_uid = parsed["value"]
            return _enrich_name_from_portrait(client, info)
        except TiebaError as error:
            raise TiebaError("无效的贴吧用户") from error

    if parsed["kind"] == "id":
        attempts = [
            ("panel", {"id": parsed["value"]}, None),
            ("user_json", {"id": parsed["value"]}, None),
        ]
    else:
        attempts = [
            ("panel", {"un": parsed["value"]}, None),
            ("user_json", {"un": parsed["value"]}, None),
        ]

    for kind, params, uid in attempts:
        try:
            if kind == "panel":
                info = _resolve_via_panel(client, params, tieba_uid=uid)
            else:
                info = _resolve_via_user_json(client, params)
            if info.portrait or info.tieba_uid:
                if not info.portrait and parsed["kind"] == "id":
                    info.portrait = parsed["value"]
                return _enrich_name_from_portrait(client, info) if info.portrait else info
        except TiebaError as error:
            last_error = error
            continue
    raise TiebaError("无效的贴吧用户") from last_error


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
