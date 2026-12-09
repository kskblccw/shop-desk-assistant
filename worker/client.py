"""与后端 AI 服务通信的客户端（worker 侧，同步）。

只依赖 requests（微信自动化层本身已依赖），不额外增加 worker 环境负担。
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import requests

BACKEND_URL = os.environ.get("ATTENDANT_BACKEND", "http://127.0.0.1:8787").rstrip("/")
# 后端整条链（生成 → 可检索一次 → 质检 → 最多重写一次）最长 AGENT_BUDGET_SECONDS，
# 这里要留出网络与落库的余量，否则 worker 先超时会让「后端已写库、微信没发出去」错位。
TIMEOUT = float(os.environ.get("ATTENDANT_TIMEOUT", "100"))


def _read_token() -> str:
    """访问口令：优先取控制台注入的环境变量，其次读 data/access_token.txt。"""
    token = (os.environ.get("ATTENDANT_TOKEN") or "").strip()
    if token:
        return token
    candidates = [Path(__file__).resolve().parents[1], Path.cwd()]
    for base in candidates:
        path = base / "data" / "access_token.txt"
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if value:
            return value
    return ""


TOKEN = _read_token()


def _headers() -> dict:
    return {"X-Auth-Token": TOKEN} if TOKEN else {}


def _log(message: str) -> None:
    print(f"[worker] {message}", flush=True)


if not TOKEN:
    _log("未找到访问口令（data/access_token.txt），后端若已启用鉴权将全部静默")


def ask_reply(contact: str, text: str, images: list[dict] | None = None) -> dict:
    """请求后端决策。任何异常都返回 silent，绝不冒险乱发消息。

    只在「连不上后端」时重试一次。等后端超时说明后端可能已经处理完并写库了，
    这时再发一次只会拿到「重复消息」的空结果，白等一轮还会卡住整个扫描循环。
    """
    data_urls = [
        str(item.get("data_url"))
        for item in (images or [])
        if isinstance(item, dict) and item.get("data_url")
    ][:3]
    payload = {"contact": contact, "text": text or "", "images": data_urls, "trigger": "ai"}

    last_error = ""
    for attempt in range(2):
        try:
            # 连接阶段单独给一个短超时，后端没起来时不必干等 TIMEOUT 秒
            response = requests.post(
                f"{BACKEND_URL}/api/wechat/reply",
                json=payload,
                headers=_headers(),
                timeout=(5, TIMEOUT),
            )
            response.raise_for_status()
            body = response.json()
            if body.get("action") == "reply" and body.get("reply"):
                return body
            _log(f"[不回复] {contact}: {body.get('reason') or body.get('action')}")
            return {"action": "silent", "reason": body.get("reason") or ""}
        except requests.exceptions.ConnectionError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt == 0:
                time.sleep(1.0)
        except Exception as exc:  # noqa: BLE001 - 后端异常时宁可不回
            last_error = f"{type(exc).__name__}: {exc}"
            break
    _log(f"[后端不可用] {last_error}")
    return {"action": "silent", "reason": last_error}


def heartbeat(payload: dict) -> None:
    try:
        requests.post(
            f"{BACKEND_URL}/api/wechat/heartbeat",
            json=payload,
            headers=_headers(),
            timeout=5,
        )
    except Exception:  # noqa: BLE001 - 心跳失败不影响主循环
        pass
