"""回复决策图：门禁 → 决策 →（按需检索一次）→ 决策 → (无需回复 | 转本人 | 直接回复)。

门禁层先做回执去重与黑白名单拦截：重复上报的消息直接结束，不进模型；
决策层再判断这条消息要不要回、要不要查知识库；检索完回到决策层作答（最多检索一次）。
"""

from __future__ import annotations

import asyncio
import time

from langgraph.graph import END, START, StateGraph

from app.agents import evaluator
from app.agents.context import get_context
from app.agents.guard import guard_node
from app.agents.policy import apply_reply_policy, clean_reply
from app.agents.prompts import NEW_MESSAGE_MARK, build_system_prompt
from app.agents.state import AgentState
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.timefmt import SHORT_FMT, local_time
from app.rag import retriever
from app.services import escalation as escalation_service
from app.services import llm, wechat_config

log = get_logger("agent_graph")

REFUSAL_HINTS = ("不知道", "不清楚", "无法回答", "不确定", "抱歉", "稍后回复", "问一下", "确认一下")
# 检索时查询向量的总时间预算（含重试）：向量服务变慢时不能拖垮整条回复链
EMBED_BUDGET_SECONDS = 8.0
# 模型偶发返回空白内容（reasoning 模型常见），重试一次；不强迫它必须回复
_RETRY_NOTE = "上一次没有输出可用内容。这次请输出完整 JSON；如果确实不需要回复，就按 silent 返回。"
_GRAPH = None


