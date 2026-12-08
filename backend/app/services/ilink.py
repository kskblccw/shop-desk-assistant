"""腾讯 iLink Bot API 客户端（async）。

协议来源：@tencent-weixin/openclaw-weixin 的 iLink 调用约定。
所有 CGI 走 JSON over HTTP，鉴权为 Bearer bot token + 固定 App-Id 头。
"""

from __future__ import annotations

import base64
import os
import random
import uuid
from urllib.parse import quote

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger("ilink")

DEFAULT_API_TIMEOUT = 20.0
QR_STATUS_TIMEOUT = 35.0

# proto: MessageType / MessageState / MessageItemType / UploadMediaType
MSG_TYPE_BOT = 2
MSG_STATE_FINISH = 2
ITEM_TEXT = 1
ITEM_IMAGE = 2
ITEM_VOICE = 3
ITEM_FILE = 4
ITEM_VIDEO = 5


class ILinKError(RuntimeError):
    pass


def _client_version(version: str) -> int:
    parts = [int(p) if p.isdigit() else 0 for p in (version or "0.0.0").split(".")]
    major = parts[0] if len(parts) > 0 else 0
    minor = parts[1] if len(parts) > 1 else 0
    patch = parts[2] if len(parts) > 2 else 0
    return ((major & 0xFF) << 16) | ((minor & 0xFF) << 8) | (patch & 0xFF)


def _wechat_uin() -> str:
    value = random.randint(0, 0xFFFFFFFF)
    return base64.b64encode(str(value).encode("utf-8")).decode("ascii")


def _base_info() -> dict:
    settings = get_settings()
    return {
        "channel_version": settings.ilink_channel_version,
        "bot_agent": settings.ilink_bot_agent,
    }


def _headers(token: str | None = None) -> dict[str, str]:
    settings = get_settings()
    headers = {
        "Content-Type": "application/json",
        "AuthorizationType": "ilink_bot_token",
        "X-WECHAT-UIN": _wechat_uin(),
        "iLink-App-Id": settings.ilink_app_id,
        "iLink-App-ClientVersion": str(_client_version(settings.ilink_channel_version)),
    }
    if token and token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    return headers


def _timeout(seconds: float) -> httpx.Timeout:
    return httpx.Timeout(connect=10.0, read=seconds + 10.0, write=10.0, pool=10.0)


async def _post(
    base_url: str,
    endpoint: str,
    payload: dict,
    *,
    token: str | None = None,
    timeout: float = DEFAULT_API_TIMEOUT,
) -> dict:
    url = base_url.rstrip("/") + "/" + endpoint.lstrip("/")
    try:
        async with httpx.AsyncClient(timeout=_timeout(timeout)) as client:
            response = await client.post(url, headers=_headers(token), json=payload)
            body = response.text
            if response.status_code >= 400:
                raise ILinKError(f"{endpoint} HTTP {response.status_code}: {body[:300]}")
    except ILinKError:
        raise
    except Exception as exc:  # noqa: BLE001 - 网络层异常统一包装
        raise ILinKError(f"{endpoint} 请求失败：{exc}") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise ILinKError(f"{endpoint} 返回非 JSON：{body[:200]}") from exc
    return data if isinstance(data, dict) else {"raw": data}


async def _get(base_url: str, endpoint: str, *, timeout: float) -> dict:
    url = base_url.rstrip("/") + "/" + endpoint.lstrip("/")
    try:
        async with httpx.AsyncClient(timeout=_timeout(timeout)) as client:
            response = await client.get(url, headers=_headers())
            body = response.text
            if response.status_code >= 400:
                raise ILinKError(f"{endpoint} HTTP {response.status_code}: {body[:300]}")
    except ILinKError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ILinKError(f"{endpoint} 请求失败：{exc}") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise ILinKError(f"{endpoint} 返回非 JSON：{body[:200]}") from exc
    return data if isinstance(data, dict) else {"raw": data}


# ── 登录（扫码）───────────────────────────────────────────────────────────────


async def get_bot_qrcode(base_url: str, local_tokens: list[str] | None = None) -> dict:
    return await _post(
        base_url,
        "ilink/bot/get_bot_qrcode?bot_type=3",
        {"local_token_list": local_tokens or []},
        timeout=20,
    )


async def get_qrcode_status(
    base_url: str, qrcode: str, verify_code: str | None = None
) -> dict:
    endpoint = f"ilink/bot/get_qrcode_status?qrcode={quote(qrcode)}"
    if verify_code:
        endpoint += f"&verify_code={quote(verify_code)}"
    try:
        return await _get(base_url, endpoint, timeout=QR_STATUS_TIMEOUT)
    except ILinKError as exc:
        # 长轮询超时/网关 524 视为 wait，继续轮询
        log.debug("qrcode_status retry: %s", exc)
        return {"status": "wait"}


