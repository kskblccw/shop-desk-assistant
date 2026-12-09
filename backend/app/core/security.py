"""本地访问口令：生成、持久化与请求校验。

控制台只监听 127.0.0.1，但同机的其它程序或浏览器页面依然能直接调接口，
所以所有 /api 路由都要求带上访问口令（X-Auth-Token 或 Bearer）。

口令来源优先级：.env 的 ACCESS_TOKEN > data/access_token.txt > 首次启动自动生成。
"""

from __future__ import annotations

import secrets
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger("security")

TOKEN_FILE_NAME = "access_token.txt"
# 健康检查要能被探活脚本直接访问，不参与鉴权
PUBLIC_PATHS = ("/api/health",)

_TOKEN_CACHE = ""


def token_file() -> Path:
    return get_settings().data_path / TOKEN_FILE_NAME


def get_access_token() -> str:
    """返回当前口令；未配置时生成一次并落盘，避免重启后前端失效。"""
    global _TOKEN_CACHE
    if _TOKEN_CACHE:
        return _TOKEN_CACHE

    configured = (get_settings().access_token or "").strip()
    if configured:
        _TOKEN_CACHE = configured
        return _TOKEN_CACHE

    path = token_file()
    try:
        existing = path.read_text(encoding="utf-8").strip()
    except OSError:
        existing = ""

    if not existing:
        existing = secrets.token_urlsafe(24)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(existing + "\n", encoding="utf-8")
            path.chmod(0o600)
        except OSError as exc:
            log.warning("access_token_write_failed path=%s err=%s", path, exc)
        log.info("access_token_generated path=%s", path)

    _TOKEN_CACHE = existing
    return _TOKEN_CACHE


def reset_cache() -> None:
    global _TOKEN_CACHE
    _TOKEN_CACHE = ""


def extract_token(request: Request) -> str:
    header = (request.headers.get("x-auth-token") or "").strip()
    if header:
        return header
    authorization = (request.headers.get("authorization") or "").strip()
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return (request.cookies.get("attendant_token") or "").strip()


def is_public(path: str, method: str) -> bool:
    if method == "OPTIONS":
        return True
    return path in PUBLIC_PATHS


async def auth_middleware(request: Request, call_next):
    settings = get_settings()
    path = request.url.path
    if not path.startswith(settings.api_prefix) or is_public(path, request.method):
        return await call_next(request)

    expected = get_access_token()
    provided = extract_token(request)
    if not expected or not provided or not secrets.compare_digest(provided, expected):
        return JSONResponse(
            status_code=401,
            content={"detail": "未授权：缺少或错误的访问口令", "code": "unauthorized"},
        )
    return await call_next(request)
