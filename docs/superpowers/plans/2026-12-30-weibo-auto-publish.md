# 漫剧自动定时发现与错峰发布 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在后台 `worker.py` 中增加每小时自动检查资源库「今日更新」资源、对可发送资源按用户配置自动创建微博（及可选贴吧）发送任务、多资源间隔 10 分钟错峰发送、同日同状态去重以及前端配置与队列管理界面的完整功能。

**Architecture:** 不引入 Celery/Redis，沿用现有 `worker.py` + PostgreSQL 架构，新增 `weibo_auto_publish_configs`（用户自动发布配置）与 `weibo_auto_publish_dispatches`（调度队列与去重记录）。`worker.py` 每轮非阻塞检查周期扫描（每 60 分钟）并按 `max(now, 队尾 + 10分钟)` 排期，到点后再实时调用 `create_manju_post_job` 生成标准 `weibo_post` `Job` 执行发布。前端在「内容发布」页新增「定时自动发布」Tab 管理开关、账号及调度队列。

**Tech Stack:** FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2, PostgreSQL / SQLite (pytest), React + TypeScript + Tailwind CSS.

---

### Task 1: 数据模型与 Alembic 数据库迁移

**Files:**
- Create: `backend/app/models/weibo_auto_publish.py`
- Modify: `backend/app/models/__init__.py`
- Create: `backend/alembic/versions/028_weibo_auto_publish.py`
- Test: `backend/tests/test_weibo_auto_publish.py`

- [ ] **Step 1: Write the failing test**

Create `backend/tests/test_weibo_auto_publish.py`:

```python
from datetime import datetime, timezone

from app.models import WeiboAutoPublishConfig, WeiboAutoPublishDispatch


def test_auto_publish_models_exist():
    now = datetime(2026, 12, 30, 1, 0, tzinfo=timezone.utc)
    cfg = WeiboAutoPublishConfig(
        user_id=1,
        enabled=True,
        account_mode="all",
        weibo_account_ids_json="[]",
        auto_comment=True,
        auto_tieba=False,
        tieba_account_id=None,
        tieba_forum="",
        scan_interval_minutes=60,
        post_interval_minutes=10,
        created_at=now,
        updated_at=now,
    )
    dispatch = WeiboAutoPublishDispatch(
        user_id=1,
        library_item_id=10,
        prefix="009",
        publish_date="2026-12-30",
        dedup_key="2026-12-30:90:0",
        title_snapshot="朝朝入梦更新至90集",
        status="pending",
        scheduled_at=now,
        created_at=now,
        updated_at=now,
    )
    assert cfg.enabled is True
    assert dispatch.dedup_key == "2026-12-30:90:0"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/test_weibo_auto_publish.py::test_auto_publish_models_exist -v`
Expected: FAIL with `ImportError: cannot import name 'WeiboAutoPublishConfig' from 'app.models'`

- [ ] **Step 3: Create ORM models, export them, and add Alembic migration**

Create `backend/app/models/weibo_auto_publish.py`:

```python
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class WeiboAutoPublishConfig(Base):
    __tablename__ = "weibo_auto_publish_configs"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_weibo_auto_publish_configs_user"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    account_mode: Mapped[str] = mapped_column(String(16), default="all")
    weibo_account_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    auto_comment: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_tieba: Mapped[bool] = mapped_column(Boolean, default=False)
    tieba_account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tieba_forum: Mapped[str] = mapped_column(String(256), default="")
    scan_interval_minutes: Mapped[int] = mapped_column(Integer, default=60)
    post_interval_minutes: Mapped[int] = mapped_column(Integer, default=10)
    last_scanned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class WeiboAutoPublishDispatch(Base):
    __tablename__ = "weibo_auto_publish_dispatches"
    __table_args__ = (
        Index(
            "ix_weibo_auto_publish_dispatches_queue",
            "user_id",
            "status",
            "scheduled_at",
        ),
        Index(
            "ix_weibo_auto_publish_dispatches_dedup",
            "user_id",
            "library_item_id",
            "dedup_key",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    library_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("library_items.id", ondelete="SET NULL"), nullable=True
    )
    prefix: Mapped[str] = mapped_column(String(16))
    publish_date: Mapped[str] = mapped_column(String(10), index=True)
    dedup_key: Mapped[str] = mapped_column(String(64))
    title_snapshot: Mapped[str] = mapped_column(String(512), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
```

Update `backend/app/models/__init__.py`:

```python
from app.models.weibo_auto_publish import (
    WeiboAutoPublishConfig,
    WeiboAutoPublishDispatch,
)
```
and add `"WeiboAutoPublishConfig"`, `"WeiboAutoPublishDispatch"` to `__all__`.

Create `backend/alembic/versions/028_weibo_auto_publish.py`:

```python
"""weibo auto publish configs and dispatches

Revision ID: 028_weibo_auto_publish
Revises: 027_tieba_accounts
Create Date: 2026-12-30
"""

from alembic import op
import sqlalchemy as sa

revision = "028_weibo_auto_publish"
down_revision = "027_tieba_accounts"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    if not conn.execute(
        sa.text("SELECT to_regclass('public.weibo_auto_publish_configs') IS NOT NULL")
    ).scalar():
        op.create_table(
            "weibo_auto_publish_configs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id"),
                nullable=False,
                index=True,
            ),
            sa.Column(
                "enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column(
                "account_mode",
                sa.String(length=16),
                nullable=False,
                server_default="all",
            ),
            sa.Column(
                "weibo_account_ids_json",
                sa.Text(),
                nullable=False,
                server_default="[]",
            ),
            sa.Column(
                "auto_comment",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
            sa.Column(
                "auto_tieba",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column("tieba_account_id", sa.Integer(), nullable=True),
            sa.Column(
                "tieba_forum",
                sa.String(length=256),
                nullable=False,
                server_default="",
            ),
            sa.Column(
                "scan_interval_minutes",
                sa.Integer(),
                nullable=False,
                server_default="60",
            ),
            sa.Column(
                "post_interval_minutes",
                sa.Integer(),
                nullable=False,
                server_default="10",
            ),
            sa.Column("last_scanned_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "user_id", name="uq_weibo_auto_publish_configs_user"
            ),
        )

    if not conn.execute(
        sa.text("SELECT to_regclass('public.weibo_auto_publish_dispatches') IS NOT NULL")
    ).scalar():
        op.create_table(
            "weibo_auto_publish_dispatches",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id"),
                nullable=False,
                index=True,
            ),
            sa.Column(
                "library_item_id",
                sa.Integer(),
                sa.ForeignKey("library_items.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("prefix", sa.String(length=16), nullable=False),
            sa.Column(
                "publish_date", sa.String(length=10), nullable=False, index=True
            ),
            sa.Column("dedup_key", sa.String(length=64), nullable=False),
            sa.Column(
                "title_snapshot",
                sa.String(length=512),
                nullable=False,
                server_default="",
            ),
            sa.Column(
                "status",
                sa.String(length=16),
                nullable=False,
                server_default="pending",
                index=True,
            ),
            sa.Column(
                "scheduled_at",
                sa.DateTime(timezone=True),
                nullable=False,
                index=True,
            ),
            sa.Column(
                "job_id",
                sa.Integer(),
                sa.ForeignKey("jobs.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_weibo_auto_publish_dispatches_queue",
            "weibo_auto_publish_dispatches",
            ["user_id", "status", "scheduled_at"],
        )
        op.create_index(
            "ix_weibo_auto_publish_dispatches_dedup",
            "weibo_auto_publish_dispatches",
            ["user_id", "library_item_id", "dedup_key"],
        )


def downgrade():
    op.drop_index(
        "ix_weibo_auto_publish_dispatches_dedup",
        table_name="weibo_auto_publish_dispatches",
    )
    op.drop_index(
        "ix_weibo_auto_publish_dispatches_queue",
        table_name="weibo_auto_publish_dispatches",
    )
    op.drop_table("weibo_auto_publish_dispatches")
    op.drop_table("weibo_auto_publish_configs")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd backend && uv run pytest tests/test_weibo_auto_publish.py::test_auto_publish_models_exist -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/models/weibo_auto_publish.py backend/app/models/__init__.py backend/alembic/versions/028_weibo_auto_publish.py backend/tests/test_weibo_auto_publish.py
git commit -m "feat: add weibo auto-publish models and migration"
```

