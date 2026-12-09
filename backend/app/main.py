"""FastAPI 入口：路由注册、静态前端托管、后台知识库监听。"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import accounts as accounts_api
from app.api import clawbot as clawbot_api
from app.api import conversations, escalations, knowledge, wechat
from app.api import settings as settings_api
from app.api import worker as worker_api
from app.core.config import ROOT_DIR, get_settings
from app.core.logging import get_logger, setup_logging
from app.core.observability import apply_langsmith_env, tracing_enabled
from app.core.security import auth_middleware, get_access_token, token_file
from app.db.session import dispose_db, init_db, session_factory
from app.services import account_config, accounts, clawbot, maintenance, notifier, watcher

# 追踪开关必须在第一次 ainvoke 之前写进环境变量，LangGraph 才会自动上报
apply_langsmith_env(get_settings())

log = get_logger("main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    settings = get_settings()
    settings.data_path.mkdir(parents=True, exist_ok=True)
    settings.inbox_dir.mkdir(parents=True, exist_ok=True)
    access_token = get_access_token()
    await init_db()
    async with session_factory()() as db:
        active = await accounts.active_account(db)
        await account_config.apply_config(db, active.id)
    watcher.start()
    maintenance.start()
    await clawbot.ensure_started()
    # 上次运行期间没发出去的转本人通知，clawbot 就绪后补发
    await notifier.retry_failed()
    log.info("attendant_started data=%s account=%s", settings.data_path, active.name)
    log.info(
        "access_token_ready source=%s path=%s length=%s",
        "env" if settings.access_token else "file",
        token_file(),
        len(access_token),
    )
    if tracing_enabled():
        log.info("langsmith_tracing_active project=%s", settings.langsmith_project)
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
# 所有 /api 路由统一要求访问口令（/api/health 与 OPTIONS 预检除外）
app.middleware("http")(auth_middleware)

PREFIX = get_settings().api_prefix
app.include_router(wechat.router, prefix=PREFIX)
app.include_router(accounts_api.router, prefix=PREFIX)
app.include_router(knowledge.router, prefix=PREFIX)
app.include_router(conversations.router, prefix=PREFIX)
app.include_router(escalations.router, prefix=PREFIX)
app.include_router(settings_api.router, prefix=PREFIX)
app.include_router(clawbot_api.router, prefix=PREFIX)
app.include_router(worker_api.router, prefix=PREFIX)

DIST_DIR = (ROOT_DIR / "frontend" / "dist").resolve()
if DIST_DIR.exists():
    app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str):
        # 前端的 history 路由回落到 index.html；路径必须先归一化再校验是否仍在 dist 内，
        # 否则 ../ 或 %2e%2e%2f 会读到 dist 之外的文件（.env、数据库等）。
        candidate = (DIST_DIR / full_path).resolve()
        if full_path and candidate.is_relative_to(DIST_DIR) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(DIST_DIR / "index.html")
