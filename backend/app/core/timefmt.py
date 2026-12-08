"""时间格式化：数据库统一存 UTC，展示/提示词统一转本地时间。"""

from __future__ import annotations

from datetime import datetime, timezone

DEFAULT_FMT = "%Y-%m-%d %H:%M"
SHORT_FMT = "%m-%d %H:%M"


def local_time(value: datetime | None, fmt: str = DEFAULT_FMT) -> str:
    """把数据库里的 naive UTC 时间转成服务器本地时间字符串。"""
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().strftime(fmt)
