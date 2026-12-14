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
    account_ids: list[int] = Field(default_factory=list)
    weibo_texts: list[str] | None = None
    tieba: WeiboManjuTiebaOut | None = None
    auto_comment: bool = True
    auto_tieba: bool = False
    tieba_forum: str | None = None
    tieba_account_id: int | None = None


class WeiboManjuImageSourceIn(BaseModel):
    account_id: int
    directory: str = Field(min_length=1, max_length=1024)
    label: str = Field(default="", max_length=512)


class WeiboManjuImageSourceOut(BaseModel):
    id: int
    account_id: int
    directory: str
    label: str
    provider: str = ""
    nickname: str = ""


class WeiboManjuCodeItemOut(BaseModel):
    code: str
    name: str = ""


class WeiboManjuCodesOut(BaseModel):
    configured: bool
    codes: list[WeiboManjuCodeItemOut]
