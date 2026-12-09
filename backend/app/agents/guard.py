"""门禁层（LangGraph 第一个节点）：回执去重 → 黑名单 / 关闭自动回复 → 主动找本人。

微信 OCR 每轮上报的是「最后一条我方消息之后的全部未读」。AI 选择静默时聊天窗口里
不会出现我方气泡，这条消息就会被反复识别、反复打到后端；这里用「内容指纹 + 已处理
回执」把它收敛掉，同一好友的同一内容在有效期内只处理一次。
"""

from __future__ import annotations

import hashlib
import re

from app.agents.context import get_context
from app.core.logging import get_logger
from app.db import repositories as repo
from app.services import escalation as escalation_service
from app.services import wechat_config

log = get_logger("agent_guard")

# 回执有效期：窗口内重复上报的同一条消息直接吞掉，不再调用模型
ACK_TTL_SECONDS = 1800

ESCALATE_PATTERNS = [
    r"转人工",
    r"人工客服",
    r"真人客服",
    r"找(你)?本人",
    r"叫(你)?本人",
    r"让(你)?本人",
    r"本人(回复|回我|来说|来接|处理)",
    r"叫(你)?老板",
    r"找(你)?主人",
    r"你主人呢",
    # 只认「你的/老板的电话」这类明确索取，避免「你们电话多少」这种问店铺号码的误伤
    r"(你|您|老板|本人)(的)?(电话|手机号?|微信号?)",
    r"(留|发|给)(个|一下)?(电话|手机号)",
    r"电话(联系|沟通|说)",
    r"打你电话",
    r"(语音|视频)通话",
]
_ESCALATE_RE = re.compile("|".join(ESCALATE_PATTERNS))


def match_manual_escalation(text: str) -> str:
    match = _ESCALATE_RE.search(text or "")
    return match.group(0) if match else ""


def message_fingerprint(contact: str, text: str, images: list[str] | None = None) -> str:
    """同一条消息的稳定指纹：好友 + 原文 + 图片内容；OCR 反复识别的结果完全一致。"""
    digest = hashlib.sha256()
    digest.update((contact or "").strip().encode("utf-8"))
    digest.update(b"\x00")
    digest.update((text or "").strip().encode("utf-8"))
    for image in images or []:
        digest.update(b"\x00")
        digest.update(str(image).encode("utf-8"))
    return digest.hexdigest()


async def guard_node(state: dict) -> dict:
    """命中任一门禁条件就静默结束，不进入模型决策。"""
    ctx = get_context()
    cfg = ctx.get("cfg") or {}
    db = ctx["db"]
    conversation = ctx["conversation"]
    contact = state.get("contact") or ""
    text = state.get("text") or ""
    fingerprint = ctx.get("fingerprint") or ""

    if fingerprint and await repo.has_message_ack(
        db, conversation.id, fingerprint, ttl_seconds=ACK_TTL_SECONDS
    ):
        return {"skip": True, "duplicate": True, "reason": "重复消息（已处理过）"}

    if not conversation.auto_reply:
        return {"skip": True, "reason": "已关闭该好友自动回复"}

    if wechat_config.is_blacklisted(cfg, contact):
        return {
            "skip": True,
            "reason": "该好友已在黑名单（转本人后自动加入，等待你手动移出）",
        }

    keyword = match_manual_escalation(text)
    if not keyword:
        return {"skip": False}
    if not bool(cfg.get("escalation_enabled", True)):
        # 转本人开关关闭：不通知本人、不拉黑，继续交给 AI 判断能不能回答
        log.info("manual_escalation_ignored contact=%s keyword=%s", contact, keyword)
        return {"skip": False}

    # 预演只走流程，不产生通知、拉黑等副作用
    if ctx.get("dry_run"):
        return {
            "skip": True,
            "decision": "escalate",
            "reason": f"对方要求找本人（{keyword}）",
            "confidence": 1.0,
        }
    await escalation_service.trigger(
        db,
        account_id=ctx["account_id"],
        conversation=conversation,
        question=text or "[图片消息]",
        reason=f"对方主动要求找本人（命中：{keyword}）",
        trigger_type="rule",
        confidence=1.0,
    )
    return {
        "skip": True,
        "decision": "escalate",
        "reason": f"对方要求找本人（{keyword}）",
        "confidence": 1.0,
    }
