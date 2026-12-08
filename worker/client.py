"""与后端 AI 服务通信的客户端（worker 侧，同步）。

只依赖 requests（微信自动化层本身已依赖），不额外增加 worker 环境负担。
"""

from __future__ import annotations

import os
import time

import requests

BACKEND_URL = os.environ.get("ATTENDANT_BACKEND", "http://127.0.0.1:8787").rstrip("/")
TIMEOUT = float(os.environ.get("ATTENDANT_TIMEOUT", "40"))


def _log(message: str) -> None:
    print(f"[worker] {message}", flush=True)


def ask_reply(contact: str, text: str, images: list[dict] | None = None) -> dict:
    """请求后端决策。任何异常都返回 silent，绝不冒险乱发消息。"""
    data_urls = [
        str(item.get("data_url"))
        for item in (images or [])
        if isinstance(item, dict) and item.get("data_url")
    ][:3]
    payload = {"contact": contact, "text": text or "", "images": data_urls, "trigger": "ai"}

    last_error = ""
    for attempt in range(2):
        try:
            response = requests.post(
                f"{BACKEND_URL}/api/wechat/reply", json=payload, timeout=TIMEOUT
            )
            response.raise_for_status()
            body = response.json()
            if body.get("action") == "reply" and body.get("reply"):
                return body
            _log(f"[不回复] {contact}: {body.get('reason') or body.get('action')}")
            return {"action": "silent", "reason": body.get("reason") or ""}
        except Exception as exc:  # noqa: BLE001 - 后端异常时宁可不回
            last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(1.0 + attempt)
    _log(f"[后端不可用] {last_error}")
    return {"action": "silent", "reason": last_error}


def heartbeat(payload: dict) -> None:
    try:
        requests.post(f"{BACKEND_URL}/api/wechat/heartbeat", json=payload, timeout=5)
    except Exception:  # noqa: BLE001 - 心跳失败不影响主循环
        pass
