"""RAG 切片：长度上限、句子边界与重叠策略。"""

from app.rag.chunking import normalize, split_text


def test_empty_text_returns_no_chunk():
    assert split_text("   ") == []
    assert split_text("") == []


def test_short_text_single_chunk():
    assert split_text("很短的一段话") == ["很短的一段话"]


def test_normalize_collapses_spaces_and_blank_lines():
    assert normalize("a   b\r\n\r\n\r\nc") == "a b\n\nc"


def test_long_text_is_split():
    text = "\n\n".join(f"第{i}段：这款卫衣 {i} 元，5 件起批，现货可发。" for i in range(60))
    chunks = split_text(text, chunk_size=200, overlap=40)
    assert len(chunks) > 1
    for chunk in chunks:
        # 拼接重叠后单块最多超出 overlap 个字符
        assert len(chunk) <= 240
    assert "第59段" in chunks[-1]


def test_overlap_starts_on_sentence_boundary():
    text = "\n\n".join(f"第{i}段说明。价格 {i} 元。现货充足。" for i in range(40))
    chunks = split_text(text, chunk_size=120, overlap=30)
    # 除首块外，其余块都应以完整句子开头，而不是从半句中间开始
    for chunk in chunks[1:]:
        assert chunk.startswith("第") or chunk.startswith("价格") or chunk.startswith("现货")


def test_no_overlap_when_no_boundary_found():
    text = "甲" * 500
    chunks = split_text(text, chunk_size=120, overlap=30)
    assert len(chunks) > 1
    # 找不到句子边界时宁可不带重叠，每块都应是最长连续片段
    for chunk in chunks:
        assert set(chunk) == {"甲"}
