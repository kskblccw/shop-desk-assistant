"""微信消息处理：回执去重 → 门禁（guard）→ 决策（decide/retrieve/escalate）→ 落库。

worker（vendor 的微信自动化层）只负责收发，所有「回不回、回什么」都在这里决定。
"""

from __future__ import annotations

import time
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import context as agent_context
from app.agents.graph import get_graph
from app.agents.guard import ACK_TTL_SECONDS, message_fingerprint
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.models import utcnow
from app.services import account_config
from app.services import memory as memory_service

log = get_logger("wechat_reply")

# OCR 每轮上报的是「最后一条我方消息之后的全部未读」；好友连发时旧消息会被再次带上。
# 这个时间窗内的未回复 user 消息参与前缀去重。
DEDUP_WINDOW_SECONDS = 3600


def _dedup_incoming(text: str, rows: list) -> tuple[str, str]:
    """去掉 OCR 重复识别的前缀。

    微信 OCR 每轮拿到的是「最后一条我方消息之后的全部未读」，好友连发时上一轮
    已经处理过的消息会被再次带上（如先收到「第一条」，下一轮变成「第一条，第二条」）。
    这里按最近一批未回复的 user 消息做前缀比对，只保留真正新增的部分。
    返回 (有效文本, 说明)；有效文本为空表示整条都是重复消息。
    """
    clean = (text or "").strip()
    if not clean or not rows:
        return clean, ""

    cutoff = utcnow() - timedelta(seconds=DEDUP_WINDOW_SECONDS)
    pending: list[str] = []
    for row in reversed(rows):
        if row.role == "assistant":
            break
        if row.role != "user":
            continue
        content = (row.content or "").strip()
        if not content or row.created_at is None or row.created_at < cutoff:
            continue
        pending.append(content)
    if not pending:
        return clean, ""

    pending.reverse()
    joined = "，".join(pending)
    if clean == joined:
        return "", "重复消息（OCR 重复识别），已跳过"
    if clean.startswith(joined):
        remainder = clean[len(joined):].lstrip("，,、;；。 \t\r\n")
        if remainder:
            return remainder, f"已去除重复前缀：{joined[:24]}"
    return clean, ""


async def load_history(db: AsyncSession, conversation) -> tuple[list, list, str]:
    """该会话未压缩的原文行、给模型的历史消息、常驻记忆；线上与预演共用。"""
    memory_row = await repo.get_conversation_memory(db, conversation.id)
    memory_until = memory_row.until_message_id if memory_row else 0
    memory_summary = (memory_row.summary or "").strip() if memory_row else ""
    # 多取一些，过滤掉已经压缩进长期记忆的部分；真正给模型的条数由 decide_node 再截到 history_window
    history_limit = max(2, get_settings().history_window) + 10
    history_rows = [
        row
        for row in await repo.recent_messages(db, conversation.id, history_limit)
        if row.id > memory_until
    ]
    history = [
        {"role": row.role, "content": row.content, "at": row.created_at}
        for row in history_rows
        if row.role in ("user", "assistant") and row.content
    ]
    return history_rows, history, memory_summary


async def load_recall_context(
    db: AsyncSession, conversation, text: str, history: list
) -> tuple[str, bool]:
    """相关往事与「是否转过本人」；线上与预演共用。"""
    # 事件记忆用「最近几条对话 + 当前消息」检索：「上次说的那个价」只看当前消息检索不到
    episode_context = " ".join(str(item.get("content") or "") for item in history[-3:])
    episodes = await memory_service.retrieve_episodes(
        db, conversation.id, text or "", context=episode_context
    )
    prior_escalation = await repo.has_escalation(db, conversation.id)
    return episodes, prior_escalation


