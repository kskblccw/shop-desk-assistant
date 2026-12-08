"""clawbot：用 iLink Bot API 登录的微信 bot。

职责：
1. 接收本人用手机发来的文件 → 解密保存 → 自动入库；
2. 接收本人用手机发来的文字 → 直接作为笔记入库，并回一条入库结果；
3. 接收「转本人」通知请求 → 通过 iLink sendmessage 发给本人。
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db import repositories as repo
from app.db.session import session_factory
from app.rag import indexer
from app.services import accounts, ilink

log = get_logger("clawbot")

_ACCOUNT_KEY = "clawbot_account"
_CONTEXT_KEY = "clawbot_context_tokens"
_BUF_KEY = "clawbot_buf"

_STATE: dict = {
    "polling": False,
    "connected": False,
    "last_poll_at": "",
    "last_message_at": "",
    "last_error": "",
}
_LOGIN: dict | None = None
_LOGIN_POLLING = False
_TASK: asyncio.Task | None = None
_LOCK = asyncio.Lock()


# ── 账号存取 ──────────────────────────────────────────────────────────────────


async def load_account() -> dict:
    settings = get_settings()
    async with session_factory()() as db:
        account = await repo.get_kv(db, _ACCOUNT_KEY)
    merged = {
        "token": str(account.get("token") or settings.ilink_bot_token or ""),
        "bot_id": str(account.get("bot_id") or settings.ilink_bot_id or ""),
        "base_url": str(
            account.get("base_url") or settings.ilink_base_url or "https://ilinkai.weixin.qq.com"
        ),
        "owner_user_id": str(
            account.get("owner_user_id") or settings.ilink_owner_user_id or ""
        ),
        "saved_at": account.get("saved_at") or "",
    }
    return merged


async def save_account(data: dict) -> None:
    payload = {
        "token": data.get("token") or "",
        "bot_id": data.get("bot_id") or "",
        "base_url": data.get("base_url") or get_settings().ilink_base_url,
        "owner_user_id": data.get("owner_user_id") or "",
        "saved_at": datetime.now().isoformat(timespec="seconds"),
    }
    async with session_factory()() as db:
        await repo.set_kv(db, _ACCOUNT_KEY, payload)
    _STATE["connected"] = bool(payload["token"])
    _STATE["last_error"] = ""


async def _clear_account() -> None:
    async with session_factory()() as db:
        await repo.set_kv(db, _ACCOUNT_KEY, {})
        await repo.set_kv(db, _BUF_KEY, {})
        await repo.set_kv(db, _CONTEXT_KEY, {})
    _STATE.update({"connected": False, "last_error": "", "last_poll_at": "", "last_message_at": ""})


async def _remember_context(user_id: str, token: str) -> None:
    if not user_id or not token:
        return
    async with session_factory()() as db:
        stored = await repo.get_kv(db, _CONTEXT_KEY)
        if not isinstance(stored, dict):
            stored = {}
        stored[user_id] = token
        if len(stored) > 50:
            stored = dict(list(stored.items())[-50:])
        await repo.set_kv(db, _CONTEXT_KEY, stored)


async def _context_for(user_id: str) -> str:
    async with session_factory()() as db:
        stored = await repo.get_kv(db, _CONTEXT_KEY)
    return str((stored or {}).get(user_id) or "")


# ── 扫码登录 ──────────────────────────────────────────────────────────────────


async def login_start() -> dict:
    global _LOGIN
    settings = get_settings()
    async with _LOCK:
        account = await load_account()
        tokens = [account["token"]] if account.get("token") else []
        data = await ilink.get_bot_qrcode(settings.ilink_base_url, tokens)
        qrcode = str(data.get("qrcode") or "")
        url = str(data.get("qrcode_img_content") or "")
        if not qrcode or not url:
            raise ilink.ILinKError(f"获取二维码失败：{data}")
        _LOGIN = {
            "qrcode": qrcode,
            "qrcode_url": url,
            "base_url": settings.ilink_base_url,
            "verify_code": "",
            "refreshed": 0,
            "started_at": time.time(),
        }
        return {"qrcode_url": url, "expires_in": 300}


async def login_submit_code(code: str) -> None:
    if _LOGIN is not None:
        _LOGIN["verify_code"] = (code or "").strip()


async def login_poll() -> dict:
    """前端轮询入口：同一时刻只允许一个长轮询在跑，其余请求立即返回等待中。"""
    global _LOGIN_POLLING
    if _LOGIN is None:
        return {"status": "none", "message": "请先生成登录二维码"}
    if time.time() - float(_LOGIN.get("started_at") or 0) > 300:
        return {"status": "expired", "message": "二维码已过期，请重新生成"}
    if _LOGIN_POLLING:
        return {
            "status": "wait",
            "qrcode_url": _LOGIN.get("qrcode_url", ""),
            "message": "正在等待手机确认…",
        }
    _LOGIN_POLLING = True
    try:
        return await _login_poll_once()
    finally:
        _LOGIN_POLLING = False


async def _login_poll_once() -> dict:
    global _LOGIN
    settings = get_settings()
    if _LOGIN is None:
        return {"status": "none", "message": "请先生成登录二维码"}
    if time.time() - float(_LOGIN.get("started_at") or 0) > 300:
        _LOGIN = None
        return {"status": "expired", "message": "二维码已过期，请重新生成"}

    async with _LOCK:
        session = _LOGIN
        try:
            data = await ilink.get_qrcode_status(
                session["base_url"], session["qrcode"], session.get("verify_code") or None
            )
        except ilink.ILinKError as exc:
            return {"status": "wait", "message": str(exc), "qrcode_url": session["qrcode_url"]}

    status = str(data.get("status") or "wait")

    if status == "scaned_but_redirect":
        host = str(data.get("redirect_host") or "").strip()
        if host and _LOGIN is not None:
            _LOGIN["base_url"] = f"https://{host}"
        return {"status": status, "qrcode_url": session["qrcode_url"], "message": "已扫码，正在切换接入点"}

    if status == "need_verifycode":
        return {
            "status": status,
            "qrcode_url": session["qrcode_url"],
            "message": "请输入手机微信上显示的数字",
            "retry": bool(session.get("verify_code")),
        }

    if status == "verify_code_blocked":
        _LOGIN["verify_code"] = ""
        return {"status": status, "qrcode_url": session["qrcode_url"], "message": "验证码多次错误"}

    if status == "expired":
        if _LOGIN is not None and int(_LOGIN.get("refreshed") or 0) < 3:
            _LOGIN["refreshed"] = int(_LOGIN.get("refreshed") or 0) + 1
            refreshed = await login_start()
            return {
                "status": "expired",
                "qrcode_url": refreshed["qrcode_url"],
                "message": "二维码已过期，已自动刷新，请重新扫描",
            }
        _LOGIN = None
        return {"status": "expired", "message": "二维码多次过期，请重新生成"}

    if status == "binded_redirect":
        _LOGIN = None
        return {"status": "binded_redirect", "message": "该微信已绑定过此 bot，无需重复登录"}

    if status == "confirmed":
        bot_token = str(data.get("bot_token") or "").strip()
        bot_id = str(data.get("ilink_bot_id") or "").strip()
        owner = str(data.get("ilink_user_id") or "").strip()
        base_url = str(data.get("baseurl") or settings.ilink_base_url).strip() or settings.ilink_base_url
        if not bot_token or not bot_id:
            return {"status": "error", "message": "登录返回缺少 bot_token / ilink_bot_id"}
        await save_account(
            {"token": bot_token, "bot_id": bot_id, "base_url": base_url, "owner_user_id": owner}
        )
        _LOGIN = None
        await ensure_started(force=True)
        log.info("clawbot_login_ok bot_id=%s owner=%s", bot_id, owner[:6] + "***" if owner else "")
        return {
            "status": "confirmed",
            "bot_id": bot_id,
            "owner_user_id": owner,
            "base_url": base_url,
            "message": "登录成功，clawbot 已接管文件入库与转本人通知",
        }

    label = {"wait": "等待扫码", "scaned": "已扫码，请在手机上确认"}.get(status, status)
    return {"status": status, "qrcode_url": session["qrcode_url"], "message": label}


async def logout() -> None:
    global _LOGIN
    account = await load_account()
    if account.get("token"):
        try:
            await ilink.notify_stop(account["base_url"], account["token"])
        except Exception:  # noqa: BLE001 - 退出失败不影响本地清理
            pass
    await stop()
    await _clear_account()
    _LOGIN = None


# ── 后台长轮询 ────────────────────────────────────────────────────────────────


async def ensure_started(*, force: bool = False) -> bool:
    global _TASK
    settings = get_settings()
    if not settings.clawbot_enabled:
        return False
    account = await load_account()
    if not account.get("token"):
        return False
    if _TASK is not None and not _TASK.done():
        if not force:
            return True
        await stop()
    _STATE["connected"] = True
    _TASK = asyncio.create_task(_poll_loop(), name="clawbot-poll")
    log.info("clawbot_poll_started bot_id=%s", account.get("bot_id"))
    return True


async def stop() -> None:
    global _TASK
    if _TASK is not None:
        _TASK.cancel()
        try:
            await _TASK
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _TASK = None
    _STATE["polling"] = False


async def _poll_loop() -> None:
    settings = get_settings()
    failures = 0
    notify_sent = False
    try:
        while True:
            account = await load_account()
            token = account.get("token") or ""
            if not token:
                await asyncio.sleep(5)
                continue
            base_url = account.get("base_url") or settings.ilink_base_url

            if not notify_sent:
                try:
                    await ilink.notify_start(base_url, token)
                    notify_sent = True
                except Exception as exc:  # noqa: BLE001
                    log.debug("notify_start_failed: %s", exc)

            async with session_factory()() as db:
                buf_data = await repo.get_kv(db, _BUF_KEY)
            buf = str((buf_data or {}).get("buf") or "")

            _STATE["polling"] = True
            _STATE["last_poll_at"] = datetime.now().isoformat(timespec="seconds")
            try:
                data = await ilink.get_updates(
                    base_url,
                    token,
                    buf,
                    timeout=max(10, settings.ilink_long_poll_seconds),
                )
            except ilink.ILinKError as exc:
                failures += 1
                _STATE["last_error"] = str(exc)
                log.warning("clawbot_getupdates_failed(%s): %s", failures, exc)
                await asyncio.sleep(2 if failures < 3 else 30)
                if failures >= 3:
                    failures = 0
                continue

            ret = data.get("ret")
            errcode = data.get("errcode")
            if (ret not in (None, 0)) or (errcode not in (None, 0)):
                if ret == -14 or errcode == -14:
                    _STATE["connected"] = False
                    _STATE["last_error"] = "bot token 已失效，请重新扫码登录"
                    log.warning("clawbot_token_stale")
                    await asyncio.sleep(60)
                    continue
                failures += 1
                _STATE["last_error"] = (
                    f"getUpdates ret={ret} errcode={errcode} {data.get('errmsg') or ''}".strip()
                )
                log.warning("clawbot_getupdates_error: %s", _STATE["last_error"])
                await asyncio.sleep(2 if failures < 3 else 30)
                continue

            failures = 0
            _STATE["connected"] = True
            _STATE["last_error"] = ""

            new_buf = str(data.get("get_updates_buf") or "")
            if new_buf and new_buf != buf:
                async with session_factory()() as db:
                    await repo.set_kv(db, _BUF_KEY, {"buf": new_buf})

            messages = data.get("msgs") or []
            if messages:
                _STATE["last_message_at"] = datetime.now().isoformat(timespec="seconds")
                for message in messages:
                    try:
                        await _handle_message(message, account)
                    except Exception:  # noqa: BLE001 - 单条失败不能中断轮询
                        log.exception("clawbot_message_failed")
    except asyncio.CancelledError:
        try:
            account = await load_account()
            if account.get("token"):
                await ilink.notify_stop(account.get("base_url") or settings.ilink_base_url, account["token"])
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        _STATE["polling"] = False


# ── 入站消息处理（只入库，不回复）─────────────────────────────────────────────


def _allowed_users(account: dict) -> set[str]:
    settings = get_settings()
    users = {account.get("owner_user_id") or "", settings.ilink_owner_user_id}
    users.update(settings.allow_from_list)
    return {user for user in users if user}


async def _handle_message(message: dict, account: dict) -> None:
    from_user = str(message.get("from_user_id") or "")
    context_token = str(message.get("context_token") or "")
    if from_user and context_token:
        await _remember_context(from_user, context_token)

    allowed = _allowed_users(account)
    if not allowed or from_user not in allowed:
        log.info("clawbot_ignored_sender from=%s", from_user[:8] + "***" if from_user else "(empty)")
        return

    for item in message.get("item_list") or []:
        item_type = item.get("type")
        if item_type == ilink.ITEM_FILE:
            await _ingest_file(item.get("file_item") or {}, from_user)
        elif item_type == ilink.ITEM_TEXT:
            text = str((item.get("text_item") or {}).get("text") or "").strip()
            if text:
                await _ingest_text(text, from_user, context_token, account)


def _text_title(text: str) -> str:
    first = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    return first[:40] or f"ClawBot 笔记 {datetime.now().strftime('%m-%d %H:%M')}"


async def _ingest_text(text: str, from_user: str, context_token: str, account: dict) -> None:
    """手机 clawbot 发来的文字直接作为笔记入库，并回执结果。"""
    title = _text_title(text)
    async with session_factory()() as db:
        active = await accounts.active_account(db)
        document, message = await indexer.ingest_text(
            db,
            account_id=active.id,
            title=title,
            content=text,
            source="phone",
            source_ref=f"clawbot:{from_user}",
            doc_type="note",
        )
        if document is None:
            await repo.add_ingest_event(
                db,
                account_id=active.id,
                file_name=title,
                file_path="",
                sha256="",
                status="failed",
                message=message,
                trigger="clawbot",
            )
            reply = f"入库失败：{message}"
            status = "failed"
        else:
            status = "duplicate" if message else "ok"
            reply = message or f"已入库：《{document.title}》{document.chunk_count} 段"
            await repo.add_ingest_event(
                db,
                account_id=active.id,
                file_name=title,
                file_path="",
                sha256=document.sha256,
                status=status,
                message=reply,
                document_id=document.id,
                trigger="clawbot",
            )
    await _reply_text(from_user, reply, context_token, account)
    log.info("clawbot_text_ingested title=%s status=%s", title, status)


async def _reply_text(user_id: str, text: str, context_token: str, account: dict) -> None:
    token = account.get("token") or ""
    if not token or not user_id:
        return
    try:
        await ilink.send_text(
            account.get("base_url") or get_settings().ilink_base_url,
            token,
            user_id,
            text,
            context_token=context_token or None,
        )
    except ilink.ILinKError as exc:
        log.warning("clawbot_reply_failed: %s", exc)


async def _ingest_file(file_item: dict, from_user: str) -> None:
    media = file_item.get("media") or {}
    file_name = ilink.sanitize_filename(str(file_item.get("file_name") or "file.bin"))
    async with session_factory()() as db:
        account = await accounts.active_account(db)
    account_id = account.id
    try:
        raw = await ilink.download_media(media)
    except ilink.ILinKError as exc:
        log.warning("clawbot_file_download_failed name=%s err=%s", file_name, exc)
        async with session_factory()() as db:
            await repo.add_ingest_event(
                db,
                account_id=account_id,
                file_name=file_name,
                file_path="",
                sha256="",
                status="failed",
                message=f"下载/解密失败：{exc}",
                trigger="clawbot",
            )
        return

    settings = get_settings()
    target_dir = settings.clawbot_files_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target_path = target_dir / f"{stamp}_{file_name}"
    try:
        await asyncio.to_thread(target_path.write_bytes, raw)
    except OSError as exc:
        log.warning("clawbot_file_save_failed: %s", exc)

    async with session_factory()() as db:
        document, message = await indexer.ingest_bytes(
            db,
            account_id=account_id,
            file_name=file_name,
            raw=raw,
            source="phone",
            source_ref=str(target_path) if target_path.exists() else f"clawbot:{from_user}",
        )
        if document is None:
            await repo.add_ingest_event(
                db,
                account_id=account_id,
                file_name=file_name,
                file_path=str(target_path),
                sha256="",
                status="failed",
                message=message,
                trigger="clawbot",
            )
            log.warning("clawbot_ingest_failed name=%s msg=%s", file_name, message)
            return
        await repo.add_ingest_event(
            db,
            account_id=account_id,
            file_name=file_name,
            file_path=str(target_path),
            sha256=document.sha256,
            status="ok" if not message else "duplicate",
            message=message or f"已入库：《{document.title}》{document.chunk_count} 段",
            document_id=document.id,
            trigger="clawbot",
        )
    log.info("clawbot_ingested name=%s chunks=%s", file_name, document.chunk_count)


# ── 对外：发消息给本人 ────────────────────────────────────────────────────────


async def send_to_owner(text: str) -> tuple[bool, str]:
    settings = get_settings()
    account = await load_account()
    token = account.get("token") or ""
    owner = account.get("owner_user_id") or settings.ilink_owner_user_id
    if not token:
        return False, "clawbot 未登录（请在设置页扫码登录）"
    if not owner:
        return False, "未配置接收通知的本人微信 ID"
    context_token = await _context_for(owner)
    try:
        result = await ilink.send_text(
            account.get("base_url") or settings.ilink_base_url,
            token,
            owner,
            text,
            context_token=context_token or None,
        )
    except ilink.ILinKError as exc:
        log.warning("clawbot_send_failed: %s", exc)
        return False, str(exc)
    return True, f"已通过 clawbot 发送（message_id={result.get('message_id') or 'n/a'}）"


async def snapshot() -> dict:
    settings = get_settings()
    account = await load_account()
    return {
        "enabled": settings.clawbot_enabled,
        "logged_in": bool(account.get("token")),
        "connected": bool(account.get("token")) and bool(_STATE["connected"]),
        "polling": bool(_STATE["polling"]),
        "bot_id": account.get("bot_id") or "",
        "owner_user_id": account.get("owner_user_id") or "",
        "base_url": account.get("base_url") or settings.ilink_base_url,
        "saved_at": account.get("saved_at") or "",
        "last_poll_at": _STATE["last_poll_at"],
        "last_message_at": _STATE["last_message_at"],
        "last_error": _STATE["last_error"],
        "login_pending": _LOGIN is not None,
        "files_dir": str(settings.clawbot_files_dir),
    }
