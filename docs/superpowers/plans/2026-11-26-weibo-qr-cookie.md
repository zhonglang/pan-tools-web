# 微博扫码 Cookie 发博 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 去掉微博 OAuth，改为扫码拿 Cookie 绑定多账号，并用 Cookie 走非官方接口发文字/多图（≤9），保留 jobs/worker 与付费门槛。

**Architecture:** 对齐网盘扫码：`weibo_login.start_qr/poll_qr` + 内存 `LoginSessionStore`；`weibo_accounts.cookie_ciphertext` 存 Fernet Cookie；发博仍 `Job(weibo_post)`；adapter 改为 Cookie + `m.weibo.cn` 接口。

**Tech Stack:** FastAPI、SQLAlchemy、Alembic、httpx、React、现有 Fernet / worker / LoginSessionStore。

**规格：** `docs/superpowers/specs/2026-11-26-weibo-qr-cookie-design.md`

---

## 文件结构

| 文件 | 职责 |
|------|------|
| `backend/alembic/versions/024_weibo_cookie.py` | token→cookie，删 `expires_at`，清空旧行 |
| `backend/app/models/weibo.py` | Cookie 模型 |
| `backend/app/core/config.py` | 删除 `WEIBO_*` |
| `backend/app/pans/weibo_login.py` | 新浪 SSO 扫码 `start_qr` / `poll_qr` |
| `backend/app/adapters/weibo.py` | Cookie 拉资料、检测、发博（重写） |
| `backend/app/services/weibo.py` | upsert/check/execute（去 OAuth 配置） |
| `backend/app/services/weibo_oauth.py` | **删除** |
| `backend/app/api/routes/weibo.py` | login/check；删 oauth |
| `backend/app/schemas/weibo.py` | LoginOut；去 expires_at / OAuth |
| `backend/tests/test_weibo.py` | 重写测试 |
| `backend/.env.example` | 去掉 WEIBO_* |
| `frontend/src/pages/WeiboPage.tsx` | 扫码弹层 + 检测状态 |
| `frontend/src/api.ts` | 扫码/检测 API；去 OAuth |

锁定的非官方端点（实现期若 404/改字段，只改 adapter/`weibo_login`，测信用 mock）：

- 二维码：`https://login.sina.com.cn/sso/qrcode/image?entry=weibo&size=180&callback=...`
- 轮询：`https://login.sina.com.cn/sso/qrcode/check?entry=weibo&qrid=...&callback=...`
- 资料/CSRF：`https://m.weibo.cn/api/config`
- 发文：`https://m.weibo.cn/api/statuses/update`
- 传图：`https://m.weibo.cn/api/statuses/uploadPic`

---

### Task 1: 模型、迁移、配置清理

**Files:**
- Modify: `backend/app/models/weibo.py`
- Create: `backend/alembic/versions/024_weibo_cookie.py`
- Modify: `backend/app/core/config.py`
- Modify: `backend/.env.example`
- Modify: `backend/app/schemas/weibo.py`

- [ ] **Step 1: 改模型**

`backend/app/models/weibo.py` 全文件改为：

```python
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class WeiboAccount(Base):
    __tablename__ = "weibo_accounts"
    __table_args__ = (
        UniqueConstraint("user_id", "weibo_uid", name="uq_weibo_accounts_user_uid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    weibo_uid: Mapped[str] = mapped_column(String(64))
    screen_name: Mapped[str] = mapped_column(String(256), default="")
    avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    cookie_ciphertext: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="valid")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
```

- [ ] **Step 2: 迁移 024**

创建 `backend/alembic/versions/024_weibo_cookie.py`：

```python
"""weibo_accounts cookie bind

Revision ID: 024_weibo_cookie
Revises: 023_weibo_accounts
Create Date: 2026-11-26
"""

from alembic import op
import sqlalchemy as sa

revision = "024_weibo_cookie"
down_revision = "023_weibo_accounts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("DELETE FROM weibo_accounts")
    op.alter_column(
        "weibo_accounts",
        "access_token_ciphertext",
        new_column_name="cookie_ciphertext",
        existing_type=sa.Text(),
        existing_nullable=False,
    )
    op.drop_column("weibo_accounts", "expires_at")


def downgrade():
    op.add_column(
        "weibo_accounts",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.alter_column(
        "weibo_accounts",
        "cookie_ciphertext",
        new_column_name="access_token_ciphertext",
        existing_type=sa.Text(),
        existing_nullable=False,
    )
```

