"""数据仓储：会话、消息、知识库、转人工与运行时状态。

所有业务数据都带 account_id，按当前微信账号隔离。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Conversation,
    ConversationEpisode,
    ConversationMemory,
    Escalation,
    IngestEvent,
    KbChunk,
    KbDocument,
    KvState,
    Message,
    MessageAck,
    RetrievalLog,
    utcnow,
)

# ── 知识库 ────────────────────────────────────────────────────────────────────


async def list_documents(
    db: AsyncSession,
    *,
    account_id: str,
    keyword: str = "",
    source: str = "",
    enabled: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[KbDocument], int]:
    conditions = [KbDocument.account_id == account_id]
    if keyword:
        like = f"%{keyword.strip()}%"
        conditions.append(KbDocument.title.like(like) | KbDocument.content.like(like))
    if source:
        conditions.append(KbDocument.source == source)
    if enabled is not None:
        conditions.append(KbDocument.enabled.is_(enabled))

    total = await db.scalar(select(func.count()).select_from(KbDocument).where(*conditions))
    rows = (
        await db.scalars(
            select(KbDocument)
            .where(*conditions)
            .order_by(KbDocument.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return list(rows), int(total or 0)


async def get_document(
    db: AsyncSession, document_id: str, *, account_id: str | None = None
) -> KbDocument | None:
    document = await db.get(KbDocument, document_id)
    if document is None:
        return None
    if account_id is not None and document.account_id != account_id:
        return None
    return document


async def find_document_by_hash(
    db: AsyncSession, sha256: str, *, account_id: str
) -> KbDocument | None:
    if not sha256:
        return None
    return await db.scalar(
        select(KbDocument)
        .where(KbDocument.sha256 == sha256, KbDocument.account_id == account_id)
        .limit(1)
    )


async def create_document(
    db: AsyncSession,
    *,
    account_id: str,
    title: str,
    content: str,
    source: str = "upload",
    source_ref: str = "",
    doc_type: str = "document",
    sha256: str = "",
) -> KbDocument:
    document = KbDocument(
        account_id=account_id,
        title=title[:240],
        content=content,
        source=source,
        source_ref=source_ref[:500],
        doc_type=doc_type,
        sha256=sha256,
        char_count=len(content),
    )
    db.add(document)
    await db.commit()
    await db.refresh(document)
    return document


async def delete_documents(
    db: AsyncSession, document_ids: list[str], *, account_id: str
) -> int:
    if not document_ids:
        return 0
    scoped = (
        await db.scalars(
            select(KbDocument.id).where(
                KbDocument.id.in_(document_ids), KbDocument.account_id == account_id
            )
        )
    ).all()
    if not scoped:
        return 0
    await db.execute(delete(KbChunk).where(KbChunk.document_id.in_(scoped)))
    result = await db.execute(
        delete(KbDocument).where(KbDocument.id.in_(scoped), KbDocument.account_id == account_id)
    )
    await db.commit()
    return int(result.rowcount or 0)


async def set_document_enabled(
    db: AsyncSession, document_id: str, enabled: bool, *, account_id: str
) -> KbDocument | None:
    document = await get_document(db, document_id, account_id=account_id)
    if document is None:
        return None
    document.enabled = enabled
    await db.commit()
    await db.refresh(document)
    return document


async def replace_chunks(
    db: AsyncSession, document_id: str, chunks: list[tuple[int, str, bytes | None]]
) -> None:
    await db.execute(delete(KbChunk).where(KbChunk.document_id == document_id))
    for index, content, embedding in chunks:
        db.add(
            KbChunk(
                document_id=document_id,
                chunk_index=index,
                content=content,
                embedding=embedding,
            )
        )
    document = await db.get(KbDocument, document_id)
    if document is not None:
        document.chunk_count = len(chunks)
        document.char_count = sum(len(item[1]) for item in chunks)
    await db.commit()


async def list_chunks(
    db: AsyncSession, *, account_id: str, enabled_only: bool = True
) -> list[tuple[int, str, str, str, bytes | None, datetime | None]]:
    """返回 (chunk_id, document_id, title, content, embedding_bytes, 文档入库时间)。"""
    statement = (
        select(
            KbChunk.id,
            KbChunk.document_id,
            KbDocument.title,
            KbChunk.content,
            KbChunk.embedding,
            KbDocument.created_at,
        )
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbDocument.account_id == account_id)
    )
    if enabled_only:
        statement = statement.where(KbDocument.enabled.is_(True))
    rows = (await db.execute(statement)).all()
    return [(int(r[0]), str(r[1]), str(r[2]), str(r[3]), r[4], r[5]) for r in rows]


def embedding_to_bytes(vector: list[float]) -> bytes | None:
    if not vector:
        return None
    return np.asarray(vector, dtype=np.float32).tobytes()


def bytes_to_embedding(raw: bytes | None) -> np.ndarray | None:
    if not raw:
        return None
    return np.frombuffer(raw, dtype=np.float32)


async def knowledge_stats(db: AsyncSession, *, account_id: str) -> dict:
    total = await db.scalar(
        select(func.count()).select_from(KbDocument).where(KbDocument.account_id == account_id)
    )
    enabled = await db.scalar(
        select(func.count())
        .select_from(KbDocument)
        .where(KbDocument.account_id == account_id, KbDocument.enabled.is_(True))
    )
    chunks = await db.scalar(
        select(func.count())
        .select_from(KbChunk)
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbDocument.account_id == account_id)
    )
    chars = await db.scalar(
        select(func.coalesce(func.sum(KbDocument.char_count), 0)).where(
            KbDocument.account_id == account_id
        )
    )
    sources = (
        await db.execute(
            select(KbDocument.source, func.count())
            .where(KbDocument.account_id == account_id)
            .group_by(KbDocument.source)
        )
    ).all()
    return {
        "documents": int(total or 0),
        "enabled_documents": int(enabled or 0),
        "chunks": int(chunks or 0),
        "chars": int(chars or 0),
        "sources": {str(s): int(c) for s, c in sources},
    }


async def add_ingest_event(
    db: AsyncSession,
    *,
    account_id: str,
    file_name: str,
    file_path: str,
    sha256: str,
    status: str,
    message: str,
    document_id: str = "",
    trigger: str = "watch",
) -> IngestEvent:
    event = IngestEvent(
        account_id=account_id,
        file_name=file_name[:300],
        file_path=file_path[:700],
        sha256=sha256,
        status=status,
        message=message,
        document_id=document_id,
        trigger=trigger,
    )
    db.add(event)
    await db.commit()
    await db.refresh(event)
    return event


async def list_ingest_events(
    db: AsyncSession, *, account_id: str, limit: int = 30
) -> list[IngestEvent]:
    return list(
        (
            await db.scalars(
                select(IngestEvent)
                .where(IngestEvent.account_id == account_id)
                .order_by(IngestEvent.created_at.desc())
                .limit(limit)
            )
        ).all()
    )


async def add_retrieval_log(
    db: AsyncSession,
    *,
    account_id: str,
    query: str,
    top_score: float,
    hits: int,
    elapsed_ms: int,
) -> None:
    db.add(
        RetrievalLog(
            account_id=account_id,
            query=query[:300],
            top_score=float(top_score),
            hits=hits,
            elapsed_ms=elapsed_ms,
        )
    )
    await db.commit()


# ── 会话与消息 ────────────────────────────────────────────────────────────────


async def get_or_create_conversation(
    db: AsyncSession, contact: str, *, account_id: str
) -> Conversation:
    conversation = await db.scalar(
        select(Conversation)
        .where(Conversation.contact == contact, Conversation.account_id == account_id)
        .limit(1)
    )
    if conversation is not None:
        return conversation
    conversation = Conversation(account_id=account_id, contact=contact[:200])
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
    return conversation


async def get_conversation(
    db: AsyncSession, conversation_id: str, *, account_id: str | None = None
) -> Conversation | None:
    conversation = await db.get(Conversation, conversation_id)
    if conversation is None:
        return None
    if account_id is not None and conversation.account_id != account_id:
        return None
    return conversation


async def add_message(
    db: AsyncSession,
    conversation: Conversation,
    *,
    role: str,
    content: str,
    image_count: int = 0,
    decision: str = "",
) -> Message:
    message = Message(
        conversation_id=conversation.id,
        role=role,
        content=content,
        image_count=image_count,
        decision=decision,
    )
    db.add(message)
    conversation.last_message_at = utcnow()
    await db.commit()
    await db.refresh(message)
    return message


async def has_message_ack(
    db: AsyncSession, conversation_id: str, fingerprint: str, *, ttl_seconds: int
) -> bool:
    """这条内容是否已经处理过（回复、静默、转本人都算处理过）。"""
    if not fingerprint:
        return False
    cutoff = utcnow() - timedelta(seconds=max(1, ttl_seconds))
    row = await db.scalar(
        select(MessageAck.id)
        .where(
            MessageAck.conversation_id == conversation_id,
            MessageAck.fingerprint == fingerprint,
            MessageAck.created_at >= cutoff,
        )
        .limit(1)
    )
    return row is not None


async def add_message_ack(
    db: AsyncSession,
    *,
    account_id: str,
    conversation_id: str,
    fingerprint: str,
    action: str = "silent",
) -> None:
    """登记已处理回执；并发重复写入时按已存在处理，不影响本次请求。"""
    if not fingerprint:
        return
    # 同一句话隔一段时间再发时，旧回执还在（保留 48 小时）但已超出去重有效期，
    # 直接插入会撞唯一约束；这里改为刷新旧回执的时间，让它重新生效。
    payload = {
        "account_id": account_id,
        "conversation_id": conversation_id,
        "fingerprint": fingerprint,
        "action": action,
        "created_at": utcnow(),
    }
    statement = sqlite_insert(MessageAck).values(**payload)
    statement = statement.on_conflict_do_update(
        index_elements=["conversation_id", "fingerprint"], set_=payload
    )
    await db.execute(statement)
    await db.commit()


async def purge_message_acks(db: AsyncSession, hours: int) -> int:
    cutoff = utcnow() - timedelta(hours=max(1, hours))
    result = await db.execute(delete(MessageAck).where(MessageAck.created_at < cutoff))
    await db.commit()
    return int(result.rowcount or 0)


async def recent_messages(db: AsyncSession, conversation_id: str, limit: int) -> list[Message]:
    rows = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.id.desc())
            .limit(limit)
        )
    ).all()
    return list(reversed(rows))


async def get_conversation_by_contact(
    db: AsyncSession, contact: str, *, account_id: str
) -> Conversation | None:
    return await db.scalar(
        select(Conversation)
        .where(Conversation.contact == contact, Conversation.account_id == account_id)
        .limit(1)
    )


async def messages_after(
    db: AsyncSession, conversation_id: str, after_id: int, *, limit: int = 2000
) -> list[Message]:
    """按 id 升序取某条消息之后的全部消息（用于记忆压缩）。"""
    rows = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.id > int(after_id or 0))
            .order_by(Message.id.asc())
            .limit(limit)
        )
    ).all()
    return list(rows)


async def get_conversation_memory(
    db: AsyncSession, conversation_id: str
) -> ConversationMemory | None:
    return await db.get(ConversationMemory, conversation_id)


async def upsert_conversation_memory(
    db: AsyncSession,
    *,
    conversation_id: str,
    account_id: str,
    summary: str,
    until_message_id: int,
    compressed_count: int,
) -> ConversationMemory:
    memory = await db.get(ConversationMemory, conversation_id)
    if memory is None:
        memory = ConversationMemory(
            conversation_id=conversation_id,
            account_id=account_id,
            summary=summary,
            until_message_id=int(until_message_id),
            compressed_count=int(compressed_count),
        )
        db.add(memory)
    else:
        memory.account_id = account_id
        memory.summary = summary
        memory.until_message_id = int(until_message_id)
        memory.compressed_count = int(compressed_count)
        memory.updated_at = utcnow()
    await db.commit()
    await db.refresh(memory)
    return memory


async def add_conversation_episode(
    db: AsyncSession,
    *,
    conversation_id: str,
    account_id: str,
    content: str,
    from_message_id: int,
    to_message_id: int,
    embedding: bytes | None = None,
) -> ConversationEpisode:
    episode = ConversationEpisode(
        conversation_id=conversation_id,
        account_id=account_id,
        content=content,
        embedding=embedding,
        from_message_id=int(from_message_id or 0),
        to_message_id=int(to_message_id or 0),
    )
    db.add(episode)
    await db.commit()
    await db.refresh(episode)
    return episode


async def list_conversation_episodes(
    db: AsyncSession, conversation_id: str, limit: int = 300
) -> list[ConversationEpisode]:
    rows = (
        await db.scalars(
            select(ConversationEpisode)
            .where(ConversationEpisode.conversation_id == conversation_id)
            .order_by(ConversationEpisode.id.desc())
            .limit(limit)
        )
    ).all()
    return list(rows)


async def set_memory_summary(
    db: AsyncSession,
    *,
    conversation_id: str,
    account_id: str,
    summary: str,
) -> ConversationMemory:
    """人工修正常驻记忆；until_message_id 保持不变，不影响历史原文的过滤。"""
    memory = await db.get(ConversationMemory, conversation_id)
    if memory is None:
        memory = ConversationMemory(
            conversation_id=conversation_id,
            account_id=account_id,
            summary=summary,
            until_message_id=0,
            compressed_count=0,
        )
        db.add(memory)
    else:
        memory.summary = summary
        memory.updated_at = utcnow()
    await db.commit()
    await db.refresh(memory)
    return memory


async def delete_episode(
    db: AsyncSession, *, conversation_id: str, episode_id: int
) -> bool:
    """删除一条事件记忆，删掉后下一轮检索立即不再命中。"""
    result = await db.execute(
        delete(ConversationEpisode).where(
            ConversationEpisode.id == int(episode_id),
            ConversationEpisode.conversation_id == conversation_id,
        )
    )
    await db.commit()
    return bool(result.rowcount)


async def list_conversations(
    db: AsyncSession, *, account_id: str, limit: int = 50
) -> list[dict]:
    rows = (
        await db.execute(
            select(
                Conversation,
                func.count(Message.id),
            )
            .outerjoin(Message, Message.conversation_id == Conversation.id)
            .where(Conversation.account_id == account_id)
            .group_by(Conversation.id)
            .order_by(Conversation.last_message_at.desc().nullslast())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": conversation.id,
            "contact": conversation.contact,
            "auto_reply": conversation.auto_reply,
            "last_message_at": conversation.last_message_at.isoformat()
            if conversation.last_message_at
            else None,
            "message_count": int(count or 0),
        }
        for conversation, count in rows
    ]


async def list_messages(db: AsyncSession, conversation_id: str, limit: int = 200) -> list[dict]:
    rows = (
        await db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.id.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": message.id,
            "role": message.role,
            "content": message.content,
            "image_count": message.image_count,
            "decision": message.decision,
            "created_at": message.created_at.isoformat(),
        }
        for message in reversed(rows)
    ]


async def set_conversation_auto_reply(
    db: AsyncSession, conversation_id: str, enabled: bool
) -> None:
    await db.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id)
        .values(auto_reply=enabled)
    )
    await db.commit()


# ── 转人工 ────────────────────────────────────────────────────────────────────


async def create_escalation(
    db: AsyncSession,
    *,
    account_id: str,
    conversation_id: str,
    contact: str,
    question: str,
    reason: str,
    trigger: str,
    confidence: float,
) -> Escalation:
    escalation = Escalation(
        account_id=account_id,
        conversation_id=conversation_id,
        contact=contact[:200],
        question=question,
        reason=reason,
        trigger=trigger,
        confidence=float(confidence),
    )
    db.add(escalation)
    await db.commit()
    await db.refresh(escalation)
    return escalation


async def has_escalation(db: AsyncSession, conversation_id: str) -> bool:
    """该会话是否触发过转本人（用于提示模型「本人可能已接手」）。"""
    found = await db.scalar(
        select(Escalation.id).where(Escalation.conversation_id == conversation_id).limit(1)
    )
    return found is not None


async def list_escalations(
    db: AsyncSession, *, account_id: str, status: str = "", limit: int = 50
) -> list[dict]:
    statement = (
        select(Escalation)
        .where(Escalation.account_id == account_id)
        .order_by(Escalation.created_at.desc())
        .limit(limit)
    )
    if status:
        statement = statement.where(Escalation.status == status)
    rows = (await db.scalars(statement)).all()
    return [
        {
            "id": item.id,
            "conversation_id": item.conversation_id,
            "contact": item.contact,
            "question": item.question,
            "reason": item.reason,
            "trigger": item.trigger,
            "confidence": item.confidence,
            "status": item.status,
            "notify_status": item.notify_status,
            "notify_detail": item.notify_detail,
            "created_at": item.created_at.isoformat(),
            "resolved_at": item.resolved_at.isoformat() if item.resolved_at else None,
        }
        for item in rows
    ]


async def get_escalation(
    db: AsyncSession, escalation_id: str, *, account_id: str
) -> Escalation | None:
    escalation = await db.get(Escalation, escalation_id)
    if escalation is None or escalation.account_id != account_id:
        return None
    return escalation


async def update_escalation_notify(
    db: AsyncSession, escalation_id: str, *, status: str, detail: str
) -> None:
    escalation = await db.get(Escalation, escalation_id)
    if escalation is None:
        return
    escalation.notify_status = status
    escalation.notify_detail = detail[:2000]
    await db.commit()


async def resolve_escalation(db: AsyncSession, escalation_id: str) -> Escalation | None:
    escalation = await db.get(Escalation, escalation_id)
    if escalation is None:
        return None
    escalation.status = "resolved"
    escalation.resolved_at = utcnow()
    await db.commit()
    await db.refresh(escalation)
    return escalation


async def escalation_stats(db: AsyncSession, *, account_id: str) -> dict:
    rows = (
        await db.execute(
            select(Escalation.status, func.count())
            .where(Escalation.account_id == account_id)
            .group_by(Escalation.status)
        )
    ).all()
    counts = {str(status): int(count) for status, count in rows}
    return {
        "pending": counts.get("pending", 0),
        "resolved": counts.get("resolved", 0),
        "total": sum(counts.values()),
    }


async def list_escalations_notify_failed(
    db: AsyncSession, *, account_id: str | None = None, hours: int = 24, limit: int = 20
) -> list[Escalation]:
    """近段时间内「已转本人但通知没发出去」的记录，用于补发通知与首页告警。"""
    cutoff = utcnow() - timedelta(hours=max(1, hours))
    conditions = [
        Escalation.status == "pending",
        Escalation.notify_status != "sent",
        Escalation.created_at >= cutoff,
    ]
    if account_id is not None:
        conditions.append(Escalation.account_id == account_id)
    return list(
        (
            await db.scalars(
                select(Escalation)
                .where(*conditions)
                .order_by(Escalation.created_at.desc())
                .limit(limit)
            )
        ).all()
    )


async def list_documents_missing_embeddings(db: AsyncSession, *, limit: int = 200) -> list[str]:
    """存在「没有向量」的切片的文档：入库时向量化失败，需要补算。"""
    return list(
        (
            await db.scalars(
                select(KbDocument.id)
                .join(KbChunk, KbChunk.document_id == KbDocument.id)
                .where(KbChunk.embedding.is_(None))
                .distinct()
                .limit(limit)
            )
        ).all()
    )


# ── 运行时状态 ────────────────────────────────────────────────────────────────


async def set_kv(db: AsyncSession, key: str, value: dict) -> None:
    payload = json.dumps(value, ensure_ascii=False)

    statement = sqlite_insert(KvState).values(key=key, value=payload)
    statement = statement.on_conflict_do_update(index_elements=["key"], set_={"value": payload})
    await db.execute(statement)
    await db.commit()


async def get_kv(db: AsyncSession, key: str) -> dict:
    # set_kv 走 Core upsert，不会同步 ORM 里已缓存的 KvState；这里强制用库里的最新值刷新，
    # 否则同一次请求内「先写后读」会读到旧配置。
    row = await db.scalar(
        select(KvState).where(KvState.key == key).execution_options(populate_existing=True)
    )
    if row is None or not row.value:
        return {}
    try:
        return json.loads(row.value)
    except json.JSONDecodeError:
        return {}


async def update_worker_heartbeat(db: AsyncSession, payload: dict) -> None:
    await set_kv(db, "worker_heartbeat", payload)


async def purge_retrieval_logs(db: AsyncSession, days: int) -> int:
    from datetime import timedelta

    cutoff = utcnow() - timedelta(days=max(1, days))
    result = await db.execute(delete(RetrievalLog).where(RetrievalLog.created_at < cutoff))
    await db.commit()
    return int(result.rowcount or 0)


async def purge_ingest_events(db: AsyncSession, days: int) -> int:
    from datetime import timedelta

    cutoff = utcnow() - timedelta(days=max(1, days))
    result = await db.execute(delete(IngestEvent).where(IngestEvent.created_at < cutoff))
    await db.commit()
    return int(result.rowcount or 0)


async def purge_messages(db: AsyncSession, days: int) -> int:
    """删除超过保留期的聊天原文。

    只删「已经压缩进长期记忆」的部分（message.id <= memory.until_message_id），
    没压缩过的旧消息一律保留，否则会丢上下文。
    """
    if days <= 0:
        return 0
    cutoff = utcnow() - timedelta(days=max(1, days))
    memory_until = (
        select(ConversationMemory.until_message_id)
        .where(ConversationMemory.conversation_id == Message.conversation_id)
        .scalar_subquery()
    )
    result = await db.execute(
        delete(Message).where(Message.created_at < cutoff, Message.id <= memory_until)
    )
    await db.commit()
    return int(result.rowcount or 0)


async def message_counters(db: AsyncSession, *, account_id: str) -> dict:
    now = utcnow()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    base = (
        select(func.count())
        .select_from(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.account_id == account_id)
    )
    incoming = await db.scalar(
        base.where(Message.role == "user", Message.created_at >= today_start)
    )
    replied = await db.scalar(
        base.where(Message.role == "assistant", Message.created_at >= today_start)
    )
    total_incoming = await db.scalar(base.where(Message.role == "user"))
    return {
        "incoming_today": int(incoming or 0),
        "replied_today": int(replied or 0),
        "incoming_total": int(total_incoming or 0),
    }
