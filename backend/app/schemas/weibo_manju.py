from pydantic import BaseModel, Field


class WeiboManjuPromptOut(BaseModel):
    prompt: str


class WeiboManjuPromptIn(BaseModel):
    prompt: str = Field(min_length=1)
