"""按微信账号隔离的机器人配置。

每个账号的「个人配置」（白名单、黑名单、人设、提示词、节奏等）存在数据库里，
切换账号时把它投影到 vendor 使用的 wechat_config_dev.json；
模型 Key / 服务地址等基础设施字段仍以文件 + .env 为准。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db import repositories as repo
from app.services import wechat_config

log = get_logger("account_config")

_KEY_PREFIX = "wechat_config:"

PERSONAL_KEYS = (
    "whitelist_mode",
    "whitelist",
    "blacklist",
    "escalation_enabled",
    "escalate_min_confidence",
    "friend_personas",
    "system_prompt",
    "escalation_prompt",
    "scene_prompt",
    "retrieval_prompt",
    "reply_prefix",
    "include_prefix",
    "reply_delay_seconds",
    "check_interval_seconds",
    "rate_limit_1hour",
    "foreground_only",
    "enable_image_vision",
    "enable_voice_to_text",
    "ignored_keywords",
    "knowledge_base",
    "openai_api",
)


def _key(account_id: str) -> str:
    return f"{_KEY_PREFIX}{account_id}"


def _split_legacy_prompt(personal: dict) -> dict:
    """旧版身份与转人工规则写在同一段提示词里，这里按标题拆成两个字段。"""
    identity, escalation = wechat_config.split_legacy_prompt(
        str(personal.get("system_prompt") or "")
    )
    if escalation:
        personal["system_prompt"] = identity
        personal["escalation_prompt"] = escalation
    return personal


def extract_personal(config: dict) -> dict:
    base = wechat_config.load_wechat_config()
    personal = {
        key: config.get(key, base.get(key, wechat_config.DEFAULT_CONFIG.get(key)))
        for key in PERSONAL_KEYS
    }
    return _split_legacy_prompt(personal)


async def _get_personal(db: AsyncSession, account_id: str) -> dict:
    base = wechat_config.load_wechat_config()
    stored = await repo.get_kv(db, _key(account_id))
    if stored:
        personal = {
            key: stored[key] if key in stored else base.get(key, wechat_config.DEFAULT_CONFIG.get(key))
            for key in PERSONAL_KEYS
        }
        if "escalation_prompt" not in stored:
            personal = _split_legacy_prompt(personal)
        if any(key not in stored for key in PERSONAL_KEYS):
            # 新增的配置项（如 openai_api）从当前文件补种，避免升级后回落到模型默认值
            await repo.set_kv(db, _key(account_id), personal)
        return personal
    # 首次使用：沿用当前文件里的配置，保证升级后行为不变
    personal = extract_personal(base)
    await repo.set_kv(db, _key(account_id), personal)
    return personal


async def apply_config(db: AsyncSession, account_id: str) -> dict:
    """把指定账号的个人配置写入 vendor 配置文件（worker 热加载）。"""
    personal = await _get_personal(db, account_id)
    base = wechat_config.load_wechat_config()
    merged = {**base, **personal}
    wechat_config.save_wechat_config(merged)
    log.info("account_config_applied account=%s", account_id)
    return merged


async def load_config(db: AsyncSession, account_id: str) -> dict:
    """返回该账号的完整有效配置（不写文件）。"""
    personal = await _get_personal(db, account_id)
    return {**wechat_config.load_wechat_config(), **personal}


async def save_config(db: AsyncSession, account_id: str, config: dict) -> dict:
    personal = extract_personal(config)
    await repo.set_kv(db, _key(account_id), personal)
    return await apply_config(db, account_id)


async def delete_config(db: AsyncSession, account_id: str) -> None:
    await repo.set_kv(db, _key(account_id), {})


async def seed_defaults(db: AsyncSession, account_id: str) -> None:
    """新账号使用干净的默认配置，不继承其他账号的白名单/黑名单。"""
    personal = {key: wechat_config.DEFAULT_CONFIG.get(key) for key in PERSONAL_KEYS}
    await repo.set_kv(db, _key(account_id), personal)


async def add_to_blacklist(db: AsyncSession, account_id: str, contact: str) -> bool:
    name = (contact or "").strip()
    if not name:
        return False
    config = await load_config(db, account_id)
    items = wechat_config.blacklist(config)
    if name in items:
        return False
    items.append(name)
    config["blacklist"] = items
    await save_config(db, account_id, config)
    log.info("blacklist_added account=%s contact=%s", account_id, name)
    return True


async def remove_from_blacklist(db: AsyncSession, account_id: str, contact: str) -> bool:
    name = (contact or "").strip()
    if not name:
        return False
    config = await load_config(db, account_id)
    items = wechat_config.blacklist(config)
    if name not in items:
        return False
    config["blacklist"] = [item for item in items if item != name]
    await save_config(db, account_id, config)
    log.info("blacklist_removed account=%s contact=%s", account_id, name)
    return True
