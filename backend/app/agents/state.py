"""Agent 状态定义。"""

from __future__ import annotations

from typing import TypedDict


class AgentState(TypedDict, total=False):
    contact: str
    text: str
    images: list[str]
    # 门禁层命中（重复回执 / 黑名单 / 主动找本人）：直接结束，不进入模型决策
    skip: bool
    duplicate: bool
    knowledge: str
    need_knowledge: bool
    retrieval_done: bool
    # 模型申请检索时给出的查询描述，检索节点优先用它
    search_query: str
    decision: str
    reply: str
    reason: str
    confidence: float