def _as_bool(value, default: bool) -> bool:
    """模型偶尔把布尔值写成字符串，这里统一解析，避免 "false" 被当成 True。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "none", "否", "不", "")
    return bool(value)


def _remaining_budget(ctx: dict) -> float:
    """整条链剩余预算（秒）。

    生成、检索、质检、重写共用一份预算：超时不再发起新的模型调用，
    保证后端一定在 worker 的 ATTENDANT_TIMEOUT 之前把结果返回。
    """
    total = float(get_settings().agent_budget_seconds)
    started = float(ctx.get("started_at") or 0.0)
    if not started:
        return total
    return total - (time.monotonic() - started)


def _call_timeout(ctx: dict) -> float:
    """单次模型调用的超时：取单次上限与剩余预算的较小值。"""
    return max(5.0, min(get_settings().llm_timeout_seconds, _remaining_budget(ctx)))


def normalize_queries(raw_list, raw_single) -> list[str]:
    """把模型给的检索词收敛成 1~3 条：多意图时每条查一件事。

    兼容三种写法：search_queries 数组、search_queries 字符串、旧的单个 search_query。
    """
    if isinstance(raw_list, str):
        raw_list = [raw_list]
    items: list[str] = []
    if isinstance(raw_list, list):
        for item in raw_list:
            if item is None:
                continue
            text = str(item).strip()[:120]
            if text:
                items.append(text)
    single = str(raw_single or "").strip()[:200]
    if single:
        items.append(single)
    unique: list[str] = []
    for item in items:
        if item not in unique:
            unique.append(item)
    return unique[:3]


async def retrieve_node(state: AgentState) -> dict:
    """知识库检索：由决策层按需触发，检索结果回填后交回决策层。"""
    ctx = get_context()
    cfg = ctx["cfg"]
    kb = wechat_config.knowledge_config(cfg)
    if not kb.get("enabled", True):
        return {"knowledge": "", "retrieval_done": True, "need_knowledge": False}
    limits = wechat_config.knowledge_limits(cfg)
    # 检索用模型给出的「要查什么」：一条消息问了几件事就分别查，避免只召回其中一件
    queries = list(state.get("search_queries") or [])
    if not queries:
        single = (state.get("search_query") or state.get("text") or "").strip()
        queries = [single] if single else []
    if not queries:
        return {"knowledge": "", "retrieval_done": True, "need_knowledge": False}
    try:
        hits = await retriever.search_multi(
            ctx["db"],
            queries,
            account_id=ctx["account_id"],
            top_k=limits["top_k"],
            min_vector_score=limits["min_vector_score"],
            # 预演不写检索日志，避免污染检索统计
            with_log=not ctx.get("dry_run"),
            # 查询向量最多占这么多时间，超时则本次只按关键词召回
            embed_timeout=max(2.0, min(EMBED_BUDGET_SECONDS, _remaining_budget(ctx) - 5.0)),
        )
    except Exception:  # noqa: BLE001 - 检索失败退化为无知识库回答（更保守）
        log.exception("retrieve_failed")
        return {"knowledge": "", "retrieval_done": True, "need_knowledge": False}
    return {
        "knowledge": retriever.format_context(hits, max_chars=limits["max_chars"]),
        "knowledge_hits": [hit.to_dict() for hit in hits],
        "retrieval_done": True,
        "need_knowledge": False,
    }


async def decide_node(state: AgentState) -> dict:
    ctx = get_context()
    cfg = ctx["cfg"]
    contact = state.get("contact") or ""
    settings = get_settings()
    escalation_enabled = bool(cfg.get("escalation_enabled", True))
    knowledge_enabled = bool(wechat_config.knowledge_config(cfg).get("enabled", True))
    retrieval_done = bool(state.get("retrieval_done"))

    def silent_payload(reason: str, confidence: float) -> dict:
        return {
            "need_knowledge": False,
            "decision": "silent",
            "reply": "",
            "reason": reason,
            "confidence": confidence,
        }

    def retrieve_payload(reason: str, confidence: float, queries: list[str]) -> dict:
        return {
            "need_knowledge": True,
            "search_queries": queries,
            "decision": "answer",
            "reply": "",
            "reason": reason,
            "confidence": confidence,
        }

    def escalate_payload(reason: str, confidence: float) -> dict:
        return {
            "need_knowledge": False,
            "decision": "escalate",
            "reply": "",
            "reason": reason,
            "confidence": confidence,
        }

    def answer_or_silent(reply: str, reason: str, confidence: float) -> dict:
        """转本人关闭：有合规回复就发，没有就静默，不硬凑一句敷衍话。"""
        cleaned = clean_reply(reply)
        if cleaned and not cleaned.startswith("{"):
            policy_result = apply_reply_policy(cleaned)
            if policy_result["ok"]:
                return {
                    "need_knowledge": False,
                    "decision": "answer",
                    "reply": policy_result["reply"],
                    "reason": reason,
                    "confidence": confidence,
                }
        log.info(
            "reply_skipped contact=%s reason=%s", contact, reason or "没有可直接发送的回复"
        )
        return silent_payload(reason or "没有可直接发送的回复", confidence)

    system_prompt = build_system_prompt(
        cfg=cfg,
        contact=contact,
        persona=wechat_config.persona_for(cfg, contact),
        knowledge=state.get("knowledge") or "",
        memory=ctx.get("memory") or "",
        episodes=ctx.get("episodes") or "",
        prior_escalation=bool(ctx.get("prior_escalation")),
        escalation_enabled=escalation_enabled,
        retrieval_done=retrieval_done,
        knowledge_enabled=knowledge_enabled,
        eval_feedback=str(state.get("eval_feedback") or ""),
    )
    images = state.get("images") or []

    def build_messages(with_images: bool, retry: bool = False) -> list[dict]:
        items: list[dict] = [{"role": "system", "content": system_prompt}]
        for item in (ctx.get("history") or [])[-max(2, settings.history_window) :]:
            role = "assistant" if item.get("role") == "assistant" else "user"
            content = str(item.get("content") or "")
            if not content:
                continue
            # 只有客户消息带时间前缀：给自己的历史回复也加时间戳，模型会跟着在回复里写时间
            if role == "user":
                stamp = local_time(item.get("at"), SHORT_FMT)
                if stamp:
                    content = f"[{stamp}] {content}"
            items.append({"role": role, "content": content})
        current = f"{NEW_MESSAGE_MARK}\n{state.get('text') or ''}"
        if retry:
            current = f"{current}\n（{_RETRY_NOTE}）"
        items.append(
            {
                "role": "user",
                "content": llm.build_user_content(
                    current,
                    images if with_images else [],
                ),
            }
        )
        return items

    raw = ""
    data = None
    error = None

    def should_retry(payload: dict) -> bool:
        """只有“该回复却拿不出可发送内容”时才重试，检索申请、转本人、静默都是正常结果。"""
        if not _as_bool(payload.get("need_reply"), True):
            return False
        if _as_bool(payload.get("need_knowledge"), False):
            return False
        decision = str(payload.get("decision") or "").strip().lower()
        if decision in ("silent", "escalate"):
            return False
        return not clean_reply(str(payload.get("reply") or ""))

    # 模型偶尔返回空白内容或空回复，先重试一次，避免无谓的静默
    for attempt in (1, 2):
        # 重试要再花一次时间：剩余预算不够就直接用已有结果，别把整条链拖到 worker 超时
        if attempt == 2 and _remaining_budget(ctx) <= 5.0:
            log.info("decide_retry_skipped_budget contact=%s", contact)
            break
        timeout = _call_timeout(ctx)
        try:
            raw = await asyncio.wait_for(
                llm.chat_completion(
                    build_messages(True, attempt == 2),
                    config=cfg,
                    response_format={"type": "json_object"},
                ),
                timeout=timeout,
            )
            error = None
        except (llm.LLMError, TimeoutError) as exc:
            error = (
                exc
                if isinstance(exc, llm.LLMError)
                else llm.LLMError(f"模型调用超时（>{timeout:.0f} 秒）")
            )
            # 带图片的请求失败（比如模型不支持视觉）时，退回纯文本重试一次，避免直接兜底刷屏
            if images and (state.get("text") or "").strip():
                try:
                    raw = await asyncio.wait_for(
                        llm.chat_completion(
                            build_messages(False, attempt == 2),
                            config=cfg,
                            response_format={"type": "json_object"},
                        ),
                        timeout=_call_timeout(ctx),
                    )
                    error = None
                except (llm.LLMError, TimeoutError) as retry_exc:
                    error = (
                        retry_exc
                        if isinstance(retry_exc, llm.LLMError)
                        else llm.LLMError("模型调用超时")
                    )
            if error is not None:
                break
        data = llm.extract_json(raw)
        if data is not None and not should_retry(data):
            break
        if data is None and raw.strip():
            # 模型给了纯文本（不是空白），按原有逻辑尝试直接采用
            break
        log.warning(
            "llm_unusable_output contact=%s attempt=%s raw=%r", contact, attempt, raw[:120]
        )

    if error is not None:
        log.warning("llm_failed: %s", error)
        if images and not (state.get("text") or "").strip():
            # 纯图片/表情包且模型看不了图（非视觉模型）：静默即可，不能因此拉黑客户
            log.info("image_only_unreadable contact=%s", contact)
            return silent_payload("图片/表情包无法识别", 0.0)
        # 模型服务故障（超时、限流、不可用）不是客户答不了：保持沉默，
        # 不拉黑、不通知，也不登记回执，模型恢复后客户再来消息会重新处理
        log.warning("llm_failure_stay_silent contact=%s err=%s", contact, error)
        return {**silent_payload(f"大模型调用失败（{error}）", 0.0), "system_failure": True}

    if data is None:
        cleaned = clean_reply(raw)
        if not escalation_enabled:
            return answer_or_silent(cleaned, "模型未返回结构化结果", 0.65)
        if cleaned and not any(hint in cleaned for hint in REFUSAL_HINTS):
            policy_result = apply_reply_policy(cleaned)
            if policy_result["ok"]:
                return {
                    "need_knowledge": False,
                    "decision": "answer",
                    "reply": policy_result["reply"],
                    "reason": "模型未返回结构化结果，按纯文本采用",
                    "confidence": 0.65,
                }
            return escalate_payload(policy_result["reason"], 0.0)
        # 模型没按格式输出也属于模型侧故障：静默、不拉黑、不登记回执
        log.warning("llm_unparsable_stay_silent contact=%s", contact)
        return {
            **silent_payload("模型输出无法解析为有效回复", 0.0),
            "system_failure": True,
        }

    need_reply = _as_bool(data.get("need_reply"), True)
    need_knowledge = _as_bool(data.get("need_knowledge"), False)
    decision = str(data.get("decision") or "").strip().lower()
    reply = clean_reply(str(data.get("reply") or ""))
    reason = str(data.get("reason") or "").strip()[:400]
    # 模型申请检索时同时给出「要查什么」，检索节点会逐条查再融合
    queries = normalize_queries(data.get("search_queries"), data.get("search_query"))
    try:
        confidence = float(data.get("confidence"))
    except (TypeError, ValueError):
        confidence = 0.0

    if not need_reply or decision == "silent":
        return silent_payload(reason or "AI 判断无需回复", confidence)

    # 只有第一轮、且知识库可用时才允许申请检索；检索必须回决策层再判断
    if need_knowledge and not retrieval_done and knowledge_enabled:
        return retrieve_payload(
            reason or "需要检索知识库",
            confidence,
            queries or [str(state.get("text") or "").strip()],
        )

    if not escalation_enabled:
        # 转本人关闭：模型判断答不了就静默，不通知、不拉黑，也不硬凑回复
        return answer_or_silent(reply, reason or "AI 判断答不了（转本人已关闭）", confidence)

    if decision != "answer" or not reply:
        return escalate_payload(reason or "AI 判断无法回答", confidence)

    policy_result = apply_reply_policy(reply)
    if not policy_result["ok"]:
        return escalate_payload(policy_result["reason"], confidence)
    return {
        "need_knowledge": False,
        "decision": "answer",
        "reply": policy_result["reply"],
        "reason": reason,
        "confidence": confidence,
    }


def route_after_guard(state: AgentState) -> str:
    return "skip" if state.get("skip") else "decide"


def route_after_decide(state: AgentState) -> str:
    if state.get("need_knowledge") and not state.get("retrieval_done"):
        return "retrieve"
    if state.get("decision") == "escalate":
        return "escalate"
    if state.get("decision") == "answer":
        return "evaluate"
    # silent 直接结束，入口按 decision 落库
    return "end"


async def evaluate_node(state: AgentState) -> dict:
    """独立质检：只判断候选回复能不能发，不合格就带反馈回到决策层重写。

    评估用自己的一套上下文与提示词（见 evaluator），不继承生成侧的完整身份设定。
    第二次仍不合格时不再重试，直接转本人。
    """
    ctx = get_context()
    cfg = ctx["cfg"]
    settings = get_settings()
    contact = state.get("contact") or ""
    attempt = int(state.get("eval_attempt") or 0) + 1
    candidate = clean_reply(str(state.get("reply") or ""))

    if not candidate:
        return {"decision": "escalate", "reason": "候选回复为空", "eval_attempt": attempt}

    # 整条链路要控制在 agent_budget_seconds 内，剩余时间不够就不再质检，直接放行
    timeout: float | None = None
    if ctx.get("started_at"):
        remaining = _remaining_budget(ctx)
        if remaining <= 3.0:
            log.info("evaluate_skipped_budget contact=%s", contact)
            return {"eval_passed": True, "eval_attempt": attempt}
        timeout = min(settings.llm_timeout_seconds, remaining)

    verdict = await evaluator.evaluate_reply(
        cfg=cfg,
        message=state.get("text") or "",
        reply=candidate,
        knowledge=state.get("knowledge") or "",
        previous_feedback=str(state.get("eval_feedback") or ""),
        timeout=timeout,
    )
    log.info(
        "evaluate_result contact=%s attempt=%s passed=%s score=%.2f issues=%s skipped=%s",
        contact,
        attempt,
        verdict["passed"],
        verdict["score"],
        " | ".join(verdict["issues"])[:200],
        verdict.get("skipped", ""),
    )

    if verdict["passed"]:
        return {
            "eval_passed": True,
            "eval_attempt": attempt,
            "eval_score": verdict["score"],
        }

    feedback = verdict["suggestion"] or "；".join(verdict["issues"]) or "回复不符合要求"
    if attempt >= 2:
        return {
            "decision": "escalate",
            "reason": f"回复两次未通过质检：{feedback}"[:240],
            "eval_attempt": attempt,
            "eval_score": verdict["score"],
            "eval_feedback": feedback[:200],
        }
    return {
        "eval_passed": False,
        "eval_attempt": attempt,
        "eval_score": verdict["score"],
        "eval_feedback": feedback[:200],
    }


def route_after_evaluate(state: AgentState) -> str:
    if state.get("decision") == "escalate":
        return "escalate"
    if state.get("eval_passed") is False:
        return "regenerate"
    return "end"


async def escalate_node(state: AgentState) -> dict:
    ctx = get_context()
    cfg = ctx.get("cfg") or {}
    if not bool(cfg.get("escalation_enabled", True)):
        # 转本人开关关闭：只保持沉默，不通知本人、不拉黑
        log.info("escalation_skipped_disabled contact=%s", state.get("contact"))
        return {}
    if ctx.get("dry_run"):
        return {}
    await escalation_service.trigger(
        ctx["db"],
        account_id=ctx["account_id"],
        conversation=ctx["conversation"],
        question=state.get("text") or "",
        reason=state.get("reason") or "AI 无法回答",
        trigger_type=ctx.get("trigger_type", "ai"),
        confidence=float(state.get("confidence") or 0.0),
    )
    return {}


def build_graph():
    builder = StateGraph(AgentState)
    builder.add_node("guard", guard_node)
    builder.add_node("decide", decide_node)
    builder.add_node("retrieve", retrieve_node)
    builder.add_node("evaluate", evaluate_node)
    builder.add_node("escalate", escalate_node)

    builder.add_edge(START, "guard")
    builder.add_conditional_edges(
        "guard",
        route_after_guard,
        {
            "skip": END,
            "decide": "decide",
        },
    )
    builder.add_conditional_edges(
        "decide",
        route_after_decide,
        {
            "retrieve": "retrieve",
            "evaluate": "evaluate",
            "escalate": "escalate",
            "end": END,
        },
    )
    # 检索后固定回到决策层；retrieval_done 保证不会再进检索
    builder.add_edge("retrieve", "decide")
    # 质检不通过回到决策层重写（带反馈），第二次仍不通过则转本人
    builder.add_conditional_edges(
        "evaluate",
        route_after_evaluate,
        {
            "regenerate": "decide",
            "escalate": "escalate",
            "end": END,
        },
    )
    builder.add_edge("escalate", END)
    return builder.compile()


def get_graph():
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    return _GRAPH
