"""会话与消息查询（按当前微信账号隔离）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repositories as repo
from app.db.session import get_db
from app.schemas import AutoReplyIn
from app.services import accounts

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.get("")
async def list_conversations(
    limit: int = Query(default=50, ge=1, le=200), db: AsyncSession = Depends(get_db)
) -> dict:
    account = await accounts.active_account(db)
    return {"items": await repo.list_conversations(db, account_id=account.id, limit=limit)}


@router.get("/{conversation_id}/messages")
async def list_messages(
    conversation_id: str,
    limit: int = Query(default=200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> dict:
    account = await accounts.active_account(db)
    conversation = await repo.get_conversation(db, conversation_id, account_id=account.id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    memory = await repo.get_conversation_memory(db, conversation_id)
    return {
        "conversation": {
            "id": conversation.id,
            "contact": conversation.contact,
            "auto_reply": conversation.auto_reply,
        },
        "memory": {
            "summary": memory.summary if memory else "",
            "updated_at": memory.updated_at.isoformat() if memory and memory.updated_at else None,
            "compressed_count": memory.compressed_count if memory else 0,
            "until_message_id": memory.until_message_id if memory else 0,
        },
        "messages": await repo.list_messages(db, conversation_id, limit=limit),
    }


@router.patch("/{conversation_id}")
async def set_auto_reply(
    conversation_id: str, payload: AutoReplyIn, db: AsyncSession = Depends(get_db)
) -> dict:
    account = await accounts.active_account(db)
    conversation = await repo.get_conversation(db, conversation_id, account_id=account.id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    await repo.set_conversation_auto_reply(db, conversation.id, payload.auto_reply)
    return {"id": conversation.id, "auto_reply": payload.auto_reply}
