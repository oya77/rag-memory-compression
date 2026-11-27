"""提取文档原文与来源位置，将文本交给切片器。"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.ai.llm.providers.dashscope import token_count, token_tail
from app.ai.rag.chunking.splitter import CHUNK_OVERLAP_TOKENS, MAX_CHUNK_TOKENS, DocumentChunk, split_chunks
from app.core.exceptions.errors import BusinessError

__all__ = [
    "CHUNK_OVERLAP_TOKENS",
    "MAX_CHUNK_TOKENS",
    "DocumentChunk",
    "ParsedDocument",
    "detect_file_type",
    "parse_document",
]

_preview_limit = 4000
_types = {".txt": "txt", ".md": "markdown", ".markdown": "markdown", ".pdf": "pdf"}
_heading = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+(.*)|[ \t]*)$")
_underline = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_fence = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_block = re.compile(r"^ {0,3}(?:>|(?:[-+*]|[0-9]+[.)])[ \t]+)")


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


def parse_document(filename: str, data: bytes) -> ParsedDocument:
    """返回文档预览及原文片段。PDF 字符位置以提取后的页面为准。"""
    file_type = detect_file_type(filename)
    split = partial(split_chunks, token_count=token_count, token_tail=token_tail)
    chunks = []
    if file_type == "pdf":
        preview = ""
        for page, text in enumerate(_pdf_pages(data), 1):
            if len(preview) < _preview_limit:
                preview = (preview + ("\n" if page > 1 else "") + text[:_preview_limit])[:_preview_limit]
            chunks.extend(split(text, page=page))
    else:
        text = _decode_text(data)
        preview = text[:_preview_limit]
        if file_type == "markdown":
            start, section = 0, None
            for end, title in _markdown_headings(text):
                chunks.extend(split(text[start:end], start, section=section))
                start, section = end, title
            chunks.extend(split(text[start:], start, section=section))
        else:
            chunks.extend(split(text))

    if not chunks:
        message = "PDF 未提取到文字，请上传文字版 PDF" if file_type == "pdf" else "文档没有可索引的文字"
        raise BusinessError(422, message)
    return ParsedDocument(file_type, preview, chunks)
