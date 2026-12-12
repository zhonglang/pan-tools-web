import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from datetime import datetime, timezone
from urllib.parse import quote, urlparse

import httpx

from app.pans.baidu import DirEntry, stream_ranged_download
from app.pans.errors import (
    DuplicateName,
    InvalidLink,
    LoginRejected,
    RateLimited,
    TransferFailed,
    UploadCancelled,
    WrongPassword,
)

API = "https://api-pan.xunlei.com/drive/v1"
AUTH = "https://xluser-ssl.xunlei.com/v1"
CLIENT_ID = "Xp6vsxz_7IYVw2BB"
CLIENT_SECRET = "Xp6vsy4tN9toTVdMSpomVdXpRmES"
CLIENT_VERSION = "8.31.0.9726"
# Web login client. Drive file calls reject tokens issued to it.
LOGIN_CLIENT_ID = "XW5SkOhLDjnOZP7J"
LOGIN_USER_AGENT = "Mozilla/5.0"
PACKAGE_NAME = "com.xunlei.downloadprovider"
USER_AGENT = (
    "ANDROID-com.xunlei.downloadprovider/8.31.0.9726 "
    "netWorkType/WIFI appid/40 deviceName/pan-tools deviceModel/pan-tools "
    "OSVersion/13 protocolVersion/301 platformVersion/10 sdkVersion/512000"
)
DOWNLOAD_UA = "Dalvik/2.1.0 (Linux; U; Android 13; pan-tools Build/TQ3A.230805.001)"
ALGORITHMS = (
    "9uJNVj/wLmdwKrJaVj/omlQ",
    "Oz64Lp0GigmChHMf/6TNfxx7O9PyopcczMsnf",
    "Eb+L7Ce+Ej48u",
    "jKY0",
    "ASr0zCl6v8W4aidjPK5KHd1Lq3t+vBFf41dqv5+fnOd",
    "wQlozdg6r1qxh0eRmt3QgNXOvSZO6q/GXK",
    "gmirk+ciAvIgA/cxUUCema47jr/YToixTT+Q6O",
    "5IiCoM9B1/788ntB",
    "P07JH0h6qoM6TSUAK2aL9T5s2QBVeY9JWvalf",
    "+oK0AN",
)
_TOKEN_ERRORS = {10, 16, 4121, 4122}
_PENDING = {"authorization_pending", "slow_down"}
_EXPIRED = {"expired_token", "access_denied"}
_ACCESS_SKEW_SECONDS = 120