- [ ] **Step 3: 删 Settings 中 WEIBO 字段**

从 `backend/app/core/config.py` 删除：

```python
weibo_app_key: str = ""
weibo_app_secret: str = ""
weibo_redirect_uri: str = ""
weibo_rip: str = ""
weibo_frontend_base: str = ""
```

从 `backend/.env.example` 删除全部 `WEIBO_*` 行。

- [ ] **Step 4: Schema**

`backend/app/schemas/weibo.py`：

```python
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class WeiboAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    weibo_uid: str
    screen_name: str
    avatar_url: str | None
    status: str
    created_at: datetime
    updated_at: datetime


class WeiboLoginStartIn(BaseModel):
    account_id: int | None = None


class WeiboLoginOut(BaseModel):
    id: str
    status: str
    nickname: str | None = None


class OkOut(BaseModel):
    ok: bool = True
```

- [ ] **Step 5: Commit**

```bash
git add backend/app/models/weibo.py backend/alembic/versions/024_weibo_cookie.py \
  backend/app/core/config.py backend/.env.example backend/app/schemas/weibo.py
git commit -m "refactor: switch weibo_accounts to cookie model"
```

---

### Task 2: weibo_login + Cookie adapter

**Files:**
- Create: `backend/app/pans/weibo_login.py`
- Modify: `backend/app/adapters/weibo.py`（整文件重写）
- Test: `backend/tests/test_weibo.py`（先写单元测 adapter/login 解析）

- [ ] **Step 1: 写失败测试（JSONP / publish 签名）**

在 `backend/tests/test_weibo.py` 顶部替换为新辅助 + 下列测试（暂时删掉依赖旧字段的测试）：

```python
import json
import re
from datetime import datetime, timedelta, timezone
from io import BytesIO

import httpx

from app.adapters import weibo as weibo_adapter
from app.core.crypto import encrypt_cookie
from app.models import Job, JobItem, WeiboAccount, User
from app.pans import weibo_login
from app.services.weibo import execute_weibo_post
from sqlalchemy import select
from tests.test_transfers import KEY

NOW = datetime(2026, 11, 26, 4, 0, tzinfo=timezone.utc)


def test_parse_jsonp():
    raw = 'STK_1({"retcode":20000000,"data":{"qrid":"abc"}});'
    payload = weibo_login.parse_jsonp(raw)
    assert payload["data"]["qrid"] == "abc"


def test_publish_status_text_only(monkeypatch):
    calls = []

    class FakeClient:
        def get(self, url, **kwargs):
            calls.append(("get", url))
            return httpx.Response(200, json={"ok": 1, "data": {"login": True, "st": "tok", "uid": "1"}})

        def post(self, url, **kwargs):
            calls.append(("post", url, kwargs.get("data")))
            return httpx.Response(
                200, json={"ok": 1, "data": {"id": "99", "idstr": "99", "text": "hi"}}
            )

    result = weibo_adapter.publish_status(
        FakeClient(), "SUB=x", "你好", []
    )
    assert result["idstr"] == "99"
    assert any(c[0] == "post" and "statuses/update" in c[1] for c in calls)
```

- [ ] **Step 2: 跑测确认失败**

Run: `cd backend && python -m pytest tests/test_weibo.py::test_parse_jsonp tests/test_weibo.py::test_publish_status_text_only -v`  
Expected: FAIL（模块/函数不存在或旧 API）

- [ ] **Step 3: 实现 `weibo_login.py`**

创建 `backend/app/pans/weibo_login.py`：

