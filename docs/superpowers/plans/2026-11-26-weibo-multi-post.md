# 微博多账号发博 Implementation Plan

> **已取代：** 见 `2026-11-26-weibo-qr-cookie.md`（扫码 Cookie 方案）。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 付费用户可通过 OAuth2 绑定多个微博账号，并用同一文案/图片批量发博，结果进入执行记录。

**Architecture:** 系统级 App Key；`weibo_accounts` 存加密 token；`Job(type=weibo_post)` + 每账号一条 `JobItem`；worker 调 `statuses/update|upload|upload_url_text`。图片落在 `data/weibo_uploads/<job_key>/`，路径记在 `Job.directory`。

**Tech Stack:** FastAPI、SQLAlchemy、Alembic、httpx、React、现有 Fernet 加密与 worker。

**规格：** `docs/superpowers/specs/2026-11-26-weibo-multi-post-design.md`

---

## 文件结构

| 文件 | 职责 |
|------|------|
| `backend/alembic/versions/023_weibo_accounts.py` | 建表 |
| `backend/app/models/weibo.py` | `WeiboAccount` |
| `backend/app/core/config.py` | `weibo_app_key/secret/redirect_uri/rip` |
| `backend/app/adapters/weibo.py` | OAuth 换 token、users/show、发博 |
| `backend/app/services/weibo.py` | 账号 CRUD、建 job、execute_weibo_post |
| `backend/app/api/routes/weibo.py` | HTTP 路由 |
| `backend/app/worker.py` | 认领 `weibo_post` |
| `backend/tests/test_weibo.py` | 测试 |
| `frontend/src/pages/WeiboPage.tsx` | 账号+发博页 |
| `frontend/src/api.ts` / `App.tsx` / `AppShell.tsx` / `JobsPage.tsx` | 接入 |

---

### Task 1: 配置、模型、迁移

**Files:**
- Modify: `backend/app/core/config.py`
- Create: `backend/app/models/weibo.py`
- Modify: `backend/app/models/__init__.py`
- Create: `backend/alembic/versions/023_weibo_accounts.py`

- [ ] **Step 1: Settings 增加字段（默认空串，未配置时绑定接口报错）**

```python
weibo_app_key: str = ""
weibo_app_secret: str = ""
weibo_redirect_uri: str = ""
weibo_rip: str = ""
```

- [ ] **Step 2: 模型**

```python
class WeiboAccount(Base):
    __tablename__ = "weibo_accounts"
    __table_args__ = (UniqueConstraint("user_id", "weibo_uid", name="uq_weibo_accounts_user_uid"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    weibo_uid: Mapped[str] = mapped_column(String(64))
    screen_name: Mapped[str] = mapped_column(String(256), default="")
    avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    access_token_ciphertext: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="valid")
    created_at / updated_at ...
```

- [ ] **Step 3: Alembic `023_weibo_accounts`，`down_revision = "022_library_xunlei_url_backup"`**

- [ ] **Step 4: Commit** `feat: add weibo_accounts model and settings`

---

### Task 2: Weibo HTTP 适配器

**Files:**
- Create: `backend/app/adapters/weibo.py`
- Create: `backend/tests/test_weibo.py`（先写 adapter 单测）

- [ ] **Step 1: 失败测试** — mock httpx 断言 `exchange_code`、`fetch_user`、`update_status`、`upload_status` 的 URL/表单字段（含 `rip`）

- [ ] **Step 2: 实现 adapter**

```python
AUTHORIZE_URL = "https://api.weibo.com/oauth2/authorize"
TOKEN_URL = "https://api.weibo.com/oauth2/access_token"
USER_URL = "https://api.weibo.com/2/users/show.json"
UPDATE_URL = "https://api.weibo.com/2/statuses/update.json"
UPLOAD_URL = "https://api.weibo.com/2/statuses/upload.json"
UPLOAD_URL_TEXT = "https://api.weibo.com/2/statuses/upload_url_text.json"

class WeiboApiError(Exception): ...

def build_authorize_url(app_key, redirect_uri, state) -> str: ...
def exchange_code(client, app_key, app_secret, redirect_uri, code) -> dict: ...  # access_token, uid, expires_in
def fetch_user(client, access_token, uid) -> dict: ...
def update_status(client, access_token, text, rip, *, longtext=False) -> dict: ...
def upload_status(client, access_token, text, rip, image_bytes, filename) -> dict: ...
def upload_url_text(client, access_token, text, rip, pic_ids: list[str]) -> dict: ...
```

