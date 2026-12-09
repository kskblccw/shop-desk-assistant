"""知识库管理：上传、笔记、检索测试、重建、入库日志（按当前微信账号隔离）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import repositories as repo
from app.db.session import get_db
from app.rag import indexer, retriever
from app.schemas import DocumentUpdateIn, SearchIn, TextDocIn, ToggleIn
from app.services import accounts, watcher

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def _doc_view(document) -> dict:
    return {
        "id": document.id,
        "title": document.title,
        "source": document.source,
        "source_ref": document.source_ref,
        "doc_type": document.doc_type,
        "enabled": document.enabled,
        "chunk_count": document.chunk_count,
        "char_count": document.char_count,
        "preview": (document.content or "")[:160],
        "created_at": document.created_at.isoformat(),
        "updated_at": document.updated_at.isoformat(),
    }


@router.get("/documents")
async def list_documents(
    keyword: str = Query(default=""),
    source: str = Query(default=""),
    enabled: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> dict:
    account = await accounts.active_account(db)
    documents, total = await repo.list_documents(
        db,
        account_id=account.id,
        keyword=keyword,
        source=source,
        enabled=enabled,
        page=page,
        page_size=page_size,
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "account_id": account.id,
        "items": [_doc_view(document) for document in documents],
    }


@router.post("/documents", status_code=201)
async def create_text_document(payload: TextDocIn, db: AsyncSession = Depends(get_db)) -> dict:
    account = await accounts.active_account(db)
    document, message = await indexer.ingest_text(
        db,
        account_id=account.id,
        title=payload.title,
        content=payload.content,
        source="note",
        doc_type="note",
    )
    if document is None:
        raise HTTPException(status_code=400, detail=message)
    return {"document": _doc_view(document), "message": message or "已入库"}


@router.post("/upload", status_code=201)
async def upload_documents(
    files: list[UploadFile] = File(...),
    db: AsyncSession = Depends(get_db),
) -> dict:
    account = await accounts.active_account(db)
    results = []
    for upload in files:
        raw = await upload.read()
        document, message = await indexer.ingest_bytes(
            db, account_id=account.id, file_name=upload.filename or "未命名", raw=raw, source="upload"
        )
        if document is None:
            await repo.add_ingest_event(
                db,
                account_id=account.id,
                file_name=upload.filename or "未命名",
                file_path="",
                sha256="",
                status="failed",
                message=message,
                trigger="upload",
            )
            results.append({"file": upload.filename, "ok": False, "message": message})
            continue
        await repo.add_ingest_event(
            db,
            account_id=account.id,
            file_name=upload.filename or "未命名",
            file_path="",
            sha256=document.sha256,
            status="ok" if not message else "duplicate",
            message=message or f"已入库：《{document.title}》{document.chunk_count} 段",
            document_id=document.id,
            trigger="upload",
        )
        results.append(
            {
                "file": upload.filename,
                "ok": True,
                "message": message or f"已入库：{document.chunk_count} 段",
                "document": _doc_view(document),
            }
        )
    return {"results": results}


@router.get("/documents/{document_id}")
async def get_document(document_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    account = await accounts.active_account(db)
    document = await repo.get_document(db, document_id, account_id=account.id)
    if document is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    return {"document": {**_doc_view(document), "content": document.content}}


@router.put("/documents/{document_id}")
async def update_document(
    document_id: str, payload: DocumentUpdateIn, db: AsyncSession = Depends(get_db)
) -> dict:
    account = await accounts.active_account(db)
    document, message = await indexer.update_document(
        db,
        document_id,
        account_id=account.id,
        title=payload.title,
        content=payload.content,
    )
    if document is None:
        code = 404 if message == "文档不存在" else 400
        raise HTTPException(status_code=code, detail=message)
    return {"document": _doc_view(document), "message": message or "已保存并重新索引"}


@router.patch("/documents/{document_id}")
async def toggle_document(
    document_id: str, payload: ToggleIn, db: AsyncSession = Depends(get_db)
) -> dict:
    account = await accounts.active_account(db)
    document = await repo.set_document_enabled(
        db, document_id, payload.enabled, account_id=account.id
    )
    if document is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    return {"document": _doc_view(document)}


@router.delete("/documents/{document_id}")
async def delete_document(document_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    account = await accounts.active_account(db)
    if not await indexer.delete_document(db, document_id, account_id=account.id):
        raise HTTPException(status_code=404, detail="文档不存在")
    return {"deleted": document_id}


@router.post("/search")
async def search(payload: SearchIn, db: AsyncSession = Depends(get_db)) -> dict:
    account = await accounts.active_account(db)
    hits = await retriever.search(
        db, payload.query, account_id=account.id, top_k=payload.top_k
    )
    return {
        "query": payload.query,
        "context": retriever.format_context(hits),
        "results": [hit.to_dict() for hit in hits],
    }


@router.post("/reindex")
async def reindex(db: AsyncSession = Depends(get_db)) -> dict:
    account = await accounts.active_account(db)
    stats = await indexer.reindex_all(db, account_id=account.id)
    return {"message": "重建完成", **stats}


@router.get("/stats")
async def stats(db: AsyncSession = Depends(get_db)) -> dict:
    account = await accounts.active_account(db)
    return await repo.knowledge_stats(db, account_id=account.id)


@router.get("/ingest-events")
async def ingest_events(
    limit: int = Query(default=30, ge=1, le=200), db: AsyncSession = Depends(get_db)
) -> dict:
    account = await accounts.active_account(db)
    events = await repo.list_ingest_events(db, account_id=account.id, limit=limit)
    return {
        "items": [
            {
                "id": event.id,
                "file_name": event.file_name,
                "file_path": event.file_path,
                "status": event.status,
                "message": event.message,
                "trigger": event.trigger,
                "created_at": event.created_at.isoformat(),
            }
            for event in events
        ]
    }


@router.post("/scan")
async def scan_now(db: AsyncSession = Depends(get_db)) -> dict:
    stats = await watcher.scan_once(trigger="manual", baseline_missing=False)
    return {"message": "扫描完成", **stats}