```python
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

import httpx

IMAGE_URL = "https://login.sina.com.cn/sso/qrcode/image"
CHECK_URL = "https://login.sina.com.cn/sso/qrcode/check"
JSONP_RE = re.compile(r"^[^(]*\((.*)\)\s*;?\s*$", re.DOTALL)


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


def start_qr(client: httpx.Client) -> StartedQr:
    response = client.get(
        IMAGE_URL,
        params={"entry": "weibo", "size": 180, "callback": _callback()},
    )
    if response.status_code >= 400:
        raise QrLoginFailed("暂时无法打开微博登录")
    payload = parse_jsonp(response.text)
    data = payload.get("data") or {}
    qrid = data.get("qrid")
    image_b64 = data.get("image")
    if not isinstance(qrid, str) or not qrid:
        raise QrLoginFailed("未返回二维码")
    if isinstance(image_b64, str) and image_b64:
        raw = image_b64.split(",", 1)[-1]
        import base64

        try:
            image = base64.b64decode(raw)
        except Exception as exc:
            raise QrLoginFailed("二维码图片无效") from exc
        return StartedQr(qrid, image, "image/png")
    image_url = data.get("imageurl") or data.get("url")
    if isinstance(image_url, str) and image_url:
        img = client.get(image_url)
        return StartedQr(qrid, img.content, img.headers.get("content-type") or "image/png")
    raise QrLoginFailed("未返回二维码图片")


def _cookie_header(response: httpx.Response, prior: dict[str, str]) -> dict[str, str]:
    merged = dict(prior)
    for cookie in response.cookies.jar:
        merged[cookie.name] = cookie.value
    return merged


def _format_cookie(values: dict[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in values.items())


def poll_qr(client: httpx.Client, qrid: str) -> PolledQr:
    response = client.get(
        CHECK_URL,
        params={"entry": "weibo", "qrid": qrid, "callback": _callback()},
    )
    if response.status_code >= 400:
        raise QrLoginFailed("扫码状态查询失败")
    payload = parse_jsonp(response.text)
    retcode = int(payload.get("retcode") or 0)
    # 50114001 waiting, 50114002 scanned, 50114003 confirmed
    if retcode == 50114001:
        return PolledQr("waiting")
    if retcode == 50114002:
        return PolledQr("scanned")
    if retcode != 50114003:
        return PolledQr("expired")
    data = payload.get("data") or {}
    alt = data.get("url") or data.get("alt")
    if not isinstance(alt, str) or not alt:
        raise QrLoginFailed("扫码成功但未返回登录凭证")
    jar: dict[str, str] = {}
    follow = client.get(alt, follow_redirects=True)
    jar = _cookie_header(follow, jar)
    # 再打一次 m 站以收集移动端 Cookie
    mobile = client.get(
        "https://m.weibo.cn/",
        headers={"Cookie": _format_cookie(jar)},
        follow_redirects=True,
    )
    jar = _cookie_header(mobile, jar)
    cookie = _format_cookie(jar)
    if "SUB=" not in cookie and "SUBP=" not in cookie:
        raise QrLoginFailed("未拿到微博登录 Cookie")
    return PolledQr("ready", cookie)
```

- [ ] **Step 4: 重写 `adapters/weibo.py`**

```python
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
```

- [ ] **Step 5: 跑通单元测**

Run: `cd backend && python -m pytest tests/test_weibo.py::test_parse_jsonp tests/test_weibo.py::test_publish_status_text_only -v`  
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add backend/app/pans/weibo_login.py backend/app/adapters/weibo.py backend/tests/test_weibo.py
git commit -m "feat: add weibo QR login and cookie publish adapter"
```

---

### Task 3: Service 层（upsert / check / execute）

**Files:**
- Modify: `backend/app/services/weibo.py`
- Delete: `backend/app/services/weibo_oauth.py`

- [ ] **Step 1: 重写 service 关键函数**

删除 `require_weibo_config`。`upsert_account` 改为收 `cookie: str`（无 `access_token` / `expires_in`）：

```python
def upsert_account(
    session: Session,
    user_id: int,
    *,
    weibo_uid: str,
    screen_name: str,
    avatar_url: str | None,
    cookie: str,
    now: datetime,
) -> WeiboAccount:
    moment = _aware(now)
    ciphertext = encrypt_cookie(cookie, get_settings().cookie_fernet_key)
    existing = session.scalar(
        select(WeiboAccount).where(
            WeiboAccount.user_id == user_id, WeiboAccount.weibo_uid == weibo_uid
        )
    )
    if existing is None:
        existing = WeiboAccount(
            user_id=user_id,
            weibo_uid=weibo_uid,
            screen_name=screen_name or weibo_uid,
            avatar_url=avatar_url,
            cookie_ciphertext=ciphertext,
            status="valid",
            created_at=moment,
            updated_at=moment,
        )
        session.add(existing)
    else:
        existing.screen_name = screen_name or existing.screen_name
        existing.avatar_url = avatar_url or existing.avatar_url
        existing.cookie_ciphertext = ciphertext
        existing.status = "valid"
        existing.updated_at = moment
    session.flush()
    return existing
