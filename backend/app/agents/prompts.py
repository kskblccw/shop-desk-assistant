"""提示词组装：身份、场景与静默、检索、转本人规则都由页面配置提供。"""

from __future__ import annotations

import time

from app.services.wechat_config import DEFAULT_CONFIG

DECISION_FORMAT = """【输出格式】只输出完整 JSON，不要其他文字：
{"need_reply":true,"need_knowledge":false,"decision":"answer","reply":"要发的话","reason":"依据","confidence":0.9}
改法：查知识库→need_knowledge=true、reply 留空、加 search_queries；不回→need_reply=false、decision="silent"；转本人→decision="escalate"、reply 留空。
search_queries 是字符串数组：一条消息问了几件事就拆成几条，每条只查一件事、把「这个/那个」补全成具体名称或编号，最多 3 条。
reply 只写要发出去的话：不带时间日期、方括号前缀、不自报身份。confidence 为 0~1。"""

DECISION_FORMAT_NO_ESCALATE = """【输出格式】只输出完整 JSON，不要其他文字：
{"need_reply":true,"need_knowledge":false,"decision":"answer","reply":"要发的话","reason":"依据","confidence":0.9}
改法：查知识库→need_knowledge=true、reply 留空、加 search_queries；不回→need_reply=false、decision="silent"。
search_queries 是字符串数组：一条消息问了几件事就拆成几条，每条只查一件事、把「这个/那个」补全成具体名称或编号，最多 3 条。
reply 只写要发出去的话：不带时间日期、方括号前缀、不自报身份。不允许输出 escalate。"""

# 标记本次真正要回复的那条消息，避免模型把历史里的旧诉求当成当前要处理的内容
NEW_MESSAGE_MARK = "【本次要回复的新消息】"

RETRIEVED_NOTE = "知识库已检索，need_knowledge 必须为 false，不要再次申请。"

NO_KB_NOTE = "知识库未启用，need_knowledge 必须为 false，不得虚构具体事实。"

# 转本人关闭时只约束「不要转本人」，回不回仍交给决策层判断，不强制回复
ESCALATION_OFF_RULE = (
    "【处理方式】转本人已关闭，不允许输出 escalate，也不要提转人工；"
    "需要回复就正常回，不需要就 silent；知识库没有依据时不要编造事实。"
)

PRIOR_ESCALATION = (
    "【接手说明】此前触发过转本人，本人可能已处理；旧诉求不再作为本次转本人的理由，只按这次新消息判断。"
)


def build_system_prompt(
    *,
    cfg: dict | None,
    contact: str,
    persona: str,
    knowledge: str,
    memory: str = "",
    episodes: str = "",
    now: str | None = None,
    prior_escalation: bool = False,
    escalation_enabled: bool = True,
    retrieval_done: bool = False,
    knowledge_enabled: bool = True,
    eval_feedback: str = "",
) -> str:
    current = now or time.strftime("%m月%d日 %H:%M")
    config = cfg or {}

    def field(key: str) -> str:
        return str(config.get(key) or DEFAULT_CONFIG.get(key) or "").strip()

    identity = field("system_prompt")
    scene = field("scene_prompt")
    escalation_prompt = field("escalation_prompt")

    persona_text = persona or "自然随和、真诚得体的真人好友风格"
    memory_text = (memory or "").strip()
    memory_block = (
        "【长期记忆·常驻】（称呼、偏好、已定事项；更早的细节按需检索）\n"
        f"{memory_text}"
        if memory_text
        else ""
    )
    episode_text = (episodes or "").strip()
    episode_block = (
        "【相关往事】（按需检索，仅作参考；与最近对话冲突时以最近对话为准）\n"
        f"{episode_text}"
        if episode_text
        else ""
    )
    if knowledge.strip():
        knowledge_block = (
            "【本地知识库】（唯一事实来源，不得改写数字与结论）\n"
            f"{knowledge.strip()}"
        )
    elif not knowledge_enabled:
        knowledge_block = "【本地知识库】（未启用）"
    elif retrieval_done:
        knowledge_block = "【本地知识库】（已检索，但没有相关内容）"
    else:
        knowledge_block = "【本地知识库】（本次尚未检索；回答依赖具体事实时先申请检索）"

    if not knowledge_enabled:
        retrieval_note = NO_KB_NOTE
    elif retrieval_done:
        retrieval_note = RETRIEVED_NOTE
    else:
        retrieval_note = field("retrieval_prompt")

    sections = [
        identity,
        escalation_prompt if escalation_enabled else ESCALATION_OFF_RULE,
        f"【当前好友】{contact}｜{current}\n【专属人设】{persona_text}",
        scene,
        retrieval_note,
    ]
    if prior_escalation and escalation_enabled:
        sections.append(PRIOR_ESCALATION)
    if memory_block:
        sections.append(memory_block)
    if episode_block:
        sections.append(episode_block)
    sections.append(knowledge_block)
    feedback_text = (eval_feedback or "").strip()
    if feedback_text:
        sections.append(
            "【上一轮质检未通过，这次必须修正】\n"
            f"{feedback_text}\n"
            "只改被指出的问题，其他规则不变；仍然拿不到依据就走转本人，不要硬编。"
        )
    sections.append(DECISION_FORMAT if escalation_enabled else DECISION_FORMAT_NO_ESCALATE)
    return "\n\n".join(sections)
