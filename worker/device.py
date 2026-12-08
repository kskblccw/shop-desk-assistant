"""设备层：唯一直接接触 vendor/wechat_bot 的地方。

vendor 的 wechat_ai_bot_dev.py 是原版微信 UI 自动化（截图 / OCR / 点击 / 发送），
一行不改。这里只把它包成一组稳定原语，上层循环与后端决策都不再直接碰 vendor。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
VENDOR_DIR = ROOT_DIR / "vendor" / "wechat_bot"


def load_bot():
    """导入 vendor 原版微信自动化模块（导入时会初始化 OCR 与界面常量）。"""
    if str(VENDOR_DIR) not in sys.path:
        sys.path.insert(0, str(VENDOR_DIR))
    import wechat_ai_bot_dev

    return wechat_ai_bot_dev


class WechatDevice:
    """把 vendor 的界面操作收敛成设备原语。"""

    def __init__(self) -> None:
        self.bot = load_bot()

    def log(self, message: str) -> None:
        self.bot.log(message)

    def window_ok(self) -> bool:
        hwnd, _version = self.bot.get_wechat_hwnd()
        return bool(hwnd)

    def sends_recent(self) -> int:
        """最近 1 小时内的发送条数（原版节流计数，只读）。"""
        return len(getattr(self.bot, "_SEND_TIMESTAMPS", []) or [])

    def install_reply_hook(self, handler) -> None:
        """替换原版的「直连大模型生成回复」，交给后端决策。"""
        self.bot.generate_ai_reply = handler

    def run(self) -> None:
        """主循环：扫码、切会话、拟人延迟、发送时序全部沿用原版。"""
        self.bot.main_loop()