---

### Task 2: 自动发现、配置校验、标题拼装与 10 分钟排期服务

**Files:**
- Create: `backend/app/services/weibo_auto_publish.py`
- Test: `backend/tests/test_weibo_auto_publish.py`

- [ ] **Step 1: Write the failing tests**

Append tests to `backend/tests/test_weibo_auto_publish.py` covering:
- 今日更新过滤（今日集数更新、今日新增带集数、昨日更新过滤、编号排序）
- 标题拼装规则（未完结+集数、已完结+集数、已完结无集数、无集数）
- 60 分钟扫描节流 & 强制扫描
- 配图目录缺失/无图跳过且不写入去重记录，补齐后下次扫描可入队
- 10 分钟排期（9:00 扫到 10 个：9:00, 9:10, ..., 10:30）以及 10:00 再扫到 2 个顺延到 10:40, 10:50
- 同日同集数去重；同日更新到下一集（90→91）允许再次入队

```python
from datetime import datetime, timedelta, timezone
from sqlalchemy import select

from app.models import LibraryItem, WeiboAutoPublishDispatch
from app.pans.baidu import DirEntry
from app.services.weibo_auto_publish import (
    build_auto_publish_title,
    build_dedup_key,
    enqueue_auto_publish_scans,
    find_today_updated_library_items,
    scan_user_auto_publish,
    update_config,
)
from tests.test_weibo_manju import (
    NOW,
    add_pan_account,
    add_weibo_account,
    register,
    seed_image_source,
)
from tests.test_weibo_manju import FakePanAdapter


def _shanghai_utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    # Shanghai UTC+8 -> UTC
    return datetime(year, month, day, hour, minute, tzinfo=timezone(timedelta(hours=8))).astimezone(
        timezone.utc
    )


def _install_pan(monkeypatch, tree, files=None):
    adapter = FakePanAdapter(tree, files or {})
    monkeypatch.setattr(
        "app.services.weibo_manju.adapter_for",
        lambda provider, client: adapter,
    )
    return adapter


def test_today_filter_and_title_formatting(client):
    user_id = register(client, email="auto-filter@example.com")
    nine_am = _shanghai_utc(2026, 12, 30, 9, 0)
    yesterday = _shanghai_utc(2026, 12, 29, 20, 0)

    with client.app.state.session_factory() as session:
        session.add_all(
            [
                LibraryItem(
                    user_id=user_id,
                    prefix="010",
                    name="朝云潜行#完结#60",
                    finished=True,
                    latest_episode=60,
                    previous_episode=59,
                    created_at=yesterday,
                    updated_at=nine_am,
                ),
                LibraryItem(
                    user_id=user_id,
                    prefix="002",
                    name="朝朝入梦#90",
                    finished=False,
                    latest_episode=90,
                    previous_episode=None,
                    created_at=nine_am,
                    updated_at=nine_am,
                ),
                LibraryItem(
                    user_id=user_id,
                    prefix="005",
                    name="昨日旧剧",
                    finished=False,
                    latest_episode=12,
                    previous_episode=11,
                    created_at=yesterday,
                    updated_at=yesterday,
                ),
                LibraryItem(
                    user_id=user_id,
                    prefix="006",
                    name="今日只改链接",
                    finished=False,
                    latest_episode=12,
                    previous_episode=12,
                    created_at=yesterday,
                    updated_at=nine_am,
                ),
            ]
        )
        session.commit()

        rows = find_today_updated_library_items(session, user_id, nine_am)
        assert [row.prefix for row in rows] == ["002", "010"]
        assert build_auto_publish_title(rows[0]) == "朝朝入梦更新至90集"
        assert build_auto_publish_title(rows[1]) == "朝云潜行更新至60集（已完结）"
        assert build_dedup_key("2026-12-30", rows[0]) == "2026-12-30:90:0"
        assert build_dedup_key("2026-12-30", rows[1]) == "2026-12-30:60:1"


def test_scan_stagger_ten_minutes_and_skip_missing_images(client, monkeypatch):
    user_id = register(client, email="auto-scan@example.com")
    nine_am = _shanghai_utc(2026, 12, 30, 9, 0)
    ten_am = _shanghai_utc(2026, 12, 30, 10, 0)

    tree = {
        "/漫剧图": [
            DirEntry(name=f"{i:03d}", path=f"/漫剧图/{i:03d}", is_dir=True)
            for i in range(1, 13)
            if i != 11  # 011 暂时无目录
        ]
    }
    for i in range(1, 13):
        if i != 11:
            tree[f"/漫剧图/{i:03d}"] = [
                DirEntry(name="1.jpg", path=f"/漫剧图/{i:03d}/1.jpg", is_dir=False)
            ]
    _install_pan(monkeypatch, tree)

    with client.app.state.session_factory() as session:
        wb_id = add_weibo_account(session, user_id, "wb1", "微1")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)
        for i in range(1, 12):
            session.add(
                LibraryItem(
                    user_id=user_id,
                    prefix=f"{i:03d}",
                    name=f"测试剧{i}",
                    finished=False,
                    latest_episode=10 + i,
                    previous_episode=9 + i,
                    created_at=nine_am - timedelta(days=1),
                    updated_at=nine_am,
                )
            )
        update_config(
            session,
            user_id,
            enabled=True,
            account_mode="selected",
            weibo_account_ids=[wb_id],
            auto_comment=True,
            auto_tieba=False,
            now=nine_am,
        )
        session.commit()

        # 9:00 扫描：001..010 共 10 个入队，011 无图跳过
        result = scan_user_auto_publish(session, None, user_id, nine_am)
        session.commit()
        assert result.enqueued == 10
        assert result.skipped_no_images == 1

        dispatches = list(
            session.scalars(
                select(WeiboAutoPublishDispatch)
                .where(WeiboAutoPublishDispatch.user_id == user_id)
                .order_by(WeiboAutoPublishDispatch.scheduled_at, WeiboAutoPublishDispatch.id)
            )
        )
        assert len(dispatches) == 10
        assert dispatches[0].scheduled_at.replace(tzinfo=timezone.utc) == nine_am
        assert dispatches[1].scheduled_at.replace(tzinfo=timezone.utc) == nine_am + timedelta(minutes=10)
        assert dispatches[9].scheduled_at.replace(tzinfo=timezone.utc) == nine_am + timedelta(minutes=90)  # 10:30

        # 9:30 未满 60 分钟，不扫描
        assert enqueue_auto_publish_scans(session, None, nine_am + timedelta(minutes=30)) == 0

        # 10:00 补齐 011 配图目录 + 001 集数再更新到 12 + 新增 012
        tree["/漫剧图"].append(DirEntry(name="011", path="/漫剧图/011", is_dir=True))
        tree["/漫剧图/011"] = [DirEntry(name="a.jpg", path="/漫剧图/011/a.jpg", is_dir=False)]
        item_001 = session.scalars(
            select(LibraryItem).where(LibraryItem.user_id == user_id, LibraryItem.prefix == "001")
        ).one()
        item_001.previous_episode = item_001.latest_episode
        item_001.latest_episode = 12
        item_001.updated_at = ten_am
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="012",
                name="新剧12",
                finished=False,
                latest_episode=5,
                previous_episode=None,
                created_at=ten_am,
                updated_at=ten_am,
            )
        )
        session.commit()

        enqueue_auto_publish_scans(session, None, ten_am)
        session.commit()

        all_rows = list(
            session.scalars(
                select(WeiboAutoPublishDispatch)
                .where(WeiboAutoPublishDispatch.user_id == user_id)
                .order_by(WeiboAutoPublishDispatch.scheduled_at, WeiboAutoPublishDispatch.id)
            )
        )
        # 10 + (001新集数 + 011补图 + 012新增) = 13 条，且顺延排在 10:40, 10:50, 11:00
        assert len(all_rows) == 13
        assert all_rows[10].scheduled_at.replace(tzinfo=timezone.utc) == nine_am + timedelta(minutes=100)
        assert all_rows[11].scheduled_at.replace(tzinfo=timezone.utc) == nine_am + timedelta(minutes=110)
        assert all_rows[12].scheduled_at.replace(tzinfo=timezone.utc) == nine_am + timedelta(minutes=120)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/test_weibo_auto_publish.py::test_today_filter_and_title_formatting -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.services.weibo_auto_publish'`

