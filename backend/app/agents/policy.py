"""回复内容红线：长度上限与敏感形态拦截。

命中红线时不算“答不了”，而是判定为不适合作答，直接转本人。
"""

from __future__ import annotations

import re

MAX_REPLY_CHARS = 80

_URL_RE = re.compile(r"(https?://|www\.|\.com\b|\.cn\b|点击链接|点此|链接)", re.IGNORECASE)
_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d{9}|400[-\s]?\d{3}[-\s]?\d{4})(?!\d)")
_PROMISE_RE = re.compile(r"保证|承诺|百分百|100%|绝对|一定能|包您满意|无条件|包退包换")
_SENTENCE_END = "。！？!?；;，,"
# 模型会模仿聊天记录里的时间前缀，把回复开头的 [12-04 15:56] 之类去掉
_TIME_CORE = r"\d{1,2}:\d{2}"
_DATE_CHARS = r"[\d\s月日\-/.年]"
_LEADING_TIME_RES = (
    re.compile(rf"^\s*[\[【(（]\s*{_DATE_CHARS}{{0,12}}?{_TIME_CORE}\s*[\]】)）]\s*[，,。:：]?\s*"),
    re.compile(rf"^\s*\d{{1,4}}{_DATE_CHARS}{{0,10}}?{_TIME_CORE}\s*[，,。:：]?\s*"),
    re.compile(rf"^\s*{_TIME_CORE}\s*[，,。:：]?\s*"),
)


def _strip_leading_time(value: str) -> str:
    for _ in range(2):
        for pattern in _LEADING_TIME_RES:
            stripped = pattern.sub("", value, count=1)
            if stripped != value:
                value = stripped
                break
        else:
            break
    return value


def clean_reply(text: str) -> str:
    if not text:
        return ""
    value = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    value = re.sub(r"^\s*[（(][^）)]*[）)]\s*", "", value)
    value = re.sub(r"\s*[（(][^）)]*[）)]\s*$", "", value)
    value = re.sub(r"[*_#`]", "", value)
    value = value.strip()
    if value.startswith(('"', "“", "'")) and value.endswith(('"', "”", "'")):
        value = value[1:-1].strip()
    value = re.sub(r"\s*\n+\s*", " ", value)
    return _strip_leading_time(value).strip()


def _trim_to_limit(value: str, limit: int = MAX_REPLY_CHARS) -> str:
    if len(value) <= limit:
        return value
    window = value[:limit]
    cut = max(window.rfind(ch) for ch in _SENTENCE_END)
    if cut >= int(limit * 0.5):
        return window[: cut + 1].strip()
    return window.rstrip()


def apply_reply_policy(reply: str) -> dict:
    """返回 {ok, reply, reason}；ok=False 时调用方应转本人而不是发送。"""
    cleaned = clean_reply(reply)
    if not cleaned:
        return {"ok": False, "reply": "", "reason": "生成为空"}
    if _URL_RE.search(cleaned):
        return {"ok": False, "reply": "", "reason": "回复包含链接，已拦截并转本人"}
    if _PHONE_RE.search(cleaned):
        return {"ok": False, "reply": "", "reason": "回复包含电话号码，已拦截并转本人"}
    if _PROMISE_RE.search(cleaned):
        return {"ok": False, "reply": "", "reason": "回复含承诺性表述，已拦截并转本人"}
    return {"ok": True, "reply": _trim_to_limit(cleaned), "reason": ""}
