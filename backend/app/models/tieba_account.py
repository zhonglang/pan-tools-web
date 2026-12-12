from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TiebaAccount(Base):
    __tablename__ = "tieba_accounts"
    __table_args__ = (
        UniqueConstraint("user_id", "tieba_uid", name="uq_tieba_accounts_user_uid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    tieba_uid: Mapped[str] = mapped_column(String(64))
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