- [ ] **Step 3: Implement `backend/app/services/weibo_auto_publish.py`**

Write the configuration, today-filter, title-builder, dedup-key, image-precheck, and 10-minute scheduling functions in `backend/app/services/weibo_auto_publish.py`:

```python
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crud.accounts import get_for_user
from app.models import (
    LibraryItem,
    TiebaAccount,
    User,
    WeiboAccount,
    WeiboAutoPublishConfig,
    WeiboAutoPublishDispatch,
)
from app.services.library import clean_title_markers
from app.services.membership import can_use_paid_features
from app.services.tieba_accounts import (
    TiebaAccountServiceError,
    get_account as get_tieba_account,
    resolve_post_forum,
)
from app.services.weibo import WeiboServiceError, get_account as get_weibo_account
from app.services.weibo_manju import (
    _is_image_name,
    _open_pan_adapter,
    create_manju_post_job,
    get_image_source,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
DEFAULT_SCAN_INTERVAL_MINUTES = 60
DEFAULT_POST_INTERVAL_MINUTES = 10
ACTIVE_DEDUP_STATUSES = ("pending", "running", "sent")
logger = logging.getLogger(__name__)


@dataclass
class ScanSummary:
    scanned_today: int = 0
    enqueued: int = 0
    skipped_dedup: int = 0
    skipped_no_images: int = 0
    skipped_invalid: int = 0
    error: str | None = None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def shanghai_day_key(now: datetime) -> str:
    return _aware(now).astimezone(SHANGHAI).strftime("%Y-%m-%d")


def _prefix_sort_key(prefix: str) -> tuple[int, int, str]:
    cleaned = (prefix or "").strip()
    if cleaned.isdigit():
        return (0, int(cleaned), cleaned)
    return (1, 0, cleaned)


def is_library_item_updated_on(item: LibraryItem, day_key: str) -> bool:
    if item.created_at is not None and shanghai_day_key(item.created_at) == day_key:
        return True
    if (
        item.previous_episode is not None
        and item.latest_episode is not None
        and item.previous_episode != item.latest_episode
        and item.updated_at is not None
        and shanghai_day_key(item.updated_at) == day_key
    ):
        return True
    return False


def find_today_updated_library_items(
    session: Session, user_id: int, now: datetime
) -> list[LibraryItem]:
    day_key = shanghai_day_key(now)
    rows = list(
        session.scalars(
            select(LibraryItem).where(LibraryItem.user_id == user_id)
        ).all()
    )
    matched = [row for row in rows if is_library_item_updated_on(row, day_key)]
    return sorted(matched, key=lambda row: _prefix_sort_key(row.prefix))


def build_auto_publish_title(item: LibraryItem) -> str:
    name = clean_title_markers(item.name or "")
    if not name:
        return ""
    if item.latest_episode is not None:
        if item.finished:
            return f"{name}更新至{item.latest_episode}集（已完结）"
        return f"{name}更新至{item.latest_episode}集"
    if item.finished:
        return f"{name}已完结全集"
    return name


def build_dedup_key(day_key: str, item: LibraryItem) -> str:
    episode = str(item.latest_episode) if item.latest_episode is not None else "none"
    finished = "1" if item.finished else "0"
    return f"{day_key}:{episode}:{finished}"


def parse_account_ids(raw_json: str | None) -> list[int]:
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    out: list[int] = []
    seen: set[int] = set()
    for item in parsed:
        try:
            val = int(item)
        except (TypeError, ValueError):
            continue
        if val > 0 and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def get_or_create_config(
    session: Session, user_id: int, now: datetime
) -> WeiboAutoPublishConfig:
    moment = _aware(now)
    row = session.scalar(
        select(WeiboAutoPublishConfig).where(
            WeiboAutoPublishConfig.user_id == user_id
        )
    )
    if row is not None:
        return row
    row = WeiboAutoPublishConfig(
        user_id=user_id,
        enabled=False,
        account_mode="all",
        weibo_account_ids_json="[]",
        auto_comment=True,
        auto_tieba=False,
        tieba_account_id=None,
        tieba_forum="",
        scan_interval_minutes=DEFAULT_SCAN_INTERVAL_MINUTES,
        post_interval_minutes=DEFAULT_POST_INTERVAL_MINUTES,
        last_scanned_at=None,
        created_at=moment,
        updated_at=moment,
    )
    session.add(row)
    session.flush()
    return row


def resolve_target_weibo_accounts(
    session: Session,
    user_id: int,
    account_mode: str,
    selected_ids: list[int],
) -> list[WeiboAccount]:
    valid_accounts = list(
        session.scalars(
            select(WeiboAccount)
            .where(WeiboAccount.user_id == user_id, WeiboAccount.status == "valid")
            .order_by(WeiboAccount.id)
        ).all()
    )
    if account_mode == "all":
        return valid_accounts
    selected_set = set(selected_ids)
    return [row for row in valid_accounts if row.id in selected_set]


def update_config(
    session: Session,
    user_id: int,
    *,
    enabled: bool,
    account_mode: str,
    weibo_account_ids: list[int],
    auto_comment: bool,
    auto_tieba: bool,
    tieba_account_id: int | None = None,
    tieba_forum: str = "",
    now: datetime,
    client=None,
) -> WeiboAutoPublishConfig:
    moment = _aware(now)
    if account_mode not in {"all", "selected"}:
        raise WeiboServiceError("账号模式无效")

    deduped_ids: list[int] = []
    seen: set[int] = set()
    for raw_id in weibo_account_ids:
        aid = int(raw_id)
        if aid not in seen:
            seen.add(aid)
            deduped_ids.append(aid)

    if account_mode == "selected":
        for aid in deduped_ids:
            if get_weibo_account(session, user_id, aid) is None:
                raise WeiboServiceError("所选微博账号不存在")

    cleaned_forum = (tieba_forum or "").strip()
    if auto_tieba:
        if tieba_account_id is None:
            raise WeiboServiceError("开启同步发贴吧时请选择贴吧账号")
        tieba_account = get_tieba_account(session, user_id, tieba_account_id)
        if tieba_account is None:
            raise WeiboServiceError("贴吧账号不存在")
        if tieba_account.status != "valid":
            raise WeiboServiceError("所选贴吧账号已失效，请重新绑定")
        if not cleaned_forum:
            raise WeiboServiceError("开启同步发贴吧时请选择目标贴吧")
        if client is not None:
            try:
                cleaned_forum = resolve_post_forum(
                    session, client, user_id, tieba_account, cleaned_forum
                )
            except TiebaAccountServiceError as error:
                raise WeiboServiceError(str(error)) from error

    if enabled:
        valid_weibo = resolve_target_weibo_accounts(
            session, user_id, account_mode, deduped_ids
        )
        if not valid_weibo and not auto_tieba:
            raise WeiboServiceError(
                "开启自动发布需要至少一个有效微博账号或开启贴吧发布"
            )
        if get_image_source(session, user_id) is None:
            raise WeiboServiceError("请先在系统配置中设置漫剧配图网盘目录")

    row = get_or_create_config(session, user_id, moment)
    was_enabled = bool(row.enabled)
    row.enabled = bool(enabled)
    row.account_mode = account_mode
    row.weibo_account_ids_json = json.dumps(deduped_ids)
    row.auto_comment = bool(auto_comment)
    row.auto_tieba = bool(auto_tieba)
    row.tieba_account_id = tieba_account_id if auto_tieba else tieba_account_id
    row.tieba_forum = cleaned_forum if auto_tieba else cleaned_forum
    row.updated_at = moment

    if was_enabled and not row.enabled:
        pending_rows = list(
            session.scalars(
                select(WeiboAutoPublishDispatch).where(
                    WeiboAutoPublishDispatch.user_id == user_id,
                    WeiboAutoPublishDispatch.status == "pending",
                )
            ).all()
        )
        for item in pending_rows:
            item.status = "cancelled"
            item.error = "用户关闭自动发布"
            item.updated_at = moment
    elif not was_enabled and row.enabled:
        row.last_scanned_at = None

    session.flush()
    return row


def _check_user_ready_for_scan(
    session: Session, client, config: WeiboAutoPublishConfig
) -> tuple[object, str, dict[str, object]]:
    user_id = config.user_id
    selected_ids = parse_account_ids(config.weibo_account_ids_json)
    valid_weibo = resolve_target_weibo_accounts(
        session, user_id, config.account_mode, selected_ids
    )
    has_tieba = False
    if config.auto_tieba and config.tieba_account_id is not None:
        tb = get_tieba_account(session, user_id, config.tieba_account_id)
        has_tieba = tb is not None and tb.status == "valid" and bool(config.tieba_forum.strip())
    if not valid_weibo and not has_tieba:
        raise WeiboServiceError("暂无可用的有效微博或贴吧账号")

    source = get_image_source(session, user_id)
    if source is None:
        raise WeiboServiceError("未配置漫剧配图网盘目录")
    pan_account = get_for_user(session, user_id, source.account_id)
    if pan_account is None:
        raise WeiboServiceError("配图网盘账号不存在")
    if pan_account.status != "valid":
        raise WeiboServiceError("配图网盘登录已失效，请重新登录")

    pan_adapter, pan_cookie = _open_pan_adapter(session, client, pan_account)
    try:
        root_entries = pan_adapter.list_dir(pan_cookie, source.directory)
    except Exception as error:
        raise WeiboServiceError(f"读取配图根目录失败：{error}") from error
    folders = {
        entry.name.strip(): entry
        for entry in root_entries
        if entry.is_dir and entry.name.strip()
    }
    return pan_adapter, pan_cookie, folders


def scan_user_auto_publish(
    session: Session,
    client,
    user_id: int,
    now: datetime,
    *,
    force: bool = False,
) -> ScanSummary:
    moment = _aware(now)
    config = get_or_create_config(session, user_id, moment)
    summary = ScanSummary()

    if not force:
        if not config.enabled:
            return summary
        if config.last_scanned_at is not None:
            interval = timedelta(minutes=max(1, int(config.scan_interval_minutes or 60)))
            if moment - _aware(config.last_scanned_at) < interval:
                return summary

    user = session.get(User, user_id)
    if user is None or not can_use_paid_features(user, moment):
        summary.error = "会员状态不可用"
        return summary

    config.last_scanned_at = moment
    config.updated_at = moment

    try:
        pan_adapter, pan_cookie, folders = _check_user_ready_for_scan(
            session, client, config
        )
    except WeiboServiceError as error:
        summary.error = str(error)
        session.flush()
        return summary

    day_key = shanghai_day_key(moment)
    candidates = find_today_updated_library_items(session, user_id, moment)
    summary.scanned_today = len(candidates)
    if not candidates:
        session.flush()
        return summary

    existing_rows = list(
        session.scalars(
            select(WeiboAutoPublishDispatch).where(
                WeiboAutoPublishDispatch.user_id == user_id,
                WeiboAutoPublishDispatch.publish_date == day_key,
                WeiboAutoPublishDispatch.status.in_(ACTIVE_DEDUP_STATUSES),
            )
        ).all()
    )
    active_keys = {
        (row.library_item_id, row.dedup_key)
        for row in existing_rows
        if row.library_item_id is not None
    }

    ready_items: list[tuple[LibraryItem, str, str]] = []
    for item in candidates:
        title = build_auto_publish_title(item)
        prefix = (item.prefix or "").strip()
        if not title or not prefix:
            summary.skipped_invalid += 1
            continue
        dedup_key = build_dedup_key(day_key, item)
        if (item.id, dedup_key) in active_keys:
            summary.skipped_dedup += 1
            continue
        folder = folders.get(prefix)
        if folder is None:
            summary.skipped_no_images += 1
            continue
        try:
            files = pan_adapter.list_dir(pan_cookie, folder.path)
        except Exception:
            summary.skipped_no_images += 1
            continue
        if not any((not f.is_dir) and _is_image_name(f.name) for f in files):
            summary.skipped_no_images += 1
            continue
        ready_items.append((item, prefix, title))

    if not ready_items:
        session.flush()
        return summary

    post_gap = timedelta(minutes=max(1, int(config.post_interval_minutes or 10)))
    tail_scheduled = session.scalar(
        select(WeiboAutoPublishDispatch.scheduled_at)
        .where(
            WeiboAutoPublishDispatch.user_id == user_id,
            WeiboAutoPublishDispatch.status == "pending",
        )
        .order_by(WeiboAutoPublishDispatch.scheduled_at.desc())
        .limit(1)
    )
    if tail_scheduled is not None:
        first_slot = max(moment, _aware(tail_scheduled) + post_gap)
    else:
        first_slot = moment

    for index, (item, prefix, title) in enumerate(ready_items):
        dedup_key = build_dedup_key(day_key, item)
        scheduled_at = first_slot + post_gap * index
        session.add(
            WeiboAutoPublishDispatch(
                user_id=user_id,
                library_item_id=item.id,
                prefix=prefix,
                publish_date=day_key,
                dedup_key=dedup_key,
                title_snapshot=title[:512],
                status="pending",
                scheduled_at=scheduled_at,
                created_at=moment,
                updated_at=moment,
            )
        )
        active_keys.add((item.id, dedup_key))
        summary.enqueued += 1

    session.flush()
    return summary


def enqueue_auto_publish_scans(session: Session, client, now: datetime) -> int:
    moment = _aware(now)
    configs = list(
        session.scalars(
            select(WeiboAutoPublishConfig).where(
                WeiboAutoPublishConfig.enabled.is_(True)
            )
        ).all()
    )
    total = 0
    for config in configs:
        try:
            res = scan_user_auto_publish(session, client, config.user_id, moment)
            total += res.enqueued
            if res.error:
                logger.warning(
                    "auto publish scan skipped user_id=%s reason=%s",
                    config.user_id,
                    res.error,
                )
        except Exception:  # noqa: BLE001
            logger.exception("auto publish scan error user_id=%s", config.user_id)
    return total
```

