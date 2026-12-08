"""微信消息处理：回执去重 → 门禁（guard）→ 决策（decide/retrieve/escalate）→ 落库。

worker（vendor 的微信自动化层）只负责收发，所有「回不回、回什么」都在这里决定。
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import context as agent_context
from app.agents.guard import ACK_TTL_SECONDS, message_fingerprint
from app.agents.graph import get_graph
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.models import utcnow
from app.services import account_config
from app.services import escalation as escalation_service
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
    escalation_enabled = bool(cfg.get("escalation_enabled", True))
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

    memory_row = await repo.get_conversation_memory(db, conversation.id)
    memory_until = memory_row.until_message_id if memory_row else 0
    memory_summary = (memory_row.summary or "").strip() if memory_row else ""
    # 转过本人后即使已被移出黑名单，旧聊天记录里的诉求也不该再触发转本人
    prior_escalation = await repo.has_escalation(db, conversation.id)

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
    # 事件记忆按当前消息检索，只有相关的往事才进上下文
    episodes = await memory_service.retrieve_episodes(db, conversation.id, text or "")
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
            }
        )
        try:
            result = await get_graph().ainvoke(state)
        finally:
            agent_context.reset_context(token)
    except Exception as exc:  # noqa: BLE001 - 编排异常时按「答不了」处理，绝不硬编造
        log.exception("agent_invoke_failed contact=%s", contact)
        if escalation_enabled:
            await escalation_service.trigger(
                db,
                account_id=account_id,
                conversation=conversation,
                question=text or "[图片消息]",
                reason=f"回复流程异常：{exc}",
                trigger_type="error",
                confidence=0.0,
            )
            note = "[未自动回复] 回复流程异常，已加入黑名单并通知本人。"
        else:
            note = "[未自动回复] 回复流程异常（转本人功能已关闭，未通知本人）。"
        await repo.add_message(
            db,
            conversation,
            role="user",
            content=text or "",
            image_count=len(images),
        )
        await repo.add_message(
            db,
            conversation,
            role="system",
            content=note,
            decision="escalate",
        )
        await record("escalate" if escalation_enabled else "silent")
        return done(
            {
                "action": "silent",
                "reason": "处理异常，已转本人" if escalation_enabled else "处理异常",
            }
        )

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
