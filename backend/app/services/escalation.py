"""转人工：落库、把好友加入黑名单（原微信层不再回复他）、通知本人。"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.models import Conversation, Escalation, utcnow
from app.services import account_config, notifier

log = get_logger("escalation")


async def _recent_duplicate(
    db: AsyncSession, account_id: str, contact: str, question: str
) -> Escalation | None:
    cutoff = utcnow() - timedelta(minutes=10)
    return await db.scalar(
        select(Escalation)
        .where(
            Escalation.account_id == account_id,
            Escalation.contact == contact,
            Escalation.question == question,
            Escalation.status == "pending",
            Escalation.created_at >= cutoff,
        )
        .order_by(Escalation.created_at.desc())
        .limit(1)
    )


async def trigger(
    db: AsyncSession,
    *,
    account_id: str,
    conversation: Conversation,
    question: str,
    reason: str,
    trigger_type: str,
    confidence: float,
) -> Escalation | None:
    """创建转人工记录、把好友加入黑名单并通知本人；同一问题只记录一次。"""
    duplicate = await _recent_duplicate(db, account_id, conversation.contact, question)
    if duplicate is not None:
        log.info("escalation_duplicate_skipped contact=%s", conversation.contact)
        return duplicate

    escalation = await repo.create_escalation(
        db,
        account_id=account_id,
        conversation_id=conversation.id,
        contact=conversation.contact,
        question=question,
        reason=reason,
        trigger=trigger_type,
        confidence=confidence,
    )
    # 关键行为：转本人即拉黑（黑名单按账号隔离），而不是暂停 N 分钟
    await account_config.add_to_blacklist(db, account_id, conversation.contact)

    ok, detail = await notifier.notify_owner(conversation.contact, question, reason)
    await repo.update_escalation_notify(
        db,
        escalation.id,
        status="sent" if ok else "failed",
        detail=detail,
    )
    if not ok:
        # 拉黑已经生效：通知必须尽量送达，否则客户被静默了本人却不知道
        notifier.schedule_retry(escalation.id)
    await db.refresh(escalation)
    log.info(
        "escalation_created contact=%s trigger=%s notify=%s blacklisted=True",
        conversation.contact,
        trigger_type,
        escalation.notify_status,
    )
    return escalation
