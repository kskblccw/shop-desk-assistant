"""OpenAI 兼容 Chat Completions 客户端：支持多模态与 JSON 输出。"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services import wechat_config

log = get_logger("llm")

# 限流与网关抖动：退避一次再试，避免整条回复链直接判失败
_RETRY_STATUS = {429, 500, 502, 503, 504}

_HEALTH = {"consecutive_failures": 0, "last_error": "", "last_success_at": ""}


def health() -> dict:
    return dict(_HEALTH)


def _record_failure(message: str) -> None:
    _HEALTH["consecutive_failures"] = int(_HEALTH["consecutive_failures"]) + 1
    _HEALTH["last_error"] = str(message)[:300]


def _record_success() -> None:
    _HEALTH["consecutive_failures"] = 0
    _HEALTH["last_error"] = ""
    _HEALTH["last_success_at"] = datetime.now().isoformat(timespec="seconds")


class LLMError(RuntimeError):
    pass


def _endpoint(api_base: str) -> str:
    base = api_base.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def build_user_content(text: str, images: list[str]) -> str | list[dict]:
    valid = [item for item in (images or []) if isinstance(item, str) and item.startswith("data:image")]
    if not valid:
        return text
    parts: list[dict] = []
    prompt = text.strip()
    if prompt:
        prompt = (
            f"{prompt}\n"
            f"（好友同时发来 {len(valid)} 张图片/表情包，请结合画面理解对方意思）"
        )
    else:
        prompt = (
            f"（好友发来 {len(valid)} 张图片/表情包，没有文字，请结合画面理解对方意思）"
        )
    parts.append({"type": "text", "text": prompt})
    for url in valid[:3]:
        parts.append({"type": "image_url", "image_url": {"url": url}})
    return parts


async def chat_completion(
    messages: list[dict],
    *,
    config: dict | None = None,
    temperature: float | None = None,
    response_format: dict | None = None,
) -> str:
    settings = get_settings()
    cfg = config if config is not None else wechat_config.load_wechat_config()
    llm = wechat_config.llm_settings(cfg)
    if not llm["api_base"] or not llm["api_key"] or not llm["model"]:
        _record_failure("未配置大模型 api_base / api_key / model")
        raise LLMError("未配置大模型 api_base / api_key / model")

    payload: dict = {
        "model": llm["model"],
        "messages": messages,
        "temperature": llm["temperature"] if temperature is None else temperature,
    }
    if response_format:
        payload["response_format"] = response_format

    headers = {
        "Authorization": f"Bearer {llm['api_key']}",
        "Content-Type": "application/json",
    }
    url = _endpoint(llm["api_base"])
    timeout = settings.llm_timeout_seconds

    try:
        data = None
        for attempt in range(2):
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, headers=headers, json=payload)
                if response.status_code == 400 and response_format:
                    # 部分服务不支持 response_format，去掉后重试一次
                    payload.pop("response_format", None)
                    response = await client.post(url, headers=headers, json=payload)
                if response.status_code in _RETRY_STATUS and attempt == 0:
                    log.warning("llm_retry status=%s", response.status_code)
                    await asyncio.sleep(1.5)
                    continue
                response.raise_for_status()
                data = response.json()
            break
        if data is None:
            _record_failure("模型服务持续不可用")
            raise LLMError("模型服务持续不可用")
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:300] if exc.response is not None else ""
        message = f"HTTP {exc.response.status_code}: {detail}"
        _record_failure(message)
        raise LLMError(message) from exc
    except LLMError:
        raise
    except Exception as exc:  # noqa: BLE001 - 网络异常统一上抛
        message = f"请求失败：{exc}"
        _record_failure(message)
        raise LLMError(message) from exc

    choices = data.get("choices") or []
    if not choices:
        _record_failure("模型返回为空")
        raise LLMError("模型返回为空")
    content = (choices[0].get("message") or {}).get("content") or ""
    _record_success()
    return str(content)


_JSON_DECODER = json.JSONDecoder()


def extract_json(text: str) -> dict | None:
    """从模型输出里取出第一个完整 JSON 对象。

    不用贪婪正则：模型偶尔在 JSON 前后各带一段说明，或一次返回多个对象，
    ``\\{.*\\}`` 会把它们串成一个非法字符串导致解析失败。
    """
    clean = (text or "").strip()
    clean = re.sub(r"^```(?:json)?|```$", "", clean, flags=re.MULTILINE).strip()
    index = clean.find("{")
    while index != -1:
        try:
            data, _end = _JSON_DECODER.raw_decode(clean[index:])
        except json.JSONDecodeError:
            index = clean.find("{", index + 1)
            continue
        if isinstance(data, dict):
            return data
        index = clean.find("{", index + 1)
    return None