async def handle_incoming(
    db: AsyncSession,
    *,
    account_id: str,
    contact: str,
    text: str,
    images: list[str] | None = None,
    trigger_type: str = "ai",
) -> dict:
    contact = (contact or "").strip()
    images = images or []
    if not contact:
        return {"action": "silent", "reason": "缺少好友标识"}

    cfg = await account_config.load_config(db, account_id)
    conversation = await repo.get_or_create_conversation(
        db, contact, account_id=account_id
    )

    # 指纹按 OCR 原始内容计算：同一帧被反复识别时内容完全一致，才能稳定命中回执
    fingerprint = message_fingerprint(contact, text, images)

    def done(payload: dict) -> dict:
        payload.setdefault("conversation_id", conversation.id)
        return payload

    async def record(action: str) -> None:
        await repo.add_message_ack(
            db,
            account_id=account_id,
            conversation_id=conversation.id,
            fingerprint=fingerprint,
            action=action,
        )

    # 回执去重：AI 静默时聊天窗口里没有我方气泡，同一帧会被 OCR 反复上报，
    # 这里直接吞掉——不调模型、不重复写会话记录。
    if await repo.has_message_ack(
        db, conversation.id, fingerprint, ttl_seconds=ACK_TTL_SECONDS
    ):
        log.info("incoming_duplicate contact=%s", contact)
        return done(
            {"action": "silent", "reason": "重复消息（已处理过）", "duplicate": True}
        )

    history_rows, history, memory_summary = await load_history(db, conversation)

    if not images:
        text, dedup_note = _dedup_incoming(text, history_rows)
        if dedup_note:
            log.info("incoming_dedup contact=%s note=%s", contact, dedup_note)
    if not text and not images:
        await record("duplicate")
        return done({"action": "silent", "reason": "重复消息（OCR 重复识别），已跳过"})

    state = {
        "contact": contact,
        "text": text or "",
        "images": images,
        "confidence": 0.0,
    }
    episodes, prior_escalation = await load_recall_context(db, conversation, text or "", history)
    try:
        token = agent_context.set_context(
            {
                "db": db,
                "cfg": cfg,
                "account_id": account_id,
                "conversation": conversation,
                "history": history,
                "memory": memory_summary,
                "episodes": episodes,
                "prior_escalation": prior_escalation,
                "trigger_type": trigger_type,
                "fingerprint": fingerprint,
                # 质检节点用它判断剩余预算，避免整条链路超过 worker 的 40 秒超时
                "started_at": time.monotonic(),
            }
        )
        try:
            settings = get_settings()
            result = await get_graph().ainvoke(
                state,
                config={
                    "run_name": "wechat_reply",
                    "tags": ["wechat", trigger_type],
                    "metadata": {
                        "account_id": account_id,
                        "contact": contact if settings.langsmith_include_contact else "（已隐藏）",
                        "trigger": trigger_type,
                        "fingerprint": fingerprint[:8],
                    },
                },
            )
        finally:
            agent_context.reset_context(token)
    except Exception as exc:  # noqa: BLE001 - 编排异常时保持沉默，不拿编造内容回复客户
        log.exception("agent_invoke_failed contact=%s", contact)
        # 流程异常属于系统故障：不拉黑、不通知，也不落库、不登记回执
        return done({"action": "silent", "reason": f"处理异常：{exc}", "retryable": True})

    if result.get("system_failure"):
        # 模型调用失败或输出无法解析：同系统故障处理，等模型恢复后由下一条消息重新触发
        log.warning(
            "incoming_system_failure contact=%s reason=%s", contact, result.get("reason")
        )
        return done({"action": "silent", "reason": result.get("reason") or "模型调用失败", "retryable": True})

    if result.get("duplicate"):
        await record("duplicate")
        return done(
            {
                "action": "silent",
                "reason": result.get("reason") or "重复消息（已处理过）",
                "duplicate": True,
            }
        )

    decision = str(result.get("decision") or "")
    reason = str(result.get("reason") or "")

    # 门禁拦截（黑名单 / 关闭自动回复 / 主动找本人）：记一条 incoming 便于回看，然后静默
    if result.get("skip"):
        await repo.add_message(
            db,
            conversation,
            role="user",
            content=text or "",
            image_count=len(images),
        )
        if decision == "escalate":
            await repo.add_message(
                db,
                conversation,
                role="system",
                content=f"[未自动回复] {reason or '对方要求找本人'}，已加入黑名单并通知本人。",
                decision="escalate",
            )
        await record("escalate" if decision == "escalate" else "skip")
        return done({"action": "silent", "reason": reason or "门禁拦截，无需回复"})

    await repo.add_message(
        db,
        conversation,
        role="user",
        content=text or "",
        image_count=len(images),
    )

    if decision == "silent":
        await repo.add_message(
            db,
            conversation,
            role="system",
            content=f"[无需回复] {reason or 'AI 判断无需回复'}",
            decision="silent",
        )
        await record("silent")
        return done({"action": "silent", "reason": reason or "AI 判断无需回复"})

    if decision != "answer":
        await repo.add_message(
            db,
            conversation,
            role="system",
            content=f"[未自动回复] {reason or 'AI 判断无法回答'}",
            decision="escalate",
        )
        await record("escalate")
        return done({"action": "silent", "reason": reason or "AI 判断无法回答"})

    reply = str(result.get("reply") or "").strip()
    if not reply:
        await record("silent")
        return done({"action": "silent", "reason": "生成为空"})

    await repo.add_message(
        db,
        conversation,
        role="assistant",
        content=reply,
        decision="answer",
    )
    await record("answer")
    return done(
        {
            "action": "reply",
            "reply": reply,
            "reason": reason,
            "confidence": result.get("confidence") or 0.0,
        }
    )