# ── 收发消息 ──────────────────────────────────────────────────────────────────


async def get_updates(
    base_url: str, token: str, buf: str, *, timeout: float = 30.0
) -> dict:
    try:
        return await _post(
            base_url,
            "ilink/bot/getupdates",
            {"get_updates_buf": buf or "", "base_info": _base_info()},
            token=token,
            timeout=timeout,
        )
    except ILinKError as exc:
        if "timed out" in str(exc).lower() or "timeout" in str(exc).lower():
            return {"ret": 0, "msgs": [], "get_updates_buf": buf}
        raise


async def send_text(
    base_url: str,
    token: str,
    to_user_id: str,
    text: str,
    *,
    context_token: str | None = None,
) -> dict:
    payload = {
        "msg": {
            "from_user_id": "",
            "to_user_id": to_user_id,
            "client_id": f"wechatbot-max-{uuid.uuid4().hex[:16]}",
            "message_type": MSG_TYPE_BOT,
            "message_state": MSG_STATE_FINISH,
            "item_list": [{"type": ITEM_TEXT, "text_item": {"text": text}}],
        },
        "base_info": _base_info(),
    }
    if context_token:
        payload["msg"]["context_token"] = context_token
    data = await _post(base_url, "ilink/bot/sendmessage", payload, token=token)
    ret = data.get("ret")
    if ret not in (None, 0):
        raise ILinKError(f"sendmessage ret={ret} errmsg={data.get('errmsg') or ''}")
    return data


async def get_config(
    base_url: str, token: str, ilink_user_id: str, context_token: str | None = None
) -> dict:
    return await _post(
        base_url,
        "ilink/bot/getconfig",
        {
            "ilink_user_id": ilink_user_id,
            "context_token": context_token,
            "base_info": _base_info(),
        },
        token=token,
        timeout=10,
    )


async def notify_start(base_url: str, token: str) -> dict:
    return await _post(
        base_url, "ilink/bot/msg/notifystart", {"base_info": _base_info()}, token=token, timeout=10
    )


async def notify_stop(base_url: str, token: str) -> dict:
    return await _post(
        base_url, "ilink/bot/msg/notifystop", {"base_info": _base_info()}, token=token, timeout=10
    )


# ── CDN 媒体下载与解密 ────────────────────────────────────────────────────────


def parse_aes_key(aes_key_base64: str) -> bytes:
    decoded = base64.b64decode(aes_key_base64)
    if len(decoded) == 16:
        return decoded
    text = decoded.decode("ascii", errors="ignore")
    if len(text) == 32 and all(ch in "0123456789abcdefABCDEF" for ch in text):
        return bytes.fromhex(text)
    raise ILinKError(f"无法解析 aes_key（解码后 {len(decoded)} 字节）")


def _unpad_pkcs7(data: bytes) -> bytes:
    if not data:
        return data
    pad = data[-1]
    if 1 <= pad <= 16 and data.endswith(bytes([pad]) * pad):
        return data[:-pad]
    return data


def decrypt_aes_ecb(ciphertext: bytes, key: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    plaintext = decryptor.update(ciphertext) + decryptor.finalize()
    return _unpad_pkcs7(plaintext)


def build_download_url(media: dict) -> str:
    settings = get_settings()
    full_url = str(media.get("full_url") or "").strip()
    if full_url:
        return full_url
    param = str(media.get("encrypt_query_param") or "").strip()
    if not param:
        raise ILinKError("媒体缺少 full_url / encrypt_query_param")
    return f"{settings.ilink_cdn_base_url.rstrip('/')}/download?encrypted_query_param={quote(param)}"


async def download_media(media: dict) -> bytes:
    url = build_download_url(media)
    try:
        async with httpx.AsyncClient(timeout=_timeout(60)) as client:
            response = await client.get(url)
            if response.status_code >= 400:
                raise ILinKError(f"CDN 下载失败 HTTP {response.status_code}")
            raw = response.content
    except ILinKError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ILinKError(f"CDN 下载失败：{exc}") from exc

    aes_key = str(media.get("aes_key") or "").strip()
    if not aes_key:
        return raw
    try:
        return decrypt_aes_ecb(raw, parse_aes_key(aes_key))
    except ILinKError:
        raise
    except Exception as exc:  # noqa: BLE001 - 解密失败按明文返回，交由上层记录
        log.warning("decrypt_failed: %s", exc)
        return raw


def sanitize_filename(name: str, fallback: str = "file.bin") -> str:
    base = os.path.basename((name or "").replace("\\", "/")).strip()
    base = "".join(ch for ch in base if ch not in '<>:"/\\|?*' and ord(ch) >= 32)
    return base[:120] or fallback