class XunleiAdapter:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.warmed: str | None = None

    def _creds(self, cookie: str) -> dict:
        source = self.warmed if isinstance(self.warmed, str) and self.warmed else cookie
        return _loads(source)

    def prepare(self, cookie: str) -> str:
        credential = self._live(self._creds(cookie))
        return self._remember(credential)

    def verify_login(self, cookie: str) -> str:
        try:
            credential = self._live(self._creds(cookie), action="GET:/v1/user/me")
            payload = self._send(
                "GET", f"{AUTH}/user/me", credential, action="GET:/v1/user/me"
            )
        except TransferFailed as exc:
            raise LoginRejected() from exc
        for key in ("name", "username", "nickname"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return "迅雷用户"

    def list_dir(self, cookie: str, directory: str) -> list[DirEntry]:
        credential = self._live(self._creds(cookie))
        parent = _fid(directory)
        entries: list[DirEntry] = []
        page = ""
        for _ in range(100):
            payload = self._send(
                "GET",
                f"{API}/files",
                credential,
                params={
                    "parent_id": parent,
                    "page_token": page,
                    "limit": "100",
                    "with_audit": "true",
                    "filters": '{"phase":{"eq":"PHASE_TYPE_COMPLETE"},"trashed":{"eq":false}}',
                },
            )
            files = payload.get("files") or []
            if not isinstance(files, list):
                raise TransferFailed()
            for item in files:
                if isinstance(item, dict):
                    entries.append(_entry(item))
            page = (
                payload.get("next_page_token")
                if isinstance(payload.get("next_page_token"), str)
                else ""
            )
            if not page:
                return entries

    def search(
        self, cookie: str, directory: str, keyword: str, *, limit: int = 500
    ) -> list[DirEntry]:
        needle = keyword.strip().lower()
        if not needle:
            return []
        target_dir = directory.strip().rstrip("/") or "/"
        entries = self.list_dir(cookie, target_dir)
        return [
            entry for entry in entries if needle in entry.name.lower()
        ][:limit]
        raise TransferFailed()

    def create_dir(self, cookie: str, directory: str, name: str) -> DirEntry:
        credential = self._live(self._creds(cookie))
        payload = self._send(
            "POST",
            f"{API}/files",
            credential,
            body={"kind": "drive#folder", "name": name, "parent_id": _fid(directory)},
        )
        file = payload.get("file") if isinstance(payload.get("file"), dict) else payload
        fid = file.get("id") if isinstance(file, dict) else None
        if not isinstance(fid, str) or not fid:
            raise TransferFailed()
        return DirEntry(name=name, path=f"/{fid}", is_dir=True)

    def ensure_dir(self, cookie: str, path: str) -> None:
        return None

    def ensure_subdir(self, cookie: str, dest: str, relative_dir: str) -> str:
        relative = relative_dir.replace("\\", "/").strip("/")
        current = dest.strip() or "/"
        if not relative:
            return current
        for name in relative.split("/"):
            if not name:
                continue
            match = next(
                (
                    entry
                    for entry in self.list_dir(cookie, current)
                    if entry.is_dir and entry.name == name
                ),
                None,
            )
            if match is not None:
                current = match.path
            else:
                current = self.create_dir(cookie, current, name).path
        return current

    def upload_file(
        self,
        cookie: str,
        dest_dir: str,
        filename: str,
        stream,
        size: int,
        *,
        on_progress=None,
        should_stop=None,
    ) -> None:
        if should_stop and should_stop():
            raise UploadCancelled()
        data = stream.read()
        if size and len(data) != size:
            raise TransferFailed("文件大小不一致")
        actual = len(data)
        gcid = _gcid_hex(data)
        credential = self._live(self._creds(cookie), action="POST:/drive/v1/files")
        payload = self._send(
            "POST",
            f"{API}/files",
            credential,
            body={
                "kind": "drive#file",
                "parent_id": _fid(dest_dir),
                "name": filename,
                "size": actual,
                "hash": gcid,
                "upload_type": "UPLOAD_TYPE_RESUMABLE",
            },
            action="POST:/drive/v1/files",
        )
        if payload.get("upload_type") != "UPLOAD_TYPE_RESUMABLE":
            if on_progress:
                on_progress(actual)
            return
        resumable = (
            payload.get("resumable")
            if isinstance(payload.get("resumable"), dict)
            else {}
        )
        params = (
            resumable.get("params") if isinstance(resumable.get("params"), dict) else {}
        )
        bucket = params.get("bucket")
        key = params.get("key")
        endpoint = params.get("endpoint")
        access_key = params.get("access_key_id")
        secret_key = params.get("access_key_secret")
        token = params.get("security_token")
        if not all(
            isinstance(value, str) and value
            for value in (bucket, key, endpoint, access_key, secret_key, token)
        ):
            raise TransferFailed()
        assert (
            isinstance(bucket, str)
            and isinstance(key, str)
            and isinstance(endpoint, str)
        )
        assert (
            isinstance(access_key, str)
            and isinstance(secret_key, str)
            and isinstance(token, str)
        )
        if should_stop and should_stop():
            raise UploadCancelled()
        _s3_put_object(
            self.client,
            endpoint=endpoint,
            bucket=bucket,
            key=key,
            access_key=access_key,
            secret_key=secret_key,
            session_token=token,
            body=data,
        )
        if on_progress:
            on_progress(actual)

    def rename(self, cookie: str, path: str, new_name: str) -> None:
        credential = self._live(self._creds(cookie))
        self._send(
            "PATCH", f"{API}/files/{_fid(path)}", credential, body={"name": new_name}
        )

    def delete(self, cookie: str, path: str) -> None:
        self.delete_many(cookie, [path])

    def delete_many(
        self,
        cookie: str,
        paths: list[str],
        *,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        ids = [_fid(path) for path in paths if path]
        if not ids:
            return
        wait = sleeper or time.sleep
        credential = self._live(self._creds(cookie))
        payload = self._send(
            "POST",
            f"{API}/files:batchTrash",
            credential,
            body={"ids": ids},
            action="POST:/drive/v1/files:batchTrash",
        )
        task_id = (
            payload.get("task_id") if isinstance(payload.get("task_id"), str) else None
        )
        if task_id:
            self._wait_drive_task(cookie, task_id, wait)

    def copy(
        self,
        cookie: str,
        path: str,
        dest: str,
        new_name: str,
        *,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        wait = sleeper or time.sleep
        existing = self.list_dir(cookie, dest)
        if any(entry.name == new_name for entry in existing):
            raise DuplicateName()
        before = {entry.path for entry in existing}
        credential = self._live(self._creds(cookie))
        payload = self._send(
            "POST",
            f"{API}/files:batchCopy",
            credential,
            body={"ids": [_fid(path)], "to": {"parent_id": _fid(dest)}},
            action="POST:/drive/v1/files:batchCopy",
        )
        task_id = (
            payload.get("task_id") if isinstance(payload.get("task_id"), str) else None
        )
        if task_id:
            self._wait_drive_task(cookie, task_id, wait)
        newcomers: list[DirEntry] = []
        for _ in range(20):
            after = self.list_dir(cookie, dest)
            newcomers = [entry for entry in after if entry.path not in before]
            if newcomers:
                break
            wait(0.5)
        if not newcomers:
            raise TransferFailed()
        item = newcomers[0]
        if item.name != new_name:
            self.rename(cookie, item.path, new_name)

    def move(
        self,
        cookie: str,
        path: str,
        dest: str,
        *,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        self.move_many(cookie, [path], dest, sleeper=sleeper)

    def move_many(
        self,
        cookie: str,
        paths: list[str],
        dest: str,
        *,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        ids = [_fid(path) for path in paths if path]
        if not ids:
            return
        wait = sleeper or time.sleep
        credential = self._live(self._creds(cookie))
        payload = self._send(
            "POST",
            f"{API}/files:batchMove",
            credential,
            body={"ids": ids, "to": {"parent_id": _fid(dest)}},
            action="POST:/drive/v1/files:batchMove",
        )
        task_id = (
            payload.get("task_id") if isinstance(payload.get("task_id"), str) else None
        )
        if task_id:
            self._wait_drive_task(cookie, task_id, wait)

    def transfer_share(
        self,
        cookie: str,
        surl: str,
        password: str | None,
        directory: str,
        *,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        credential = self._live(self._creds(cookie))
        share_id = _share_id(surl)
        detail = self._send(
            "GET",
            f"{API}/share",
            credential,
            params={"share_id": share_id, "pass_code": password or "", "limit": "100"},
            invalid=True,
        )
        token = detail.get("pass_code_token")
        files = detail.get("files") or []
        if not isinstance(token, str) or not token or not isinstance(files, list):
            raise InvalidLink()
        file_ids = [
            item.get("id")
            for item in files
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ]
        if not file_ids:
            raise InvalidLink()
        self._send(
            "POST",
            f"{API}/share/restore",
            credential,
            body={
                "parent_id": _fid(directory),
                "share_id": share_id,
                "pass_code_token": token,
                "ancestor_ids": [],
                "file_ids": file_ids,
                "specify_parent_id": True,
            },
        )

    def open_download(self, cookie: str, path: str):
        credential = self._live(self._creds(cookie))
        payload = self._send("GET", f"{API}/files/{_fid(path)}", credential)
        candidates = _download_candidates(payload)
        if not candidates:
            raise TransferFailed()
        headers = {"User-Agent": DOWNLOAD_UA}
        for url in candidates:
            try:
                return stream_ranged_download(self.client, url, headers)
            except TransferFailed:
                continue
        raise TransferFailed("迅雷下载节点连接失败")

    def list_share_records(self, cookie: str) -> list[dict]:
        credential = self._live(self._creds(cookie))
        records: list[dict] = []
        page = ""
        for _ in range(100):
            payload = self._send(
                "GET",
                f"{API}/share/list",
                credential,
                params={"limit": "100", "page_token": page},
            )
            batch = payload.get("data")
            if batch is None:
                batch = payload.get("list") or []
            if not isinstance(batch, list):
                raise TransferFailed()
            for item in batch:
                if isinstance(item, dict):
                    records.append(_share_record(item))
            page = (
                payload.get("next_page_token")
                if isinstance(payload.get("next_page_token"), str)
                else ""
            )
            if not page:
                return records
        raise TransferFailed()

    def create_share(
        self,
        cookie: str,
        fs_id: int | None,
        password: str,
        period: str = "0",
        path: str | None = None,
        name: str | None = None,
        *,
        sleeper: Callable[[float], None] | None = None,
        file_ids: list[str] | None = None,
    ) -> tuple[str, str]:
        credential = self._live(self._creds(cookie))
        ids = list(file_ids) if file_ids is not None else [_fid(path or "")]
        if not ids or any(not item for item in ids):
            raise TransferFailed()
        days = {"0": "-1", "1": "1", "7": "7", "30": "30"}.get(period, "-1")
        body: dict = {
            "file_ids": ids,
            "share_to": "copy",
            "title": name or "分享",
            "expiration_days": days,
            "restore_limit": "-1",
            "params": {"withPassCodeInLink": "true"},
        }
        created = self._send("POST", f"{API}/share", credential, body=body)
        share_id = created.get("share_id")
        url = (
            created.get("share_url")
            if isinstance(created.get("share_url"), str)
            else ""
        )
        if not url and isinstance(share_id, str) and share_id:
            url = f"https://pan.xunlei.com/s/{share_id}"
        returned = (
            created.get("pass_code")
            if isinstance(created.get("pass_code"), str)
            else ""
        )
        code = returned.strip()
        if not url or not code:
            raise TransferFailed()
        base = url.split("#", 1)[0].split("?", 1)[0]
        return f"{base}?pwd={code}#", code

    def _live(self, credential: dict, *, action: str = "GET:/drive/v1/files") -> dict:
        if _access_expiring(credential):
            return self._refresh(credential)
        if credential.get("captcha_token"):
            self._remember(credential)
            return credential
        return self._captcha(credential, action)

    def _captcha(self, credential: dict, action: str) -> dict:
        timestamp = str(int(time.time() * 1000))
        device_id = credential["device_id"]
        client_id = _client_id(credential)
        if client_id == LOGIN_CLIENT_ID:
            body = {
                "action": action,
                "captcha_token": credential.get("captcha_token") or "",
                "client_id": client_id,
                "device_id": device_id,
                "meta": {"timestamp": timestamp},
            }
        else:
            body = {
                "action": action,
                "captcha_token": credential.get("captcha_token") or "",
                "client_id": CLIENT_ID,
                "device_id": device_id,
                "meta": {
                    "client_version": CLIENT_VERSION,
                    "package_name": PACKAGE_NAME,
                    "user_id": credential.get("user_id") or "",
                    "timestamp": timestamp,
                    "captcha_sign": _captcha_sign(device_id, timestamp),
                },
                "redirect_uri": "xlaccsdk01://xunlei.com/callback?state=harbor",
            }
        payload = self._post_json(
            f"{AUTH}/shield/captcha/init",
            credential,
            body,
            authorized=False,
        )
        token = payload.get("captcha_token")
        if not isinstance(token, str) or not token:
            raise LoginRejected()
        credential["captcha_token"] = token
        self._remember(credential)
        return credential

    def _refresh(self, credential: dict) -> dict:
        client_id = _client_id(credential)
        body = {
            "grant_type": "refresh_token",
            "refresh_token": credential["refresh_token"],
            "client_id": client_id,
        }
        if client_id == CLIENT_ID:
            body["client_secret"] = CLIENT_SECRET
        payload = self._post_json(
            f"{AUTH}/auth/token",
            credential,
            body,
            authorized=False,
        )
        _apply_tokens(credential, payload)
        return self._captcha(credential, "GET:/drive/v1/files")

    def _wait_drive_task(
        self, cookie: str, task_id: str, sleeper: Callable[[float], None]
    ) -> None:
        # Task payloads include a human message like "已添加"; do not route through _send,
        # which treats any non-empty "message" as an API error.
        credential = self._live(self._creds(cookie))
        url = f"{API}/tasks/{task_id}"
        action = f"GET:/drive/v1/tasks/{task_id}"
        for _ in range(40):
            try:
                response = self.client.get(
                    url, headers=self._headers(credential), timeout=20
                )
            except Exception as exc:
                raise TransferFailed() from exc
            if response.status_code == 429:
                raise RateLimited()
            payload = _json_body(response)
            code = _error_code(payload)
            if response.status_code == 401 or code in _TOKEN_ERRORS:
                credential = self._refresh(credential)
                continue
            if code == 9:
                credential["captcha_token"] = ""
                credential = self._captcha(credential, action)
                continue
            if response.status_code >= 400:
                raise TransferFailed()
            phase = payload.get("phase")
            if phase == "PHASE_TYPE_COMPLETE":
                self._remember(credential)
                return
            if phase == "PHASE_TYPE_ERROR":
                raise TransferFailed()
            sleeper(0.5)
        raise TransferFailed()

    def _send(
        self,
        method: str,
        url: str,
        credential: dict,
        *,
        params: dict | None = None,
        body: dict | None = None,
        invalid: bool = False,
        action: str | None = None,
        _retried: bool = False,
    ) -> dict:
        try:
            response = self.client.request(
                method,
                url,
                params=params,
                json=body,
                headers=self._headers(credential),
                timeout=20,
            )
        except Exception as exc:
            raise TransferFailed() from exc
        if response.status_code == 429:
            raise RateLimited()
        payload = _json_body(response)
        code = _error_code(payload)
        if not _retried and (response.status_code == 401 or code in _TOKEN_ERRORS):
            credential = self._refresh(credential)
            return self._send(
                method,
                url,
                credential,
                params=params,
                body=body,
                invalid=invalid,
                action=action,
                _retried=True,
            )
        if not _retried and code == 9:
            credential["captcha_token"] = ""
            credential = self._captcha(credential, action or _action(method, url))
            return self._send(
                method,
                url,
                credential,
                params=params,
                body=body,
                invalid=invalid,
                action=action,
                _retried=True,
            )
        if response.status_code >= 400 or _error_text(payload):
            _raise_api(payload, invalid=invalid)
        self._remember(credential)
        return payload

    def _post_json(
        self, url: str, credential: dict, body: dict, *, authorized: bool
    ) -> dict:
        headers = self._headers(credential)
        if not authorized:
            headers.pop("Authorization", None)
            headers.pop("X-Captcha-Token", None)
        try:
            response = self.client.post(url, json=body, headers=headers, timeout=20)
            payload = _json_body(response)
        except Exception as exc:
            raise LoginRejected() from exc
        if response.status_code >= 400 or not payload:
            raise LoginRejected()
        return payload

    def _headers(self, credential: dict) -> dict[str, str]:
        client_id = _client_id(credential)
        headers = {
            "Authorization": f"Bearer {credential['access_token']}",
            "User-Agent": LOGIN_USER_AGENT
            if client_id == LOGIN_CLIENT_ID
            else USER_AGENT,
            "x-device-id": credential["device_id"],
            "x-client-id": client_id,
            "x-client-version": "0.0.1"
            if client_id == LOGIN_CLIENT_ID
            else CLIENT_VERSION,
        }
        token = credential.get("captcha_token")
        if isinstance(token, str) and token:
            headers["X-Captcha-Token"] = token
        return headers

    def _remember(self, credential: dict) -> str:
        dumped = json.dumps(credential, separators=(",", ":"), sort_keys=True)
        self.warmed = dumped
        return dumped


def _client_id(credential: dict) -> str:
    client_id = credential.get("client_id")
    if client_id == LOGIN_CLIENT_ID:
        return LOGIN_CLIENT_ID
    return CLIENT_ID


def _loads(cookie: str) -> dict:
    try:
        payload = json.loads(cookie)
    except json.JSONDecodeError as exc:
        raise LoginRejected() from exc
    if not isinstance(payload, dict):
        raise LoginRejected()
    for key in ("access_token", "refresh_token", "device_id", "user_id"):
        if not isinstance(payload.get(key), str) or not payload[key]:
            raise LoginRejected()
    return payload


def _jwt_exp(access_token: str | None) -> int | None:
    if not isinstance(access_token, str):
        return None
    parts = access_token.split(".")
    if len(parts) < 2:
        return None
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except Exception:
        return None
    if not isinstance(claims, dict):
        return None
    exp = claims.get("exp")
    return int(exp) if isinstance(exp, (int, float)) else None


def _access_expiring(credential: dict, *, skew: int = _ACCESS_SKEW_SECONDS) -> bool:
    exp = credential.get("expires_at")
    if not isinstance(exp, (int, float)):
        exp = _jwt_exp(
            credential.get("access_token")
            if isinstance(credential.get("access_token"), str)
            else None
        )
    if not isinstance(exp, (int, float)):
        return False
    return time.time() >= float(exp) - skew


def _apply_tokens(credential: dict, payload: dict) -> None:
    access = payload.get("access_token")
    refresh = payload.get("refresh_token")
    if (
        not isinstance(access, str)
        or not access
        or not isinstance(refresh, str)
        or not refresh
    ):
        raise LoginRejected()
    credential["access_token"] = access
    credential["refresh_token"] = refresh
    credential["captcha_token"] = ""
    expires_in = payload.get("expires_in")
    if isinstance(expires_in, (int, float)) and expires_in > 0:
        credential["expires_at"] = int(time.time()) + int(expires_in)
        return
    exp = _jwt_exp(access)
    if exp is not None:
        credential["expires_at"] = exp


def _captcha_sign(device_id: str, timestamp: str) -> str:
    raw = f"{CLIENT_ID}{CLIENT_VERSION}{PACKAGE_NAME}{device_id}{timestamp}"
    for algorithm in ALGORITHMS:
        raw = hashlib.md5((raw + algorithm).encode()).hexdigest()
    return "1." + raw


def _action(method: str, url: str) -> str:
    return f"{method}:{urlparse(url).path}"


def _json_body(response: httpx.Response) -> dict:
    try:
        payload = response.json()
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _error_code(payload: dict) -> int | None:
    value = payload.get("error_code")
    if isinstance(value, int):
        return value
    return None


def _error_text(payload: dict) -> str:
    for key in ("error", "error_description", "message"):
        value = payload.get(key)
        if isinstance(value, str) and value and value not in {"OK", "success"}:
            return value
    return ""


def _raise_api(payload: dict, *, invalid: bool) -> None:
    text = _error_text(payload)
    if "提取码" in text or "pass_code" in text:
        raise WrongPassword()
    if (
        "未登录" in text
        or "unauthenticated" in text
        or _error_code(payload) in _TOKEN_ERRORS
    ):
        raise LoginRejected()
    if "同名" in text or "duplicate" in text:
        raise DuplicateName()
    if invalid or "not_found" in text or "不存在" in text:
        raise InvalidLink()
    raise TransferFailed()


def _download_candidates(payload: dict) -> list[str]:
    raw: list[str] = []

    def add(value: object) -> None:
        if isinstance(value, str) and value and value not in raw:
            raw.append(value)

    add(payload.get("web_content_link"))
    links = payload.get("links")
    if isinstance(links, dict):
        octet = links.get("application/octet-stream")
        if isinstance(octet, dict):
            add(octet.get("url"))
        primary = links.get("primary")
        if isinstance(primary, dict):
            add(primary.get("url"))
    medias = payload.get("medias")
    if isinstance(medias, list):
        origin = None
        available: list[str] = []
        for item in medias:
            if not isinstance(item, dict):
                continue
            media_link = item.get("link") if isinstance(item.get("link"), dict) else {}
            url = media_link.get("url") if isinstance(media_link, dict) else None
            if not isinstance(url, str) or not url:
                continue
            if item.get("need_more_quota"):
                continue
            if item.get("category") == "category_origin":
                origin = url
                break
            available.append(url)
        if origin:
            add(origin)
        for url in available:
            add(url)

    ordered: list[str] = []

    def push(url: str) -> None:
        if url not in ordered:
            ordered.append(url)

    for url in raw:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https" and host.endswith(
            ("-lixian.xunlei.com", ".lixian.xunlei.com")
        ):
            # Xunlei vip-lixian edge nodes frequently reset HTTPS (SSL UNEXPECTED_EOF);
            # HTTP on the same signed URL responds immediately and supports concurrent Range.
            push("http://" + url[len("https://") :])
            push(url)
        elif parsed.scheme == "https":
            push(url)
            push("http://" + url[len("https://") :])
        else:
            push(url)
    return ordered


def _download_url(payload: dict) -> str | None:
    candidates = _download_candidates(payload)
    return candidates[0] if candidates else None


def _fid(directory: str) -> str:
    cleaned = directory.strip().rstrip("/")
    if cleaned in {"", "/"}:
        return ""
    return cleaned.rsplit("/", 1)[-1]


def _gcid_hex(data: bytes) -> str:
    size = len(data)
    block = 0x40000
    while size / block > 0x200 and block < 0x200000:
        block <<= 1
    outer = hashlib.sha1()
    offset = 0
    while offset < size:
        chunk = data[offset : offset + block]
        outer.update(hashlib.sha1(chunk).digest())
        offset += len(chunk)
    return outer.hexdigest().upper()


def _s3_put_object(
    client: httpx.Client,
    *,
    endpoint: str,
    bucket: str,
    key: str,
    access_key: str,
    secret_key: str,
    session_token: str,
    body: bytes,
) -> None:
    cleaned = endpoint
    prefix = f"{bucket}."
    if cleaned.startswith(prefix):
        cleaned = cleaned[len(prefix) :]
    if not cleaned.startswith("http"):
        cleaned = f"https://{cleaned}"
    parsed = urlparse(cleaned)
    host = parsed.netloc
    path = f"/{bucket}/{quote(key, safe='/')}"
    amz_date = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    date_stamp = amz_date[:8]
    region = "xunlei"
    service = "s3"
    payload_hash = hashlib.sha256(body).hexdigest()
    canonical_headers = (
        f"host:{host}\n"
        f"x-amz-content-sha256:{payload_hash}\n"
        f"x-amz-date:{amz_date}\n"
        f"x-amz-security-token:{session_token}\n"
    )
    signed_headers = "host;x-amz-content-sha256;x-amz-date;x-amz-security-token"
    canonical_request = (
        f"PUT\n{path}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    )
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = (
        f"AWS4-HMAC-SHA256\n{amz_date}\n{credential_scope}\n"
        f"{hashlib.sha256(canonical_request.encode()).hexdigest()}"
    )

    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode(), hashlib.sha256).digest()

    signing_key = _sign(
        _sign(
            _sign(_sign(("AWS4" + secret_key).encode(), date_stamp), region), service
        ),
        "aws4_request",
    )
    signature = hmac.new(
        signing_key, string_to_sign.encode(), hashlib.sha256
    ).hexdigest()
    authorization = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    url = f"{parsed.scheme}://{host}{path}"
    try:
        response = client.put(
            url,
            headers={
                "Authorization": authorization,
                "x-amz-content-sha256": payload_hash,
                "x-amz-date": amz_date,
                "x-amz-security-token": session_token,
                "Content-Type": "application/octet-stream",
            },
            content=body,
            timeout=120,
        )
    except Exception as exc:
        raise TransferFailed() from exc
    if response.status_code not in {200, 201}:
        raise TransferFailed()


def _share_id(value: str) -> str:
    marker = "pan.xunlei.com/s/"
    if marker in value:
        return value.split(marker, 1)[1].split("?", 1)[0].strip("/")
    return value


def _entry(item: dict) -> DirEntry:
    fid = item.get("id") if isinstance(item.get("id"), str) else ""
    name = item.get("name") if isinstance(item.get("name"), str) else fid
    kind = item.get("kind") if isinstance(item.get("kind"), str) else ""
    return DirEntry(
        name=name or fid,
        path=f"/{fid}",
        is_dir=kind == "drive#folder",
        size=_number(item.get("size")),
        created_at=_timestamp(item.get("created_time")),
        modified_at=_timestamp(item.get("modified_time")),
        fs_id=None,
    )


def _number(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    return None


def _timestamp(value: object) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return int(parsed.timestamp())


def _optional_count(item: dict, key: str) -> int | None:
    if key not in item or isinstance(item.get(key), bool):
        return None
    return _number(item.get(key))


def _share_record(item: dict) -> dict:
    share_id = item.get("share_id") if isinstance(item.get("share_id"), str) else ""
    url = item.get("share_url") if isinstance(item.get("share_url"), str) else ""
    if not url and share_id:
        url = f"https://pan.xunlei.com/s/{share_id}"
    title = item.get("title") if isinstance(item.get("title"), str) else ""
    record = {
        "shareId": share_id,
        "url": url,
        "title": title,
        "views": _optional_count(item, "view_count"),
        "transfers": _optional_count(item, "restore_count"),
        "downloads": _optional_count(item, "download_count"),
    }
    created = _timestamp(item.get("create_time"))
    if created is not None:
        record["ctime"] = created
    return record
