"""worker 对接与系统状态。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db import repositories as repo
from app.db.session import get_db
from app.schemas import HeartbeatIn, ReplyIn, ReplyOut
from app.services import accounts
from app.services import memory as memory_service
from app.services import status as status_service
from app.services import wechat_reply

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
    if conversation_id:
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
    """沙盒预演：走真实检索与提示词，但不落库、不发消息、不转本人。"""
    from app.agents.prompts import NEW_MESSAGE_MARK, build_system_prompt
    from app.rag import retriever
    from app.services import account_config, llm, wechat_config

    account = await accounts.active_account(db)
    cfg = await account_config.load_config(db, account.id)
    limits = wechat_config.knowledge_limits(cfg)
    hits = await retriever.search(
        db,
        payload.text,
        account_id=account.id,
        top_k=limits["top_k"],
        min_vector_score=limits["min_vector_score"],
        with_log=False,
    )
    knowledge = retriever.format_context(hits, max_chars=limits["max_chars"])
    conversation = await repo.get_conversation_by_contact(
        db, payload.contact, account_id=account.id
    )
    memory_summary = (
        await memory_service.get_summary(db, conversation.id) if conversation else ""
    )
    episodes = (
        await memory_service.retrieve_episodes(db, conversation.id, payload.text)
        if conversation
        else ""
    )
    prior_escalation = (
        await repo.has_escalation(db, conversation.id) if conversation else False
    )
    system_prompt = build_system_prompt(
        cfg=cfg,
        contact=payload.contact,
        persona=wechat_config.persona_for(cfg, payload.contact),
        knowledge=knowledge,
        memory=memory_summary,
        episodes=episodes,
        prior_escalation=prior_escalation,
        escalation_enabled=bool(cfg.get("escalation_enabled", True)),
        retrieval_done=True,
        knowledge_enabled=bool(wechat_config.knowledge_config(cfg).get("enabled", True)),
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": llm.build_user_content(
                f"{NEW_MESSAGE_MARK}\n{payload.text}", payload.images
            ),
        },
    ]
    try:
        raw = await llm.chat_completion(
            messages, config=cfg, response_format={"type": "json_object"}
        )
    except llm.LLMError as exc:
        return {"ok": False, "error": str(exc), "knowledge": [hit.to_dict() for hit in hits]}

    data = llm.extract_json(raw) or {"decision": "unknown", "reply": raw}
    decision = str(data.get("decision") or "")
    reply = str(data.get("reply") or "")
    reason = str(data.get("reason") or "")
    if (
        decision == "answer"
        and bool(cfg.get("escalation_enabled", True))
        and reply
    ):
        # 与真实链路一致：把握低于页面配置的阈值时，不自己回，转本人
        limit = wechat_config.escalation_threshold(cfg)
        try:
            confidence = float(data.get("confidence"))
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < limit:
            decision, reply = "escalate", ""
            reason = f"{reason or '把握不足'}（置信度 {confidence:.2f} < 阈值 {limit:.2f}）"
    if decision == "answer":
        from app.agents.policy import apply_reply_policy

        policy_result = apply_reply_policy(reply)
        if not policy_result["ok"]:
            decision, reply, reason = "escalate", "", policy_result["reason"]
        else:
            reply = policy_result["reply"]
    return {
        "ok": True,
        "decision": decision,
        "reply": reply,
        "reason": reason,
        "confidence": data.get("confidence"),
        "blacklisted": wechat_config.is_blacklisted(cfg, payload.contact),
        "knowledge": [hit.to_dict() for hit in hits],
    }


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
