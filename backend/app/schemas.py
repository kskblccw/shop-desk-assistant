"""API 请求 / 响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class HeartbeatIn(BaseModel):
    pid: int | None = None
    wechat_ok: bool = False
    last_scan_at: str = ""
    sends_today: int = 0
    last_error: str = ""


class ReplyIn(BaseModel):
    contact: str = Field(min_length=1)
    text: str = ""
    images: list[str] = Field(default_factory=list)
    trigger: str = "ai"


class ReplyOut(BaseModel):
    action: str
    reply: str = ""
    reason: str = ""
    confidence: float = 0.0


class TextDocIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1)


class DocumentUpdateIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1)


class SearchIn(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=4, ge=1, le=20)


class ToggleIn(BaseModel):
    enabled: bool


class AutoReplyIn(BaseModel):
    auto_reply: bool


class MemoryUpdateIn(BaseModel):
    summary: str = ""


class ResolveIn(BaseModel):
    resume: bool = True


class VerifyCodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)


class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    wechat_id: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=200)


class WechatConfigIn(BaseModel):
    config: dict
