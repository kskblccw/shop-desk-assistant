"""运行状态汇总：当前微信账号、worker 心跳、消息统计、知识库与转人工概况。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db import repositories as repo
from app.rag import embeddings
from app.services import (
    account_config,
    accounts,
    clawbot,
    llm,
    watcher,
    wechat_config,
    worker_control,
)


def _parse_ts(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


async def snapshot(db: AsyncSession) -> dict:
    settings = get_settings()
    account = await accounts.active_account(db)

    heartbeat = await repo.get_kv(db, "worker_heartbeat")
    heartbeat_at = _parse_ts(str(heartbeat.get("ts") or ""))
    online = bool(
        heartbeat_at
        and (datetime.now() - heartbeat_at).total_seconds()
        <= settings.worker_heartbeat_timeout
    )

    cfg = await account_config.load_config(db, account.id)
    llm_cfg = wechat_config.llm_settings(cfg)
    kb = await repo.knowledge_stats(db, account_id=account.id)
    escalations = await repo.escalation_stats(db, account_id=account.id)
    counters = await repo.message_counters(db, account_id=account.id)
    clawbot_state = await clawbot.snapshot()
    worker_state = await worker_control.status(db)
    llm_health = llm.health()

    alerts: list[dict] = []
    if not online:
        alerts.append(
            {
                "level": "warning",
                "code": "worker_offline",
                "title": "微信助手未运行",
                "detail": "点右上角「启动脚本」，或在桌面运行 启动微信助手.bat",
            }
        )
    if int(llm_health.get("consecutive_failures") or 0) >= 3:
        alerts.append(
            {
                "level": "error",
                "code": "llm_failing",
                "title": "大模型连续调用失败",
                "detail": str(llm_health.get("last_error") or "请检查 API Key 与网络"),
            }
        )
    if clawbot_state.get("logged_in") and not clawbot_state.get("connected"):
        alerts.append(
            {
                "level": "error",
                "code": "clawbot_disconnected",
                "title": "clawbot 已断开",
                "detail": str(clawbot_state.get("last_error") or "请重新扫码登录"),
            }
        )
    if int(embeddings.health().get("consecutive_failures") or 0) >= 3:
        alerts.append(
            {
                "level": "warning",
                "code": "embedding_failing",
                "title": "向量服务连续调用失败",
                "detail": str(
                    embeddings.health().get("last_error") or "检索已退回纯关键词匹配，请检查向量模型配置"
                ),
            }
        )
    notify_failed = await repo.list_escalations_notify_failed(db, account_id=account.id)
    if notify_failed:
        alerts.append(
            {
                "level": "error",
                "code": "escalation_notify_failed",
                "title": f"有 {len(notify_failed)} 位客户转给你但通知没发出去",
                "detail": "这些客户已被静默，请到「转本人」页面手动重发通知或直接回复",
            }
        )
    if not cfg.get("whitelist_mode", True):
        alerts.append(
            {
                "level": "warning",
                "code": "whitelist_off",
                "title": "当前会对所有好友自动回复",
                "detail": "白名单模式已关闭，建议只在测试时使用",
            }
        )

    return {
        "account": {
            "id": account.id,
            "name": account.name,
            "wechat_id": account.wechat_id,
        },
        "worker": {
            "online": online,
            "heartbeat_at": heartbeat.get("ts"),
            "pid": heartbeat.get("pid"),
            "wechat_ok": heartbeat.get("wechat_ok"),
            "last_scan_at": heartbeat.get("last_scan_at"),
            "sends_today": heartbeat.get("sends_today", 0),
            "last_error": heartbeat.get("last_error", ""),
        },
        "worker_process": {
            "running": worker_state["running"],
            "pid": worker_state["pid"],
            "python_exists": worker_state["python_exists"],
        },
        "alerts": alerts,
        "llm": {
            "configured": bool(
                llm_cfg["api_base"] and llm_cfg["api_key"] and llm_cfg["model"]
            ),
            "model": llm_cfg["model"],
            "api_base": llm_cfg["api_base"],
            "consecutive_failures": int(llm_health.get("consecutive_failures") or 0),
            "last_error": str(llm_health.get("last_error") or ""),
        },
        "vector": {
            "configured": embeddings.is_configured(),
            "provider": settings.embedding_provider,
            "model": settings.embedding_model,
            "consecutive_failures": int(embeddings.health().get("consecutive_failures") or 0),
            "last_error": str(embeddings.health().get("last_error") or ""),
        },
        "clawbot": clawbot_state,
        "knowledge": kb,
        "escalations": escalations,
        "messages": counters,
        "watch": {
            "dirs": [str(path) for path in settings.watch_dirs],
            "last_scan_at": watcher.last_scan_at(),
        },
        "wechat": {
            "whitelist_mode": bool(cfg.get("whitelist_mode", True)),
            "whitelist": cfg.get("whitelist") or [],
            "blacklist": wechat_config.blacklist(cfg),
        },
    }
