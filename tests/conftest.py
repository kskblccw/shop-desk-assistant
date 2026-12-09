"""测试公共夹具：临时数据目录、临时微信配置、隔离的 SQLite。

所有夹具都把路径重定向到 tmp_path，确保测试不会碰到真实的
data/attendant.db 和 vendor/wechat_bot/wechat_config_dev.json。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("WECHAT_CONFIG_PATH", str(tmp_path / "wechat_config.json"))
    monkeypatch.setenv("ACCESS_TOKEN", "test-token")
    monkeypatch.setenv("CLAWBOT_ENABLED", "false")
    monkeypatch.setenv("KB_WATCH_DIRS", str(tmp_path / "inbox"))

    from app.core import config, security

    config.get_settings.cache_clear()
    security.reset_cache()
    yield config.get_settings()
    config.get_settings.cache_clear()
    security.reset_cache()


@pytest.fixture
async def db(settings):
    from app.db import session as session_module

    session_module._engine = None
    session_module._factory = None
    await session_module.init_db()
    async with session_module.session_factory()() as session:
        yield session
    await session_module.dispose_db()


@pytest.fixture
async def raw_client(db):
    """不带访问口令的 HTTP 客户端（走 ASGI，不启动 lifespan）。"""
    import httpx
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.fixture
async def client(raw_client):
    """带正确访问口令的 HTTP 客户端。"""
    raw_client.headers["X-Auth-Token"] = "test-token"
    yield raw_client