```

新增：

```python
from app.adapters.weibo import fetch_profile


def check_account(
    session: Session, client, user_id: int, account_id: int, now: datetime
) -> WeiboAccount:
    account = get_account(session, user_id, account_id)
    if account is None:
        raise WeiboServiceError("账号不存在")
    moment = _aware(now)
    cookie = decrypt_cookie(account.cookie_ciphertext, get_settings().cookie_fernet_key)
    try:
        profile = fetch_profile(client, cookie)
        account.screen_name = profile["screen_name"] or account.screen_name
        if profile.get("avatar_url"):
            account.avatar_url = profile["avatar_url"]
        account.status = "valid"
        account.updated_at = moment
    except WeiboApiError as error:
        mark_expired(session, account, moment)
        if error.expired:
            raise WeiboServiceError("登录已失效，请重新扫码") from error
        raise WeiboServiceError(str(error)) from error
    session.flush()
    return account
```

`execute_weibo_post`：去掉 `require_weibo_config` / `expires_at` 判断；解密 `cookie_ciphertext`；`publish_status(client, cookie, text, images)`（无 rip/token）。过期文案改为「登录已失效，请重新扫码」。已 `expired` 账号直接失败同文案。

`create_post_job` 保持；校验账号时若 `status != "valid"` 仍可拒绝或允许入队后失败——按规格：**入队或执行时已 expired → item 失败**。实现选执行期失败（与现逻辑一致），创建 job 时仍要求账号属于用户且存在。

- [ ] **Step 2: 删除 `weibo_oauth.py`**

```bash
rm backend/app/services/weibo_oauth.py
```

确认无其它 import。

- [ ] **Step 3: 补集成测草稿（下一步路由一起跑）后 Commit**

```bash
git add backend/app/services/weibo.py
git rm backend/app/services/weibo_oauth.py
git commit -m "refactor: weibo service uses cookie and status check"
```

---

### Task 4: 路由（扫码 + 检测，删 OAuth）

**Files:**
- Modify: `backend/app/api/routes/weibo.py`

- [ ] **Step 1: 重写路由**

保留 `accounts` / `DELETE` / `posts`。删除 oauth。新增 login 三件套与 check。复用 `LoginSessionStore`：`sign=qrid`，`gid="weibo"`。

关键结构：

```python
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
import httpx

from app.adapters.weibo import WeiboApiError, fetch_profile
from app.pans.weibo_login import QrLoginFailed, poll_qr, start_qr
from app.schemas.weibo import OkOut, WeiboAccountOut, WeiboLoginOut, WeiboLoginStartIn
from app.services.baidu_login_sessions import LoginSessionStore
from app.services.weibo import (
    WeiboServiceError,
    check_account,
    create_post_job,
    delete_account,
    get_account,
    list_accounts,
    upsert_account,
)

# ... PAID_ONLY, ALLOWED_IMAGE_TYPES, _paid, _pan_client 保留


def get_weibo_login_store(request: Request) -> LoginSessionStore:
    store = getattr(request.app.state, "weibo_login_sessions", None)
    if store is None:
        store = LoginSessionStore()
        request.app.state.weibo_login_sessions = store
    return store


