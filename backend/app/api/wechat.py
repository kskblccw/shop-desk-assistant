"""worker 对接与系统状态。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.session import get_db
from app.schemas import HeartbeatIn, ReplyIn, ReplyOut
from app.services import accounts, wechat_reply
from app.services import memory as memory_service
from app.services import status as status_service

log = get_logger("wechat_api")

router = APIRouter(tags=["wechat"])


@router.get("/health")
async def health() -> dict:
    return {"ok": True, "time": datetime.now().isoformat(timespec="seconds")}


@router.get("/status")
async def status(db: AsyncSession = Depends(get_db)) -> dict:
    return await status_service.snapshot(db)


@router.post("/wechat/heartbeat")
async def heartbeat(payload: HeartbeatIn, db: AsyncSession = Depends(get_db)) -> dict:
    await repo.update_worker_heartbeat(
        db,
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "pid": payload.pid,
            "wechat_ok": payload.wechat_ok,
            "last_scan_at": payload.last_scan_at,
            "sends_today": payload.sends_today,
            "last_error": payload.last_error,
        },
    )
    return {"ok": True}


@router.post("/wechat/reply", response_model=ReplyOut)
async def reply(
    payload: ReplyIn,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> ReplyOut:
    account = await accounts.active_account(db)
    result = await wechat_reply.handle_incoming(
        db,
        account_id=account.id,
        contact=payload.contact,
        text=payload.text,
        images=payload.images,
        trigger_type=payload.trigger or "ai",
    )
    conversation_id = str(result.get("conversation_id") or "")
    # 只在实际发出回复后检查压缩：静默、重复上报没有新增信息量，不必跑压缩检查
    if conversation_id and result.get("action") == "reply":
        background.add_task(memory_service.compress_if_needed, account.id, conversation_id)
    if result.get("action") == "reply":
        return ReplyOut(
            action="reply",
            reply=str(result.get("reply") or ""),
            reason=str(result.get("reason") or ""),
            confidence=float(result.get("confidence") or 0.0),
        )
    return ReplyOut(action="silent", reason=str(result.get("reason") or ""))


@router.get("/wechat/config")
async def get_wechat_config(db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import account_config, accounts, wechat_config

    account = await accounts.active_account(db)
    config = await account_config.load_config(db, account.id)
    return {
        "config": wechat_config.public_view(config),
        "path": str(get_settings().wechat_config_file),
        "account": {"id": account.id, "name": account.name},
    }


@router.post("/wechat/preview")
async def preview_reply(payload: ReplyIn, db: AsyncSession = Depends(get_db)) -> dict:
    """沙盒预演：直接跑线上的同一条决策图（门禁 → 决策 → 按需检索 → 质检 → 最多重写一次），
    只是关掉落库、发消息、转本人、拉黑这些副作用，并把每一步的轨迹返回给控制台。"""
    import time

    from app.agents import context as agent_context
    from app.agents.graph import get_graph
    from app.db.models import Conversation
    from app.services import account_config, wechat_config

    account = await accounts.active_account(db)
    cfg = await account_config.load_config(db, account.id)
    steps: list[dict] = []

    def step(name: str, detail: str) -> None:
        steps.append({"step": name, "detail": detail})

    def describe(node: str, update: dict) -> None:
        queries = update.get("search_queries") or []
        if node == "guard":
            step(
                "skip" if update.get("skip") else "guard",
                update.get("reason") or "通过门禁（未命中黑名单与主动找本人）",
            )
        elif node == "decide" and update.get("need_knowledge"):
            step("decide", f"申请检索：{' ｜ '.join(queries)}")
        elif node == "decide":
            decision = str(update.get("decision") or "")
            detail = str(update.get("reason") or "无说明")
            if decision == "answer":
                detail = f"{update.get('reply') or ''}｜{detail}"
            step("decide", f"{decision}｜{detail}")
        elif node == "retrieve":
            step("retrieve", f"召回 {len(update.get('knowledge_hits') or [])} 个片段，已交回决策层")
        elif node == "evaluate":
            if update.get("eval_passed"):
                step("evaluate", f"质检通过｜得分 {(update.get('eval_score') or 0):.2f}")
            else:
                detail = f"质检不通过｜得分 {(update.get('eval_score') or 0):.2f}｜{update.get('eval_feedback') or ''}"
                step("evaluate" if update.get("decision") == "escalate" else "regenerate", detail)
        elif node == "escalate":
            step("escalate", "线上会通知本人并把该好友加入黑名单")

    # 与线上 handle_incoming 一致：同一份配置、同一套历史与记忆准备；
    # 预演不为陌生好友新建会话，避免控制台里出现测试联系人
    conversation = await repo.get_conversation_by_contact(
        db, payload.contact, account_id=account.id
    )
    if conversation is None:
        conversation = Conversation(
            account_id=account.id, contact=payload.contact[:200], auto_reply=True
        )
    _history_rows, history, memory_summary = await wechat_reply.load_history(db, conversation)
    episodes, prior_escalation = await wechat_reply.load_recall_context(
        db, conversation, payload.text or "", history
    )
    state = {
        "contact": payload.contact,
        "text": payload.text or "",
        "images": payload.images,
        "confidence": 0.0,
    }
    token = agent_context.set_context(
        {
            "db": db,
            "cfg": cfg,
            "account_id": account.id,
            "conversation": conversation,
            "history": history,
            "memory": memory_summary,
            "episodes": episodes,
            "prior_escalation": prior_escalation,
            "trigger_type": "preview",
            "fingerprint": "",
            "started_at": time.monotonic(),
            "dry_run": True,
        }
    )
    final: dict = dict(state)
    error = ""
    try:
        async for chunk in get_graph().astream(
            state,
            config={"run_name": "wechat_preview", "tags": ["wechat", "preview"]},
            stream_mode="updates",
        ):
            for node, update in chunk.items():
                update = update or {}
                describe(node, update)
                final.update(update)
    except Exception as exc:  # noqa: BLE001 - 预演失败只回报错误，不产生任何副作用
        log.exception("preview_failed")
        error = str(exc)
    finally:
        agent_context.reset_context(token)

    decision = str(final.get("decision") or "silent")
    knowledge = final.get("knowledge_hits") or []
    result = {
        "ok": not error,
        "knowledge": knowledge,
        "blacklisted": wechat_config.is_blacklisted(cfg, payload.contact),
        "steps": steps,
    }
    if error:
        result["error"] = error
        return result
    evaluation = None
    if final.get("eval_attempt"):
        evaluation = {
            "passed": bool(final.get("eval_passed")),
            "score": float(final.get("eval_score") or 0.0),
            "issues": [],
            "suggestion": final.get("eval_feedback") or "",
        }
    result.update(
        decision=decision,
        reply=str(final.get("reply") or "") if decision == "answer" else "",
        reason=str(final.get("reason") or ""),
        confidence=final.get("confidence"),
        system_failure=bool(final.get("system_failure")),
        evaluation=evaluation,
    )
    return result


@router.get("/logs")
async def logs(lines: int = 200) -> dict:
    """读取运行日志尾部，供控制台实时查看。"""
    path = get_settings().data_path / "attendant.log"
    if not path.exists():
        return {"lines": []}
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {"lines": [], "error": str(exc)}
    return {"lines": content[-max(20, min(lines, 800)) :]}
