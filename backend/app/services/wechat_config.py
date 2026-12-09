"""微信配置文件读写：与 worker（vendor 代码）共用同一份 JSON，热加载。"""

from __future__ import annotations

import json
import threading
from typing import Any

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger("wechat_config")

_LOCK = threading.RLock()

DEFAULT_CONFIG: dict[str, Any] = {
    "ai_engine": "openai_api",
    "openai_api": {
        "api_key": "",
        "api_base": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "temperature": 0.7,
    },
    "system_prompt": (
        "你是广州服装批发档口的老板助理，替老板在微信上回拿货的客户。\n"
        "【身份】别自称老板；问是不是老板或机器人，就说是老板助理，需要拍板的事帮他转达。\n"
        "【客户】实体店、直播间、二批、微商代理，都懂行，说话直接，不用哄。\n"
        "【语气】像档口助理发微信：短句、干脆，一条说完，20~60 字，最多 80 字；"
        "可用「拿货、混批、款表、排单、返单、代发」这类行话；"
        "不用客服腔，不堆表情，不用 markdown，不分点。\n"
        "【事实】价格、起批、阶梯价、现货、尺码、补货、上新、运费、代发、退换，"
        "只能按知识库说，不编款号，没有的不猜；客户要款表、报价单、尺码表，"
        "按知识库流程引导，不自己贴价目表。\n"
        "【红线】不说「保证、承诺、绝对、百分百、最低价、一定能、包退包换」之类；不发链接和手机号。"
    ),
    "escalation_prompt": (
        "【转老板】这些情况输出 decision=escalate，由系统通知老板，别编话糊弄：\n"
        "1. 要老板拍板：特批价、低于底价、账期欠款返点、独家、改款定制；\n"
        "2. 超出起批和现货规则的大单，或要合同、发票、对公；\n"
        "3. 具体价格、库存、上新、发货进度，知识库查不到；\n"
        "4. 售后升级：退款、索赔、质量投诉，规则覆盖不了；\n"
        "5. 要老板本人、电话、语音视频、私人微信，或涉及转账、收款码、身份信息；\n"
        "6. 骂人、威胁差评曝光。"
    ),
    "scene_prompt": (
        "【对话场景】微信单聊，你替老板一对一回客户。\n"
        "- 历史消息只用来理解上下文（称呼、款号、聊到哪），不是这次要回的；"
        "转不转老板也只按「本次要回复的新消息」那条判断。\n"
        "- 客户连发几条，只回最后一条的核心问题，不逐条回。\n"
        "- 收尾（好的、收到、嗯嗯、谢谢、哈哈）、纯表情包、空内容、群发通知，"
        '输出 need_reply=false、decision="silent"。'
    ),
    "retrieval_prompt": (
        "【知识库检索】回答要依赖档口事实时先申请检索：拿货价、阶梯价、起批量、混批、现货、尺码颜色、"
        "补货、上新、运费、代发、退换售后。\n"
        "做法：need_knowledge=true、reply 留空，search_queries 写清要查什么——"
        "把「这个、那款」补全成具体款名或款号，如「秋季连帽卫衣的批发价和现货数量」，别照抄原句。\n"
        "一条消息问了几件事就写几条（最多 3 条），比如「卫衣黑色有货吗、100 件什么价、能不能代发」"
        "要拆成现货、价格、代发三条，否则只会查到其中一件。\n"
        "寒暄、道谢、闲聊、安抚、确认收到，直接回，不用检索。"
    ),
    "eval_prompt": (
        "你是微信客服回复的质检员。只看一条候选回复能不能直接发给客户，不负责重写。\n\n"
        "【判不合格】\n"
        "1. 出现参考资料和客户消息里都没有的具体事实：价格、起批量、库存数、尺码、发货时间、款号；\n"
        "2. 改写了参考资料里的数字或规则；\n"
        "3. 答非所问，或漏掉客户这次问的核心问题；\n"
        "4. 含链接、手机号、二维码、微信号；\n"
        "5. 含「保证、承诺、绝对、百分百、最低价、一定能、包退包换」等承诺性表述；\n"
        "6. 超过 80 字，或分点、markdown、表情堆砌；\n"
        "7. 自称 AI、机器人，或提到「知识库」「系统」「检索」；\n"
        "8. 明显客服模板腔，不像档口助理发微信。\n\n"
        "【判合格】\n"
        "- 短句、口语，直接回答客户这次问的事；\n"
        "- 具体事实都能在参考资料或客户自己的话里找到；\n"
        "- 没依据时明确说去确认，而不是编一个数；\n"
        "- 没有明显问题时一律判合格，不要为了挑刺而挑刺。\n\n"
        "【输出】只输出 JSON，不要其他文字：\n"
        '{"passed": true 或 false, "score": 0~1, "issues": ["一句话指出问题"], "suggestion": "一句话说明该怎么改"}\n'
        "score 低于 0.6 视为不合格。宁可判不合格，也不要放行编造的内容。"
    ),
    "reply_prefix": "",
    "include_prefix": False,
    "whitelist_mode": True,
    "whitelist": [],
    "blacklist": ["微信团队", "文件传输助手", "腾讯新闻", "微信支付", "服务通知", "订阅号消息"],
    "escalation_enabled": True,
    "reply_delay_seconds": [30, 120],
    "check_interval_seconds": 0.8,
    "foreground_only": True,
    "rate_limit_1hour": 30,
    "ignored_keywords": ["按住鼠标", "语音输入文字", "按住说话", "按Enter发送", "发送(S)"],
    "friend_personas": {"默认": "干脆实在、懂行、不客套"},
    "knowledge_base": {"enabled": True, "top_k": 4},
    "enable_image_vision": True,
    "enable_voice_to_text": False,
}


