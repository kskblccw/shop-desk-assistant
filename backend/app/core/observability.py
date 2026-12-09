"""LangSmith 追踪：可选接入，未配置时完全静默。

实现方式是把配置投影成 LangChain 约定的环境变量，LangGraph 在 ainvoke 时
会自动上报每个节点的输入输出、耗时和模型调用，不需要改图结构。

注意：开启后完整的对话内容（含客户消息、知识库片段、模型回复）会上传到
LangSmith 云端，属于第三方数据出境，默认关闭。
"""

from __future__ import annotations

import os

from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger("observability")

_TRUTHY = ("1", "true", "yes", "on")
_ENV_KEYS = (
    "LANGCHAIN_TRACING_V2",
    "LANGSMITH_TRACING",
    "LANGCHAIN_API_KEY",
    "LANGCHAIN_ENDPOINT",
    "LANGCHAIN_PROJECT",
)


def tracing_enabled() -> bool:
    value = os.environ.get("LANGCHAIN_TRACING_V2") or os.environ.get("LANGSMITH_TRACING") or ""
    return value.strip().lower() in _TRUTHY


def apply_langsmith_env(settings: Settings) -> bool:
    """写入追踪所需环境变量；返回最终是否启用。"""
    if not settings.langsmith_enabled:
        return tracing_enabled()

    if not settings.langsmith_api_key.strip():
        log.warning("langsmith_enabled_but_missing_key")
        return False

    os.environ["LANGCHAIN_TRACING_V2"] = "true"
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGCHAIN_API_KEY"] = settings.langsmith_api_key.strip()
    os.environ["LANGCHAIN_PROJECT"] = settings.langsmith_project.strip() or "shop-desk-assistant"
    if settings.langsmith_endpoint.strip():
        os.environ["LANGCHAIN_ENDPOINT"] = settings.langsmith_endpoint.strip()

    log.info(
        "langsmith_enabled project=%s endpoint=%s",
        os.environ["LANGCHAIN_PROJECT"],
        os.environ.get("LANGCHAIN_ENDPOINT", ""),
    )
    return True


def clear_langsmith_env() -> None:
    """测试用：清掉本模块写入的变量。"""
    for key in _ENV_KEYS:
        os.environ.pop(key, None)
