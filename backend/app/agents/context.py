"""请求级上下文：DB 会话、微信配置、会话对象。

LangGraph 1.x 的节点签名不再注入 config，这里用 ContextVar 传递，
既避免版本差异，也保证每次请求互相隔离。
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any

_CTX: ContextVar[dict[str, Any] | None] = ContextVar("agent_ctx", default=None)


def set_context(payload: dict[str, Any]) -> Token:
    return _CTX.set(payload)


def reset_context(token: Token) -> None:
    _CTX.reset(token)


def get_context() -> dict[str, Any]:
    value = _CTX.get()
    if not value:
        raise RuntimeError("Agent 上下文未初始化")
    return value