多图：若官方 `statuses/upload_pic` 可用则先传图拿 pid；否则第一版多图循环 `upload` 仅支持「每账号发第一张」会违背规格——实现时用 `upload` 单图路径 + 多图走 `upload_url_text`（若缺单独传图接口，则用多次临时方案：仅文档化第一版最多 1 张，或查找 `statuses/upload_pic`）。

**规格要求最多 9 张。** 查实后采用：`POST https://api.weibo.com/2/statuses/upload_pic.json`（若存在）或等价接口；若环境无法确认，第一版实现 **1 张用 upload，2+ 张逐张 upload_pic 再 upload_url_text**；测试 mock 即可。

- [ ] **Step 3: 测试通过并 Commit** `feat: add weibo API adapter`

---

### Task 3: Service + OAuth/账号路由

**Files:**
- Create: `backend/app/services/weibo.py`
- Create: `backend/app/schemas/weibo.py`
- Create: `backend/app/api/routes/weibo.py`
- Modify: `backend/app/main.py`
- Modify: `backend/tests/test_weibo.py`

- [ ] **Step 1: 测试** `test_oauth_callback_upserts_account`、`test_list_accounts_paid_only`、`test_unbind`

- [ ] **Step 2: service** — `upsert_account_from_token`、`list_accounts`、`delete_account`、`mark_expired`；token 用 `encrypt_cookie`/`decrypt_cookie`

- [ ] **Step 3: routes**
  - `GET /api/weibo/oauth/start` → authorize_url（state=签名或随机存 session/内存短表）
  - `GET /api/weibo/oauth/callback?code&state` → 换 token → 重定向 `/weibo?bound=1`
  - `GET /api/weibo/accounts`
  - `DELETE /api/weibo/accounts/{id}`
  - 未配置 key → 422「未配置微博开放平台」
  - 非付费 → 403

State 存储：进程内 `dict[state] = {user_id, exp}`（与 baidu login sessions 类似）即可。

- [ ] **Step 4: Commit** `feat: weibo oauth bind and account APIs`

---

### Task 4: 创建发博任务 + worker 执行

**Files:**
- Modify: `backend/app/services/weibo.py`
- Modify: `backend/app/api/routes/weibo.py`
- Modify: `backend/app/worker.py`
- Modify: `backend/app/services/transfers.py`（`reclaim_stale` 含 `weibo_post`）
- Modify: `backend/tests/test_weibo.py`

- [ ] **Step 1: 测试** 创建 job 后 item 数=账号数；`execute_weibo_post` mock 成功写 result；过期账号 item failed 其他继续

- [ ] **Step 2: `POST /api/weibo/posts`** multipart
  - 校验付费、文案非空或有图、账号归属且 valid、图片 ≤9、类型 jpg/png/gif
  - 保存图片到 `backend/data/weibo_uploads/<uuid>/`
  - Job：`type=weibo_post`，`directory=相对路径`，`directory_label=文案前 80 字`
  - 每账号 JobItem：`input_text=json.dumps({"weibo_account_id": id, "text": text})`

- [ ] **Step 3: `execute_weibo_post`**
  - 解析 item → decrypt token → 按图数量调 adapter → 成功 `result=json weibo id/url`，失败写 error；token 失效 mark expired
  - `finish_job` 复用 transfers 逻辑或本地汇总 pending/succeeded/failed

- [ ] **Step 4: worker `JOB_TYPES` 增加 `weibo_post`**

- [ ] **Step 5: Commit** `feat: queue weibo multi-account posts`

---

### Task 5: 前端页面

**Files:**
- Create: `frontend/src/pages/WeiboPage.tsx`
- Modify: `frontend/src/api.ts`、`App.tsx`、`AppShell.tsx`、`JobsPage.tsx`、`JobPage.tsx`

- [ ] **Step 1: api** `weiboAccounts`、`weiboOAuthStart`、`unbindWeibo`、`createWeiboPost(formData)`

- [ ] **Step 2: WeiboPage** — 付费门闸；账号卡片；授权按钮打开 `authorize_url`；发博表单多选+textarea+图片；提交后 `navigate(/jobs/:id)`

- [ ] **Step 3: 导航与执行记录类型名「发微博」**

- [ ] **Step 4: Commit** `feat: add weibo posting page`

---

## 自检

- Spec：OAuth、多账号、图文、worker、付费、解绑 — 均有 task
- 阅读量监控未纳入
- `weibo_post` / `WeiboAccount` 命名一致
