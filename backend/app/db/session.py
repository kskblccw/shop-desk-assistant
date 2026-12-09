"""异步会话工厂（SQLite）与轻量 schema 迁移。"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import event, insert, inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.models import Account, Base, new_id, utcnow

_engine = None
_factory: async_sessionmaker[AsyncSession] | None = None

# 手写迁移的版本号（PRAGMA user_version），后续结构变更递增并在 _migrate 里分流
SCHEMA_VERSION = 2

# 需要按微信账号隔离的表
SCOPED_TABLES = (
    "kb_documents",
    "ingest_events",
    "conversations",
    "escalations",
    "retrieval_logs",
)
DEFAULT_ACCOUNT_NAME = "默认微信"


def _sqlite_pragmas(dbapi_conn, _record) -> None:
    """SQLite 并发调优：WAL 让读写不互斥，busy_timeout 避免瞬时锁直接报错。"""
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def engine():
    global _engine, _factory
    if _engine is None:
        settings = get_settings()
        settings.data_path.mkdir(parents=True, exist_ok=True)
        _engine = create_async_engine(settings.db_url, echo=False, future=True)
        event.listen(_engine.sync_engine, "connect", _sqlite_pragmas)
        _factory = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)
    return _engine


def session_factory() -> async_sessionmaker[AsyncSession]:
    engine()
    assert _factory is not None
    return _factory


def _table_names(sync_conn) -> list[str]:
    return inspect(sync_conn).get_table_names()


def _columns(sync_conn, table: str) -> list[str]:
    return [column["name"] for column in inspect(sync_conn).get_columns(table)]


def _create_all(sync_conn) -> None:
    Base.metadata.create_all(sync_conn)


async def _rebuild_conversations(conn) -> None:
    """旧版 conversations 的 contact 是唯一键，多账号会冲突，这里重建表结构。"""
    await conn.execute(text("PRAGMA legacy_alter_table=ON"))
    await conn.execute(text("ALTER TABLE conversations RENAME TO conversations_legacy"))
    # 索引名在 SQLite 内是全局的，重命名后仍在旧表上，必须先删掉再建新表
    await conn.execute(text("DROP INDEX IF EXISTS ix_conversations_contact"))
    await conn.execute(text("DROP INDEX IF EXISTS ix_conversations_last_message_at"))
    await conn.run_sync(_create_all)
    await conn.execute(
        text(
            "INSERT INTO conversations "
            "(id, account_id, contact, auto_reply, created_at, updated_at, last_message_at) "
            "SELECT id, '', contact, auto_reply, created_at, updated_at, last_message_at "
            "FROM conversations_legacy"
        )
    )
    await conn.execute(text("DROP TABLE conversations_legacy"))
    await conn.execute(text("PRAGMA legacy_alter_table=OFF"))


async def _migrate(conn) -> None:
    tables = set(await conn.run_sync(_table_names))
    if "conversations" in tables:
        columns = await conn.run_sync(lambda c: _columns(c, "conversations"))
        if "account_id" not in columns:
            await _rebuild_conversations(conn)

    tables = set(await conn.run_sync(_table_names))
    for table in SCOPED_TABLES:
        if table not in tables:
            continue
        columns = await conn.run_sync(lambda c, t=table: _columns(c, t))
        if "account_id" in columns:
            continue
        await conn.execute(
            text(f'ALTER TABLE {table} ADD COLUMN account_id VARCHAR(36) NOT NULL DEFAULT ""')
        )

    # 确保至少有一个账号，并把历史数据挂到默认账号下
    existing = (await conn.execute(text("SELECT id FROM accounts ORDER BY created_at LIMIT 1"))).first()
    if existing is None:
        account_id = new_id()
        now = utcnow()
        await conn.execute(
            insert(Account).values(
                id=account_id,
                name=DEFAULT_ACCOUNT_NAME,
                wechat_id="",
                note="首次使用自动创建",
                created_at=now,
                updated_at=now,
            )
        )
    else:
        account_id = existing[0]
    for table in SCOPED_TABLES:
        if table in set(await conn.run_sync(_table_names)):
            await conn.execute(
                text(f'UPDATE {table} SET account_id = :aid WHERE account_id IS NULL OR account_id = \'\''),
                {"aid": account_id},
            )

    # 记录结构版本，后续变更可以按版本分流（PRAGMA 不支持绑定参数）
    await conn.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))


async def init_db() -> None:
    async with engine().begin() as conn:
        await conn.run_sync(_create_all)
        await _migrate(conn)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with session_factory()() as session:
        yield session


async def dispose_db() -> None:
    global _engine, _factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _factory = None
