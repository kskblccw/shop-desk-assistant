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
_SENTENCE_ENDS = "。！？!?；;\n"
# 一条消息最多拆成几个查询；再多会明显拉长检索耗时
MAX_QUERY_COUNT = 3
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


def _rrf_fuse_groups(groups: list[tuple[str, list[Hit]]], *, limit: int) -> list[Hit]:
    """按排名做 RRF 融合。多 query 召回时把每个 query 的关键词/向量排名都放进 groups。"""
    settings = get_settings()
    k = max(1, settings.rag_rrf_k)
    weights = {"vector": settings.rag_vector_weight, "keyword": settings.rag_keyword_weight}
    fused: dict[int, float] = {}
    best: dict[int, Hit] = {}
    sources: dict[int, set[str]] = {}

    for source, hits in groups:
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


async def _rank(
    snapshot: _IndexSnapshot,
    query: str,
    *,
    candidates: int,
    threshold: float,
    embed_timeout: float | None = None,
) -> tuple[list[Hit], list[Hit]]:
    """单个查询的关键词排名与向量排名。"""
    keyword_hits: list[Hit] = []
    for index, score in snapshot.bm25.search(query, candidates):
        chunk_id, document_id, title, content, _embedding, created_at = snapshot.rows[index]
        keyword_hits.append(
            Hit(chunk_id, document_id, title, content, score, ("keyword",), created_at)
        )

    vector_hits: list[Hit] = []
    if snapshot.vector_matrix is not None:
        query_vector = await _embed_query(query, embed_timeout)
        if query_vector.size and query_vector.size == snapshot.vector_matrix.shape[1]:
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
    return keyword_hits, vector_hits


async def _embed_query(query: str, timeout: float | None) -> np.ndarray:
    """查询向量算不出来（超时、服务异常）时返回空数组，本次只走关键词召回。"""
    call = embeddings.embed_query(query)
    try:
        raw = await (asyncio.wait_for(call, timeout=timeout) if timeout is not None else call)
    except Exception:  # noqa: BLE001 - 向量服务故障不能打断回复
        log.warning("embed_query_failed_fallback_keyword")
        return np.asarray([], dtype=np.float32)
    return np.asarray(raw or [], dtype=np.float32)


async def search_multi(
    db: AsyncSession,
    queries: list[str],
    *,
    account_id: str,
    top_k: int | None = None,
    min_vector_score: float | None = None,
    with_log: bool = True,
    embed_timeout: float | None = None,
) -> list[Hit]:
    """多 query 召回：一条消息问了几件事，就分别检索再融合排名。

    单 query 只会命中其中一个意图，多意图问题因此经常漏召回；这里让每个 query
    各自出排名，最后统一做 RRF，避免某个意图被另一个意图的高分词挤掉。
    """
    started = time.perf_counter()
    clean: list[str] = []
    for raw in queries or []:
        text = str(raw or "").strip()
        if text and text not in clean:
            clean.append(text)
    clean = clean[:MAX_QUERY_COUNT]
    if not clean:
        return []

    settings = get_settings()
    limit = top_k or settings.rag_top_k
    candidates = max(limit, settings.rag_candidates)
    threshold = (
        settings.rag_min_vector_score if min_vector_score is None else min_vector_score
    )
    snapshot = await _get_snapshot(db, account_id)

    groups: list[tuple[str, list[Hit]]] = []
    # 查询向量共用一段时间预算：向量服务变慢时不能把整条回复链拖到超时
    embed_deadline = (time.monotonic() + embed_timeout) if embed_timeout else None
    for text in clean:
        left = max(0.0, embed_deadline - time.monotonic()) if embed_deadline else None
        keyword_hits, vector_hits = await _rank(
            snapshot,
            text,
            candidates=candidates,
            threshold=threshold,
            embed_timeout=left,
        )
        groups.append(("keyword", keyword_hits))
        groups.append(("vector", vector_hits))

    hits = _rrf_fuse_groups(groups, limit=limit)
    if settings.rag_min_score > 0:
        hits = [hit for hit in hits if hit.score >= settings.rag_min_score]

    if with_log:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        try:
            await repo.add_retrieval_log(
                db,
                account_id=account_id,
                query=" | ".join(clean)[:400],
                top_score=hits[0].score if hits else 0.0,
                hits=len(hits),
                elapsed_ms=elapsed_ms,
            )
        except Exception:  # noqa: BLE001 - 日志失败不影响主链路
            log.exception("retrieval_log_failed")
    return hits


async def search(
    db: AsyncSession,
    query: str,
    *,
    account_id: str,
    top_k: int | None = None,
    min_vector_score: float | None = None,
    with_log: bool = True,
) -> list[Hit]:
    return await search_multi(
        db,
        [query],
        account_id=account_id,
        top_k=top_k,
        min_vector_score=min_vector_score,
        with_log=with_log,
    )


def _fit_body(text: str, limit: int) -> str:
    """把片段正文压到字数上限内，尽量在句末截断，不切半句。"""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    window = text[:limit]
    cut = max(window.rfind(mark) for mark in _SENTENCE_ENDS)
    if cut >= int(limit * 0.5):
        return window[: cut + 1].rstrip()
    return window.rstrip() + "…"


def format_context(hits: list[Hit], *, max_chars: int | None = None) -> str:
    if not hits:
        return ""
    settings = get_settings()
    budget = max_chars or settings.rag_max_context_chars
    separator = "\n\n---\n\n"
    lines: list[str] = []
    used = 0
    total = len(hits)
    for index, hit in enumerate(hits, start=1):
        # 剩余字数在剩余片段之间平分：否则排在后面的片段会被硬截得只剩半句，
        # 一条消息问几件事时，排在第三件的知识就读不全
        left = total - index + 1
        allowance = (budget - used) // left
        stamp = local_time(hit.created_at)
        stamp_text = f"（入库时间：{stamp}）" if stamp else ""
        header = f"[{index}] 《{hit.title}》{stamp_text}\n"
        body = _fit_body(hit.content.strip(), allowance - len(header))
        if not body:
            break
        block = header + body
        lines.append(block)
        used += len(block) + len(separator)
    return separator.join(lines)
