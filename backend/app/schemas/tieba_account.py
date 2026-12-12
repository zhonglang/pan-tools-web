from pydantic import BaseModel, Field


class TiebaAccountOut(BaseModel):
    id: int
    tieba_uid: str
    screen_name: str
    avatar_url: str | None = None
    status: str

    model_config = {"from_attributes": True}


class TiebaAccountBindIn(BaseModel):
    cookie: str = Field(min_length=10)
    account_id: int | None = None


class TiebaLoginStartIn(BaseModel):
    account_id: int | None = None


class TiebaLoginOut(BaseModel):
    id: str
    status: str
    nickname: str | None = None


class TiebaLikedForumOut(BaseModel):
    name: str
    fid: str = ""


class TiebaLikedForumsOut(BaseModel):
    forums: list[TiebaLikedForumOut]
