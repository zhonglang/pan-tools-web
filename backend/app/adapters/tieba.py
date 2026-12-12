"""Baidu Tieba public author/post fetch (no login).

Endpoints used:
- Author panel: GET https://tieba.baidu.com/home/get/panel?id=portrait&ie=utf-8
- Author json:  GET https://tieba.baidu.com/i/sys/user_json?uid=UID|un=USERNAME
- Post titles:  GET https://tieba.baidu.com/home/get/getthread?id={portrait}&pn={n}&ie=utf-8
- Post views:   POST http://c.tieba.baidu.com/c/u/feed/userpost?is_thread=1 (freq_num == 浏览量)

Note: numeric UID must never use panel?id=<digits> (returns unrelated users).
Prefer homepage portrait links; bare UID is validated via client profile / user_json.
Web getthread omits view counts; client userpost with is_thread=1 returns author
threads + freq_num. Without is_thread, some accounts only return old reply activity.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
USER_JSON_URL = "https://tieba.baidu.com/i/sys/user_json"
PANEL_URL = "https://tieba.baidu.com/home/get/panel"
GET_THREAD_URL = "https://tieba.baidu.com/home/get/getthread"
SEARCH_THREAD_URL = "https://tieba.baidu.com/mo/q/search/thread"
USERPOST_URL = "http://c.tieba.baidu.com/c/u/feed/userpost"
USER_PROFILE_URL = "http://c.tieba.baidu.com/c/u/user/profile"
CLIENT_SECRET = "tiebaclient!!!"
CLIENT_VERSION = "8.2.2"
# Safety ceiling only — fetch continues while Tieba reports has_more.
POST_SOFT_LIMIT = 5000
USERPOST_MAX_PAGES = 200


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
    forum_name: str = ""
    reply_count: int = 0
    published_at: datetime | None = None


def normalize_portrait(value: str | None) -> str | None:
    """Tieba home links often look like id=tb.1.xxx?t=123 — strip the timestamp suffix."""
    if value is None:
        return None
    text = unquote(str(value)).strip()
    if not text:
        return None
    text = text.split("?", 1)[0].split("&", 1)[0].strip()
    return text or None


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
            return {"kind": "un", "value": unquote(params["un"][0]).strip()}
        if "id" in params and params["id"]:
            raw = unquote(params["id"][0])
            cleaned = normalize_portrait(raw) or raw
            if re.fullmatch(r"\d+", cleaned):
                return {"kind": "uid", "value": cleaned}
            return {"kind": "id", "value": cleaned}
        raise TiebaError("无法从链接解析贴吧作者")
    return {"kind": "un", "value": text}


def _decode_body(content: bytes) -> str:
    # Tieba often labels user_json as charset=GBK while the body is truncated UTF-8.
    # Falling back to GBK turns nicknames into mojibake; prefer UTF-8 with replace.
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        utf8 = content.decode("utf-8", errors="replace")
        stripped = utf8.lstrip()
        if stripped.startswith("{") or stripped.startswith("["):
            if utf8.count("\ufffd") <= 4:
                return utf8
        for encoding in ("gb18030", "gbk"):
            try:
                return content.decode(encoding)
            except UnicodeDecodeError:
                continue
        return utf8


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


def _is_generic_tieba_name(text: str) -> bool:
    return text.startswith("贴吧用户_") or _is_masked_phone_name(text)


def _pick_name(*candidates: Any, fallback: str) -> str:
    weak: list[str] = []
    for value in candidates:
        text = str(value or "").strip()
        if not text:
            continue
        if _is_generic_tieba_name(text):
            weak.append(text)
            continue
        return text
    if weak:
        return weak[0]
    return fallback


def parse_author_payload(raw: str | bytes) -> TiebaAuthorInfo:
    data = _load_json(raw)
    if not isinstance(data, dict):
        raise TiebaError("无法解析贴吧作者")
    creator = data.get("creator") if isinstance(data.get("creator"), dict) else {}
    uid = creator.get("id") or data.get("id")
    if uid is None or str(uid).strip() == "":
        raise TiebaError("无效的贴吧用户")
    raw_portrait = creator.get("portrait") or data.get("portrait")
    portrait_text = normalize_portrait(raw_portrait if isinstance(raw_portrait, str) else None)
    name = _pick_name(
        creator.get("show_nickname"),
        creator.get("name_show"),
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
    raw_portrait = payload.get("portrait") or payload.get("portrait_h")
    portrait_text = normalize_portrait(raw_portrait if isinstance(raw_portrait, str) else None)
    uid = str(tieba_uid or payload.get("id") or "").strip()
    if not uid and not portrait_text:
        raise TiebaError("无效的贴吧用户")
    if not uid:
        uid = portrait_text or ""
    name = _pick_name(
        payload.get("show_nickname"),
        payload.get("name_show"),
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


def _parse_published_at(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        ts = int(float(str(value).strip()))
    except ValueError:
        return None
    if ts <= 0:
        return None
    # Tieba sometimes returns ms; normalize to seconds.
    if ts > 10_000_000_000:
        ts //= 1000
    return datetime.fromtimestamp(ts, tz=timezone.utc)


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
        title = str(row.get("title") or "").strip()
        if not title or title == tid_text:
            # Author thread list should have real titles; skip junk rows.
            continue
        view_count = _as_int(
            row.get("view_num")
            or row.get("view_count")
            or row.get("pv")
            or row.get("pv_num")
            or row.get("freq_num")
        )
        posts.append(
            TiebaPostInfo(
                tid=tid_text,
                title=title,
                url=f"https://tieba.baidu.com/p/{tid_text}",
                view_count=view_count,
                forum_name=str(row.get("forum_name") or "").strip(),
                reply_count=_as_int(row.get("reply_num")),
                published_at=_parse_published_at(row.get("create_time")),
            )
        )
    return posts


def _mobile_headers() -> dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 "
            "Mobile/15E148 Safari/604.1"
        ),
        "Referer": "https://tieba.baidu.com/",
        "Accept": "application/json, text/javascript, */*; q=0.01",
    }


def lookup_uid_from_thread(client, tid: str, *, portrait: str | None = None) -> str | None:
    response = client.get(
        SEARCH_THREAD_URL, params={"word": tid, "pn": 1}, headers=_mobile_headers()
    )
    status = getattr(response, "status_code", None)
    if status is not None and int(status) >= 400:
        return None
    content = getattr(response, "content", None)
    if content is None:
        text = getattr(response, "text", "") or ""
        content = text.encode("utf-8")
    try:
        data = _load_json(content)
    except TiebaError:
        return None
    rows = ((data.get("data") or {}) if isinstance(data, dict) else {}).get("post_list")
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("tid") or "") != str(tid):
            continue
        user = row.get("user") if isinstance(row.get("user"), dict) else {}
        uid = user.get("user_id") or user.get("id")
        if uid is None:
            continue
        user_portrait = normalize_portrait(
            str(user.get("portrait") or "").rsplit("/", 1)[-1] or None
        )
        if portrait and user_portrait and user_portrait != portrait:
            continue
        return str(uid)
    return None


def lookup_uid_from_pb_page(client, tid: str, *, portrait: str | None = None) -> str | None:
    """Resolve author UID via client thread page when web search returns nothing."""
    if not hasattr(client, "post"):
        return None
    payload = _client_signed(
        {
            "kz": tid,
            "pn": "1",
            "rn": "1",
            "_client_type": "2",
            "_client_version": CLIENT_VERSION,
            "_client_id": f"wappc_{int(time.time() * 1000)}",
            "_phone_imei": "000000000000000",
            "net_type": "1",
        }
    )
    try:
        raw = _post_form(
            client,
            "http://c.tieba.baidu.com/c/f/pb/page",
            payload,
            user_agent=f"bdtieba/{CLIENT_VERSION}",
        )
        data = _load_json(raw)
    except TiebaError:
        return None
    if not isinstance(data, dict):
        return None
    portrait_norm = normalize_portrait(portrait)
    candidates: list[dict[str, Any]] = []
    thread = data.get("thread") if isinstance(data.get("thread"), dict) else {}
    author = thread.get("author") if isinstance(thread.get("author"), dict) else None
    if author:
        candidates.append(author)
    user_list = data.get("user_list")
    if isinstance(user_list, list):
        candidates.extend(row for row in user_list if isinstance(row, dict))
    for row in candidates:
        uid = row.get("id") or row.get("user_id")
        if uid is None or not str(uid).isdigit():
            continue
        row_portrait = normalize_portrait(
            str(row.get("portrait") or "").rsplit("/", 1)[-1] or None
        )
        if portrait_norm and row_portrait and row_portrait != portrait_norm:
            continue
        return str(uid)
    return None


def enrich_author_uid(client, info: TiebaAuthorInfo) -> TiebaAuthorInfo:
    if info.tieba_uid.isdigit() or not info.portrait:
        return info
    try:
        raw = _get(
            client,
            GET_THREAD_URL,
            {"id": info.portrait, "pn": 1, "ie": "utf-8"},
        )
        posts = parse_posts_payload(raw)
    except TiebaError:
        return info
    if not posts:
        return info
    uid = lookup_uid_from_thread(client, posts[0].tid, portrait=info.portrait)
    if not uid:
        uid = lookup_uid_from_pb_page(client, posts[0].tid, portrait=info.portrait)
    if uid:
        info.tieba_uid = uid
        info.home_url = _home_url(portrait=info.portrait, uid=uid)
    return info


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


def _response_content(response) -> bytes:
    content = getattr(response, "content", None)
    if content is None:
        text = getattr(response, "text", "") or ""
        content = text.encode("utf-8")
    return content


def _get(client, url: str, params: dict[str, Any] | None = None) -> bytes:
    response = client.get(url, params=params, headers=_request_headers())
    status = getattr(response, "status_code", None)
    if status is not None and int(status) >= 400:
        raise TiebaError("贴吧请求失败，请稍后重试")
    return _response_content(response)


def _client_signed(payload: dict[str, Any]) -> dict[str, str]:
    body = {str(key): str(value) for key, value in payload.items()}
    raw = "".join(f"{key}={body[key]}" for key in sorted(body)) + CLIENT_SECRET
    body["sign"] = hashlib.md5(raw.encode("utf-8")).hexdigest().upper()
    return body


def _post_form(client, url: str, data: dict[str, str], *, user_agent: str) -> bytes:
    response = client.post(
        url,
        data=data,
        headers={
            "User-Agent": user_agent,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    status = getattr(response, "status_code", None)
    if status is not None and int(status) >= 400:
        raise TiebaError("贴吧请求失败，请稍后重试")
    return _response_content(response)


def parse_userpost_payload(raw: str | bytes) -> list[TiebaPostInfo]:
    """Parse client userpost list; freq_num is the public view count.

    Prefer requesting with is_thread=1 so the feed is author threads (not replies).
    Callers should still only enrich tids already known from getthread.
    """
    data = _load_json(raw)
    if not isinstance(data, dict):
        return []
    rows = data.get("post_list")
    if not isinstance(rows, list):
        return []
    posts: list[TiebaPostInfo] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        tid = row.get("thread_id") or row.get("tid") or row.get("id")
        if tid is None or str(tid).strip() == "":
            continue
        tid_text = str(tid).strip()
        if tid_text in seen:
            continue
        seen.add(tid_text)
        title = str(row.get("title") or "").strip()
        if not title:
            abstract = str(row.get("abstract") or "").strip()
            title = abstract[:80] if abstract else ""
        posts.append(
            TiebaPostInfo(
                tid=tid_text,
                title=title,
                url=f"https://tieba.baidu.com/p/{tid_text}",
                view_count=_as_int(row.get("freq_num") or row.get("view_num")),
                forum_name=str(row.get("forum_name") or "").strip(),
                reply_count=_as_int(row.get("reply_num")),
                published_at=_parse_published_at(row.get("create_time")),
            )
        )
    return posts


def fetch_userpost_pages(
    client,
    uid: str,
    *,
    limit: int = POST_SOFT_LIMIT,
    sleeper: Callable[[float], None] | None = None,
) -> list[TiebaPostInfo]:
    sleep = sleeper or time.sleep
    collected: list[TiebaPostInfo] = []
    seen: set[str] = set()
    page = 1
    while len(collected) < limit and page <= USERPOST_MAX_PAGES:
        payload = _client_signed(
            {
                "uid": uid,
                "pn": str(page),
                "rn": "50",
                # Critical: without is_thread=1, some authors only return old replies
                # and current threads never get freq_num / view counts.
                "is_thread": "1",
                "_client_type": "2",
                "_client_version": CLIENT_VERSION,
                "_client_id": f"wappc_{int(time.time() * 1000)}",
                "_phone_imei": "000000000000000",
                "net_type": "1",
            }
        )
        raw = _post_form(
            client,
            USERPOST_URL,
            payload,
            user_agent=f"bdtieba/{CLIENT_VERSION}",
        )
        batch = parse_userpost_payload(raw)
        if not batch:
            break
        grew = False
        for post in batch:
            if post.tid in seen:
                continue
            seen.add(post.tid)
            collected.append(post)
            grew = True
            if len(collected) >= limit:
                break
        if not grew:
            break
        page += 1
        sleep(0.25)
    return collected[:limit]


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


def _resolve_via_client_profile(client, uid: str) -> TiebaAuthorInfo | None:
    """Resolve numeric UID via app profile API; reject empty shell accounts."""
    if not hasattr(client, "post"):
        return None
    payload = _client_signed(
        {
            "uid": uid,
            "need_post_count": "1",
            "page": "1",
            "_client_type": "2",
            "_client_version": CLIENT_VERSION,
            "_client_id": f"wappc_{int(time.time() * 1000)}",
            "_phone_imei": "000000000000000",
            "net_type": "1",
        }
    )
    try:
        raw = _post_form(
            client,
            USER_PROFILE_URL,
            payload,
            user_agent=f"bdtieba/{CLIENT_VERSION}",
        )
        data = _load_json(raw)
    except TiebaError:
        return None
    if not isinstance(data, dict):
        return None
    if str(data.get("error_code") or "0") not in ("0", ""):
        return None
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    if not user:
        return None
    got_uid = str(user.get("id") or user.get("user_id") or "").strip()
    if got_uid and got_uid != str(uid):
        return None
    portrait = normalize_portrait(
        str(user.get("portrait") or "").rsplit("/", 1)[-1] or None
    )
    name = _pick_name(
        user.get("show_nickname"),
        user.get("name_show"),
        user.get("name"),
        fallback="",
    )
    thread_num = _as_int(user.get("thread_num"))
    post_num = _as_int(user.get("post_num"))
    # Tieba echoes arbitrary digits as hollow profiles (empty name, zero activity).
    if not name and thread_num <= 0 and post_num <= 0:
        raise TiebaError("无效的贴吧 UID，请改用主页链接添加")
    if not portrait and not name:
        raise TiebaError("无效的贴吧 UID，请改用主页链接添加")
    return TiebaAuthorInfo(
        tieba_uid=str(uid),
        name=name or str(uid),
        home_url=_home_url(portrait=portrait, uid=str(uid)),
        avatar_url=_avatar_from_portrait(portrait),
        portrait=portrait,
    )


def _resolve_numeric_uid(client, uid: str) -> TiebaAuthorInfo:
    # Never call panel?id=<digits> — Tieba may return a different user.
    try:
        profile = _resolve_via_client_profile(client, uid)
    except TiebaError:
        raise
    except Exception:
        profile = None
    if profile is not None:
        return _enrich_name_from_portrait(client, profile)
    try:
        info = _resolve_via_user_json(client, {"uid": uid})
    except TiebaError as error:
        raise TiebaError("无效的贴吧 UID，请改用主页链接添加") from error
    if info.tieba_uid != uid:
        info.tieba_uid = uid
    if not info.portrait:
        raise TiebaError("无效的贴吧 UID，请改用主页链接添加")
    return _enrich_name_from_portrait(client, info)


def resolve_author(client, query: str) -> TiebaAuthorInfo:
    parsed = resolve_author_query(query)
    last_error: Exception | None = None

    if parsed["kind"] == "uid" or (
        parsed["kind"] == "id" and re.fullmatch(r"\d+", parsed["value"])
    ):
        return _resolve_numeric_uid(client, parsed["value"])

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
                info.portrait = normalize_portrait(info.portrait)
                if info.portrait:
                    info = _enrich_name_from_portrait(client, info)
                return enrich_author_uid(client, info)
        except TiebaError as error:
            last_error = error
            continue
    raise TiebaError("无效的贴吧用户") from last_error


def _iter_getthread_posts(
    client,
    author: TiebaAuthorInfo,
    *,
    limit: int,
    sleeper: Callable[[float], None],
) -> list[TiebaPostInfo]:
    portrait = author.portrait
    if not portrait:
        refreshed = resolve_author(client, author.tieba_uid)
        portrait = refreshed.portrait
        if portrait:
            author.portrait = portrait
            author.home_url = refreshed.home_url or author.home_url
            author.avatar_url = refreshed.avatar_url or author.avatar_url
            author.name = author.name or refreshed.name
    if not portrait:
        return []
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
        sleeper(0.35)
    return collected[:limit]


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
    if not author.tieba_uid.isdigit():
        enrich_author_uid(client, author)
    web_posts = _iter_getthread_posts(client, author, limit=limit, sleeper=sleep)
    if not author.tieba_uid.isdigit():
        if not web_posts:
            raise TiebaError("无法获取作者作品列表")
        return web_posts

    try:
        # Pull view/reply map covering the same ceiling as author threads.
        client_posts = fetch_userpost_pages(
            client, author.tieba_uid, limit=limit, sleeper=sleep
        )
    except TiebaError:
        client_posts = []
    # userpost mixes replies to other authors — only enrich matching author threads.
    by_tid = {post.tid: post for post in client_posts}
    merged: list[TiebaPostInfo] = []
    for post in web_posts:
        extra = by_tid.get(post.tid)
        title = post.title or (extra.title if extra and extra.title else "") or post.tid
        merged.append(
            TiebaPostInfo(
                tid=post.tid,
                title=title,
                url=post.url,
                view_count=(
                    extra.view_count if extra is not None else post.view_count
                ),
                forum_name=post.forum_name or (extra.forum_name if extra else ""),
                reply_count=(
                    extra.reply_count if extra is not None else post.reply_count
                ),
                published_at=post.published_at or (extra.published_at if extra else None),
            )
        )
    if not merged:
        raise TiebaError("无法获取作者作品列表")
    return merged[:limit]
