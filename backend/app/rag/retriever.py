"""混合检索：BM25 关键词 + 向量语义，RRF 融合。

个人知识库规模有限，向量走内存 cosine、关键词走进程内 BM25，
避免引入 Milvus/ES；接口与 new ecommerce_cs 的双路召回保持一致。
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.timefmt import local_time
from app.db import repositories as repo
from app.db.models import KbChunk, KbDocument
from app.rag import embeddings

log = get_logger("retriever")

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_RE = re.compile(r"[a-zA-Z0-9_]{2,}")
_STOP_TERMS = {
    "你好",
    "我们",
    "你们",
    "他们",
    "这个",
    "那个",
    "什么",
    "怎么",
    "可以",
    "是否",
    "如何",
    "哪些",
    "哪个",
    "多少",
    "请问",
    "帮我",
    "一下",
    "没有",
    "就是",
    "不是",
    "然后",
    "现在",
    "今天",
    "明天",
}


@dataclass
class Hit:
    chunk_id: int
    document_id: str
    title: str
    content: str
    score: float
    sources: tuple[str, ...] = ()
    created_at: datetime | None = None

    def to_dict(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "title": self.title,
            "content": self.content,
            "score": round(self.score, 5),
            "sources": list(self.sources),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


def tokenize(text: str) -> list[str]:
    lowered = (text or "").lower()
    tokens: list[str] = []
    for run in _CJK_RE.findall(lowered):
        if len(run) <= 8:
            tokens.append(run)
        for index in range(len(run) - 1):
            tokens.append(run[index : index + 2])
    for word in _ASCII_RE.findall(lowered):
        tokens.append(word)
    return [token for token in tokens if token not in _STOP_TERMS]


class _BM25:
    def __init__(self, rows: list[tuple[int, str, str, str]]):
        self.chunk_ids: list[int] = []
        self.doc_ids: list[str] = []
        self.titles: list[str] = []
        self.contents: list[str] = []
        self.term_freq: list[dict[str, int]] = []
        self.doc_freq: dict[str, int] = {}
        self.lengths: list[int] = []

        for chunk_id, document_id, title, content in rows:
            tokens = tokenize(f"{title} {title} {content}")
            frequencies: dict[str, int] = {}
            for token in tokens:
                frequencies[token] = frequencies.get(token, 0) + 1
            for token in frequencies:
                self.doc_freq[token] = self.doc_freq.get(token, 0) + 1
            self.chunk_ids.append(chunk_id)
            self.doc_ids.append(document_id)
            self.titles.append(title)
            self.contents.append(content)
            self.term_freq.append(frequencies)
            self.lengths.append(max(1, len(tokens)))

        self.total = len(self.chunk_ids)
        self.avg_length = (sum(self.lengths) / self.total) if self.total else 0.0

    def search(self, query: str, limit: int) -> list[tuple[int, float]]:
        if not self.total:
            return []
        terms = list(dict.fromkeys(tokenize(query)))[:12]
        if not terms:
            return []
        k1, b = 1.5, 0.75
        scored: list[tuple[int, float]] = []
        for index in range(self.total):
            frequencies = self.term_freq[index]
            length = self.lengths[index]
            score = 0.0
            for term in terms:
                tf = frequencies.get(term, 0)
                if tf == 0:
                    continue
                df = self.doc_freq.get(term, 0)
                idf = math.log(1 + (self.total - df + 0.5) / (df + 0.5))
                denominator = tf + k1 * (1 - b + b * length / self.avg_length)
                score += idf * tf * (k1 + 1) / denominator
            if score > 0:
                scored.append((index, score))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:limit]


@dataclass
class _IndexSnapshot:
    version: tuple[int, int, int]
    bm25: _BM25
    rows: list[tuple[int, str, str, str, bytes | None, datetime | None]]
    vector_matrix: np.ndarray | None
    vector_rows: list[int]


_cache: dict[str, _IndexSnapshot] = {}
_lock = asyncio.Lock()


async def _kb_version(db: AsyncSession, account_id: str) -> tuple[int, int, int]:
    chunk_count = await db.scalar(
        select(func.count())
        .select_from(KbChunk)
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbDocument.account_id == account_id)
    )
    max_id = await db.scalar(
        select(func.coalesce(func.max(KbChunk.id), 0))
        .select_from(KbChunk)
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbDocument.account_id == account_id)
    )
    enabled_docs = await db.scalar(
        select(func.count())
        .select_from(KbDocument)
        .where(KbDocument.account_id == account_id, KbDocument.enabled.is_(True))
    )
    return int(chunk_count or 0), int(max_id or 0), int(enabled_docs or 0)


async def _build_snapshot(
    db: AsyncSession, version: tuple[int, int, int], account_id: str
) -> _IndexSnapshot:
    rows = await repo.list_chunks(db, account_id=account_id, enabled_only=True)
    bm25 = _BM25([(row[0], row[1], row[2], row[3]) for row in rows])

    vector_indices = [index for index, row in enumerate(rows) if row[4]]
    matrix: np.ndarray | None = None
    if vector_indices:
        vectors = [repo.bytes_to_embedding(rows[index][4]) for index in vector_indices]
        valid = [vector for vector in vectors if vector is not None]
        if valid and len(valid) == len(vector_indices):
            matrix = np.vstack(valid)
            norms = np.linalg.norm(matrix, axis=1)
            norms[norms == 0] = 1e-9
            matrix = matrix / norms[:, None]
    return _IndexSnapshot(
        version=version,
        bm25=bm25,
        rows=rows,
        vector_matrix=matrix,
        vector_rows=vector_indices,
    )


async def _get_snapshot(db: AsyncSession, account_id: str) -> _IndexSnapshot:
    version = await _kb_version(db, account_id)
    cached = _cache.get(account_id)
    if cached is not None and cached.version == version:
        return cached
    async with _lock:
        cached = _cache.get(account_id)
        if cached is not None and cached.version == version:
            return cached
        snapshot = await _build_snapshot(db, version, account_id)
        _cache[account_id] = snapshot
        return snapshot


def invalidate_cache(account_id: str | None = None) -> None:
    if account_id is None:
        _cache.clear()
    else:
        _cache.pop(account_id, None)


def _rrf_fuse(
    bm25_hits: list[Hit],
    vector_hits: list[Hit],
    *,
    limit: int,
) -> list[Hit]:
    settings = get_settings()
    k = max(1, settings.rag_rrf_k)
    weights = {"vector": settings.rag_vector_weight, "keyword": settings.rag_keyword_weight}
    fused: dict[int, float] = {}
    best: dict[int, Hit] = {}
    sources: dict[int, set[str]] = {}

    for source, hits in (("vector", vector_hits), ("keyword", bm25_hits)):
        weight = weights.get(source, 1.0)
        for rank, hit in enumerate(hits, start=1):
            fused[hit.chunk_id] = fused.get(hit.chunk_id, 0.0) + weight / (k + rank)
            sources.setdefault(hit.chunk_id, set()).add(source)
            if hit.chunk_id not in best or source == "vector":
                best[hit.chunk_id] = hit

    ordered = sorted(fused.items(), key=lambda item: item[1], reverse=True)
    results: list[Hit] = []
    for chunk_id, score in ordered[: max(1, limit)]:
        base = best[chunk_id]
        results.append(
            Hit(
                chunk_id=chunk_id,
                document_id=base.document_id,
                title=base.title,
                content=base.content,
                score=score,
                sources=tuple(sorted(sources[chunk_id])),
                created_at=base.created_at,
            )
        )
    return results


async def search(
    db: AsyncSession,
    query: str,
    *,
    account_id: str,
    top_k: int | None = None,
    min_vector_score: float | None = None,
    with_log: bool = True,
) -> list[Hit]:
    started = time.perf_counter()
    clean = (query or "").strip()
    if not clean:
        return []

    settings = get_settings()
    limit = top_k or settings.rag_top_k
    candidates = max(limit, settings.rag_candidates)
    threshold = (
        settings.rag_min_vector_score if min_vector_score is None else min_vector_score
    )
    snapshot = await _get_snapshot(db, account_id)

    keyword_hits: list[Hit] = []
    for index, score in snapshot.bm25.search(clean, candidates):
        chunk_id, document_id, title, content, _embedding, created_at = snapshot.rows[index]
        keyword_hits.append(
            Hit(chunk_id, document_id, title, content, score, ("keyword",), created_at)
        )

    vector_hits: list[Hit] = []
    if snapshot.vector_matrix is not None:
        query_vector = np.asarray(await embeddings.embed_query(clean), dtype=np.float32)
        if query_vector.size == snapshot.vector_matrix.shape[1]:
            norm = float(np.linalg.norm(query_vector)) or 1e-9
            scores = snapshot.vector_matrix @ (query_vector / norm)
            order = np.argsort(scores)[::-1][:candidates]
            for position in order:
                similarity = float(scores[int(position)])
                # 只保留语义上足够接近的片段；无关内容不塞进提示词，避免冒充知识库依据
                if similarity <= 0 or similarity < threshold:
                    continue
                row_index = snapshot.vector_rows[int(position)]
                chunk_id, document_id, title, content, _embedding, created_at = snapshot.rows[row_index]
                vector_hits.append(
                    Hit(chunk_id, document_id, title, content, similarity, ("vector",), created_at)
                )

    hits = _rrf_fuse(keyword_hits, vector_hits, limit=limit)
    if settings.rag_min_score > 0:
        hits = [hit for hit in hits if hit.score >= settings.rag_min_score]

    if with_log:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        try:
            await repo.add_retrieval_log(
                db,
                account_id=account_id,
                query=clean,
                top_score=hits[0].score if hits else 0.0,
                hits=len(hits),
                elapsed_ms=elapsed_ms,
            )
        except Exception:  # noqa: BLE001 - 日志失败不影响主链路
            log.exception("retrieval_log_failed")
    return hits


def format_context(hits: list[Hit], *, max_chars: int | None = None) -> str:
    if not hits:
        return ""
    settings = get_settings()
    budget = max_chars or settings.rag_max_context_chars
    lines: list[str] = []
    used = 0
    for index, hit in enumerate(hits, start=1):
        stamp = local_time(hit.created_at)
        stamp_text = f"（入库时间：{stamp}）" if stamp else ""
        block = f"[{index}] 《{hit.title}》{stamp_text}\n{hit.content.strip()}"
        if used + len(block) > budget:
            remaining = budget - used
            if remaining > 80:
                lines.append(block[:remaining].rstrip() + "…")
            break
        lines.append(block)
        used += len(block)
    return "\n\n---\n\n".join(lines)