@router.post("/login", response_model=WeiboLoginOut, status_code=201)
def start_weibo_login(
    body: WeiboLoginStartIn,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
):
    _paid(user)
    if body.account_id is not None and get_account(session, user.id, body.account_id) is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    try:
        started = start_qr(_pan_client(request))
    except QrLoginFailed as exc:
        raise HTTPException(status_code=502, detail="暂时无法打开微博登录，请稍后再试") from exc
    item = get_weibo_login_store(request).create(
        user_id=user.id,
        account_id=body.account_id,
        sign=started.qrid,
        gid="weibo",
        image=started.image,
        content_type=started.content_type,
    )
    return WeiboLoginOut(id=item.id, status=item.status, nickname=None)


@router.get("/login/{session_id}/qrcode")
def weibo_login_qrcode(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user),
):
    _paid(user)
    item = get_weibo_login_store(request).get(session_id, user.id)
    if item is None or item.status == "expired":
        raise HTTPException(status_code=404, detail="登录已过期，请重新发起")
    return Response(content=item.image, media_type=item.content_type)


@router.get("/login/{session_id}", response_model=WeiboLoginOut)
def weibo_login_status(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    store = get_weibo_login_store(request)
    item = store.get(session_id, user.id)
    if item is None:
        raise HTTPException(status_code=404, detail="登录已过期，请重新发起")
    if item.status in {"ready", "expired"}:
        return WeiboLoginOut(id=item.id, status=item.status, nickname=item.nickname)
    try:
        polled = poll_qr(_pan_client(request), item.sign)
    except QrLoginFailed as exc:
        store.mark(session_id, user.id, "expired")
        raise HTTPException(status_code=502, detail=str(exc) or "扫码失败") from exc
    if polled.status in {"waiting", "scanned"}:
        store.mark(session_id, user.id, polled.status)
        return WeiboLoginOut(id=item.id, status=polled.status, nickname=None)
    if polled.status != "ready" or not polled.cookie:
        store.mark(session_id, user.id, "expired")
        return WeiboLoginOut(id=item.id, status="expired", nickname=None)
    try:
        profile = fetch_profile(_pan_client(request), polled.cookie)
        # 若带 account_id 重绑：校验 UID 一致，否则仍按 UID upsert（规格：同 uid upsert）
        upsert_account(
            session,
            user.id,
            weibo_uid=profile["uid"],
            screen_name=profile["screen_name"],
            avatar_url=profile["avatar_url"] or None,
            cookie=polled.cookie,
            now=now,
        )
        session.commit()
        store.mark(session_id, user.id, "ready", cookie=polled.cookie, nickname=profile["screen_name"])
        return WeiboLoginOut(id=item.id, status="ready", nickname=profile["screen_name"])
    except (WeiboApiError, WeiboServiceError) as error:
        session.rollback()
        store.mark(session_id, user.id, "expired")
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/accounts/{account_id}/check", response_model=WeiboAccountOut)
def check_weibo_account(
    account_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
    now: datetime = Depends(now_utc),
):
    _paid(user)
    try:
        account = check_account(session, _pan_client(request), user.id, account_id, now)
        session.commit()
    except WeiboServiceError as error:
        session.rollback()
        detail = str(error)
        code = 404 if detail == "账号不存在" else 422
        # 失效时 check_account 已 mark_expired 并 flush；需 commit 状态
        if "重新扫码" in detail:
            session.commit()
        raise HTTPException(status_code=code, detail=detail) from error
    return WeiboAccountOut.model_validate(account)
```

注意：`check_account` 在失效路径应 `session.commit()` 保留 `expired`——上例外分支已处理。更干净做法：`check_account` 总是更新 status，路由统一 `commit` 后再按结果抛错；实现时选一种并写清。

推荐实现：

```python
def check_account(...):
    ...
    try:
        profile = fetch_profile(...)
        account.status = "valid"
        ...
        session.flush()
        return account, None
    except WeiboApiError as error:
        mark_expired(...)
        session.flush()
        return account, str(error) if ... else "登录已失效，请重新扫码"
```

或路由里 `except` 后 `session.commit()` 再 raise（上面草稿已有）。

- [ ] **Step 2: 测试扫码 mock 落库 + check + 发博**

补全 `backend/tests/test_weibo.py`：

```python
def register(client, email="weibo@example.com", plan="paid"):
    response = client.post(
        "/api/auth/register", json={"email": email, "password": "password-123"}
    )
    assert response.status_code == 201
    with client.app.state.session_factory() as session:
        user = session.scalars(select(User).where(User.email == email)).one()
        if plan == "paid":
            user.plan = "paid"
            user.plan_expires_at = NOW + timedelta(days=3650)
            session.commit()
        return user.id


def add_weibo_account(session, user_id: int, uid: str, name: str, status="valid") -> int:
    account = WeiboAccount(
        user_id=user_id,
        weibo_uid=uid,
        screen_name=name,
        avatar_url=None,
        cookie_ciphertext=encrypt_cookie("SUB=x; SUBP=y", KEY),
        status=status,
        created_at=NOW,
        updated_at=NOW,
    )
    session.add(account)
    session.commit()
    session.refresh(account)
    return account.id


def test_free_user_cannot_list_weibo_accounts(client):
    register(client, plan="free")
    assert client.get("/api/weibo/accounts").status_code == 403


def test_login_ready_upserts_account(client, monkeypatch):
    user_id = register(client, email="bind@example.com")

    class Started:
        qrid = "qr1"
        image = b"png"
        content_type = "image/png"

    monkeypatch.setattr("app.api.routes.weibo.start_qr", lambda client: Started())
    monkeypatch.setattr(
        "app.api.routes.weibo.poll_qr",
        lambda client, qrid: type("P", (), {"status": "ready", "cookie": "SUB=1"})(),
    )
    monkeypatch.setattr(
        "app.api.routes.weibo.fetch_profile",
        lambda client, cookie: {
            "uid": "1001",
            "screen_name": "测试号",
            "avatar_url": "https://example.com/a.jpg",
        },
    )
    started = client.post("/api/weibo/login", json={})
    assert started.status_code == 201, started.text
    sid = started.json()["id"]
    polled = client.get(f"/api/weibo/login/{sid}")
    assert polled.status_code == 200
    assert polled.json()["status"] == "ready"
    with client.app.state.session_factory() as session:
        row = session.scalars(select(WeiboAccount).where(WeiboAccount.user_id == user_id)).one()
        assert row.weibo_uid == "1001"
        assert row.screen_name == "测试号"
        assert row.status == "valid"


def test_check_marks_expired(client, monkeypatch):
    user_id = register(client, email="check@example.com")
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "9", "号")

    def boom(client, cookie):
        raise WeiboApiError("未登录", expired=True)

    monkeypatch.setattr("app.services.weibo.fetch_profile", boom)
    response = client.post(f"/api/weibo/accounts/{account_id}/check")
    assert response.status_code == 422
    with client.app.state.session_factory() as session:
        assert session.get(WeiboAccount, account_id).status == "expired"


