"""FastAPI 入口：路由注册、静态前端托管、后台知识库监听。"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import accounts as accounts_api
from app.api import clawbot as clawbot_api
from app.api import conversations, escalations, knowledge, settings as settings_api, wechat, worker as worker_api
from app.core.config import ROOT_DIR, get_settings
from app.core.logging import get_logger, setup_logging
from app.db.session import dispose_db, init_db, session_factory
from app.services import account_config, accounts, clawbot, maintenance, watcher

log = get_logger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    settings = get_settings()
    settings.data_path.mkdir(parents=True, exist_ok=True)
    settings.inbox_dir.mkdir(parents=True, exist_ok=True)
    await init_db()
    async with session_factory()() as db:
        active = await accounts.active_account(db)
        await account_config.apply_config(db, active.id)
    watcher.start()
    maintenance.start()
    await clawbot.ensure_started()
    log.info("attendant_started data=%s account=%s", settings.data_path, active.name)
    try:
        yield
    finally:
        await clawbot.stop()
        await maintenance.stop()
        await watcher.stop()
        await dispose_db()
        log.info("attendant_stopped")


app = FastAPI(title="微信 AI 自动回复助手", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8787"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

PREFIX = get_settings().api_prefix
app.include_router(wechat.router, prefix=PREFIX)
app.include_router(accounts_api.router, prefix=PREFIX)
app.include_router(knowledge.router, prefix=PREFIX)
app.include_router(conversations.router, prefix=PREFIX)
app.include_router(escalations.router, prefix=PREFIX)
app.include_router(settings_api.router, prefix=PREFIX)
app.include_router(clawbot_api.router, prefix=PREFIX)
app.include_router(worker_api.router, prefix=PREFIX)

DIST_DIR = ROOT_DIR / "frontend" / "dist"
if DIST_DIR.exists():
    app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        candidate = DIST_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(DIST_DIR / "index.html")