(We'll add `dispatch_due_auto_publish`, `reclaim_stale_auto_publish`, `cancel_dispatch`, `list_dispatches` in Task 3.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_weibo_auto_publish.py -v`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/weibo_auto_publish.py backend/tests/test_weibo_auto_publish.py
git commit -m "feat: add auto-publish discovery and 10-min staggering service"
```

---

### Task 3: 到点派发、`worker.py` 集成与故障恢复

**Files:**
- Modify: `backend/app/services/weibo_auto_publish.py`
- Modify: `backend/app/services/transfers.py:182-217`
- Modify: `backend/app/worker.py:1-50`
- Test: `backend/tests/test_weibo_auto_publish.py`

- [ ] **Step 1: Write the failing tests**

Append tests to `backend/tests/test_weibo_auto_publish.py` covering:
- `dispatch_due_auto_publish` creates `weibo_post` `Job` using `create_manju_post_job`, sets `dispatch.status == "sent"` & `dispatch.job_id`, and `run_once` executes the `Job` to publish to every configured Weibo account + optional Tieba + auto-comment
- `account_mode == "all"` automatically includes newly bound valid accounts
- Failed dispatch (e.g. AI error) marks that single dispatch `failed` without blocking subsequent dispatches scheduled 10m later
- Disabling `enabled` cancels `pending` dispatches
- `reclaim_stale_auto_publish` recovers `running` dispatches older than 15 minutes

```python
from app.models import Job, JobItem
from app.services.weibo_auto_publish import (
    cancel_dispatch,
    dispatch_due_auto_publish,
    list_dispatches,
    reclaim_stale_auto_publish,
)
from app.worker import run_once
from tests.test_weibo_manju import _enable_doubao, add_tieba_account


def test_worker_dispatches_due_item_and_isolates_failures(client, monkeypatch):
    user_id = register(client, email="auto-dispatch@example.com")
    _enable_doubao(monkeypatch)
    nine_am = _shanghai_utc(2026, 12, 30, 9, 0)
    ten_past_nine = nine_am + timedelta(minutes=10)

    tree = {
        "/漫剧图": [
            DirEntry(name="001", path="/漫剧图/001", is_dir=True),
            DirEntry(name="002", path="/漫剧图/002", is_dir=True),
        ],
        "/漫剧图/001": [DirEntry(name="a.jpg", path="/漫剧图/001/a.jpg", is_dir=False)],
        "/漫剧图/002": [DirEntry(name="b.jpg", path="/漫剧图/002/b.jpg", is_dir=False)],
    }
    _install_pan(
        monkeypatch,
        tree,
        {"/漫剧图/001/a.jpg": b"img1", "/漫剧图/002/b.jpg": b"img2"},
    )

    calls = {"count": 0}

    def fake_doubao(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("豆包临时超时")
        return json.dumps(
            {
                "weibo": ["微博文案A", "微博文案B"],
                "tieba": {"title": "贴吧标题", "body": "贴吧正文"},
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr("app.adapters.doubao.chat", fake_doubao)
    posted_weibo: list[str] = []
    monkeypatch.setattr(
        "app.services.weibo.publish_status",
        lambda c, cookie, text, images: (
            posted_weibo.append(text),
            {"idstr": f"wb-{len(posted_weibo)}", "text": text},
        )[1],
    )
    comments: list[str] = []
    monkeypatch.setattr(
        "app.services.weibo.create_comment",
        lambda c, cookie, status_id, text: (comments.append(text), {"idstr": "c1"})[1],
    )

    with client.app.state.session_factory() as session:
        add_weibo_account(session, user_id, "wb-a", "微甲")
        add_weibo_account(session, user_id, "wb-b", "微乙")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)
        session.add_all(
            [
                LibraryItem(
                    user_id=user_id,
                    prefix="001",
                    name="剧一#10",
                    finished=False,
                    latest_episode=10,
                    previous_episode=9,
                    baidu_url="https://pan.baidu.com/s/1",
                    created_at=nine_am - timedelta(days=1),
                    updated_at=nine_am,
                ),
                LibraryItem(
                    user_id=user_id,
                    prefix="002",
                    name="剧二#20",
                    finished=False,
                    latest_episode=20,
                    previous_episode=19,
                    baidu_url="https://pan.baidu.com/s/2",
                    created_at=nine_am - timedelta(days=1),
                    updated_at=nine_am,
                ),
            ]
        )
        update_config(
            session,
            user_id,
            enabled=True,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=nine_am,
        )
        session.commit()

    # 9:00：扫描出 2 条，第 1 条（001）立刻派发失败（豆包抛错），第 2 条（002）仍为 pending 等 9:10
    monkeypatch.setattr("app.worker.now_utc", lambda: nine_am)
    run_once(client.app.state.session_factory, None)

    with client.app.state.session_factory() as session:
        rows = list_dispatches(session, user_id)
        by_prefix = {row.prefix: row for row in rows}
        assert by_prefix["001"].status == "failed"
        assert "豆包临时超时" in (by_prefix["001"].error or "")
        assert by_prefix["002"].status == "pending"

    # 9:10：第 2 条（002）到期派发成功，并由 worker 立即执行发送微博+评论
    monkeypatch.setattr("app.worker.now_utc", lambda: ten_past_nine)
    worked = run_once(client.app.state.session_factory, None)
    assert worked is True

    with client.app.state.session_factory() as session:
        rows = list_dispatches(session, user_id)
        by_prefix = {row.prefix: row for row in rows}
        assert by_prefix["002"].status == "sent"
        assert by_prefix["002"].job_id is not None
        job = session.get(Job, by_prefix["002"].job_id)
        assert job is not None
        assert job.status == "succeeded"
    assert posted_weibo == ["微博文案A", "微博文案B"]
    assert len(comments) == 2


def test_disable_cancels_pending_and_reclaim_stale_running(client):
    user_id = register(client, email="auto-cancel@example.com")
    nine_am = _shanghai_utc(2026, 12, 30, 9, 0)
    with client.app.state.session_factory() as session:
        add_weibo_account(session, user_id, "wb1", "微1")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)
        update_config(
            session,
            user_id,
            enabled=True,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=nine_am,
        )
        d1 = WeiboAutoPublishDispatch(
            user_id=user_id,
            library_item_id=None,
            prefix="001",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:1:0",
            title_snapshot="剧1更新至1集",
            status="pending",
            scheduled_at=nine_am + timedelta(minutes=10),
            created_at=nine_am,
            updated_at=nine_am,
        )
        d2 = WeiboAutoPublishDispatch(
            user_id=user_id,
            library_item_id=None,
            prefix="002",
            publish_date="2026-12-30",
            dedup_key="2026-12-30:2:0",
            title_snapshot="剧2更新至2集",
            status="running",
            scheduled_at=nine_am,
            created_at=nine_am,
            updated_at=nine_am,
        )
        session.add_all([d1, d2])
        session.commit()

        update_config(
            session,
            user_id,
            enabled=False,
            account_mode="all",
            weibo_account_ids=[],
            auto_comment=True,
            auto_tieba=False,
            now=nine_am + timedelta(minutes=5),
        )
        reclaim_stale_auto_publish(session, nine_am + timedelta(minutes=20))
        session.commit()

        session.refresh(d1)
        session.refresh(d2)
        assert d1.status == "cancelled"
        assert d2.status == "failed"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/test_weibo_auto_publish.py::test_worker_dispatches_due_item_and_isolates_failures -v`
Expected: FAIL with `ImportError`

- [ ] **Step 3: Implement dispatch, cancel, list, reclaim_stale, and wire into `worker.py`**

Add to `backend/app/services/weibo_auto_publish.py`:

```python
def list_dispatches(
    session: Session, user_id: int, limit: int = 50
) -> list[WeiboAutoPublishDispatch]:
    return list(
        session.scalars(
            select(WeiboAutoPublishDispatch)
            .where(WeiboAutoPublishDispatch.user_id == user_id)
            .order_by(
                WeiboAutoPublishDispatch.scheduled_at.desc(),
                WeiboAutoPublishDispatch.id.desc(),
            )
            .limit(limit)
        ).all()
    )


def cancel_dispatch(
    session: Session, user_id: int, dispatch_id: int, now: datetime
) -> WeiboAutoPublishDispatch:
    moment = _aware(now)
    row = session.get(WeiboAutoPublishDispatch, dispatch_id)
    if row is None or row.user_id != user_id:
        raise WeiboServiceError("调度记录不存在")
    if row.status != "pending":
        raise WeiboServiceError("仅待发送状态的记录可取消")
    row.status = "cancelled"
    row.error = "用户手动取消"
    row.updated_at = moment
    session.flush()
    return row


def reclaim_stale_auto_publish(session: Session, now: datetime) -> None:
    moment = _aware(now)
    cutoff = moment - timedelta(minutes=15)
    rows = list(
        session.scalars(
            select(WeiboAutoPublishDispatch).where(
                WeiboAutoPublishDispatch.status == "running"
            )
        ).all()
    )
    for row in rows:
        if _aware(row.updated_at) < cutoff:
            row.status = "failed"
            row.error = "worker 异常中断"
            row.updated_at = moment


def dispatch_due_auto_publish(session: Session, client, now: datetime) -> bool:
    moment = _aware(now)
    row = session.scalar(
        select(WeiboAutoPublishDispatch)
        .where(
            WeiboAutoPublishDispatch.status == "pending",
            WeiboAutoPublishDispatch.scheduled_at <= moment,
        )
        .order_by(
            WeiboAutoPublishDispatch.scheduled_at,
            WeiboAutoPublishDispatch.id,
        )
        .limit(1)
    )
    if row is None:
        return False

    row.status = "running"
    row.updated_at = moment
    session.commit()

    dispatch_id = row.id
    user_id = row.user_id
    try:
        config = session.scalar(
            select(WeiboAutoPublishConfig).where(
                WeiboAutoPublishConfig.user_id == user_id
            )
        )
        user = session.get(User, user_id)
        if (
            config is None
            or not config.enabled
            or user is None
            or not can_use_paid_features(user, moment)
        ):
            row.status = "cancelled"
            row.error = "自动发布已关闭或权限不可用"
            row.updated_at = datetime.now(timezone.utc)
            session.commit()
            return False

        selected_ids = parse_account_ids(config.weibo_account_ids_json)
        valid_weibo = resolve_target_weibo_accounts(
            session, user_id, config.account_mode, selected_ids
        )
        weibo_ids = [acc.id for acc in valid_weibo]
        if not weibo_ids and not config.auto_tieba:
            row.status = "failed"
            row.error = "无可用微博账号"
            row.updated_at = datetime.now(timezone.utc)
            session.commit()
            return False

        job = create_manju_post_job(
            session,
            client,
            user_id,
            title=row.title_snapshot,
            code=row.prefix,
            account_ids=weibo_ids,
            weibo_texts=None,
            now=moment,
            auto_comment=bool(config.auto_comment),
            auto_tieba=bool(config.auto_tieba),
            tieba_forum=config.tieba_forum or None,
            tieba_account_id=config.tieba_account_id,
        )
        row.job_id = job.id
        row.status = "sent"
        row.error = None
        row.updated_at = datetime.now(timezone.utc)
        session.commit()
        return True
    except Exception as error:  # noqa: BLE001
        session.rollback()
        failed_row = session.get(WeiboAutoPublishDispatch, dispatch_id)
        if failed_row is not None:
            failed_row.status = "failed"
            failed_row.error = (str(error).strip() or "自动派发失败")[:500]
            failed_row.updated_at = datetime.now(timezone.utc)
            session.commit()
        logger.exception("auto publish dispatch failed dispatch_id=%s", dispatch_id)
        return False
```

Modify `backend/app/worker.py`:
Import `dispatch_due_auto_publish`, `enqueue_auto_publish_scans`, `reclaim_stale_auto_publish` from `app.services.weibo_auto_publish`, and in `run_once`:
```python
    with session_factory() as session:
        reclaim_stale(session, now)
        reclaim_stale_auto_publish(session, now)
        enqueue_daily_syncs(session, now)
        enqueue_tieba_daily(session, now)
        enqueue_auto_publish_scans(session, client, now)
        session.commit()
        dispatch_due_auto_publish(session, client, now)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_weibo_auto_publish.py -v`
Expected: All tests in `test_weibo_auto_publish.py` PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/weibo_auto_publish.py backend/app/worker.py backend/tests/test_weibo_auto_publish.py
git commit -m "feat: integrate auto-publish scan and dispatch into worker"
```

---

### Task 4: Pydantic Schemas 与 FastAPI 路由

**Files:**
- Create: `backend/app/schemas/weibo_auto_publish.py`
- Modify: `backend/app/api/routes/weibo.py`
- Test: `backend/tests/test_weibo_auto_publish.py`

- [ ] **Step 1: Write the failing API tests**

Append API tests to `backend/tests/test_weibo_auto_publish.py` covering:
- Non-paid user gets 403
- `GET /api/weibo/manju/auto-publish` returns default disabled config + empty dispatches
- `PUT /api/weibo/manju/auto-publish` validates & persists config (enabled, account_mode, weibo_account_ids, auto_comment, auto_tieba, tieba_account_id, tieba_forum)
- `POST /api/weibo/manju/auto-publish/scan` triggers scan and returns summary + dispatches
- `POST /api/weibo/manju/auto-publish/dispatches/{id}/cancel` cancels pending dispatch

```python
def test_auto_publish_api_lifecycle(client, monkeypatch):
    free_id = register(client, email="free-auto@example.com", plan="free")
    res_free = client.get("/api/weibo/manju/auto-publish")
    assert res_free.status_code == 403

    user_id = register(client, email="paid-auto@example.com", plan="paid")
    tree = {
        "/漫剧图": [DirEntry(name="008", path="/漫剧图/008", is_dir=True)],
        "/漫剧图/008": [DirEntry(name="a.jpg", path="/漫剧图/008/a.jpg", is_dir=False)],
    }
    _install_pan(monkeypatch, tree)

    initial = client.get("/api/weibo/manju/auto-publish")
    assert initial.status_code == 200
    assert initial.json()["config"]["enabled"] is False
    assert initial.json()["dispatches"] == []

    # 校验：无账号无贴吧无法开启
    bad_put = client.put(
        "/api/weibo/manju/auto-publish",
        json={
            "enabled": True,
            "account_mode": "all",
            "weibo_account_ids": [],
            "auto_comment": True,
            "auto_tieba": False,
        },
    )
    assert bad_put.status_code == 422

    with client.app.state.session_factory() as session:
        wb_id = add_weibo_account(session, user_id, "wb-api", "接口微")
        pan_id = add_pan_account(session, user_id)
        seed_image_source(session, user_id, pan_id)
        now_utc_val = datetime.now(timezone.utc)
        session.add(
            LibraryItem(
                user_id=user_id,
                prefix="008",
                name="测试新剧#18",
                finished=False,
                latest_episode=18,
                previous_episode=None,
                created_at=now_utc_val,
                updated_at=now_utc_val,
            )
        )
        session.commit()

    saved = client.put(
        "/api/weibo/manju/auto-publish",
        json={
            "enabled": True,
            "account_mode": "selected",
            "weibo_account_ids": [wb_id],
            "auto_comment": True,
            "auto_tieba": False,
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["config"]["enabled"] is True
    assert saved.json()["config"]["weibo_account_ids"] == [wb_id]

    scanned = client.post("/api/weibo/manju/auto-publish/scan")
    assert scanned.status_code == 200, scanned.text
    assert scanned.json()["enqueued"] == 1
    assert len(scanned.json()["dispatches"]) == 1
    dispatch_id = scanned.json()["dispatches"][0]["id"]

    cancelled = client.post(
        f"/api/weibo/manju/auto-publish/dispatches/{dispatch_id}/cancel"
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd backend && uv run pytest tests/test_weibo_auto_publish.py::test_auto_publish_api_lifecycle -v`
Expected: FAIL with `404 Not Found`

- [ ] **Step 3: Create schemas and add routes**

Create `backend/app/schemas/weibo_auto_publish.py`:

```python
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class WeiboAutoPublishConfigIn(BaseModel):
    enabled: bool = False
    account_mode: Literal["all", "selected"] = "all"
    weibo_account_ids: list[int] = Field(default_factory=list)
    auto_comment: bool = True
    auto_tieba: bool = False
    tieba_account_id: int | None = None
    tieba_forum: str = ""


class WeiboAutoPublishConfigOut(BaseModel):
    enabled: bool
    account_mode: Literal["all", "selected"]
    weibo_account_ids: list[int]
    auto_comment: bool
    auto_tieba: bool
    tieba_account_id: int | None = None
    tieba_forum: str = ""
    scan_interval_minutes: int
    post_interval_minutes: int
    last_scanned_at: datetime | None = None


class WeiboAutoPublishDispatchOut(BaseModel):
    id: int
    library_item_id: int | None = None
    prefix: str
    publish_date: str
    dedup_key: str
    title_snapshot: str
    status: str
    scheduled_at: datetime
    job_id: int | None = None
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class WeiboAutoPublishStateOut(BaseModel):
    config: WeiboAutoPublishConfigOut
    dispatches: list[WeiboAutoPublishDispatchOut]


class WeiboAutoPublishScanOut(BaseModel):
    scanned_today: int
    enqueued: int
    skipped_dedup: int
    skipped_no_images: int
    skipped_invalid: int
    error: str | None = None
    config: WeiboAutoPublishConfigOut
    dispatches: list[WeiboAutoPublishDispatchOut]
```

Modify `backend/app/api/routes/weibo.py`:
Add helper serializers `_auto_config_out(row)` and `_auto_dispatch_out(row)`, and register:
- `GET /api/weibo/manju/auto-publish`
- `PUT /api/weibo/manju/auto-publish`
- `POST /api/weibo/manju/auto-publish/scan`
- `POST /api/weibo/manju/auto-publish/dispatches/{dispatch_id}/cancel`

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd backend && uv run pytest tests/test_weibo_auto_publish.py -v`
Expected: All tests in `test_weibo_auto_publish.py` PASS

- [ ] **Step 5: Commit**

```bash
git add backend/app/schemas/weibo_auto_publish.py backend/app/api/routes/weibo.py backend/tests/test_weibo_auto_publish.py
git commit -m "feat: add weibo auto-publish API endpoints"
```

---

### Task 5: 前端 API 封装与「定时自动发布」界面

**Files:**
- Modify: `frontend/src/api.ts`
- Create: `frontend/src/components/WeiboAutoPublishPanel.tsx`
- Modify: `frontend/src/pages/WeiboPage.tsx`

- [ ] **Step 1: Add TypeScript types & API methods to `frontend/src/api.ts`**

Add `WeiboAutoPublishConfig`, `WeiboAutoPublishDispatch`, `WeiboAutoPublishState`, `WeiboAutoPublishScanResult` types and `weiboAutoPublishState`, `saveWeiboAutoPublish`, `scanWeiboAutoPublish`, `cancelWeiboAutoPublishDispatch` methods in `api`.

- [ ] **Step 2: Create `frontend/src/components/WeiboAutoPublishPanel.tsx`**

Implement a clean, self-contained panel receiving `weiboAccounts`, `tiebaAccounts`, `onError`, `onNotice`:
- Loads initial config & dispatch queue via `api.weiboAutoPublishState()`.
- When `autoTieba` is checked and `tiebaAccountId` is chosen, fetches forums via `api.tiebaAccountForums(tiebaAccountId)` (matching existing pattern in `WeiboPage.tsx`).
- Renders:
  1. 配置卡片：总开关、规则说明（每小时扫描今日更新、多个资源间隔 10 分钟、缺图跳过下小时重试、同日同集数不重发）、微博发布范围（「全部有效账号」/「指定微博账号」多选）、自动评论开关、同步发贴吧开关与贴吧账号/贴吧选择、「保存配置」与「立即检查一次」按钮。
  2. 调度队列与记录列表：展示编号、标题、预计发送时间（`scheduled_at` 上海时区格式化）、状态徽标（待发送 / 派发中 / 已派发 / 失败 / 已取消）、失败/取消原因、待发条目「取消」按钮、已生成 `job_id` 条目「查看任务」链接（`<Link to={/jobs/${row.job_id}}>`），以及刷新按钮。

- [ ] **Step 3: Integrate into `frontend/src/pages/WeiboPage.tsx`**

- Update `type PublishMode = "auto" | "manual" | "schedule";`
- Expand the mode tab bar from `grid-cols-2` to `grid-cols-3` and add the 3rd Tab:「定时自动发布」（副标题：`每小时扫描今日更新 · 多资源间隔 10 分钟`）。
- When `publishMode === "schedule"`, render `<WeiboAutoPublishPanel ... />` in place of the transient step-1 & step-2 manual/AI cards so the user clearly sees and edits persistent auto-publish configuration and queue without mixing it with one-off selections.

- [ ] **Step 4: Build frontend to verify TypeScript and Vite bundling**

Run: `cd frontend && npm run build`
Expected: Exit code 0, zero TypeScript or Vite build errors.

- [ ] **Step 5: Run full new backend test suite + commit**

Run: `cd backend && uv run pytest tests/test_weibo_auto_publish.py tests/test_weibo.py -v`
Expected: PASS

```bash
git add frontend/src/api.ts frontend/src/components/WeiboAutoPublishPanel.tsx frontend/src/pages/WeiboPage.tsx
git commit -m "feat: add scheduled auto-publish tab and queue UI on weibo page"
```
