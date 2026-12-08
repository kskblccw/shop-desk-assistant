"""Embedding 客户端：OpenAI 兼容 /embeddings 或 DashScope 原生接口。

未配置或调用失败时静默降级为纯关键词检索。
"""

from __future__ import annotations

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger("embeddings")

DASHSCOPE_EMBEDDING_URL = (
    "https://dashscope.aliyuncs.com/api/v1/services/embeddings/text-embedding/text-embedding"
)


def _resolve() -> tuple[str, str, str, str]:
    """返回 (provider, url, api_key, model)。"""
    settings = get_settings()
    provider = (settings.embedding_provider or "openai").strip().lower()
    base = (settings.embedding_api_base or "").strip()
    key = (settings.embedding_api_key or "").strip()
    model = (settings.embedding_model or "").strip()

    if not base or not model or not key:
        from app.services.wechat_config import load_wechat_config

        cfg = load_wechat_config()
        openai_cfg = cfg.get("openai_api") or {}
        base = base or str(openai_cfg.get("api_base") or "")
        key = key or str(openai_cfg.get("api_key") or "")
        if not model:
            model = str(cfg.get("embedding_model") or "")

    if not model:
        return provider, "", "", ""
    if provider == "dashscope":
        return provider, DASHSCOPE_EMBEDDING_URL, key, model
    if not base:
        return provider, "", "", ""
    url = base.rstrip("/")
    if not url.endswith("/embeddings"):
        url = f"{url}/embeddings"
    return provider, url, key, model


def is_configured() -> bool:
    _provider, url, _key, model = _resolve()
    return bool(url and model)


async def _embed_openai(url: str, key: str, model: str, texts: list[str]) -> list[list[float]]:
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    results: list[list[float]] = []
    settings = get_settings()
    async with httpx.AsyncClient(timeout=settings.embedding_timeout_seconds) as client:
        for start in range(0, len(texts), 16):
            batch = texts[start : start + 16]
            response = await client.post(url, headers=headers, json={"model": model, "input": batch})
            response.raise_for_status()
            items = (response.json().get("data") or [])
            results.extend([item.get("embedding") or [] for item in items])
    return results


async def _embed_dashscope(url: str, key: str, model: str, texts: list[str]) -> list[list[float]]:
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    results: list[list[float]] = []
    settings = get_settings()
    async with httpx.AsyncClient(timeout=settings.embedding_timeout_seconds) as client:
        for start in range(0, len(texts), 10):
            batch = texts[start : start + 10]
            response = await client.post(
                url,
                headers=headers,
                json={"model": model, "input": {"texts": batch}},
            )
            response.raise_for_status()
            payload = response.json()
            items = ((payload.get("output") or {}).get("embeddings")) or []
            ordered = sorted(items, key=lambda item: item.get("text_index", 0))
            results.extend([item.get("embedding") or [] for item in ordered])
    return results


async def embed_documents(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    provider, url, key, model = _resolve()
    if not url:
        return []
    try:
        if provider == "dashscope":
            return await _embed_dashscope(url, key, model, texts)
        return await _embed_openai(url, key, model, texts)
    except Exception as exc:  # noqa: BLE001 - 外部服务失败必须降级
        log.warning("embedding_failed_fallback_bm25: %s", exc)
        return []


async def embed_query(text: str) -> list[float]:
    vectors = await embed_documents([text])
    return vectors[0] if vectors else []
