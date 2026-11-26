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
