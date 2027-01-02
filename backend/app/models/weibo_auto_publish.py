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
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class WeiboAutoPublishConfig(Base):
    __tablename__ = "weibo_auto_publish_configs"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_weibo_auto_publish_configs_user"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    account_mode: Mapped[str] = mapped_column(String(16), default="all")
    weibo_account_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    auto_comment: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_tieba: Mapped[bool] = mapped_column(Boolean, default=False)
    tieba_account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tieba_forum: Mapped[str] = mapped_column(String(256), default="")
    scan_interval_minutes: Mapped[int] = mapped_column(Integer, default=30)
    post_interval_minutes: Mapped[int] = mapped_column(Integer, default=10)
    blacklist_prefixes_json: Mapped[str] = mapped_column(Text, default="[]")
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
        Index(
            "uq_weibo_auto_publish_dispatches_active",
            "user_id",
            "library_item_id",
            "dedup_key",
            unique=True,
            sqlite_where=text(
                "library_item_id IS NOT NULL AND status IN ('pending', 'running', 'sent')"
            ),
            postgresql_where=text(
                "library_item_id IS NOT NULL AND status IN ('pending', 'running', 'sent')"
            ),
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
