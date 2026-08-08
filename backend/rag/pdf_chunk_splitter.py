"""PDF Token 预算切分器。

结构化解析层负责给出不重叠的章节正文；本模块再按 Token 预算生成
可检索窗口。窗口保留章节和页码元数据，并使用少量重叠避免边界信息丢失。
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from extractors.structured_pdf import ChapterIndex, StructuredPdfDocument
from .chip_json_splitter import ChunkMetadata, DocumentChunk


DEFAULT_MAX_TOKENS = 420
DEFAULT_OVERLAP_TOKENS = 60


def estimate_tokens(text: str) -> int:
    """依赖无关的保守 Token 估算：CJK 单字计数，其他文本约 4 字符/token。"""
    cjk = len(re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", text))
    other = len(re.sub(r"[\u3400-\u9fff\uf900-\ufaff\s]", "", text))
    return cjk + (other + 3) // 4


def split_pdf_to_chunks(
    struct_doc: StructuredPdfDocument,
    pdf_name: str = "",
    max_tokens: int = DEFAULT_MAX_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
) -> List[DocumentChunk]:
    """按章节和 Token 窗口切分 PDF，短正文或纯表格章节也会保留。"""
    if max_tokens <= 0:
        raise ValueError("max_tokens 必须大于 0")
    if overlap_tokens < 0 or overlap_tokens >= max_tokens:
        raise ValueError("overlap_tokens 必须处于 [0, max_tokens) 范围")
    if not pdf_name:
        pdf_name = Path(struct_doc.pdf_path).name

    chunks: List[DocumentChunk] = []
    for chapter in struct_doc.get_flat_chapters():
        text = struct_doc.get_chapter_text(chapter.chapter_id)
        tables = struct_doc.get_chapter_tables_md(chapter.chapter_id)
        body = text.strip()
        if tables.strip():
            body = f"{body}\n\n表格：\n{tables.strip()}" if body else f"表格：\n{tables.strip()}"
        if not body:
            continue

        prefix = f"章节：{chapter.title}\n层级：L{chapter.level}\n\n"
        body_budget = max(32, max_tokens - estimate_tokens(prefix))
        windows = _split_token_windows(body, body_budget, min(overlap_tokens, body_budget - 1))
        count = len(windows)
        for index, window in enumerate(windows):
            content = prefix + window
            chunk_id = _gen_id(
                struct_doc.pdf_hash, pdf_name, chapter.chapter_id, index, content
            )
            metadata = _build_metadata(pdf_name, chapter, index, count)
            chunks.append(DocumentChunk(id=chunk_id, content=content, metadata=metadata))
    return chunks


def _split_token_windows(text: str, max_tokens: int, overlap_tokens: int) -> List[str]:
    units = [unit.strip() for unit in re.split(r"(?<=[。！？.!?])\s+|\n{2,}", text) if unit.strip()]
    if not units:
        units = [text]

    # 过长单元先按字符二分，直至每段落入预算。
    normalized: List[str] = []
    for unit in units:
        pending = [unit]
        while pending:
            item = pending.pop(0)
            if estimate_tokens(item) <= max_tokens or len(item) <= 1:
                normalized.append(item)
                continue
            cut = max(1, len(item) // 2)
            pending[0:0] = [item[:cut], item[cut:]]

    windows: List[str] = []
    current: List[str] = []
    current_tokens = 0
    for unit in normalized:
        unit_tokens = estimate_tokens(unit)
        if current and current_tokens + unit_tokens > max_tokens:
            windows.append("\n".join(current))
            overlap: List[str] = []
            overlap_size = 0
            for previous in reversed(current):
                previous_tokens = estimate_tokens(previous)
                if previous_tokens > overlap_tokens:
                    break
                if overlap and overlap_size + previous_tokens > overlap_tokens:
                    break
                overlap.insert(0, previous)
                overlap_size += previous_tokens
                if overlap_size >= overlap_tokens:
                    break
            current = overlap
            current_tokens = overlap_size
            if current_tokens + unit_tokens > max_tokens:
                current = []
                current_tokens = 0
        current.append(unit)
        current_tokens += unit_tokens
    if current:
        windows.append("\n".join(current))
    return windows


def _build_metadata(
    pdf_name: str,
    chapter: ChapterIndex,
    chunk_index: int,
    chunk_count: int,
) -> ChunkMetadata:
    return ChunkMetadata(
        chunk_type="pdf_chapter",
        source_file=pdf_name,
        pdf_name=pdf_name,
        chapter_id=chapter.chapter_id,
        title=chapter.title[:100],
        page_start=chapter.page_start + 1,
        page_end=max(chapter.page_start, chapter.content_page_end) + 1,
        chapter_level=f"L{chapter.level}",
        chunk_index=chunk_index,
        chunk_count=chunk_count,
    )


def _gen_id(
    pdf_hash: str,
    pdf_name: str,
    chapter_id: str,
    chunk_index: int,
    content: str,
) -> str:
    content_hash = hashlib.sha256(content.encode()).hexdigest()[:16]
    key = f"{pdf_hash}:{pdf_name}:{chapter_id}:{chunk_index}:{content_hash}"
    return hashlib.sha256(key.encode()).hexdigest()[:24]


def get_page_range_from_metadata(meta: Dict[str, Any]) -> Tuple[int, int]:
    """从块元数据提取 1-indexed 页码范围。"""
    page_start = meta.get("page_start", 0)
    page_end = meta.get("page_end", 0)
    if page_start or page_end:
        return page_start, page_end
    resource = meta.get("resource_name", "")
    if resource.startswith("page_"):
        rest = resource[5:]
        dash_index = rest.find("-")
        if dash_index > 0:
            try:
                return int(rest[:dash_index]), int(rest[dash_index + 1:])
            except ValueError:
                pass
    return 0, 0
