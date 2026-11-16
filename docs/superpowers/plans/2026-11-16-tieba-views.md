# Tieba Views Monitoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let each logged-in user monitor Baidu Tieba authors’ post view counts, with manual refresh plus a Shanghai-midnight job that stores yesterday’s final views per post.

**Architecture:** New `TiebaAuthor` / `TiebaPost` / `TiebaPostViewDay` tables; public HTTP adapter under `app/adapters/tieba.py`; service CRUD + sync; `Job.type="tieba_sync"` with nullable `account_id`; worker enqueues in the same 00:00–00:02 window as pan daily-close; React `/tieba` page (no collect).

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, httpx, existing Job worker, React + existing AppShell.

**Spec:** `docs/superpowers/specs/2026-11-16-tieba-views-design.md`

---

## File map

| File | Role |
|------|------|
| `backend/app/models/tieba.py` | `TiebaAuthor`, `TiebaPost`, `TiebaPostViewDay` |
| `backend/app/models/job.py` | `Job.account_id` → nullable |
| `backend/app/models/__init__.py` | Export new models |
| `backend/alembic/versions/019_tieba_views.py` | Tables + nullable `jobs.account_id` |
| `backend/app/adapters/__init__.py` | Package |
| `backend/app/adapters/tieba.py` | Resolve author + paginate posts (injectable client) |
| `backend/app/services/tieba.py` | CRUD, refresh, list posts+delta, enqueue/execute |
| `backend/app/schemas/tieba.py` | Request/response models |
| `backend/app/api/routes/tieba.py` | `/api/tieba/...` routes |
| `backend/app/main.py` | Include router |
| `backend/app/worker.py` | Enqueue + execute `tieba_sync` |
| `backend/tests/test_tieba_adapter.py` | Parse fixtures |
| `backend/tests/test_tieba.py` | Service + API + enqueue |
| `backend/tests/fixtures/tieba/` | Captured HTML/JSON snippets |
| `frontend/src/api.ts` | Tieba client helpers + types |
| `frontend/src/pages/TiebaPage.tsx` | Authors + posts UI |
| `frontend/src/App.tsx` | Route `/tieba` |
| `frontend/src/components/AppShell.tsx` | Nav item |
| `frontend/src/pages/JobsPage.tsx` | Label `tieba_sync` |

**Constants (share across service/adapter):**

```python
POST_SOFT_LIMIT = 500
TIEBA_AUTHOR_DIR_PREFIX = "tieba-author:"  # directory = f"{TIEBA_AUTHOR_DIR_PREFIX}{author.id}"
```

Reuse `in_previous_day_window` and `SHANGHAI` from `app.services.stats` (do not copy the window logic).

---

### Task 1: Models + Alembic migration

**Files:**
- Create: `backend/app/models/tieba.py`
- Modify: `backend/app/models/job.py`
- Modify: `backend/app/models/__init__.py`
- Create: `backend/alembic/versions/019_tieba_views.py`
- Test: `backend/tests/test_tieba.py` (smoke create via API client / session)

- [ ] **Step 1: Write failing import/smoke test**

Create `backend/tests/test_tieba.py`:

```python
from sqlalchemy import select

from app.models import TiebaAuthor, TiebaPost, TiebaPostViewDay, User


def register(client, email="tieba@example.com"):
    response = client.post("/api/auth/register", json={"email": email, "password": "password-123"})
    assert response.status_code == 201


def test_tieba_models_create_and_unique_day(client):
    register(client)
    from app.main import create_app
    # client fixture already created app; use session_factory from app state via request
    with client.app.state.session_factory() as session:
        user = session.scalar(select(User).where(User.email == "tieba@example.com"))
        assert user is not None
        author = TiebaAuthor(
            user_id=user.id,
            tieba_uid="12345",
            name="测试作者",
            home_url="https://tieba.baidu.com/home/main?id=abc",
        )
        session.add(author)
        session.flush()
        post = TiebaPost(
            author_id=author.id,
            tid="999",
            title="帖子A",
            url="https://tieba.baidu.com/p/999",
            view_count=10,
        )
        session.add(post)
        session.flush()
        from datetime import date

        session.add(TiebaPostViewDay(post_id=post.id, stat_date=date(2026, 11, 15), view_count=8))
        session.commit()
        rows = session.scalars(select(TiebaPostViewDay)).all()
        assert len(rows) == 1
```

