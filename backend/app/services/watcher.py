"""知识库自动入库：监听本地投递目录，新文件静默入库（clawbot 直接入库，这里作为兜底）。"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.models import IngestEvent
from app.db.session import session_factory
from app.rag import indexer, parsers
from app.services import accounts

log = get_logger("watcher")

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "models", "sessions", "logs"}
# path -> (mtime, size, sha256)；避免每轮重复读取大文件做哈希
_file_cache: dict[str, tuple[float, int, str]] = {}
_task: asyncio.Task | None = None
_last_scan_at: datetime | None = None


def _iter_files(root: Path):
    try:
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            try:
                relative_parts = path.relative_to(root).parts
            except ValueError:
                continue
            if any(part in _SKIP_DIRS or part.startswith(".") for part in relative_parts):
                continue
            if parsers.is_supported(path):
                yield path
    except OSError:
        return


def _parse_at(value: object) -> float:
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return 0.0


async def scan_once(*, trigger: str = "watch", baseline_missing: bool = True) -> dict:
    """扫描一轮并入库新文件。首次运行时把当时已有的历史文件记为基线，不批量灌库。"""
    global _last_scan_at
    settings = get_settings()
    stats = {"scanned": 0, "ingested": 0, "duplicated": 0, "failed": 0, "skipped": 0}
    now = datetime.now()
    now_ts = now.timestamp()

    async with session_factory()() as db:
        account = await accounts.active_account(db)
        for root in settings.watch_dirs:
            if not root.exists():
                continue
            is_inbox = root == settings.inbox_dir
            baseline_key = f"watch_baseline_at:{account.id}:{root}"
            baseline = await repo.get_kv(db, baseline_key)
            baseline_ts = _parse_at(baseline.get("at")) if baseline else 0.0
            if baseline_ts <= 0:
                baseline_ts = now_ts
                if baseline_missing:
                    await repo.set_kv(
                        db,
                        baseline_key,
                        {"at": now.isoformat(timespec="seconds")},
                    )

            processed = 0
            for path in _iter_files(root):
                if processed >= 15:
                    break
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if stat.st_size <= 0 or stat.st_size > settings.max_upload_bytes:
                    continue
                # 首次接管目录时，历史文件不自动灌入知识库；投递目录除外
                if not is_inbox and stat.st_mtime < baseline_ts:
                    stats["skipped"] += 1
                    continue
                stats["scanned"] += 1

                cached = _file_cache.get(f"{account.id}:{path}")
                if cached and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
                    continue

                # 读文件与哈希是同步 IO，放进线程里跑，避免卡住后端的其它请求
                try:
                    raw = await asyncio.to_thread(path.read_bytes)
                except OSError:
                    continue
                digest = await asyncio.to_thread(hashlib.sha256, raw)
                digest = digest.hexdigest()
                _file_cache[f"{account.id}:{path}"] = (stat.st_mtime, stat.st_size, digest)

                seen = await db.scalar(
                    select(IngestEvent.id)
                    .where(IngestEvent.sha256 == digest, IngestEvent.account_id == account.id)
                    .limit(1)
                )
                if seen is not None:
                    continue

                document, message = await indexer.ingest_bytes(
                    db,
                    account_id=account.id,
                    file_name=path.name,
                    raw=raw,
                    source="phone" if not is_inbox else "inbox",
                    source_ref=str(path),
                )
                processed += 1
                if document is not None and not message:
                    stats["ingested"] += 1
                    await repo.add_ingest_event(
                        db,
                        account_id=account.id,
                        file_name=path.name,
                        file_path=str(path),
                        sha256=digest,
                        status="ok",
                        message=f"已入库：《{document.title}》{document.chunk_count} 段",
                        document_id=document.id,
                        trigger=trigger,
                    )
                    log.info("kb_auto_ingested file=%s chunks=%s", path.name, document.chunk_count)
                elif document is not None:
                    stats["duplicated"] += 1
                    await repo.add_ingest_event(
                        db,
                        account_id=account.id,
                        file_name=path.name,
                        file_path=str(path),
                        sha256=digest,
                        status="duplicate",
                        message=message,
                        document_id=document.id,
                        trigger=trigger,
                    )
                else:
                    stats["failed"] += 1
                    await repo.add_ingest_event(
                        db,
                        account_id=account.id,
                        file_name=path.name,
                        file_path=str(path),
                        sha256=digest,
                        status="failed",
                        message=message,
                        trigger=trigger,
                    )

    _last_scan_at = datetime.now()
    return stats


async def _loop() -> None:
    settings = get_settings()
    interval = max(5, settings.kb_watch_interval_seconds)
    await asyncio.sleep(3)
    while True:
        try:
            stats = await scan_once()
            if stats["ingested"] or stats["failed"]:
                log.info("kb_watch_round %s", stats)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 后台任务不能因单轮异常退出
            log.exception("kb_watch_round_failed")
        await asyncio.sleep(interval)


def start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop(), name="kb-watcher")


async def stop() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        try:
            await _task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _task = None


def last_scan_at() -> str | None:
    return _last_scan_at.isoformat() if _last_scan_at else None