def test_create_post_job_and_execute(client, monkeypatch):
    user_id = register(client, email="post@example.com")
    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda client_obj, cookie, text, images: {
            "idstr": "999",
            "id": 999,
            "text": text,
        },
    )
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "2002", "发博号")
    response = client.post(
        "/api/weibo/posts",
        data=[("text", "你好微博"), ("account_ids", str(account_id))],
    )
    assert response.status_code == 201, response.text
    job_id = response.json()["id"]
    with client.app.state.session_factory() as session:
        job = session.get(Job, job_id)
        execute_weibo_post(session, client=None, job=job, now=NOW)
        session.commit()
        item = session.scalars(select(JobItem).where(JobItem.job_id == job_id)).one()
        assert item.status == "succeeded"


def test_oauth_routes_gone(client):
    register(client)
    assert client.get("/api/weibo/oauth/start").status_code == 404


def test_unbind_weibo_account(client):
    user_id = register(client, email="unbind-weibo@example.com")
    with client.app.state.session_factory() as session:
        account_id = add_weibo_account(session, user_id, "3003", "解绑号")
    assert client.delete(f"/api/weibo/accounts/{account_id}").status_code == 200
    assert client.get("/api/weibo/accounts").json() == []
```

（文件顶部保留 `test_parse_jsonp` / `test_publish_status_text_only`，并 `from app.adapters.weibo import WeiboApiError`。）

- [ ] **Step 3: 跑全量 weibo 测试**

Run: `cd backend && python -m pytest tests/test_weibo.py -v`  
Expected: 全部 PASS

- [ ] **Step 4: Commit**

```bash
git add backend/app/api/routes/weibo.py backend/tests/test_weibo.py backend/app/services/weibo.py
git commit -m "feat: weibo QR bind routes and drop OAuth"
```

---

### Task 5: 前端扫码弹层 + 检测状态

**Files:**
- Modify: `frontend/src/api.ts`
- Modify: `frontend/src/pages/WeiboPage.tsx`

- [ ] **Step 1: API**

`WeiboAccount` 去掉 `expires_at`。替换 OAuth：

```typescript
  weiboStartLogin: (accountId?: number) =>
    request<{ id: string; status: string; nickname: string | null }>("/api/weibo/login", {
      method: "POST",
      body: JSON.stringify({ account_id: accountId ?? null }),
    }),
  weiboLoginStatus: (id: string) =>
    request<{ id: string; status: string; nickname: string | null }>(`/api/weibo/login/${id}`),
  checkWeiboAccount: (accountId: number) =>
    request<WeiboAccount>(`/api/weibo/accounts/${accountId}/check`, { method: "POST" }),
