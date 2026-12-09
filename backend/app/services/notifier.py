"""转本人通知：通过 clawbot（iLink Bot API）把消息发到本人微信。"""

from __future__ import annotations

import asyncio
from datetime import datetime

from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.models import Escalation
from app.db.session import session_factory
from app.services import clawbot

log = get_logger("notifier")


def compose_message(contact: str, question: str, reason: str) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "【微信助手 · 需要你本人回复】",
        f"好友：{contact}",
        f"对方说：{question.strip()[:400] or '（无文字内容，可能是图片/表情）'}",
        f"没自动回复的原因：{reason}",
        f"时间：{now}",
        "请及时打开微信亲自回复。",
    ]
    return "\n".join(lines)


async def notify_owner(contact: str, question: str, reason: str) -> tuple[bool, str]:
    """返回 (是否成功, 说明)。失败不抛异常，由调用方记录到转人工记录里。"""
    text = compose_message(contact, question, reason)
    try:
        return await clawbot.send_to_owner(text)
    except Exception as exc:  # noqa: BLE001 - 通知失败绝不能中断回复主链路
        log.exception("notify_owner_failed")
        return False, f"clawbot 发送异常：{exc}"


# 发送失败后的补发间隔：拉黑已经生效，通知却没送达的话本人不会知道有客户在等
RETRY_DELAYS = (10, 30, 90)
_retrying: set[str] = set()


def schedule_retry(escalation_id: str) -> None:
    """登记一次补发；同一条记录同时只跑一个补发任务。"""
    if not escalation_id or escalation_id in _retrying:
        return
    _retrying.add(escalation_id)
    asyncio.create_task(_retry_loop(escalation_id), name=f"notify-retry-{escalation_id}")


async def _retry_loop(escalation_id: str) -> None:
    try:
        for delay in RETRY_DELAYS:
            await asyncio.sleep(delay)
            if await retry_notify(escalation_id):
                return
        log.warning("notify_retry_exhausted escalation=%s", escalation_id)
    except Exception:  # noqa: BLE001 - 后台补发不能把异常抛到事件循环
        log.exception("notify_retry_failed escalation=%s", escalation_id)
    finally:
        _retrying.discard(escalation_id)


async def retry_notify(escalation_id: str) -> bool:
    """重发一条转本人通知并把结果写回记录；已送达的不再重发。"""
    async with session_factory()() as db:
        escalation = await db.get(Escalation, escalation_id)
        if escalation is None or escalation.status != "pending":
            return True
        if escalation.notify_status == "sent":
            return True
        ok, detail = await notify_owner(
            escalation.contact, escalation.question, escalation.reason
        )
        await repo.update_escalation_notify(
            db, escalation_id, status="sent" if ok else "failed", detail=detail
        )
        if ok:
            log.info("notify_retry_sent escalation=%s", escalation_id)
        return ok


async def retry_failed() -> None:
    """后端启动时给近 24 小时内没发出去的通知排一次补发。"""
    async with session_factory()() as db:
        rows = await repo.list_escalations_notify_failed(db)
    for row in rows:
        schedule_retry(row.id)
