from pydantic import BaseModel, Field


class WeiboManjuPromptOut(BaseModel):
    prompt: str


class WeiboManjuPromptIn(BaseModel):
    prompt: str = Field(min_length=1)


class WeiboManjuGenerateIn(BaseModel):
    title: str = Field(min_length=1)
    account_count: int = Field(ge=1, le=50)


class WeiboManjuTiebaOut(BaseModel):
    title: str
    body: str


class WeiboManjuGenerateOut(BaseModel):
    weibo_texts: list[str]
    tieba: WeiboManjuTiebaOut


class WeiboManjuPostIn(BaseModel):
    title: str = Field(min_length=1)
    code: str | None = None
    account_ids: list[int] = Field(min_length=1)
    weibo_texts: list[str] | None = None
    tieba: WeiboManjuTiebaOut | None = None
