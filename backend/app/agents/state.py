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
    # 本次检索命中的片段明细（供预演展示）
    knowledge_hits: list[dict]
    # 模型侧故障（调用失败、输出无法解析）：静默、不拉黑、不登记回执
    system_failure: bool
    need_knowledge: bool
    retrieval_done: bool
    # 模型申请检索时给出的查询描述，检索节点优先用它
    search_query: str
    search_queries: list[str]
    decision: str
    reply: str
    reason: str
    confidence: float
    # 质检节点：候选回复是否通过、第几次评估、不通过时的修正反馈
    eval_passed: bool
    eval_attempt: int
    eval_score: float
    eval_feedback: str