ESCALATION_MARKER = "【什么时候不要回复、改为找本人】"


def split_legacy_prompt(text: str) -> tuple[str, str]:
    """旧版把身份与转人工规则写在同一个提示词里，升级时按标题拆成两段。"""
    raw = (text or "").strip()
    index = raw.find(ESCALATION_MARKER)
    if index < 0:
        return raw, ""
    return raw[:index].strip(), raw[index:].strip()


def _deep_merge(base: dict, override: dict) -> dict:
    result = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_wechat_config() -> dict[str, Any]:
    path = get_settings().wechat_config_file
    with _LOCK:
        data: dict[str, Any] = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - 配置文件损坏时回退默认值
                log.exception("wechat_config_load_failed path=%s", path)
                data = {}
        return _deep_merge(DEFAULT_CONFIG, data)


def save_wechat_config(config: dict[str, Any]) -> None:
    path = get_settings().wechat_config_file
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = _deep_merge(DEFAULT_CONFIG, config or {})
    with _LOCK:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=4),
            encoding="utf-8",
        )
        tmp.replace(path)
    log.info("wechat_config_saved path=%s", path)


def public_view(config: dict[str, Any]) -> dict[str, Any]:
    """给前端展示时脱敏，避免 API Key 回显到页面。"""
    view = json.loads(json.dumps(config, ensure_ascii=False))
    openai_cfg = view.get("openai_api")
    if isinstance(openai_cfg, dict) and openai_cfg.get("api_key"):
        openai_cfg["api_key"] = "••••••••"
    return view


def merge_masked_key(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    openai_new = (new or {}).get("openai_api")
    if isinstance(openai_new, dict) and str(openai_new.get("api_key", "")).startswith("••"):
        merged = dict(new)
        openai_merged = dict(openai_new)
        openai_merged["api_key"] = ((old.get("openai_api") or {}).get("api_key")) or ""
        merged["openai_api"] = openai_merged
        return merged
    return new


def llm_settings(config: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = get_settings()
    cfg = config if config is not None else load_wechat_config()
    openai_cfg = cfg.get("openai_api") or {}
    # 页面保存的模型配置优先，未填写时才回落到 .env 的 LLM_* 变量
    api_base = str(cfg.get("api_url") or openai_cfg.get("api_base") or settings.llm_api_base or "")
    api_key = str(cfg.get("api_key") or openai_cfg.get("api_key") or settings.llm_api_key or "")
    model = str(cfg.get("api_model") or openai_cfg.get("model") or settings.llm_model or "")
    try:
        temperature = float(openai_cfg.get("temperature", settings.llm_temperature))
    except (TypeError, ValueError):
        temperature = settings.llm_temperature
    return {
        "api_base": api_base.strip().rstrip("/"),
        "api_key": api_key.strip(),
        "model": model.strip(),
        "temperature": temperature,
    }


def persona_for(config: dict[str, Any], contact: str) -> str:
    personas = config.get("friend_personas") or {}
    if not isinstance(personas, dict):
        return ""
    return str(personas.get(contact) or personas.get("默认") or "").strip()


def knowledge_config(config: dict[str, Any]) -> dict[str, Any]:
    raw = config.get("knowledge_base")
    if not isinstance(raw, dict):
        return {"enabled": True}
    return raw


def knowledge_limits(config: dict[str, Any]) -> dict[str, float | int | None]:
    """页面里配置的检索条数、上下文长度、向量相似度阈值；没配置时返回 None 走全局默认值。"""
    raw = knowledge_config(config)

    def _positive(value: Any) -> int | None:
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None

    def _ratio(value: Any) -> float | None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return min(1.0, max(0.0, number))

    return {
        "top_k": _positive(raw.get("top_k")),
        "max_chars": _positive(raw.get("max_context_chars")),
        "min_vector_score": _ratio(raw.get("min_vector_score")),
    }


def blacklist(config: dict[str, Any]) -> list[str]:
    return [str(item).strip() for item in (config.get("blacklist") or []) if str(item).strip()]


def is_blacklisted(config: dict[str, Any], contact: str) -> bool:
    name = (contact or "").strip()
    if not name:
        return False
    return any(item == name for item in blacklist(config))

