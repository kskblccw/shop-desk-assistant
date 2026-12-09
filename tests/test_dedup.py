"""OCR 重复上报的前缀去重。"""

from datetime import timedelta
from types import SimpleNamespace

from app.db.models import utcnow
from app.services.wechat_reply import _dedup_incoming


def _row(role: str, content: str, minutes: int = 0):
    return SimpleNamespace(
        role=role, content=content, created_at=utcnow() - timedelta(minutes=minutes)
    )


def test_full_duplicate_dropped():
    rows = [_row("user", "第一款有黑色吗")]
    text, note = _dedup_incoming("第一款有黑色吗", rows)
    assert text == ""
    assert "重复" in note


def test_prefix_duplicate_keeps_new_part():
    rows = [_row("user", "第一款有黑色吗")]
    text, note = _dedup_incoming("第一款有黑色吗，那灰色呢", rows)
    assert text == "那灰色呢"
    assert note


def test_multiple_pending_prefix():
    rows = [_row("user", "第一款有黑色吗"), _row("user", "多少钱")]
    text, _note = _dedup_incoming("第一款有黑色吗，多少钱，要5件", rows)
    assert text == "要5件"


def test_unrelated_text_untouched():
    rows = [_row("user", "第一款有黑色吗")]
    assert _dedup_incoming("第二款什么价", rows)[0] == "第二款什么价"


def test_expired_rows_are_ignored():
    rows = [_row("user", "第一款有黑色吗", minutes=180)]
    assert _dedup_incoming("第一款有黑色吗", rows)[0] == "第一款有黑色吗"


def test_assistant_reply_stops_scan():
    rows = [_row("user", "第一款有黑色吗"), _row("assistant", "有货")]
    assert _dedup_incoming("第一款有黑色吗", rows)[0] == "第一款有黑色吗"
