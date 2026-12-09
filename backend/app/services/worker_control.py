"""从网页控制台启停微信自动化脚本（worker）。

worker 需要 Python 3.11/3.12（rapidocr 限制），路径由 WORKER_PYTHON 指定。
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import subprocess
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ROOT_DIR, get_settings
from app.core.logging import get_logger
from app.core.security import get_access_token
from app.db import repositories as repo

log = get_logger("worker_control")

KV_KEY = "worker_process"
_CREATE_NO_WINDOW = 0x08000000
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_STILL_ACTIVE = 259
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class WorkerControlError(RuntimeError):
    pass


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    handle = ctypes.windll.kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
    )
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return bool(ok) and code.value == _STILL_ACTIVE
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _process_path(pid: int) -> str:
    handle = ctypes.windll.kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
    )
    if not handle:
        return ""
    try:
        size = ctypes.c_ulong(1024)
        buf = ctypes.create_unicode_buffer(1024)
        ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(
            handle, 0, buf, ctypes.byref(size)
        )
        return buf.value if ok else ""
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _orphan_worker_pid() -> int | None:
    """读取 vendor 目录里的 pid 文件，找出不是控制台启动、但仍在跑的 worker。"""
    pid_file = ROOT_DIR / "vendor" / "wechat_bot" / "wechat_bot_dev.pid"
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if not _alive(pid):
        return None
    # 防止 pid 复用误杀别的进程：确认它就是配置里的 worker 解释器
    expected = str(Path(get_settings().worker_python).expanduser()).lower()
    actual = _process_path(pid).lower()
    if expected and actual and actual != expected:
        return None
    return pid


def _paths() -> tuple[Path, Path, Path]:
    settings = get_settings()
    python_path = Path(settings.worker_python).expanduser()
    script_path = (ROOT_DIR / settings.worker_script).resolve()
    log_path = settings.data_path / "worker.out.log"
    return python_path, script_path, log_path


def _tail(log_path: Path, lines: int = 15) -> str:
    try:
        content = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


async def _read_state(db: AsyncSession) -> dict:
    return await repo.get_kv(db, KV_KEY)


async def status(db: AsyncSession) -> dict:
    settings = get_settings()
    python_path, script_path, log_path = _paths()
    state = await _read_state(db)
    pid = state.get("pid")
    running = _alive(pid)
    if not running:
        # 可能是手动启动或后端重启前遗留的 worker：从 pid 文件把它接管回来，
        # 否则控制台会误以为没在运行，点启动只会再拉起一个被单实例互斥挡掉的进程
        orphan = _orphan_worker_pid()
        if orphan:
            pid = orphan
            running = True
            state = {"pid": orphan, "started_at": "", "external": True}
        elif pid:
            await repo.set_kv(db, KV_KEY, {})
            state = {}
    return {
        "running": running,
        "pid": pid if running else None,
        "started_at": state.get("started_at") if running else "",
        "external": bool(state.get("external")) if running else False,
        "python": str(python_path),
        "python_exists": python_path.exists(),
        "script": str(script_path),
        "script_exists": script_path.exists(),
        "log_path": str(log_path),
        "log_tail": _tail(log_path) if not running else "",
        "heartbeat_timeout": settings.worker_heartbeat_timeout,
    }


def _spawn(python: str, script: Path, log_path: Path, env: dict) -> subprocess.Popen:
    """同步启动子进程；由调用方放进线程池，避免阻塞事件循环。"""
    log_file = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    try:
        log_file.write(
            f"\n===== {datetime.now().isoformat(timespec='seconds')} 控制台启动 worker =====\n"
        )
        log_file.flush()
        return subprocess.Popen(
            [python, str(script)],
            cwd=str(ROOT_DIR),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=env,
            creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP,
        )
    finally:
        log_file.close()


async def start(db: AsyncSession) -> dict:
    current = await status(db)
    if current["running"]:
        return {**current, "message": "微信助手已在运行"}
    if not current["python_exists"]:
        raise WorkerControlError(
            f"找不到 Python 解释器：{current['python']}。"
            "请安装 Python 3.11 并安装 vendor/wechat_bot/requirements.txt，"
            "或修改 .env 里的 WORKER_PYTHON。"
        )
    if not current["script_exists"]:
        raise WorkerControlError(f"找不到 worker 脚本：{current['script']}")

    log_path = Path(current["log_path"])
    log_path.parent.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env.setdefault("ATTENDANT_BACKEND", "http://127.0.0.1:8787")
    env.setdefault("ATTENDANT_TIMEOUT", str(get_settings().worker_timeout_seconds))
    env.setdefault("ATTENDANT_TOKEN", get_access_token())
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")

    try:
        process = await asyncio.to_thread(
            _spawn, str(current["python"]), Path(current["script"]), log_path, env
        )
    except OSError as exc:
        raise WorkerControlError(f"启动失败：{exc}") from exc

    await repo.set_kv(
        db,
        KV_KEY,
        {"pid": process.pid, "started_at": datetime.now().isoformat(timespec="seconds")},
    )
    await asyncio.sleep(3.0)

    if not _alive(process.pid):
        detail = _tail(log_path, 25)
        await repo.set_kv(db, KV_KEY, {})
        raise WorkerControlError(
            "worker 启动后立即退出，常见原因：Python 版本不是 3.11/3.12，"
            "或未安装 vendor/wechat_bot/requirements.txt。\n" + detail
        )

    log.info("worker_started pid=%s", process.pid)
    return {**(await status(db)), "message": "微信助手已启动"}


async def stop(db: AsyncSession) -> dict:
    current = await status(db)
    pid = current.get("pid")
    if not current["running"] or not pid:
        await repo.set_kv(db, KV_KEY, {})
        return {"running": False, "message": "微信助手未在运行"}
    try:
        await asyncio.to_thread(
            subprocess.run,
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=_CREATE_NO_WINDOW,
            check=False,
        )
    except OSError as exc:
        raise WorkerControlError(f"停止失败：{exc}") from exc

    for _ in range(10):
        if not _alive(pid):
            break
        await asyncio.sleep(0.5)
    await repo.set_kv(db, KV_KEY, {})
    # 主动停止后立即让控制台显示离线，不必等心跳超时
    await repo.set_kv(db, "worker_heartbeat", {})
    log.info("worker_stopped pid=%s", pid)
    return {"running": False, "pid": pid, "message": "微信助手已停止"}


async def stop_if_running(db: AsyncSession) -> bool:
    current = await status(db)
    if not current["running"]:
        return False
    await stop(db)
    return True
