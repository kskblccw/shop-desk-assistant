"""知识库入库：解析 → 切片 → 向量化 → 落库，并热更新检索缓存。"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.models import KbDocument
from app.rag import embeddings, parsers, retriever
from app.rag.chunking import split_text

log = get_logger("indexer")

CHUNK_SIZE = 650
CHUNK_OVERLAP = 60


async def _index_document(db: AsyncSession, document: KbDocument) -> KbDocument:
    chunks = split_text(document.content, CHUNK_SIZE, CHUNK_OVERLAP)
    vectors = await embeddings.embed_documents(chunks)
    if len(vectors) != len(chunks):
        vectors = [None] * len(chunks)  # type: ignore[list-item]

    payload: list[tuple[int, str, bytes | None]] = []
    for index, content in enumerate(chunks):
        vector = vectors[index] if index < len(vectors) else None
        payload.append((index, content, repo.embedding_to_bytes(vector or [])))
    await repo.replace_chunks(db, document.id, payload)
    retriever.invalidate_cache(document.account_id)
    return document


async def ingest_text(
    db: AsyncSession,
    *,
    account_id: str,
    title: str,
    content: str,
    source: str = "note",
    source_ref: str = "",
    doc_type: str = "note",
) -> tuple[KbDocument | None, str]:
    clean = (content or "").strip()
    if not clean:
        return None, "内容为空"
    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()
    existing = await repo.find_document_by_hash(db, digest, account_id=account_id)
    if existing is not None:
        return existing, "已存在（按内容去重）"

    document = await repo.create_document(
        db,
        account_id=account_id,
        title=title or "未命名笔记",
        content=clean,
        source=source,
        source_ref=source_ref,
        doc_type=doc_type,
        sha256=digest,
    )
    await _index_document(db, document)
    await db.refresh(document)
    return document, ""


async def ingest_bytes(
    db: AsyncSession,
    *,
    account_id: str,
    file_name: str,
    raw: bytes,
    source: str = "upload",
    source_ref: str = "",
) -> tuple[KbDocument | None, str]:
    settings = get_settings()
    if len(raw) > settings.max_upload_bytes:
        return None, f"文件超过 {settings.kb_max_file_mb}MB 限制"

    suffix = Path(file_name).suffix.lower()
    if suffix not in parsers.SUPPORTED_EXTS:
        return None, f"不支持的格式 {suffix or '(无扩展名)'}"

    digest = hashlib.sha256(raw).hexdigest()
    existing = await repo.find_document_by_hash(db, digest, account_id=account_id)
    if existing is not None:
        return existing, "已存在（按内容去重）"

    try:
        # docx / pdf 解析是同步的耗时操作，放进线程里跑，避免卡住后端的其它请求
        text = await asyncio.to_thread(parsers.extract_from_bytes, file_name, raw)
    except Exception as exc:  # noqa: BLE001 - 第三方解析库异常需回传给前端
        log.exception("parse_failed file=%s", file_name)
        return None, f"解析失败：{exc}"

    if not (text or "").strip():
        return None, "未能从文件中提取到文字（可能为扫描件/纯图片 PDF）"

    document = await repo.create_document(
        db,
        account_id=account_id,
        title=Path(file_name).stem,
        content=text,
        source=source,
        source_ref=source_ref or file_name,
        doc_type="document",
        sha256=digest,
    )
    await _index_document(db, document)
    await db.refresh(document)
    return document, ""


async def ingest_path(
    db: AsyncSession,
    path: Path,
    *,
    account_id: str,
    source: str = "phone",
) -> tuple[KbDocument | None, str]:
    if not path.exists() or not path.is_file():
        return None, "文件不存在"
    settings = get_settings()
    if path.stat().st_size > settings.max_upload_bytes:
        return None, f"文件超过 {settings.kb_max_file_mb}MB 限制"
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return None, f"读取失败：{exc}"
    return await ingest_bytes(
        db,
        account_id=account_id,
        file_name=path.name,
        raw=raw,
        source=source,
        source_ref=str(path),
    )


async def update_document(
    db: AsyncSession,
    document_id: str,
    *,
    account_id: str,
    title: str,
    content: str,
) -> tuple[KbDocument | None, str]:
    """就地修改文档标题与正文，并重新切片、向量化，立即生效。"""
    document = await repo.get_document(db, document_id, account_id=account_id)
    if document is None:
        return None, "文档不存在"
    clean = (content or "").strip()
    if not clean:
        return None, "内容为空"

    digest = hashlib.sha256(clean.encode("utf-8")).hexdigest()
    duplicated = await repo.find_document_by_hash(db, digest, account_id=account_id)
    message = ""
    if duplicated is not None and duplicated.id != document.id:
        message = f"已保存（正文与《{duplicated.title}》完全相同）"

    document.title = (title or "").strip()[:240] or "未命名笔记"
    document.content = clean
    document.sha256 = digest
    document.char_count = len(clean)
    await db.commit()
    await db.refresh(document)
    await _index_document(db, document)
    await db.refresh(document)
    return document, message


async def backfill_embeddings(db: AsyncSession) -> int:
    """给入库时向量化失败的文档补算向量，否则这些切片只能被关键词召回。

    每轮最多处理 limit 份文档，剩下的留给下一轮清理任务。
    """
    if not embeddings.is_configured():
        return 0
    document_ids = await repo.list_documents_missing_embeddings(db)
    backfilled = 0
    for document_id in document_ids:
        document = await db.get(KbDocument, document_id)
        if document is None:
            continue
        await _index_document(db, document)
        backfilled += 1
    if backfilled:
        log.info("embedding_backfilled documents=%s", backfilled)
    return backfilled


async def reindex_document(db: AsyncSession, document_id: str) -> KbDocument | None:
    document = await repo.get_document(db, document_id)
    if document is None:
        return None
    return await _index_document(db, document)


async def reindex_all(db: AsyncSession, *, account_id: str) -> dict:
    documents, _total = await repo.list_documents(
        db, account_id=account_id, page=1, page_size=10000
    )
    chunks = 0
    for document in documents:
        await _index_document(db, document)
        await db.refresh(document)
        chunks += document.chunk_count
    return {"documents": len(documents), "chunks": chunks}


async def delete_document(db: AsyncSession, document_id: str, *, account_id: str) -> bool:
    deleted = await repo.delete_documents(db, [document_id], account_id=account_id)
    if deleted:
        retriever.invalidate_cache(account_id)
    return bool(deleted)
