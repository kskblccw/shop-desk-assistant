"""微信窗口离屏挂载（网页控制台版）。

等价于原版 GUI 的「👻 隐藏微信至离屏」按钮：把微信主窗口移到 (-3000, -3000)
的负坐标离屏区，桌面不再占位；DWM / PrintWindow 依然能抓到 100% 真实画面。
再点一次则还原到隐藏前记录的桌面位置。

这里只做 Win32 窗口定位与显隐，不涉及微信的收发消息逻辑。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db import repositories as repo
from app.services import wechat_config

log = get_logger("wechat_window")

user32 = ctypes.windll.user32
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, ctypes.c_ssize_t)

KV_KEY = "wechat_window"
OFFSCREEN_X = -3000
OFFSCREEN_Y = -3000
DEFAULT_RECT = [100, 100, 1100, 750]
_SW_RESTORE = 9
_SWP_SHOWWINDOW = 0x0040
_SWP_NOACTIVATE = 0x0010
_FLAGS = _SWP_SHOWWINDOW | _SWP_NOACTIVATE


class WindowError(RuntimeError):
    pass


class _WindowPlacement(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("rcNormalPosition", wintypes.RECT),
    ]


def _find_wechat_hwnd() -> int | None:
    """按窗口类名定位微信主窗口（与原版 get_wechat_hwnd 的筛选规则一致）。"""
    candidates: list[tuple[int, str]] = []

    def _enum(hwnd, _lparam):
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buf, 256)
        cls = class_buf.value
        if "Qt51514QWindowIcon" in cls or "WeChatMainWndForPC" in cls:
            title_buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title_buf, 256)
            candidates.append((hwnd, title_buf.value))
        return True

    user32.EnumWindows(WNDENUMPROC(_enum), 0)
    if not candidates:
        return None
    # 微信 4.x 的空壳代理窗口标题固定为纯英文 Weixin，优先选真实主窗口
    real = [hwnd for hwnd, title in candidates if title != "Weixin"]
    return (real or [hwnd for hwnd, _ in candidates])[0]


def _rect(hwnd: int) -> list[int]:
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return [int(rect.left), int(rect.top), int(rect.right - rect.left), int(rect.bottom - rect.top)]


def _normal_rect(hwnd: int) -> list[int] | None:
    """最小化状态下也能拿到还原后的正常位置尺寸。"""
    try:
        placement = _WindowPlacement()
        placement.length = ctypes.sizeof(_WindowPlacement)
        if user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
            normal = placement.rcNormalPosition
            width = int(normal.right - normal.left)
            height = int(normal.bottom - normal.top)
            if width >= 400 and height >= 300 and normal.left >= -500 and normal.top >= -500:
                return [int(normal.left), int(normal.top), width, height]
    except Exception:  # noqa: BLE001 - 取不到时交给调用方回退
        log.exception("window_placement_failed hwnd=%s", hwnd)
    return None


def _is_truly_offscreen(hwnd: int, rect: list[int]) -> bool:
    # 只有「没被系统最小化」且坐标落在负向离屏区，才算真正的离屏隐藏
    return (not bool(user32.IsIconic(hwnd))) and (rect[0] < -500 or rect[1] < -500)


def current_state() -> dict:
    hwnd = _find_wechat_hwnd()
    if not hwnd:
        return {"found": False, "state": "missing", "rect": None}
    rect = _rect(hwnd)
    if user32.IsIconic(hwnd):
        state = "minimized"
    elif _is_truly_offscreen(hwnd, rect):
        state = "hidden"
    else:
        state = "shown"
    return {"found": True, "state": state, "rect": rect}


def _validate_rect(rect: list[int] | None) -> list[int]:
    try:
        x, y, width, height = [int(value) for value in (rect or DEFAULT_RECT)[:4]]
    except (TypeError, ValueError):
        x, y, width, height = DEFAULT_RECT
    width, height = max(400, width), max(300, height)
    screen_w = int(user32.GetSystemMetrics(0))
    screen_h = int(user32.GetSystemMetrics(1))
    if x < 0 or x > screen_w - 200 or y < 0 or y > screen_h - 200:
        x = max(50, int((screen_w - width) / 2))
        y = max(50, int((screen_h - height) / 2))
    return [x, y, width, height]


async def _load_saved_rect(db: AsyncSession) -> list[int]:
    data = await repo.get_kv(db, KV_KEY)
    rect = data.get("rect") if isinstance(data, dict) else None
    return rect if isinstance(rect, list) and len(rect) >= 4 else list(DEFAULT_RECT)


async def toggle(db: AsyncSession) -> dict:
    """离屏与桌面之间切换一次，返回切换后的状态。"""
    hwnd = _find_wechat_hwnd()
    if not hwnd:
        raise WindowError("未检测到微信窗口，请先打开微信")

    rect = _rect(hwnd)
    saved = await _load_saved_rect(db)

    if _is_truly_offscreen(hwnd, rect):
        x, y, width, height = _validate_rect(saved)
        user32.ShowWindow(hwnd, _SW_RESTORE)
        user32.SetWindowPos(hwnd, 0, x, y, width, height, _FLAGS)
        log.info("wechat_window_restored rect=%s", [x, y, width, height])
        return {
            "state": "shown",
            "rect": [x, y, width, height],
            "message": f"微信已还原到桌面 ({x}, {y})，{width}x{height}",
        }

    # 隐藏前先记住桌面位置：正常状态记当前矩形，最小化则取还原后的正常矩形
    if user32.IsIconic(hwnd):
        normal = _normal_rect(hwnd)
        if normal:
            saved = normal
    elif rect[0] >= -500 and rect[1] >= -500 and rect[2] >= 400 and rect[3] >= 300:
        saved = rect

    _, _, width, height = _validate_rect(saved)
    await repo.set_kv(db, KV_KEY, {"rect": [int(value) for value in saved]})
    user32.ShowWindow(hwnd, _SW_RESTORE)
    user32.SetWindowPos(hwnd, 0, OFFSCREEN_X, OFFSCREEN_Y, width, height, _FLAGS)
    log.info("wechat_window_hidden saved=%s", saved)
    message = "微信已隐藏至离屏，桌面不再占位"
    if wechat_config.load_wechat_config().get("foreground_only", True):
        message += "；当前是前台常驻模式，微信不在前台时不会自动回复，要离屏自动回复请到「设置 → 微信与 AI」关闭该模式"
    return {
        "state": "hidden",
        "rect": [OFFSCREEN_X, OFFSCREEN_Y, width, height],
        "message": message,
    }
