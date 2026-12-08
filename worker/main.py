"""微信 UI 自动化 worker：设备层（vendor 原版）+ 后端决策。

vendor/wechat_bot 一行不改；本进程只做三件事：
1. 把 bot 的 generate_ai_reply 换成「问后端」，微信收发仍走原版；
2. 同一好友同一内容在极短窗口内只问一次后端，OCR 反复识别时不再打爆后端；
3. 定时上报心跳，让控制台知道微信是否在跑。
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import client  # noqa: E402
import device  # noqa: E402

# AI 不回复时聊天窗口里没有我方气泡，同一帧会被 OCR 反复识别；
# 这个窗口内重复上报直接复用上一次结果，不再请求后端。
REPEAT_TTL_SECONDS = 30

_device: device.WechatDevice | None = None
_state = {"last_error": "", "started_at": datetime.now().isoformat(timespec="seconds")}
_repeats: dict[str, float] = {}
_repeat_lock = threading.Lock()


def _repeat_key(sender, message_content, images) -> str:
    digest = hashlib.sha256()
    digest.update(str(sender).encode("utf-8"))
    digest.update(b"\x00")
    digest.update(str(message_content or "").encode("utf-8"))
    digest.update(b"\x00")
    digest.update(str(len(images or [])).encode("utf-8"))
    return digest.hexdigest()


def _log(message: str) -> None:
    if _device is not None:
        _device.log(message)


def _remember_repeat(key: str, now: float) -> None:
    with _repeat_lock:
        _repeats[key] = now
        if len(_repeats) > 300:
            for stale in [k for k, ts in _repeats.items() if now - ts > REPEAT_TTL_SECONDS]:
                _repeats.pop(stale, None)


def generate_ai_reply(sender, message_content, images=None):
    """替换原版的大模型直连：改为交给后端 AI 服务决策，避免本地重复实现。"""
    key = _repeat_key(sender, message_content, images)
    now = time.time()
    with _repeat_lock:
        last = _repeats.get(key)
        if last is not None and now - last < REPEAT_TTL_SECONDS:
            return ""

    try:
        result = client.ask_reply(str(sender), str(message_content or ""), images)
    except Exception as exc:  # noqa: BLE001 - 兜底，绝不让异常打断扫描循环
        _state["last_error"] = f"{type(exc).__name__}: {exc}"
        _log(f"⚠️ [AI 服务异常] {exc}")
        _remember_repeat(key, now)
        return ""

    if result.get("action") != "reply":
        _log(f"🤐 [本轮不回复] {result.get('reason') or ''}")
        _remember_repeat(key, now)
        return ""
    return str(result.get("reply") or "")


def _heartbeat_loop() -> None:
    while True:
        try:
            if _device is not None:
                client.heartbeat(
                    {
                        "pid": os.getpid(),
                        "wechat_ok": _device.window_ok(),
                        "last_scan_at": datetime.now().isoformat(timespec="seconds"),
                        "sends_today": _device.sends_recent(),
                        "last_error": _state["last_error"],
                    }
                )
        except Exception:  # noqa: BLE001 - 心跳线程不能退出
            pass
        time.sleep(10)


def main() -> None:
    global _device
    try:
        _device = device.WechatDevice()
    except Exception as exc:  # noqa: BLE001 - OCR 依赖缺失时给出明确指引
        print("=" * 68, flush=True)
        print("启动失败：无法加载微信自动化核心（vendor/wechat_bot）。", flush=True)
        print(f"原因：{exc}", flush=True)
        print("请确认已安装 vendor/wechat_bot/requirements.txt，并使用 Python 3.11/3.12。", flush=True)
        print("=" * 68, flush=True)
        raise

    # 模块加载后立刻接管，避免任何窗口期误用原版直连大模型的实现
    _device.install_reply_hook(generate_ai_reply)

    threading.Thread(target=_heartbeat_loop, name="heartbeat", daemon=True).start()
    _device.log("=" * 60)
    _device.log("🧠 AI 决策已切换到后端服务（LangGraph + 知识库 + 转本人）")
    _device.log("=" * 60)
    _device.run()


if __name__ == "__main__":
    main()
