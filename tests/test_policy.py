"""回复红线：长度、链接、电话、承诺性表述与文本清洗。"""

from app.agents.policy import MAX_REPLY_CHARS, apply_reply_policy, clean_reply


def test_plain_reply_passes():
    result = apply_reply_policy("这款卫衣现货有黑色和灰色，5 件起批")
    assert result["ok"] is True
    assert "5 件起批" in result["reply"]


def test_link_is_blocked():
    assert apply_reply_policy("详情看 https://example.com")["ok"] is False
    assert apply_reply_policy("加我 www.abc.com")["ok"] is False
    assert apply_reply_policy("点此链接下单")["ok"] is False


def test_phone_is_blocked():
    assert apply_reply_policy("电话 13800138000")["ok"] is False


def test_promise_is_blocked():
    assert apply_reply_policy("质量绝对没问题，包退包换")["ok"] is False


def test_long_reply_is_trimmed():
    result = apply_reply_policy("这款有现货，可以先看样。" * 20)
    assert result["ok"] is True
    assert len(result["reply"]) <= MAX_REPLY_CHARS


def test_empty_reply_rejected():
    assert apply_reply_policy("   ")["ok"] is False


def test_time_prefix_is_stripped():
    assert clean_reply("[12-04 15:56] 好的，今天发出") == "好的，今天发出"
    assert clean_reply("12:30 收到") == "收到"


def test_markdown_and_quotes_are_cleaned():
    assert clean_reply('"**好的**"') == "好的"
    assert clean_reply("好的\n\n库存还够") == "好的 库存还够"
