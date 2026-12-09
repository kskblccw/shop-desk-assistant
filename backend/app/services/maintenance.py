"""定期清理：clawbot 缓存文件、检索日志与入库事件。

日志文件本身由 RotatingFileHandler 与 vendor 的按大小轮转控制。
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.session import session_factory
from app.rag import indexer

log = get_logger("maintenance")

_task: asyncio.Task | None = None
_last_run: str = ""


def _clean_files(directory, keep_days: int) -> int:
    if not directory.exists():
        return 0
    cutoff = time.time() - keep_days * 86400
    removed = 0
    for path in directory.iterdir():
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


async def run_once() -> dict:
    global _last_run
    settings = get_settings()
    removed_files = _clean_files(settings.clawbot_files_dir, settings.clawbot_file_retention_days)

    async with session_factory()() as db:
        removed_logs = await repo.purge_retrieval_logs(db, settings.retrieval_log_retention_days)
        removed_events = await repo.purge_ingest_events(db, settings.ingest_event_retention_days)
        # 回执只需覆盖「消息被反复上报」的窗口，保留 2 天足够
        removed_acks = await repo.purge_message_acks(db, 48)
        removed_messages = await repo.purge_messages(db, settings.message_retention_days)
        # 入库时向量化失败的文档在这里补算向量
        backfilled_documents = await indexer.backfill_embeddings(db)

    _last_run = datetime.now().isoformat(timespec="seconds")
    result = {
        "clawbot_files": removed_files,
        "retrieval_logs": removed_logs,
        "ingest_events": removed_events,
        "message_acks": removed_acks,
        "messages": removed_messages,
        "backfilled_documents": backfilled_documents,
    }
    if any(result.values()):
        log.info("maintenance_round %s", result)
    return result


async def _loop() -> None:
    interval = max(30, get_settings().maintenance_interval_minutes) * 60
    await asyncio.sleep(30)
    while True:
        try:
            await run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 清理失败不能影响主服务
            log.exception("maintenance_failed")
        await asyncio.sleep(interval)


def start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop(), name="maintenance")


async def stop() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        try:
            await _task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _task = None


def last_run() -> str:
    return _last_run
