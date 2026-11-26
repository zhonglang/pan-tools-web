from datetime import datetime

from pydantic import BaseModel, ConfigDict


class WeiboAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    weibo_uid: str
    screen_name: str
    avatar_url: str | None
    status: str
    expires_at: datetime
    created_at: datetime
    updated_at: datetime


class WeiboOAuthStartOut(BaseModel):
    authorize_url: str


class OkOut(BaseModel):
    ok: bool = True
