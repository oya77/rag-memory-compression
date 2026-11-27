"""按段落、句子和字符递归切片，保留原文偏移。"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter

MAX_CHUNK_TOKENS = 512
CHUNK_OVERLAP_TOKENS = 64

_split_length_limit = MAX_CHUNK_TOKENS * 16


@dataclass(frozen=True)
class DocumentChunk:
    text: str
    token_count: int
    page: int | None
    section: str | None
    start_offset: int
    end_offset: int


def _recursive_splitter(length: Callable[[str], int]) -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(
        separators=[
            r"\r?\n(?:[^\S\r\n]*\r?\n)+",
            r"[。！？]+[”’」』）】]*|[.!?]+[\"'\)\]]*(?=\s|$)",
            r"\s+",
            r"[\s\S]{512}",
            "",
        ],
        keep_separator="end",
        is_separator_regex=True,
        chunk_size=MAX_CHUNK_TOKENS - CHUNK_OVERLAP_TOKENS,
        chunk_overlap=0,
        length_function=length,
        strip_whitespace=False,
    )


def _bounded_parts(text: str, length: Callable[[str], int]) -> Iterator[str]:
    # 合并后重新计数，处理分词边界变化导致的预算偏差。
    if length(text) <= MAX_CHUNK_TOKENS:
        yield text
        return
    mid = len(text) // 2
    yield from _bounded_parts(text[:mid], length)
    yield from _bounded_parts(text[mid:], length)


def split_chunks(
    text: str,
    offset: int = 0,
    *,
    token_count: Callable[[str], int],
    token_tail: Callable[[str, int], str],
    page: int | None = None,
    section: str | None = None,
) -> Iterator[DocumentChunk]:
    """按给定分词规则切分原文并保留来源位置。"""

    def length(value: str) -> int:
        # 先递归拆分超长段落，避免为判断是否超出预算而编码整段正文。
        if len(value) > _split_length_limit:
            return MAX_CHUNK_TOKENS + 1
        return token_count(value)

    stripped = text.lstrip()
    offset += len(text) - len(stripped)
    text = stripped.rstrip()
    if not text:
        return

    parts = [text] if length(text) <= MAX_CHUNK_TOKENS else _recursive_splitter(length).split_text(text)
    position = 0
    previous = ""
    previous_end = 0
    pending: DocumentChunk | None = None
    for part in parts:
        for piece in _bounded_parts(part, length):
            start = position + len(piece) - len(piece.lstrip())
            end = position + len(piece.rstrip())
            position += len(piece)
            if start >= end:
                continue
            content = text[start:end]
            count = token_count(content)
            budget = min(CHUNK_OVERLAP_TOKENS, MAX_CHUNK_TOKENS - count)
            overlap_start = start
            if start - previous_end < _split_length_limit:
                while previous and budget > 0:
                    tail = token_tail(previous, budget).lstrip()
                    if not tail:
                        break
                    candidate_start = previous_end - len(tail)
                    candidate_count = length(text[candidate_start:end])
                    if candidate_count <= MAX_CHUNK_TOKENS:
                        overlap_start, count = candidate_start, candidate_count
                        break
                    budget -= candidate_count - MAX_CHUNK_TOKENS

            chunk = DocumentChunk(
                text[overlap_start:end], count, page, section, offset + overlap_start, offset + end,
            )
            # 新片段末尾向前推进。起点重合时，新片段已覆盖上一片。
            if pending is not None and pending.start_offset < chunk.start_offset:
                yield pending
            pending = chunk
            previous, previous_end = content, end

    if pending is not None:
        yield pending
