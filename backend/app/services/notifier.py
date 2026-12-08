"""转本人通知：通过 clawbot（iLink Bot API）把消息发到本人微信。"""

from __future__ import annotations

from datetime import datetime

from app.core.logging import get_logger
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
