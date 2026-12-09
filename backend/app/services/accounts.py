"""微信账号（工作区）管理：知识库、会话、转本人记录按账号隔离。"""

from __future__ import annotations

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.models import (
    Account,
    Conversation,
    ConversationEpisode,
    ConversationMemory,
    Escalation,
    IngestEvent,
    KbChunk,
    KbDocument,
    Message,
    MessageAck,
    RetrievalLog,
)
from app.db.session import DEFAULT_ACCOUNT_NAME
from app.rag import retriever
from app.services import account_config, worker_control

log = get_logger("accounts")

_ACTIVE_KEY = "active_account_id"


async def list_accounts(db: AsyncSession) -> list[Account]:
    return list((await db.scalars(select(Account).order_by(Account.created_at))).all())


async def ensure_default(db: AsyncSession) -> Account:
    account = await db.scalar(select(Account).order_by(Account.created_at).limit(1))
    if account is not None:
        return account
    account = Account(name=DEFAULT_ACCOUNT_NAME, note="首次使用自动创建")
    db.add(account)
    try:
        await db.commit()
        await db.refresh(account)
        log.info("default_account_created id=%s", account.id)
        return account
    except IntegrityError:
        # 并发请求同时创建时，回滚后读取已存在的账号
        await db.rollback()
        existing = await db.scalar(select(Account).order_by(Account.created_at).limit(1))
        if existing is None:
            raise
        return existing


async def active_account(db: AsyncSession) -> Account:
    state = await repo.get_kv(db, _ACTIVE_KEY)
    account_id = str((state or {}).get("id") or "")
    if account_id:
        account = await db.get(Account, account_id)
        if account is not None:
            return account
    account = await ensure_default(db)
    await repo.set_kv(db, _ACTIVE_KEY, {"id": account.id})
    return account


async def activate(db: AsyncSession, account_id: str) -> Account | None:
    account = await db.get(Account, account_id)
    if account is None:
        return None
    # 换号前先停 worker，避免切换过程中继续用旧号配置回复
    await worker_control.stop_if_running(db)
    await repo.set_kv(db, _ACTIVE_KEY, {"id": account.id})
    await account_config.apply_config(db, account.id)
    log.info("active_account_switched id=%s name=%s", account.id, account.name)
    return account


async def create_account(
    db: AsyncSession, *, name: str, wechat_id: str = "", note: str = ""
) -> Account:
    clean = (name or "").strip()
    if not clean:
        raise ValueError("账号名称不能为空")
    exists = await db.scalar(select(Account).where(Account.name == clean).limit(1))
    if exists is not None:
        raise ValueError("该账号名称已存在")
    account = Account(name=clean[:80], wechat_id=(wechat_id or "").strip()[:120], note=(note or "").strip()[:200])
    db.add(account)
    await db.commit()
    await db.refresh(account)
    await account_config.seed_defaults(db, account.id)
    log.info("account_created id=%s name=%s", account.id, account.name)
    return account


async def delete_account(db: AsyncSession, account_id: str) -> bool:
    accounts = await list_accounts(db)
    if len(accounts) <= 1:
        raise ValueError("至少保留一个微信账号")
    account = await db.get(Account, account_id)
    if account is None:
        return False

    conversation_ids = select(Conversation.id).where(Conversation.account_id == account_id)
    document_ids = select(KbDocument.id).where(KbDocument.account_id == account_id)
    # SQLite 默认不开启外键级联，带 account_id 的从表要显式删除，否则留下孤儿数据
    await db.execute(delete(ConversationEpisode).where(ConversationEpisode.account_id == account_id))
    await db.execute(delete(MessageAck).where(MessageAck.account_id == account_id))
    await db.execute(delete(ConversationMemory).where(ConversationMemory.account_id == account_id))
    await db.execute(delete(Message).where(Message.conversation_id.in_(conversation_ids)))
    await db.execute(delete(Escalation).where(Escalation.account_id == account_id))
    await db.execute(delete(Conversation).where(Conversation.account_id == account_id))
    await db.execute(delete(KbChunk).where(KbChunk.document_id.in_(document_ids)))
    await db.execute(delete(KbDocument).where(KbDocument.account_id == account_id))
    await db.execute(delete(IngestEvent).where(IngestEvent.account_id == account_id))
    await db.execute(delete(RetrievalLog).where(RetrievalLog.account_id == account_id))
    await db.execute(delete(Account).where(Account.id == account_id))
    await db.commit()
    await account_config.delete_config(db, account_id)
    retriever.invalidate_cache()

    state = await repo.get_kv(db, _ACTIVE_KEY)
    if str((state or {}).get("id") or "") == account_id:
        fallback = await db.scalar(select(Account).order_by(Account.created_at).limit(1))
        if fallback is not None:
            await repo.set_kv(db, _ACTIVE_KEY, {"id": fallback.id})
    log.info("account_deleted id=%s", account_id)
    return True


async def account_stats(db: AsyncSession) -> list[dict]:
    active = await active_account(db)
    doc_counts = dict(
        (
            await db.execute(
                select(KbDocument.account_id, func.count()).group_by(KbDocument.account_id)
            )
        ).all()
    )
    conv_counts = dict(
        (
            await db.execute(
                select(Conversation.account_id, func.count()).group_by(Conversation.account_id)
            )
        ).all()
    )
    pending_counts = dict(
        (
            await db.execute(
                select(Escalation.account_id, func.count())
                .where(Escalation.status == "pending")
                .group_by(Escalation.account_id)
            )
        ).all()
    )
    return [
        {
            "id": account.id,
            "name": account.name,
            "wechat_id": account.wechat_id,
            "note": account.note,
            "active": account.id == active.id,
            "documents": int(doc_counts.get(account.id, 0)),
            "conversations": int(conv_counts.get(account.id, 0)),
            "pending_escalations": int(pending_counts.get(account.id, 0)),
            "created_at": account.created_at.isoformat(),
        }
        for account in await list_accounts(db)
    ]