```

删除 `weiboOAuthStart`。

- [ ] **Step 2: WeiboPage 扫码弹层**

参考 `AccountsPage` 的 `PanLoginDialog`，做 `WeiboLoginDialog`：

- `api.weiboStartLogin(accountId?)` → 展示 `/api/weibo/login/${id}/qrcode`
- 每 2s `weiboLoginStatus`；`ready` 时 `onDone()` 关弹层并 `load()`
- `expired` 显示「已过期，请关闭后重试」
- 文案：「请用微博 App 扫一扫」

主页面：

- 「扫码绑定」打开弹层（无 accountId）
- 过期行：「重新扫码」打开弹层（带 accountId）
- 「检测状态」调用 `checkWeiboAccount`，刷新列表；422 时用返回 detail 作 error，仍 `load()`
- 去掉 `?bound=` / OAuth `window.location` 逻辑；列表不再展示 `expires_at`

- [ ] **Step 3: 手动点验（可选）**

前端 `npm run build` 无类型错误。

- [ ] **Step 4: Commit**

```bash
git add frontend/src/api.ts frontend/src/pages/WeiboPage.tsx
git commit -m "feat: weibo page QR bind and status check"
```

---

### Task 6: 收尾与回归

**Files:**
- Grep 清理残留 `WEIBO_APP` / `oauth` / `expires_at` / `weibo_oauth` / `access_token_ciphertext`
- 旧计划文档可选标注已取代（不强制改代码）

- [ ] **Step 1: 全库检索残留**

```bash
rg -n "weibo_oauth|WEIBO_APP|weibo_app_key|access_token_ciphertext|WeiboOAuth|/oauth/" backend frontend
```

Expected: 无业务残留（文档里旧规格可保留「已取代」说明）。

- [ ] **Step 2: 跑测试**

```bash
cd backend && python -m pytest tests/test_weibo.py -v
```

Expected: PASS

- [ ] **Step 3: 若本地 DB 已有 023，执行迁移**

```bash
cd backend && alembic upgrade head
```

- [ ] **Step 4: 最终 commit（仅当还有清理改动）**

```bash
git add -u
git commit -m "chore: remove leftover weibo OAuth references"
```

---

## Spec 覆盖自检

| 规格项 | 任务 |
|--------|------|
| 只扫码绑定 | T4 + T5 |
| 删 OAuth / WEIBO_* | T1 + T3 + T4 + T6 |
| cookie 模型 / 清空旧行 | T1 |
| 文+≤9 图多账号发博 | T2 publish + T3 execute（既有 posts） |
| 失败标过期 | T3 execute |
| 检测状态 | T3 check + T4 路由 + T5 |
| 付费 403 | 既有 `_paid` + 测试 |
| 非官方端点锁定 | T2 文件头常量 |

无 TBD；`check` 失效 commit 行为在 T4 写明。
