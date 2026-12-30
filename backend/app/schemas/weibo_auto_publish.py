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
