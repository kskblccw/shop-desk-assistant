"""回复质检：独立上下文与独立提示词，只判断候选回复能不能直接发出去。

设计要点：
- 不继承生成侧的完整身份提示词，只看「客户问了什么 + 回复写了什么 + 参考资料」，
  避免评估时被生成侧的行文风格带偏；
- 质检提示词本身放在账号配置（eval_prompt）里，页面可改，这里只做兜底；
- 只输出结构化结论，不负责重写；
- 质检器自身不可用（超时/报错）时放行，避免所有消息被误判转本人。
"""

from __future__ import annotations

import asyncio

from app.services import llm, wechat_config

# 与账号配置里的 eval_prompt 保持一致，仅作为配置缺失时的兜底
DEFAULT_EVAL_PROMPT = str(wechat_config.DEFAULT_CONFIG.get("eval_prompt") or "")


def build_eval_messages(
    *,
    message: str,
    reply: str,
    knowledge: str,
    previous_feedback: str = "",
    system_prompt: str = "",
) -> list[dict]:
    system = (system_prompt or "").strip() or DEFAULT_EVAL_PROMPT
    reference = (knowledge or "").strip() or "（本次没有可用的知识库内容）"
    previous = (
        f"\n\n【上一轮已指出的问题】\n{previous_feedback.strip()}"
        if (previous_feedback or "").strip()
        else ""
    )
    user = (
        f"【客户这条消息】\n{(message or '').strip() or '（无文字，可能是图片）'}\n\n"
        f"【候选回复】\n{(reply or '').strip()}\n\n"
        f"【参考资料】\n{reference}"
        f"{previous}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _as_verdict(payload: dict) -> dict:
    passed_raw = payload.get("passed")
    if isinstance(passed_raw, str):
        passed = passed_raw.strip().lower() in ("true", "1", "yes", "是", "通过")
    elif isinstance(passed_raw, bool):
        passed = passed_raw
    else:
        passed = None

    try:
        score = float(payload.get("score"))
    except (TypeError, ValueError):
        score = 1.0 if passed else 0.0
    score = min(1.0, max(0.0, score))

    issues = [
        str(item).strip()[:120]
        for item in (payload.get("issues") or [])
        if str(item).strip()
    ][:3]
    suggestion = str(payload.get("suggestion") or "").strip()[:200]

    if passed is None:
        # 模型没给明确结论时按分数兜底
        passed = score >= 0.6
    return {"passed": passed, "score": score, "issues": issues, "suggestion": suggestion}


async def evaluate_reply(
    *,
    cfg: dict,
    message: str,
    reply: str,
    knowledge: str,
    previous_feedback: str = "",
    timeout: float | None = None,
) -> dict:
    """返回 {passed, score, issues, suggestion, skipped?}。"""
    messages = build_eval_messages(
        message=message,
        reply=reply,
        knowledge=knowledge,
        previous_feedback=previous_feedback,
        system_prompt=str((cfg or {}).get("eval_prompt") or ""),
    )
    try:
        call = llm.chat_completion(
            messages,
            config=cfg,
            temperature=0.1,
            response_format={"type": "json_object"},
        )
        raw = await (asyncio.wait_for(call, timeout=timeout) if timeout else call)
    except (llm.LLMError, TimeoutError) as exc:
        # 质检器不可用不应阻塞正常回复，否则一次故障等于全量转本人
        return {
            "passed": True,
            "score": 0.0,
            "issues": [],
            "suggestion": "",
            "skipped": f"质检不可用：{exc}",
        }

    payload = llm.extract_json(raw)
    if not isinstance(payload, dict):
        return {
            "passed": True,
            "score": 0.0,
            "issues": [],
            "suggestion": "",
            "skipped": "质检返回无法解析，已放行",
        }
    return _as_verdict(payload)
