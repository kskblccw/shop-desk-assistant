"""设置：微信配置读写、模型与通知连通性测试。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.observability import tracing_enabled
from app.db.session import get_db
from app.schemas import WechatConfigIn
from app.services import account_config, accounts, clawbot, llm, notifier, wechat_config

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/wechat")
async def get_wechat(db: AsyncSession = Depends(get_db)) -> dict:
    account = await accounts.active_account(db)
    config = await account_config.load_config(db, account.id)
    return {
        "config": wechat_config.public_view(config),
        "path": str(get_settings().wechat_config_file),
        "account": {"id": account.id, "name": account.name},
    }


@router.put("/wechat")
async def save_wechat(
    payload: WechatConfigIn, db: AsyncSession = Depends(get_db)
) -> dict:
    account = await accounts.active_account(db)
    old = await account_config.load_config(db, account.id)
    merged = wechat_config.merge_masked_key(old, payload.config)
    await account_config.save_config(db, account.id, merged)
    return {
        "ok": True,
        "path": str(get_settings().wechat_config_file),
        "account": {"id": account.id, "name": account.name},
    }


@router.get("/runtime")
async def runtime(db: AsyncSession = Depends(get_db)) -> dict:
    settings = get_settings()
    account = await accounts.active_account(db)
    cfg = await account_config.load_config(db, account.id)
    return {
        "data_dir": str(settings.data_path),
        "wechat_config": str(settings.wechat_config_file),
        "watch_dirs": [str(path) for path in settings.watch_dirs],
        "history_window": settings.history_window,
        "rag_top_k": settings.rag_top_k,
        "llm_timeout_seconds": settings.llm_timeout_seconds,
        "agent_budget_seconds": settings.agent_budget_seconds,
        "message_retention_days": settings.message_retention_days,
        "account": {"id": account.id, "name": account.name, "wechat_id": account.wechat_id},
        "blacklist": wechat_config.blacklist(cfg),
        "worker": {
            "python": settings.worker_python,
            "script": settings.worker_script,
            "timeout_seconds": settings.worker_timeout_seconds,
        },
        "maintenance": {
            "interval_minutes": settings.maintenance_interval_minutes,
            "clawbot_file_days": settings.clawbot_file_retention_days,
            "retrieval_log_days": settings.retrieval_log_retention_days,
            "ingest_event_days": settings.ingest_event_retention_days,
        },
        "clawbot": await clawbot.snapshot(),
        "observability": {
            "langsmith_enabled": tracing_enabled(),
            "langsmith_project": settings.langsmith_project,
            "langsmith_include_contact": settings.langsmith_include_contact,
        },
    }


@router.post("/test-llm")
async def test_llm(db: AsyncSession = Depends(get_db)) -> dict:
    try:
        answer = await llm.chat_completion(
            [
                {"role": "system", "content": "你是连通性测试助手。"},
                {"role": "user", "content": "只回复两个字：正常"},
            ],
            temperature=0,
        )
    except llm.LLMError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "answer": answer.strip()[:100]}


@router.post("/test-notify")
async def test_notify() -> dict:
    ok, detail = await notifier.notify_owner(
        "测试好友",
        "这是一条来自微信助手控制台的测试消息，收到即说明转本人通知链路正常。",
        "连通性测试",
    )
    return {"ok": ok, "detail": detail}
