"""提取文档原文并按段落、句子和字符递归切片。"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.core.exceptions.errors import BusinessError
from app.integrations.model import token_count, token_tail

MAX_CHUNK_TOKENS = 512
CHUNK_OVERLAP_TOKENS = 64

_preview_limit = 4000
_split_length_limit = MAX_CHUNK_TOKENS * 16
_types = {".txt": "txt", ".md": "markdown", ".markdown": "markdown", ".pdf": "pdf"}
_heading = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+(.*)|[ \t]*)$")
_underline = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_fence = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_block = re.compile(r"^ {0,3}(?:>|(?:[-+*]|[0-9]+[.)])[ \t]+)")


@dataclass(frozen=True)
class DocumentChunk:
    text: str
    token_count: int
    page: int | None
    section: str | None
    start_offset: int
    end_offset: int


@dataclass(frozen=True)
class ParsedDocument:
    file_type: str
    preview: str
    chunks: list[DocumentChunk]


def detect_file_type(filename: str) -> str:
    file_type = _types.get(Path(filename).suffix.lower())
    if file_type is None:
        raise BusinessError(415, "支持上传 TXT、Markdown 和文字版 PDF")
    return file_type


def _decode_text(data: bytes) -> str:
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("gb18030")
    except UnicodeDecodeError as exc:
        raise BusinessError(422, "无法读取文本编码，请将文档保存为 UTF-8 后重试") from exc
    if "\x00" in text:
        raise BusinessError(422, "文本包含空字符，请将文档保存为 UTF-8 后重试")
    return text


def _pdf_pages(data: bytes) -> Iterator[str]:
    if b"%PDF-" not in data[:1024]:
        raise BusinessError(422, "无法解析 PDF，请检查文件是否完整")
    try:
        pdf = PdfReader(BytesIO(data))
        if pdf.is_encrypted:
            raise BusinessError(422, "请上传未加密的文字版 PDF")
        for page in pdf.pages:
            yield page.extract_text() or ""
    except (PyPdfError, ValueError, OSError) as exc:
        raise BusinessError(422, "无法解析 PDF，请检查文件是否完整") from exc


def _markdown_headings(text: str) -> Iterator[tuple[int, str | None]]:
    offset = 0
    fence = ""
    previous = None
    for raw in text.splitlines(keepends=True):
        start = offset
        offset += len(raw)
        line = raw.rstrip("\r\n")
        marker = _fence.match(line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = ""
            continue
        if marker:
            fence = marker[1]
            previous = None
            continue

        heading = _heading.match(line)
        if heading:
            title = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", heading[1] or "").strip()
            yield start, title or None
            previous = None
        elif _underline.match(line):
            if previous:
                yield previous
            previous = None
        elif line.strip() and not line.startswith(("    ", "\t")) and not _block.match(line):
            previous = (start, line.strip())
        else:
            previous = None


def _split_length(text: str) -> int:
    # 先递归拆分超长段落，避免为判断是否超出预算而编码整段正文。
    if len(text) > _split_length_limit:
        return MAX_CHUNK_TOKENS + 1
    return token_count(text)


_splitter = RecursiveCharacterTextSplitter(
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
    length_function=_split_length,
    strip_whitespace=False,
)


def _bounded_parts(text: str) -> Iterator[str]:
    # 合并后重新计数，处理分词边界变化导致的预算偏差。
    if _split_length(text) <= MAX_CHUNK_TOKENS:
        yield text
        return
    mid = len(text) // 2
    yield from _bounded_parts(text[:mid])
    yield from _bounded_parts(text[mid:])


def _chunks(
    text: str,
    offset: int = 0,
    *,
    page: int | None = None,
    section: str | None = None,
) -> Iterator[DocumentChunk]:
    stripped = text.lstrip()
    offset += len(text) - len(stripped)
    text = stripped.rstrip()
    if not text:
        return

    parts = [text] if _split_length(text) <= MAX_CHUNK_TOKENS else _splitter.split_text(text)
    position = 0
    previous = ""
    previous_end = 0
    pending: DocumentChunk | None = None
    for part in parts:
        for piece in _bounded_parts(part):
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
                    candidate_count = _split_length(text[candidate_start:end])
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


def parse_document(filename: str, data: bytes) -> ParsedDocument:
    """返回文档预览及原文片段。PDF 字符位置以提取后的页面为准。"""
    file_type = detect_file_type(filename)
    chunks = []
    if file_type == "pdf":
        preview = ""
        for page, text in enumerate(_pdf_pages(data), 1):
            if len(preview) < _preview_limit:
                preview = (preview + ("\n" if page > 1 else "") + text[:_preview_limit])[:_preview_limit]
            chunks.extend(_chunks(text, page=page))
    else:
        text = _decode_text(data)
        preview = text[:_preview_limit]
        if file_type == "markdown":
            start, section = 0, None
            for end, title in _markdown_headings(text):
                chunks.extend(_chunks(text[start:end], start, section=section))
                start, section = end, title
            chunks.extend(_chunks(text[start:], start, section=section))
        else:
            chunks.extend(_chunks(text))

    if not chunks:
        message = "PDF 未提取到文字，请上传文字版 PDF" if file_type == "pdf" else "文档没有可索引的文字"
        raise BusinessError(422, message)
    return ParsedDocument(file_type, preview, chunks)
