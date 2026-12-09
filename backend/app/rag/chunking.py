"""文本切片：按段落聚合，控制单块长度并保留重叠上下文。"""

from __future__ import annotations

import re

_PARAGRAPH_RE = re.compile(r"\n\s*\n+")
_SENTENCE_RE = re.compile(r"(?<=[。！？!?；;\n])")
# 重叠只能从完整句子/行之后开始，避免把「65元」截成「5元」这种半句
_OVERLAP_BOUNDARIES = ("\n", "。", "！", "？", "；", ";")


def _tail_overlap(text: str, overlap: int) -> str:
    """取上一块末尾的重叠内容，并退到最近的换行或句末之后。

    直接按字符截取会把价格、款名切成半截，下一块单独看就对不上。
    找不到合适边界时宁可不要重叠，也不带半句进下一块。
    """
    if overlap <= 0 or not text:
        return ""
    tail = text[-overlap:]
    cut = -1
    for char in _OVERLAP_BOUNDARIES:
        cut = max(cut, tail.rfind(char))
    if cut < 0:
        return ""
    return tail[cut + 1 :].strip()


def normalize(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_text(text: str, chunk_size: int = 420, overlap: int = 60) -> list[str]:
    clean = normalize(text)
    if not clean:
        return []
    if len(clean) <= chunk_size:
        return [clean]

    units: list[str] = []
    for paragraph in _PARAGRAPH_RE.split(clean):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= chunk_size:
            units.append(paragraph)
            continue
        buffer = ""
        for sentence in _SENTENCE_RE.split(paragraph):
            if not sentence:
                continue
            if len(buffer) + len(sentence) <= chunk_size:
                buffer += sentence
                continue
            if buffer:
                units.append(buffer.strip())
            # 单句本身超过 chunk_size（无标点的长表格行、URL 串等）时硬切，
            # 否则这一块会远超上限，检索时挤掉其它片段
            while len(sentence) > chunk_size:
                units.append(sentence[:chunk_size])
                sentence = sentence[chunk_size:]
            buffer = sentence
        if buffer.strip():
            units.append(buffer.strip())

    chunks: list[str] = []
    current = ""
    for unit in units:
        if not current:
            current = unit
        elif len(current) + 1 + len(unit) <= chunk_size:
            current = f"{current}\n{unit}"
        else:
            chunks.append(current)
            tail = _tail_overlap(current, overlap)
            current = f"{tail}\n{unit}".strip() if tail else unit
    if current.strip():
        chunks.append(current)
    return [chunk for chunk in chunks if chunk.strip()]
