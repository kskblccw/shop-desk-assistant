"""clawbot（iLink Bot API）：扫码登录、状态、测试通知。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas import VerifyCodeIn
from app.services import clawbot, ilink, notifier

router = APIRouter(prefix="/clawbot", tags=["clawbot"])


@router.get("/status")
async def status() -> dict:
    return await clawbot.snapshot()


@router.post("/login/start")
async def login_start() -> dict:
    try:
        return await clawbot.login_start()
    except ilink.ILinKError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/login/status")
async def login_status() -> dict:
    return await clawbot.login_poll()


@router.post("/login/verify")
async def login_verify(payload: VerifyCodeIn) -> dict:
    await clawbot.login_submit_code(payload.code)
    return {"ok": True}


@router.post("/logout")
async def logout() -> dict:
    await clawbot.logout()
    return {"ok": True}


@router.post("/test-notify")
async def test_notify() -> dict:
    ok, detail = await notifier.notify_owner(
        "测试好友",
        "这是一条来自微信助手控制台的测试消息，收到即说明 clawbot 通知链路正常。",
        "连通性测试",
    )
    return {"ok": ok, "detail": detail}
