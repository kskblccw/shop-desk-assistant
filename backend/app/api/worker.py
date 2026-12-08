"""网页控制台启停微信自动化脚本。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services import wechat_window, worker_control

router = APIRouter(prefix="/worker", tags=["worker"])


@router.get("/status")
async def status(db: AsyncSession = Depends(get_db)) -> dict:
    return await worker_control.status(db)


@router.get("/window")
async def window_state() -> dict:
    return wechat_window.current_state()


@router.post("/window/toggle")
async def window_toggle(db: AsyncSession = Depends(get_db)) -> dict:
    try:
        result = await wechat_window.toggle(db)
    except wechat_window.WindowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **result}


@router.post("/start")
async def start(db: AsyncSession = Depends(get_db)) -> dict:
    try:
        return await worker_control.start(db)
    except worker_control.WorkerControlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stop")
async def stop(db: AsyncSession = Depends(get_db)) -> dict:
    try:
        return await worker_control.stop(db)
    except worker_control.WorkerControlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
