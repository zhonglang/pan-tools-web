from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class WeiboManjuRun(Base):
    __tablename__ = "weibo_manju_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(512), default="")
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tieba_title: Mapped[str] = mapped_column(String(512), default="")
    tieba_body: Mapped[str] = mapped_column(Text, default="")
    weibo_texts_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