- [ ] **Step 2: Run test — expect fail (models missing)**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba.py::test_tieba_models_create_and_unique_day -q`

Expected: FAIL (ImportError `TiebaAuthor`)

- [ ] **Step 3: Implement models + nullable Job.account_id**

`backend/app/models/tieba.py`:

```python
from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TiebaAuthor(Base):
    __tablename__ = "tieba_authors"
    __table_args__ = (UniqueConstraint("user_id", "tieba_uid", name="uq_tieba_authors_user_uid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    tieba_uid: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(256), default="")
    home_url: Mapped[str] = mapped_column(String(1024), default="")
    avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class TiebaPost(Base):
    __tablename__ = "tieba_posts"
    __table_args__ = (UniqueConstraint("author_id", "tid", name="uq_tieba_posts_author_tid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("tieba_authors.id", ondelete="CASCADE"), index=True)
    tid: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(512), default="")
    url: Mapped[str] = mapped_column(String(1024), default="")
    view_count: Mapped[int] = mapped_column(Integer, default=0)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class TiebaPostViewDay(Base):
    __tablename__ = "tieba_post_view_days"
    __table_args__ = (UniqueConstraint("post_id", "stat_date", name="uq_tieba_post_view_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("tieba_posts.id", ondelete="CASCADE"), index=True)
    stat_date: Mapped[date] = mapped_column(Date)
    view_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
```

In `backend/app/models/job.py`, change:

```python
account_id: Mapped[int | None] = mapped_column(
    ForeignKey("pan_accounts.id"), index=True, nullable=True
)
```

Export in `backend/app/models/__init__.py`:

```python
from app.models.tieba import TiebaAuthor, TiebaPost, TiebaPostViewDay
# add to __all__
```

Alembic `019_tieba_views.py` (`down_revision = "018_linked_rename_groups"`):

- `op.alter_column("jobs", "account_id", existing_type=sa.Integer(), nullable=True)`
- create three tables matching models (indexes + unique constraints + FKs with `ondelete="CASCADE"` for post/day)

- [ ] **Step 4: Re-run smoke test**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba.py::test_tieba_models_create_and_unique_day -q`

Expected: PASS (`AUTO_CREATE_TABLES=true` in tests)

- [ ] **Step 5: Commit**

```bash
git add backend/app/models/tieba.py backend/app/models/job.py backend/app/models/__init__.py \
  backend/alembic/versions/019_tieba_views.py backend/tests/test_tieba.py
git commit -m "$(cat <<'EOF'
feat: add tieba models and nullable job account_id

EOF
)"
```

---

### Task 2: Tieba HTTP adapter (fixture-tested)

**Files:**
- Create: `backend/app/adapters/__init__.py`
- Create: `backend/app/adapters/tieba.py`
- Create: `backend/tests/test_tieba_adapter.py`
- Create: `backend/tests/fixtures/tieba/author_panel.json` (and/or HTML)
- Create: `backend/tests/fixtures/tieba/posts_page1.json`

**Adapter contract** (implement against real public endpoints during this task; lock response shape into fixtures — do not call the network in unit tests):

```python
@dataclass
class TiebaAuthorInfo:
    tieba_uid: str
    name: str
    home_url: str
    avatar_url: str | None = None


@dataclass
class TiebaPostInfo:
    tid: str
    title: str
    url: str
    view_count: int


class TiebaError(Exception):
    """User-facing Chinese message in str(error)."""


def resolve_author(client, query: str) -> TiebaAuthorInfo: ...
def iter_posts(client, author: TiebaAuthorInfo, *, limit: int = 500) -> list[TiebaPostInfo]: ...
```

**Resolve rules:**
- Strip whitespace; if digits-only → treat as UID
- If URL contains `un=` → username; if `id=` → portrait/id param; if `/home/main` path keep as home
- Fetch public user panel / home page; parse `tieba_uid`, display name, avatar
- Raise `TiebaError("无效的贴吧用户")` / `TiebaError("无法解析贴吧作者")` on failure

**Posts rules:**
- Paginate until empty page or `limit` reached
- Prefer JSON endpoints if available; otherwise parse HTML; keep parsing in pure functions `parse_author_payload` / `parse_posts_payload` so tests feed fixture bytes
- Sleep between pages only when using live client (injectable sleeper, default `time.sleep`; tests pass `lambda _: None`)

- [ ] **Step 1: Write failing adapter tests**

```python
from pathlib import Path
from app.adapters.tieba import parse_author_payload, parse_posts_payload, resolve_author_query

FIXTURES = Path(__file__).parent / "fixtures" / "tieba"


def test_resolve_author_query_uid_and_url():
    assert resolve_author_query("12345")["kind"] == "uid"
    assert resolve_author_query("https://tieba.baidu.com/home/main?un=foo")["kind"] == "un"
    assert resolve_author_query("https://tieba.baidu.com/home/main?id=portrait")["kind"] == "id"


def test_parse_author_payload_fixture():
    raw = (FIXTURES / "author_panel.json").read_text(encoding="utf-8")
    info = parse_author_payload(raw)
    assert info.tieba_uid
    assert info.name
    assert info.home_url.startswith("https://tieba.baidu.com/")


def test_parse_posts_payload_fixture():
    raw = (FIXTURES / "posts_page1.json").read_text(encoding="utf-8")
    posts = parse_posts_payload(raw)
    assert posts
    assert posts[0].tid
    assert posts[0].view_count >= 0
```

Capture fixtures once with a one-off script / browser (not committed as a test that hits network). Minimal valid JSON matching whatever the chosen endpoint returns is enough — adjust parsers to fixtures, not the reverse in CI.

- [ ] **Step 2: Run tests — expect fail**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba_adapter.py -q`

Expected: FAIL (module missing)

- [ ] **Step 3: Implement adapter + fixtures**

Implement `backend/app/adapters/tieba.py` with the contract above. Use httpx-like `.get(url)` on the injected client. Document the concrete URLs in a module docstring once verified.

- [ ] **Step 4: Pass adapter tests**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba_adapter.py -q`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/adapters backend/tests/test_tieba_adapter.py backend/tests/fixtures/tieba
git commit -m "$(cat <<'EOF'
feat: add public Tieba author/post adapter

EOF
)"
```

---

### Task 3: Service — authors CRUD, refresh posts, list with delta

**Files:**
- Create/modify: `backend/app/services/tieba.py`
- Modify: `backend/tests/test_tieba.py`

Core functions:

```python
POST_SOFT_LIMIT = 500
TIEBA_AUTHOR_DIR_PREFIX = "tieba-author:"


class TiebaServiceError(Exception):
    pass


def list_authors(session, user_id: int) -> list[TiebaAuthor]: ...


def add_author(session, user_id: int, query: str, client) -> TiebaAuthor:
    # resolve_author; reject duplicate (user_id, tieba_uid); persist


def delete_author(session, user_id: int, author_id: int) -> None:
    # 404 if missing/other user; delete cascades


def upsert_posts_from_fetch(session, author: TiebaAuthor, posts: list, *, now) -> None:
    # update/create TiebaPost; set view_count, title, url, last_seen_at; author.last_synced_at = now
    # do NOT touch TiebaPostViewDay


def refresh_author_posts(session, user_id: int, author_id: int, client, *, now, sleeper=None) -> TiebaAuthor:
    # ownership check; iter_posts(..., limit=POST_SOFT_LIMIT); upsert_posts_from_fetch


def list_posts_with_delta(session, user_id: int, author_id: int, *, today=None) -> list[dict]:
    # today default = Shanghai today
    # yesterday = today - 1 day
    # join left TiebaPostViewDay on stat_date=yesterday
    # each dict: id, tid, title, url, view_count, yesterday_view_count, delta
    # sort by view_count desc
```

- [ ] **Step 1: Failing service tests with fake client**

```python
class FakeTiebaClient:
    def __init__(self, author, posts):
        self.author = author
        self.posts = posts


# Monkeypatch app.adapters.tieba.resolve_author / iter_posts in tests


def test_add_and_list_authors_isolated(client, monkeypatch):
    register(client, "a@example.com")
    # patch resolve_author to return fixed TiebaAuthorInfo
    # POST /api/tieba/authors will be Task 5 — for now call service directly via session
    ...


def test_refresh_updates_posts_but_not_view_days(client, monkeypatch):
    ...
    assert session.scalars(select(TiebaPostViewDay)).all() == []


def test_list_posts_delta_uses_yesterday_row(client):
    # seed author/post with view_count=20 and ViewDay(yesterday)=15 → delta=5
    ...
```

Until routes exist, call service functions with `client.app.state.session_factory`.

- [ ] **Step 2: Run — expect fail**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba.py -q -k "refresh or delta or add_and_list"`

Expected: FAIL (service missing)

- [ ] **Step 3: Implement `services/tieba.py`**

Include Chinese errors via `TiebaServiceError` wrapping `TiebaError`.

- [ ] **Step 4: Pass service tests**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba.py -q`

Expected: PASS (adapter tests still pass)

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/tieba.py backend/tests/test_tieba.py
git commit -m "$(cat <<'EOF'
feat: add tieba author CRUD refresh and post deltas

EOF
)"
```

---

### Task 4: Daily enqueue + execute + worker wiring

**Files:**
- Modify: `backend/app/services/tieba.py`
- Modify: `backend/app/worker.py`
- Modify: `backend/tests/test_tieba.py`

```python
def author_directory(author_id: int) -> str:
    return f"{TIEBA_AUTHOR_DIR_PREFIX}{author_id}"


def parse_author_id_from_directory(directory: str) -> int | None:
    if not directory.startswith(TIEBA_AUTHOR_DIR_PREFIX):
        return None
    try:
        return int(directory.removeprefix(TIEBA_AUTHOR_DIR_PREFIX))
    except ValueError:
        return None


def enqueue_tieba_daily(session, now: datetime) -> None:
    from app.services.stats import in_previous_day_window, SHANGHAI
    if not in_previous_day_window(now):
        return
    local = now.astimezone(SHANGHAI) if now.tzinfo else now.replace(tzinfo=timezone.utc).astimezone(SHANGHAI)
    day_start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    authors = session.scalars(select(TiebaAuthor)).all()
    for author in authors:
        directory = author_directory(author.id)
        existing = session.scalar(
            select(Job).where(
                Job.type == "tieba_sync",
                Job.directory == directory,
                Job.created_at >= day_start,
            )
        )
        if existing is not None:
            continue
        session.add(
            Job(
                user_id=author.user_id,
                account_id=None,
                type="tieba_sync",
                status="pending",
                directory=directory,
                directory_label=author.name or directory,
                created_at=now,
                updated_at=now,
            )
        )


def execute_tieba_sync(session, client, job: Job, sleeper, now: datetime) -> None:
    from app.services.stats import SHANGHAI
    job.status = "running"
    job.updated_at = now
    author_id = parse_author_id_from_directory(job.directory)
    author = session.get(TiebaAuthor, author_id) if author_id else None
    if author is None:
        job.status = "failed"
        job.error = "作者不存在"
        job.updated_at = now
        return
    try:
        info = TiebaAuthorInfo(
            tieba_uid=author.tieba_uid,
            name=author.name,
            home_url=author.home_url,
            avatar_url=author.avatar_url,
        )
        posts = iter_posts(client, info, limit=POST_SOFT_LIMIT, sleeper=sleeper)
        upsert_posts_from_fetch(session, author, posts, now=now)
        local = now.astimezone(SHANGHAI)
        stat_date = (local.date() - timedelta(days=1))
        # load all posts for author; upsert ViewDay for each in one go; on exception set job failed and rollback day writes
        for post in session.scalars(select(TiebaPost).where(TiebaPost.author_id == author.id)):
            row = session.scalar(
                select(TiebaPostViewDay).where(
                    TiebaPostViewDay.post_id == post.id,
                    TiebaPostViewDay.stat_date == stat_date,
                )
            )
            if row is None:
                session.add(TiebaPostViewDay(post_id=post.id, stat_date=stat_date, view_count=post.view_count))
            else:
                row.view_count = post.view_count
        job.status = "succeeded"
        job.error = None
    except Exception as error:
        job.status = "failed"
        job.error = str(error)[:500] or "贴吧同步失败"
    job.updated_at = now
```

Worker changes in `run_once`:

1. After `enqueue_daily_syncs(session, now)`, call `enqueue_tieba_daily(session, now)`.
2. Extend job type filters to include `"tieba_sync"` for both running and pending selects.
3. Branch: `elif job.type == "tieba_sync": execute_tieba_sync(...)`.

- [ ] **Step 1: Tests for enqueue window + execute writes yesterday**

```python
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_enqueue_tieba_daily_only_in_window(client):
    # seed author
    inside = datetime(2026, 11, 16, 0, 1, tzinfo=SHANGHAI).astimezone(timezone.utc)
    outside = datetime(2026, 11, 16, 1, 0, tzinfo=SHANGHAI).astimezone(timezone.utc)
    enqueue_tieba_daily(session, outside)
    assert session.scalars(select(Job).where(Job.type == "tieba_sync")).all() == []
    enqueue_tieba_daily(session, inside)
    enqueue_tieba_daily(session, inside)  # idempotent
    assert len(session.scalars(select(Job).where(Job.type == "tieba_sync")).all()) == 1


def test_execute_tieba_sync_writes_yesterday_view_day(client, monkeypatch):
    # patch iter_posts; run execute at Shanghai 2026-11-16 00:01 → stat_date 2026-11-15
    ...
```

- [ ] **Step 2: Run — expect fail**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba.py -q -k "enqueue_tieba or execute_tieba"`

Expected: FAIL

- [ ] **Step 3: Implement enqueue/execute + worker**

- [ ] **Step 4: Pass tests**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba.py tests/test_tieba_adapter.py -q`

Expected: PASS

Also smoke: `cd backend && .venv/bin/python -m pytest tests/test_stats.py -q -k enqueue_daily` to ensure worker type filter change did not break imports (worker tested indirectly).

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/tieba.py backend/app/worker.py backend/tests/test_tieba.py
git commit -m "$(cat <<'EOF'
feat: enqueue and run daily tieba_sync jobs

EOF
)"
```

---

### Task 5: API routes + schemas

**Files:**
- Create: `backend/app/schemas/tieba.py`
- Create: `backend/app/api/routes/tieba.py`
- Modify: `backend/app/main.py`
- Modify: `backend/tests/test_tieba.py`

Schemas:

```python
class TiebaAuthorIn(BaseModel):
    query: str


class TiebaAuthorOut(BaseModel):
    id: int
    tieba_uid: str
    name: str
    home_url: str
    avatar_url: str | None
    last_synced_at: str | None


class TiebaPostOut(BaseModel):
    id: int
    tid: str
    title: str
    url: str
    view_count: int
    yesterday_view_count: int | None
    delta: int | None
```

Routes (`APIRouter`, paths as in spec):

| Method | Path | Handler |
|--------|------|---------|
| GET | `/api/tieba/authors` | list |
| POST | `/api/tieba/authors` | add (`201`); `TiebaServiceError` → 400 |
| DELETE | `/api/tieba/authors/{id}` | `{ok:true}`; missing → 404 |
| GET | `/api/tieba/authors/{id}/posts` | list with delta |
| POST | `/api/tieba/authors/{id}/refresh` | sync refresh; return author out + optional `posts` count |

Use `Depends(get_current_user)`, `Depends(get_db)`, and `request.app.state` httpx client if one exists — otherwise `httpx.Client()` in a dependency matching other routes. Prefer reusing any shared pan HTTP client on `app.state` if present; else create short-lived client in the refresh/add handlers.

- [ ] **Step 1: API tests**

```python
def test_tieba_api_isolation_and_refresh(client, monkeypatch):
    register(client, "u1@example.com")
    # patch resolve_author / iter_posts
    added = client.post("/api/tieba/authors", json={"query": "12345"})
    assert added.status_code == 201
    author_id = added.json()["id"]
    refreshed = client.post(f"/api/tieba/authors/{author_id}/refresh")
    assert refreshed.status_code == 200
    posts = client.get(f"/api/tieba/authors/{author_id}/posts")
    assert posts.status_code == 200
    assert isinstance(posts.json(), list)
    client.post("/api/auth/logout")
    register(client, "u2@example.com")
    assert client.get("/api/tieba/authors").json() == []
    assert client.get(f"/api/tieba/authors/{author_id}/posts").status_code == 404
```

- [ ] **Step 2: Run — expect fail (404 routes)**

- [ ] **Step 3: Implement schemas + routes + `main.py` include**

```python
from app.api.routes import tieba
app.include_router(tieba.router)
```

- [ ] **Step 4: Pass API tests**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba.py tests/test_tieba_adapter.py -q`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/schemas/tieba.py backend/app/api/routes/tieba.py backend/app/main.py backend/tests/test_tieba.py
git commit -m "$(cat <<'EOF'
feat: add /api/tieba author and post endpoints

EOF
)"
```

---

### Task 6: Frontend page + nav + jobs labels

**Files:**
- Modify: `frontend/src/api.ts`
- Create: `frontend/src/pages/TiebaPage.tsx`
- Modify: `frontend/src/App.tsx`
- Modify: `frontend/src/components/AppShell.tsx`
- Modify: `frontend/src/pages/JobsPage.tsx`

- [ ] **Step 1: Add API types + methods**

In `frontend/src/api.ts`:

```typescript
export type TiebaAuthor = {
  id: number;
  tieba_uid: string;
  name: string;
  home_url: string;
  avatar_url: string | null;
  last_synced_at: string | null;
};

export type TiebaPost = {
  id: number;
  tid: string;
  title: string;
  url: string;
  view_count: number;
  yesterday_view_count: number | null;
  delta: number | null;
};

// on api object:
tiebaAuthors: () => request<TiebaAuthor[]>("/api/tieba/authors"),
addTiebaAuthor: (query: string) =>
  request<TiebaAuthor>("/api/tieba/authors", { method: "POST", body: JSON.stringify({ query }) }),
deleteTiebaAuthor: (id: number) =>
  request<{ ok: boolean }>(`/api/tieba/authors/${id}`, { method: "DELETE" }),
tiebaPosts: (authorId: number) => request<TiebaPost[]>(`/api/tieba/authors/${authorId}/posts`),
refreshTiebaAuthor: (authorId: number) =>
  request<TiebaAuthor>(`/api/tieba/authors/${authorId}/refresh`, { method: "POST" }),
```

- [ ] **Step 2: Build `TiebaPage.tsx`**

Layout (match existing page patterns: `PageHeader`, tables, muted borders — no collect UI):

- Left column (~240px): author list; selected state; input +「添加」; delete with `confirm`
- Right: header with author name, buttons「刷新作品」「加载全部」(both call `refreshTiebaAuthor` then reload posts — same soft limit server-side)
- Table columns: 标题 (external link), 浏览量, 日增 (`delta == null ? "—" : delta`)
- Empty states: 无作者 / 无作品
- Errors via local `error` string from API messages

- [ ] **Step 3: Wire route + nav**

`AppShell` items insert after 资源库 or 数据概览:

```typescript
{ to: "/tieba", label: "贴吧监控", end: false, icon: "chart" }, // reuse icon or add simple "list"/"users"
```

`App.tsx`: protected route like `/library` rendering `<TiebaPage />`.

`JobsPage.tsx`:

```typescript
const typeName = { ..., tieba_sync: "贴吧同步" };
// taskStatus running: if tieba_sync → "正在同步贴吧"
function directoryText(job) {
  if (job.type === "tieba_sync") return job.directory_label || "贴吧作者";
  ...
}
```

- [ ] **Step 4: Manual UI check**

Run frontend dev server if available; confirm nav link, empty page, no「采集」text.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/api.ts frontend/src/pages/TiebaPage.tsx frontend/src/App.tsx \
  frontend/src/components/AppShell.tsx frontend/src/pages/JobsPage.tsx
git commit -m "$(cat <<'EOF'
feat: add Tieba monitoring page and navigation

EOF
)"
```

---

### Task 7: End-to-end backend path (add → refresh → daily → delta)

**Files:**
- Modify: `backend/tests/test_tieba.py` only

- [ ] **Step 1: Write E2E-style test with patches**

```python
def test_tieba_flow_refresh_then_daily_delta(client, monkeypatch):
    register(client, "flow@example.com")
    # patch resolve + iter_posts returning one post view_count=100
    author_id = client.post("/api/tieba/authors", json={"query": "1"}).json()["id"]
    client.post(f"/api/tieba/authors/{author_id}/refresh")
    posts = client.get(f"/api/tieba/authors/{author_id}/posts").json()
    assert posts[0]["view_count"] == 100
    assert posts[0]["delta"] is None
    # bump patch to view_count=130; run execute_tieba_sync at Shanghai midnight window moment
    # then list posts: yesterday_view_count=130, and if current still 130 delta=0
    # OR: after daily wrote 100, refresh to 130 → delta=30
    ...
```

Exact sequence required by spec:

1. Refresh → current=100, no day row, delta=null  
2. Daily sync at next day’s 00:01 with fetch still 100 → `stat_date=yesterday` view=100  
3. Refresh to 130 → list delta=30  

- [ ] **Step 2: Run full tieba suite**

Run: `cd backend && .venv/bin/python -m pytest tests/test_tieba.py tests/test_tieba_adapter.py -q`

Expected: PASS

- [ ] **Step 3: Commit**

```bash
git add backend/tests/test_tieba.py
git commit -m "$(cat <<'EOF'
test: cover tieba refresh and daily view delta flow

EOF
)"
```

---

## Spec coverage checklist

| Spec item | Task |
|-----------|------|
| Per-user authors, URL/un/UID add | 2, 3, 5, 6 |
| Posts list + current views + delta | 3, 5, 6 |
| Midnight job, stat_date=yesterday | 4, 7 |
| Manual refresh without day write | 3, 7 |
| No collect / no library import | 6 (UI), out of scope elsewhere |
| `Job.account_id` nullable + `tieba_sync` | 1, 4 |
| Soft limit 500 | 2, 3, 4 |
| Fixture tests, no live network in CI | 2 |
| Jobs page label | 6 |
| All logged-in users (no paid gate) | 4 enqueue |

## Notes for implementers

- Prefer parsing helpers over scraping in tests; if Tieba HTML changes, update fixtures + parsers only.
- Do not write `TiebaPostViewDay` from refresh or from API.
- Cascade deletes: rely on DB `ON DELETE CASCADE`; SQLite tests with `create_all` need FKs enabled (`PRAGMA foreign_keys=ON` — confirm existing engine setup already enables this; if deletes leave orphans, fix in Task 3 delete path with explicit child deletes).
- Apply Alembic `019` on real deployments; tests use `AUTO_CREATE_TABLES`.
