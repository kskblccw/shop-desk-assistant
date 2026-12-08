"""转人工记录：查看、重发通知、移出黑名单恢复自动回复（按账号隔离）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repositories as repo
from app.db.session import get_db
from app.schemas import ResolveIn
from app.services import account_config, accounts, notifier

router = APIRouter(prefix="/escalations", tags=["escalations"])


async def _get_escalation(db: AsyncSession, escalation_id: str, account_id: str):
    escalation = await repo.get_escalation(db, escalation_id, account_id=account_id)
    if escalation is None:
        raise HTTPException(status_code=404, detail="记录不存在")
    return escalation


@router.get("")
async def list_escalations(
    status: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
) -> dict:
    account = await accounts.active_account(db)
    return {
        "items": await repo.list_escalations(db, account_id=account.id, status=status, limit=limit),
        "stats": await repo.escalation_stats(db, account_id=account.id),
    }


@router.post("/{escalation_id}/resolve")
async def resolve(
    escalation_id: str, payload: ResolveIn, db: AsyncSession = Depends(get_db)
) -> dict:
    account = await accounts.active_account(db)
    escalation = await _get_escalation(db, escalation_id, account.id)
    await repo.resolve_escalation(db, escalation.id)
    resumed = False
    if payload.resume:
        resumed = await account_config.remove_from_blacklist(db, account.id, escalation.contact)
        conversation = await repo.get_conversation(
            db, escalation.conversation_id, account_id=account.id
        )
        if conversation is not None:
            await repo.set_conversation_auto_reply(db, conversation.id, True)
    return {"id": escalation.id, "status": "resolved", "resumed": payload.resume, "unblacklisted": resumed}


@router.post("/{escalation_id}/notify")
async def resend_notify(escalation_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    account = await accounts.active_account(db)
    escalation = await _get_escalation(db, escalation_id, account.id)
    ok, detail = await notifier.notify_owner(
        escalation.contact, escalation.question, escalation.reason
    )
    await repo.update_escalation_notify(
        db, escalation.id, status="sent" if ok else "failed", detail=detail
    )
    return {"ok": ok, "detail": detail}


@router.post("/{escalation_id}/resume-autoreply")
async def resume_auto_reply(escalation_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    account = await accounts.active_account(db)
    escalation = await _get_escalation(db, escalation_id, account.id)
    removed = await account_config.remove_from_blacklist(db, account.id, escalation.contact)
    conversation = await repo.get_conversation(
        db, escalation.conversation_id, account_id=account.id
    )
    if conversation is not None:
        await repo.set_conversation_auto_reply(db, conversation.id, True)
    await repo.resolve_escalation(db, escalation.id)
    return {"ok": True, "contact": escalation.contact, "unblacklisted": removed}
