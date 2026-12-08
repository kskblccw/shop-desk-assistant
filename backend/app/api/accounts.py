"""微信账号（工作区）管理：切换后知识库/会话/转本人记录互不污染。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.schemas import AccountIn
from app.services import accounts, worker_control

router = APIRouter(prefix="/accounts", tags=["accounts"])


@router.get("")
async def list_accounts(db: AsyncSession = Depends(get_db)) -> dict:
    items = await accounts.account_stats(db)
    active = next((item for item in items if item["active"]), None)
    return {"items": items, "active_id": active["id"] if active else ""}


@router.post("", status_code=201)
async def create_account(payload: AccountIn, db: AsyncSession = Depends(get_db)) -> dict:
    try:
        account = await accounts.create_account(
            db, name=payload.name, wechat_id=payload.wechat_id, note=payload.note
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "id": account.id,
        "name": account.name,
        "wechat_id": account.wechat_id,
        "note": account.note,
    }


@router.post("/{account_id}/activate")
async def activate_account(account_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    was_running = (await worker_control.status(db))["running"]
    account = await accounts.activate(db, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    return {
        "ok": True,
        "active_id": account.id,
        "name": account.name,
        "worker_stopped": was_running,
    }


@router.delete("/{account_id}")
async def delete_account(account_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    try:
        deleted = await accounts.delete_account(db, account_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="账号不存在")
    return {"deleted": account_id}
