from pydantic import BaseModel, Field


class TiebaAuthorIn(BaseModel):
    query: str = Field(min_length=1)


class TiebaAuthorPinIn(BaseModel):
    pinned: bool


class TiebaAuthorOut(BaseModel):
    id: int
    tieba_uid: str
    name: str
    home_url: str
    avatar_url: str | None
    pinned: bool = False
    post_count: int = 0
    last_synced_at: str | None


class TiebaPostOut(BaseModel):
    id: int
    tid: str
    title: str
    url: str
    forum_name: str = ""
    reply_count: int = 0
    published_at: str | None = None
    view_count: int
    yesterday_view_count: int | None
    delta: int | None
