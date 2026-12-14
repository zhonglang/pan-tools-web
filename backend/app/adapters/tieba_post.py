"""Tieba web post/reply helpers (Cookie login)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
TBS_URL = "https://tieba.baidu.com/dc/common/tbs"
IMGTBS_URL = "https://tieba.baidu.com/dc/common/imgtbs"
USERINFO_URL = "https://tieba.baidu.com/f/user/json_userinfo"
LIKED_FORUMS_WEB_URL = "https://tieba.baidu.com/mo/q/newmoindex"
LIKED_FORUMS_CLIENT_URL = "http://c.tieba.baidu.com/c/f/forum/like"
CLIENT_LOGIN_URLS = (
    "http://tieba.baidu.com/c/s/login",
    "http://c.tieba.baidu.com/c/s/login",
)
FID_URL = "https://tieba.baidu.com/f/commit/share/fnameShareApi"
UPLOAD_URL = "https://uploadphotos.baidu.com/upload/pic"
THREAD_ADD_URL = "https://tieba.baidu.com/f/commit/thread/add"
POST_ADD_URL = "https://tieba.baidu.com/f/commit/post/add"
CLIENT_SECRET = "tiebaclient!!!"
CLIENT_VERSION = "6.9.2.1"
# 贴吧图床只收常见位图；网盘偶发 HEIC/ftyp 伪装成 .jpg
_JPEG_MAGIC = b"\xff\xd8\xff"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_GIF_MAGIC = b"GIF8"
_WEBP_RIFF = b"RIFF"
_WEBP_MARK = b"WEBP"


class TiebaPostError(Exception):
    def __init__(self, message: str, *, expired: bool = False, captcha: bool = False):
        super().__init__(message)
        self.expired = expired
        self.captcha = captcha


def _headers(cookie: str, *, referer: str | None = None) -> dict[str, str]:
    headers = {
        "User-Agent": DEFAULT_UA,
        "Cookie": cookie.strip(),
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "X-Requested-With": "XMLHttpRequest",
    }
    if referer:
        headers["Referer"] = referer
    return headers


def parse_jsonish(text: str | bytes | None) -> Any:
    if text is None:
        return None
    if isinstance(text, bytes):
        raw = text.decode("utf-8", errors="ignore").strip()
    else:
        raw = str(text).strip()
    if not raw:
        return None
    if not raw.startswith("{") and not raw.startswith("["):
        start = raw.find("(")
        end = raw.rfind(")")
        if start >= 0 and end > start:
            raw = raw[start + 1 : end].strip()
    try:
        return json.loads(raw)
    except Exception:
        return None


def _load_json(response) -> Any:
    text = getattr(response, "text", "") or ""
    parsed = parse_jsonish(text)
    if parsed is not None:
        return parsed
    try:
        return response.json()
    except Exception as error:
        raise TiebaPostError("贴吧返回无法解析") from error


def _cookie_has_bduss(cookie: str) -> bool:
    return bool(re.search(r"(?:^|;\s*)BDUSS=", cookie or "", flags=re.I))


def _bduss_from_cookie(cookie: str) -> str:
    match = re.search(r"(?:^|;\s*)BDUSS=([^;]+)", cookie or "", flags=re.I)
    return match.group(1).strip() if match else ""


def _normalize_profile(
    uid: Any, name: Any = "", avatar: Any = ""
) -> dict[str, str] | None:
    cleaned_uid = str(uid or "").strip()
    if not cleaned_uid or cleaned_uid in {"0", "null", "None"}:
        return None
    cleaned_name = str(name or "").strip() or cleaned_uid
    cleaned_avatar = str(avatar or "").strip()
    if cleaned_avatar and not cleaned_avatar.startswith("http"):
        cleaned_avatar = (
            f"https://himg.bdimg.com/sys/portrait/item/{cleaned_avatar}.jpg"
        )
    return {
        "uid": cleaned_uid,
        "screen_name": cleaned_name,
        "avatar_url": cleaned_avatar,
    }


def _profile_from_userinfo_payload(data: Any) -> dict[str, str] | None:
    if not isinstance(data, dict):
        return None
    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    if not isinstance(payload, dict):
        return None
    # some payloads nest again under user
    user = payload.get("user") if isinstance(payload.get("user"), dict) else payload
    return _normalize_profile(
        user.get("user_id")
        or user.get("id")
        or user.get("uid")
        or payload.get("user_id"),
        user.get("user_name")
        or user.get("user_nickname")
        or user.get("name")
        or user.get("name_show")
        or payload.get("user_name"),
        user.get("portrait_url")
        or user.get("user_portrait")
        or user.get("portrait")
        or user.get("avatar")
        or payload.get("portrait"),
    )


def _client_signed(payload: dict[str, str]) -> dict[str, str]:
    items = {str(key): str(value) for key, value in payload.items()}
    raw = "".join(f"{key}={items[key]}" for key in sorted(items)) + CLIENT_SECRET
    items["sign"] = hashlib.md5(raw.encode("utf-8")).hexdigest().upper()
    return items


def _profile_via_client_login(client, cookie: str) -> dict[str, str] | None:
    """Match iikira/baidu-tools: bdusstoken=BDUSS|null + client sign."""
    bduss = _bduss_from_cookie(cookie)
    if not bduss or not hasattr(client, "post"):
        return None
    timestamp = str(int(time.time()))
    # 字段对齐 iikira/baidu-tools NewUserInfoByBDUSS
    payload = _client_signed(
        {
            "bdusstoken": f"{bduss}|null",
            "channel_id": "",
            "channel_uid": "",
            "stErrorNums": "0",
            "subapp_type": "mini",
            "timestamp": f"{timestamp}922",
            "_client_type": "2",
            "_client_version": CLIENT_VERSION,
            "_client_id": f"wappc_{timestamp}000",
            "_phone_imei": "000000000000000",
            "from": "mini_ad_wandoujia",
            "model": "SM-G955N",
            "net_type": "1",
            "cuid": hashlib.md5(
                f"{bduss}{CLIENT_VERSION}".encode("utf-8")
            ).hexdigest().upper(),
        }
    )
    headers = {
        "User-Agent": f"bdtb for Android {CLIENT_VERSION}",
        "Cookie": f"ka=open; BDUSS={bduss}",
        "Content-Type": "application/x-www-form-urlencoded",
        "net": "1",
        "client_logid": f"{timestamp}416",
        "Connection": "Keep-Alive",
    }
    for url in CLIENT_LOGIN_URLS:
        try:
            response = client.post(url, data=payload, headers=headers, timeout=20)
        except Exception:
            continue
        data = parse_jsonish(getattr(response, "text", "") or "")
        if not isinstance(data, dict):
            continue
        if str(data.get("error_code") or "0") not in ("0", ""):
            continue
        user = data.get("user") if isinstance(data.get("user"), dict) else {}
        profile = _normalize_profile(
            user.get("id") or user.get("user_id"),
            user.get("name") or user.get("name_show") or user.get("show_nickname"),
            user.get("portrait"),
        )
        if profile is not None:
            return profile
    return None


def _profile_from_page_html(html: str) -> dict[str, str] | None:
    if not html:
        return None
    # PageData.user = {...} or "user":{..."user_id":123...}
    uid = ""
    for pattern in (
        r"PageData\.user\s*=\s*\{[^}]*?\buser_id['\"]?\s*:\s*['\"]?(\d+)",
        r"['\"]user_id['\"]\s*:\s*['\"]?(\d{5,})",
        r"\buser_id['\"]?\s*:\s*['\"]?(\d{5,})",
    ):
        match = re.search(pattern, html)
        if match:
            uid = match.group(1)
            break
    if not uid:
        return None
    name = ""
    for pattern in (
        r"\bname_show\s*:\s*['\"]([^'\"]+)",
        r"\buser_name\s*:\s*['\"]([^'\"]+)",
        r"['\"]name_show['\"]\s*:\s*['\"]([^'\"]+)",
        r"['\"]user_name['\"]\s*:\s*['\"]([^'\"]+)",
    ):
        match = re.search(pattern, html)
        if match:
            name = match.group(1)
            break
    portrait = ""
    match = re.search(r"\bportrait\s*:\s*['\"]([^'\"]+)", html)
    if match:
        portrait = match.group(1)
    return _normalize_profile(uid, name, portrait)


def _profile_via_homepage(client, cookie: str) -> dict[str, str] | None:
    try:
        response = client.get(
            "https://tieba.baidu.com/",
            headers={
                **_headers(cookie, referer="https://www.baidu.com/"),
                "Accept": "text/html,application/xhtml+xml",
            },
            timeout=20,
            follow_redirects=True,
        )
    except Exception:
        return None
    return _profile_from_page_html(getattr(response, "text", "") or "")


def fetch_tbs(client, cookie: str) -> str:
    if not _cookie_has_bduss(cookie):
        raise TiebaPostError("Cookie 缺少 BDUSS", expired=True)
    # tbs 只需 BDUSS，避免其它域 Cookie 干扰
    bduss = _bduss_from_cookie(cookie)
    response = client.get(
        TBS_URL,
        headers=_headers(f"BDUSS={bduss}", referer="https://tieba.baidu.com/"),
        timeout=20,
    )
    data = _load_json(response)
    if not isinstance(data, dict) or int(data.get("is_login") or 0) != 1:
        raise TiebaPostError("贴吧登录已失效，请重新扫码绑定", expired=True)
    tbs = str(data.get("tbs") or "").strip()
    if not tbs:
        raise TiebaPostError("获取 tbs 失败")
    return tbs


def fetch_profile_best_effort(client, cookie: str) -> dict[str, str] | None:
    """Return profile if any strategy works; never raises for empty profile."""
    try:
        fetch_tbs(client, cookie)
    except TiebaPostError:
        # Cookie 可能仍可用于客户端登录
        pass
    except Exception:
        pass
    # 1) 客户端 bdusstoken 登录（最稳）
    profile = _profile_via_client_login(client, cookie)
    if profile is not None:
        return profile
    # 2) web json_userinfo
    try:
        response = client.get(
            USERINFO_URL,
            headers=_headers(cookie, referer="https://tieba.baidu.com/"),
            timeout=20,
        )
        profile = _profile_from_userinfo_payload(
            parse_jsonish(getattr(response, "text", "") or "")
        )
        if profile is not None:
            return profile
    except Exception:
        pass
    # 3) 首页 PageData.user
    profile = _profile_via_homepage(client, cookie)
    if profile is not None:
        return profile
    return None


def fetch_profile(client, cookie: str) -> dict[str, str]:
    profile = fetch_profile_best_effort(client, cookie)
    if profile is not None:
        return profile
    raise TiebaPostError("读取贴吧资料失败，请重新扫码绑定")


def _ok_no(data: dict) -> bool:
    """Tieba web APIs use no=0 for success; avoid `0 or -1` falsy trap."""
    return data.get("no") in (0, "0")


def _lookup_forum_fid(client, cookie: str, name: str) -> str | None:
    response = client.get(
        FID_URL,
        params={"fname": name, "ie": "utf-8"},
        headers=_headers(cookie, referer="https://tieba.baidu.com/"),
        timeout=20,
    )
    data = _load_json(response)
    if not isinstance(data, dict) or not _ok_no(data):
        return None
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    fid_raw = payload.get("fid")
    if fid_raw in (None, "", 0, "0"):
        return None
    fid = str(fid_raw).strip()
    return fid or None


def resolve_forum(client, cookie: str, forum: str) -> tuple[str, str]:
    """Return (kw, fid). Accepts names with trailing 吧 and retries without it."""
    name = (forum or "").strip()
    if not name:
        raise TiebaPostError("请填写贴吧名称")
    candidates = [name]
    # 用户常填「漫剧吧」，接口 fname 一般不含末尾「吧」
    if name.endswith("吧") and len(name) > 1:
        candidates.append(name[:-1])
    for candidate in candidates:
        fid = _lookup_forum_fid(client, cookie, candidate)
        if fid:
            return candidate, fid
    raise TiebaPostError(f"找不到贴吧「{name}」")


def resolve_forum_fid(client, cookie: str, forum: str) -> str:
    _kw, fid = resolve_forum(client, cookie, forum)
    return fid


def _forum_row(name: Any, fid: Any) -> dict[str, str] | None:
    cleaned_name = str(name or "").strip()
    cleaned_fid = str(fid or "").strip()
    if not cleaned_name:
        return None
    if cleaned_fid in {"", "0", "None", "null"}:
        cleaned_fid = ""
    return {"name": cleaned_name, "fid": cleaned_fid}


def _liked_forums_via_web(client, cookie: str) -> list[dict[str, str]]:
    try:
        response = client.get(
            LIKED_FORUMS_WEB_URL,
            headers=_headers(cookie, referer="https://tieba.baidu.com/"),
            timeout=20,
        )
    except Exception:
        return []
    data = parse_jsonish(getattr(response, "text", "") or "")
    if not isinstance(data, dict):
        return []
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    rows = payload.get("like_forum") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = _forum_row(row.get("forum_name") or row.get("name"), row.get("forum_id") or row.get("id"))
        if item is None or item["name"] in seen:
            continue
        seen.add(item["name"])
        out.append(item)
    return out


def _liked_forums_via_client(client, cookie: str) -> list[dict[str, str]]:
    bduss = _bduss_from_cookie(cookie)
    if not bduss or not hasattr(client, "post"):
        return []
    timestamp = str(int(time.time()))
    payload = _client_signed(
        {
            "BDUSS": bduss,
            "_client_type": "2",
            "_client_id": f"wappc_{timestamp}",
            "_client_version": CLIENT_VERSION,
            "_phone_imei": "000000000000000",
            "from": "tieba",
            "page_no": "1",
            "page_size": "200",
            "model": "SM-G955N",
            "net_type": "1",
            "timestamp": timestamp,
            "vcode_tag": "11",
        }
    )
    try:
        response = client.post(
            LIKED_FORUMS_CLIENT_URL,
            data=payload,
            headers={
                "User-Agent": f"bdtb for Android {CLIENT_VERSION}",
                "Cookie": f"ka=open; BDUSS={bduss}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=20,
        )
    except Exception:
        return []
    data = parse_jsonish(getattr(response, "text", "") or "")
    if not isinstance(data, dict):
        return []
    if str(data.get("error_code") or "0") not in ("0", ""):
        return []
    forum_list = data.get("forum_list")
    buckets: list[Any] = []
    if isinstance(forum_list, dict):
        for key in ("gconforum", "non-gconforum"):
            value = forum_list.get(key)
            if isinstance(value, list):
                buckets.extend(value)
            elif isinstance(value, dict):
                buckets.append(value)
    elif isinstance(forum_list, list):
        buckets = forum_list
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in buckets:
        if not isinstance(row, dict):
            continue
        item = _forum_row(row.get("name") or row.get("forum_name"), row.get("id") or row.get("forum_id"))
        if item is None or item["name"] in seen:
            continue
        seen.add(item["name"])
        out.append(item)
    return out


def list_liked_forums(client, cookie: str) -> list[dict[str, str]]:
    """Return followed forums as [{name, fid}, ...] in API order."""
    if not _cookie_has_bduss(cookie):
        raise TiebaPostError("Cookie 缺少 BDUSS", expired=True)
    # web 常用列表优先（顺序更接近用户手机端「常用」），失败再走客户端关注接口
    forums = _liked_forums_via_web(client, cookie)
    if forums:
        return forums
    forums = _liked_forums_via_client(client, cookie)
    if forums:
        return forums
    raise TiebaPostError("该账号没有关注任何贴吧")


def pick_forum_name(
    forums: list[dict[str, str]], preferred: str | None = None
) -> str:
    """Prefer an explicit name if it is in the list; otherwise first followed forum."""
    if not forums:
        raise TiebaPostError("该账号没有关注任何贴吧")
    wanted = (preferred or "").strip()
    if wanted.endswith("吧") and len(wanted) > 1:
        candidates = [wanted, wanted[:-1]]
    else:
        candidates = [wanted] if wanted else []
    names = {row["name"]: row["name"] for row in forums}
    # case-insensitive match for Latin names; Chinese exact
    lower_map = {row["name"].casefold(): row["name"] for row in forums}
    for candidate in candidates:
        if candidate in names:
            return names[candidate]
        folded = candidate.casefold()
        if folded in lower_map:
            return lower_map[folded]
    if wanted:
        raise TiebaPostError(
            f"「{wanted}」不在该账号关注的贴吧中，请从关注列表选择"
        )
    return forums[0]["name"]


def is_uploadable_image(raw: bytes) -> bool:
    if not raw or len(raw) < 12:
        return False
    if raw.startswith(_JPEG_MAGIC) or raw.startswith(_PNG_MAGIC) or raw.startswith(
        _GIF_MAGIC
    ):
        return True
    if raw.startswith(_WEBP_RIFF) and raw[8:12] == _WEBP_MARK:
        return True
    return False


def is_heif_bytes(raw: bytes) -> bool:
    """HEIC/HEIF still image often disguised as .jpg from cloud drives."""
    return bool(raw) and len(raw) >= 12 and raw[4:8] == b"ftyp"


def jpeg_dimensions(raw: bytes) -> tuple[int, int] | None:
    """Return the largest SOF width/height (skip EXIF thumbnail)."""
    if not raw or not raw.startswith(_JPEG_MAGIC):
        return None
    best: tuple[int, int] | None = None
    best_area = 0
    i = 2
    length = len(raw)
    while i + 9 < length:
        if raw[i] != 0xFF:
            i += 1
            continue
        marker = raw[i + 1]
        if marker == 0xD9:  # EOI
            break
        if marker == 0xDA:  # SOS — image data follows
            break
        if marker in (0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0x01):
            i += 2
            continue
        if marker == 0x00 or marker == 0xFF:
            i += 1
            continue
        if i + 4 > length:
            break
        seg_len = int.from_bytes(raw[i + 2 : i + 4], "big")
        if seg_len < 2 or i + 2 + seg_len > length:
            break
        # SOF0 / SOF2 baseline & progressive
        if marker in (0xC0, 0xC2) and seg_len >= 7:
            height = int.from_bytes(raw[i + 5 : i + 7], "big")
            width = int.from_bytes(raw[i + 7 : i + 9], "big")
            area = width * height
            if area > best_area:
                best_area = area
                best = (width, height)
        i += 2 + seg_len
    return best


def _image_content_type(raw: bytes, filename: str) -> tuple[str, str]:
    name = (filename or "image.jpg").strip() or "image.jpg"
    lower = name.lower()
    if raw.startswith(_PNG_MAGIC) or lower.endswith(".png"):
        return ("image.png" if not lower.endswith(".png") else name, "image/png")
    if raw.startswith(_GIF_MAGIC) or lower.endswith(".gif"):
        return ("image.gif" if not lower.endswith(".gif") else name, "image/gif")
    if (raw.startswith(_WEBP_RIFF) and raw[8:12] == _WEBP_MARK) or lower.endswith(
        ".webp"
    ):
        return ("image.webp" if not lower.endswith(".webp") else name, "image/webp")
    # 默认按 jpeg；网盘文件名常很长，缩短以免上传校验失败
    short = name if lower.endswith((".jpg", ".jpeg")) else "image.jpg"
    if len(short) > 64:
        short = "image.jpg"
    return (short, "image/jpeg")


def _run_convert_command(command: list[str]) -> bool:
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("image convert failed: %s (%s)", command[:2], error)
        return False
    return completed.returncode == 0


def _convert_heif_with_pillow(src: str, dst: str) -> bool:
    try:
        from pillow_heif import register_heif_opener
        from PIL import Image
    except Exception:
        return False
    try:
        register_heif_opener()
        with Image.open(src) as image:
            rgb = image.convert("RGB")
            rgb.save(dst, format="JPEG", quality=95)
        return True
    except Exception as error:
        logger.warning("pillow HEIF convert failed: %s", error)
        return False


def _is_likely_heic_tile(dims: tuple[int, int] | None) -> bool:
    """ffmpeg often dumps a single 512×512 HEIC grid tile."""
    if dims is None:
        return True
    width, height = dims
    if width <= 0 or height <= 0:
        return True
    # typical grid tile; also reject tiny thumbnails
    if width <= 512 and height <= 512:
        return True
    return False


def convert_heif_to_jpeg(raw: bytes) -> bytes | None:
    """Convert HEIC/HEIF (incl. tiled grids) to full-resolution JPEG.

    Prefer macOS ``sips`` / Pillow — ffmpeg often only exports one 512px tile.
    Reject tile-sized outputs and fall through to the next converter.
    """
    if not raw:
        return None
    with tempfile.TemporaryDirectory(prefix="tieba-heif-") as folder:
        src = os.path.join(folder, "input.heic")
        dst = os.path.join(folder, "output.jpg")
        with open(src, "wb") as handle:
            handle.write(raw)

        def _try_read_good_jpeg(*, reject_tile: bool = False) -> bytes | None:
            if not os.path.isfile(dst):
                return None
            with open(dst, "rb") as handle:
                out = handle.read()
            if not out.startswith(_JPEG_MAGIC):
                return None
            if reject_tile:
                dims = jpeg_dimensions(out)
                if _is_likely_heic_tile(dims):
                    logger.warning(
                        "HEIF convert produced tile-sized JPEG %s, trying next method",
                        dims,
                    )
                    try:
                        os.remove(dst)
                    except OSError:
                        pass
                    return None
            return out

        # 1) pillow-heif（跨平台，Linux Docker 与 macOS 行为一致，完整合成 HEIC grid）
        if _convert_heif_with_pillow(src, dst):
            good = _try_read_good_jpeg(reject_tile=False)
            if good is not None:
                return good
        # 2) sips（macOS 系统兜底）
        sips = shutil.which("sips")
        if sips and _run_convert_command(
            [sips, "-s", "format", "jpeg", src, "--out", dst]
        ):
            good = _try_read_good_jpeg(reject_tile=False)
            if good is not None:
                return good
        # 3) ffmpeg 兜底（可能只导出单分块；若仍是 tile 则放弃）
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg and _run_convert_command(
            [
                ffmpeg,
                "-y",
                "-i",
                src,
                "-frames:v",
                "1",
                "-update",
                "1",
                dst,
            ]
        ):
            good = _try_read_good_jpeg(reject_tile=True)
            if good is not None:
                return good
        return None


def prepare_image_for_upload(
    filename: str, raw: bytes
) -> tuple[str, bytes, str] | None:
    """Return (filename, bytes, content_type) ready for Tieba upload, or None."""
    if not raw:
        return None
    data = raw
    name = filename or "image.jpg"
    if not is_uploadable_image(data):
        if not is_heif_bytes(data):
            return None
        converted = convert_heif_to_jpeg(data)
        if not converted:
            return None
        data = converted
        name = "image.jpg"
    safe_name, content_type = _image_content_type(data, name)
    return safe_name, data, content_type


def format_tieba_rich_text(text: str) -> str:
    """Tieba web commit strips plain \\n; [br] is preserved as real line breaks."""
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    # avoid turning already-formatted content into [br][br] spam
    if "[br]" in normalized.casefold():
        return normalized.strip()
    return normalized.strip().replace("\n", "[br]")


def fetch_imgtbs(client, cookie: str) -> str:
    """Image-upload tbs; falls back to common tbs when imgtbs is unavailable."""
    bduss = _bduss_from_cookie(cookie)
    cookie_header = f"BDUSS={bduss}" if bduss else cookie
    try:
        response = client.get(
            IMGTBS_URL,
            headers=_headers(cookie_header, referer="https://tieba.baidu.com/"),
            timeout=20,
        )
        data = parse_jsonish(getattr(response, "text", "") or "")
        if isinstance(data, dict):
            payload = data.get("data") if isinstance(data.get("data"), dict) else {}
            tbs = str(payload.get("tbs") or data.get("tbs") or "").strip()
            if tbs:
                return tbs
    except Exception:
        pass
    return fetch_tbs(client, cookie)


def upload_image(
    client, cookie: str, filename: str, raw: bytes, *, fid: str
) -> dict[str, str]:
    prepared = prepare_image_for_upload(filename, raw)
    if prepared is None:
        raise TiebaPostError("配图格式不受支持（需 JPEG/PNG/GIF/WebP，HEIC 可自动转换）")
    safe_name, payload, content_type = prepared
    fid_text = str(fid or "").strip()
    if not fid_text:
        raise TiebaPostError("缺少贴吧 fid，无法上传配图")
    tbs = fetch_imgtbs(client, cookie)
    bduss = _bduss_from_cookie(cookie)
    cookie_header = f"BDUSS={bduss}" if bduss else cookie
    response = client.post(
        UPLOAD_URL,
        params={
            "tbs": tbs,
            "fid": fid_text,
            "save_yun_album": "1",
        },
        headers=_headers(cookie_header, referer="https://tieba.baidu.com/"),
        files={"file": (safe_name, payload, content_type)},
        timeout=60,
    )
    data = _load_json(response)
    if not isinstance(data, dict):
        raise TiebaPostError("上传贴吧图片失败")
    err_no = data.get("err_no")
    if err_no not in (0, "0", None):
        msg = str(data.get("err_msg") or data.get("error") or "").strip()
        raise TiebaPostError(msg[:200] or f"上传贴吧图片失败({err_no})")
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    encode = str(info.get("pic_id_encode") or "").strip()
    # 与网页编辑器一致：imgsa + forum/pic/item 原图路径
    if encode:
        url = f"http://imgsa.baidu.com/forum/pic/item/{encode}.jpg"
    else:
        url = str(
            info.get("pic_water")
            or info.get("pic_url")
            or data.get("pic_url")
            or ""
        ).strip()
    if not url:
        raise TiebaPostError("上传贴吧图片未返回地址")
    width = str(info.get("fullpic_width") or info.get("width") or "").strip()
    height = str(info.get("fullpic_height") or info.get("height") or "").strip()
    return {"url": url, "width": width, "height": height, "pic_id_encode": encode}


def _embed_image_bbcode(uploaded: dict[str, str]) -> str:
    """Tieba only renders images when [img] carries pic_type/width/height."""
    url = str(uploaded.get("url") or "").strip()
    if url.startswith("http://"):
        url = "https://" + url[len("http://") :]
    try:
        width = max(1, int(str(uploaded.get("width") or "0")))
    except ValueError:
        width = 0
    try:
        height = max(1, int(str(uploaded.get("height") or "0")))
    except ValueError:
        height = 0
    # 与网页编辑器一致：展示宽度上限 560
    if width > 0 and height > 0:
        display_w = min(width, 560)
        display_h = max(1, round(height * display_w / width))
    else:
        display_w, display_h = 560, 560
    return f"[img pic_type=0 width={display_w} height={display_h}]{url}[/img]"


def _raise_commit_error(data: dict) -> None:
    code = data.get("no")
    if code in (0, "0", None) and not data.get("err_code"):
        # some payloads use err_code
        err_code = data.get("err_code")
        if err_code in (None, 0, "0"):
            return
    err_code = data.get("err_code") or data.get("no")
    msg = str(
        data.get("error") or data.get("errmsg") or data.get("msg") or ""
    ).strip()
    text = json.dumps(data, ensure_ascii=False)
    if "验证码" in msg or "验证码" in text or str(err_code) in {"2150040", "5"}:
        raise TiebaPostError(msg or "贴吧要求验证码，请稍后手动处理", captcha=True)
    if "登录" in msg or str(err_code) in {"1", "11"}:
        raise TiebaPostError(msg or "贴吧登录已失效，请重新粘贴 Cookie", expired=True)
    # 232000：内容含裸 HTML（如 <a>/<br>）时服务端按错误编码解析并拒绝
    if str(err_code) in {"232000", "2000"}:
        raise TiebaPostError(
            msg or "贴吧拒绝该评论内容（请勿使用 HTML，改用 [url]/[br]）"
        )
    raise TiebaPostError(msg or f"贴吧发帖失败({err_code})")


def create_thread(
    client,
    cookie: str,
    *,
    forum: str,
    title: str,
    content: str,
    images: list[tuple[str, bytes]] | None = None,
) -> dict[str, str]:
    tbs = fetch_tbs(client, cookie)
    kw, fid = resolve_forum(client, cookie, forum)
    body = format_tieba_rich_text(content or "")
    uploaded_count = 0
    for filename, raw in images or []:
        if not raw:
            continue
        prepared = prepare_image_for_upload(filename, raw)
        if prepared is None:
            logger.warning(
                "tieba skip unsupported image %s (bytes=%d, heif=%s)",
                filename,
                len(raw),
                is_heif_bytes(raw),
            )
            continue
        safe_name, safe_bytes, _ = prepared
        try:
            uploaded = upload_image(client, cookie, safe_name, safe_bytes, fid=fid)
        except TiebaPostError as err:
            logger.warning("tieba upload image %s failed: %s", filename, err)
            # 单张失败不阻断整帖；继续尝试其余配图
            continue
        embed = _embed_image_bbcode(uploaded)
        body = f"{body}[br][br]{embed}" if body else embed
        uploaded_count += 1
        if uploaded_count >= 9:
            break
    if not (title or "").strip() and not body:
        raise TiebaPostError("贴吧标题和正文不能同时为空")
    data = {
        "ie": "utf-8",
        "kw": kw,
        "fid": fid,
        "tid": "0",
        "vcode_md5": "",
        "floor_num": "0",
        "rich_text": "1",
        "tbs": tbs,
        "content": body,
        "title": (title or "").strip(),
        "prefix": "",
        "is_winphone": "0",
    }
    response = client.post(
        THREAD_ADD_URL,
        data=data,
        headers=_headers(
            cookie, referer=f"https://tieba.baidu.com/f?kw={quote(kw)}"
        ),
        timeout=30,
    )
    payload = _load_json(response)
    if not isinstance(payload, dict):
        raise TiebaPostError("贴吧发帖返回异常")
    if not _ok_no(payload):
        _raise_commit_error(payload)
    info = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    tid = str(info.get("tid") or info.get("thread_id") or "").strip()
    if not tid:
        # sometimes nested
        tid = str(payload.get("tid") or "").strip()
    if not tid:
        raise TiebaPostError("发帖成功但未返回帖子 ID")
    return {
        "tid": tid,
        "fid": fid,
        "forum": kw,
        "url": f"https://tieba.baidu.com/p/{tid}",
        "images": str(uploaded_count),
    }


def create_reply(
    client,
    cookie: str,
    *,
    forum: str,
    fid: str,
    tid: str,
    content: str,
) -> dict[str, str]:
    text = format_tieba_rich_text(content or "")
    if not text:
        raise TiebaPostError("评论内容为空")
    tbs = fetch_tbs(client, cookie)
    data = {
        "ie": "utf-8",
        "kw": forum.strip(),
        "fid": fid,
        "tid": tid,
        "vcode_md5": "",
        "floor_num": "0",
        "rich_text": "1",
        "tbs": tbs,
        "content": text,
        "is_winphone": "0",
    }
    response = client.post(
        POST_ADD_URL,
        data=data,
        headers=_headers(
            cookie, referer=f"https://tieba.baidu.com/p/{tid}"
        ),
        timeout=30,
    )
    payload = _load_json(response)
    if not isinstance(payload, dict):
        raise TiebaPostError("贴吧评论返回异常")
    if not _ok_no(payload):
        _raise_commit_error(payload)
    info = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    # 网页版 post/add 成功时常不回 pid；no/err_code=0 即视为已发表
    pid = str(info.get("pid") or info.get("post_id") or "").strip()
    if not pid and info.get("tid") is not None:
        pid = "ok"
    return {"pid": pid, "tid": tid}
