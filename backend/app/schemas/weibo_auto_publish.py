from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field


class WeiboAutoPublishConfigIn(BaseModel):
    enabled: bool = False
    account_mode: Literal["all", "selected"] = "all"
    weibo_account_ids: list[Annotated[int, Field(strict=True, ge=1)]] = Field(
        default_factory=list, max_length=100
    )
    auto_comment: bool = True
    auto_tieba: bool = False
    tieba_account_id: Annotated[int, Field(strict=True, ge=1)] | None = None
    tieba_forum: str = Field(default="", max_length=256)
    scan_interval_minutes: Annotated[int, Field(strict=True, ge=5, le=1440)] = 30
    blacklist_prefixes: list[Annotated[str, Field(min_length=1, max_length=16)]] = Field(
        default_factory=list, max_length=500
    )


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
    blacklist_prefixes: list[str] = Field(default_factory=list)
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
    skipped_blacklisted: int = 0
    error: str | None = None
    config: WeiboAutoPublishConfigOut
    dispatches: list[WeiboAutoPublishDispatchOut]
