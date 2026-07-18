"""
PDF 章节切分器

将 StructuredPdfDocument 的章节树切分成带页码的检索文档块。
每个块天然携带 page_start / page_end，供 RAG 返回页码引用，
并供前端"跳转到第N页"按钮使用。

切分策略（V5 调整）：
1. 遍历所有 flat 章节
2. 过滤空章节（char_count < 100）
3. 每个章节作为一个完整文档块，不再按字数拆分
   - 保留章节完整上下文，召回后用户可看到整章内容
   - 超长章节由嵌入模型自行截断（bge-small-zh-v1.5 上限 512 token）
4. 每个块 content = 标题 + 层级 + 文本 + 表格摘要
5. 元数据携带 page_start / page_end / chapter_id / title / chapter_level
"""
from __future__ import annotations

import hashlib
from typing import List, Dict, Any, Tuple
from pathlib import Path

from extractors.structured_pdf import StructuredPdfDocument, ChapterIndex
from .chip_json_splitter import DocumentChunk, ChunkMetadata


# 章节最小字符数（少于则跳过，过滤目录/空白页等噪声）
MIN_CHAPTER_CHARS = 100
# 章节文本最大保留字符数（避免单个 chunk 过大拖慢嵌入与存储，
# 同时不破坏章节边界——这是文本截断而非章节拆分）
MAX_CHAPTER_TEXT_CHARS = 8000
# 表格摘要最大字符数
MAX_TABLE_SUMMARY_CHARS = 800


def split_pdf_to_chunks(
    struct_doc: StructuredPdfDocument,
    pdf_name: str = "",
) -> List[DocumentChunk]:
    """将结构化PDF按章节切分成带页码的文档块

    Args:
        struct_doc: 已解析的结构化PDF文档
        pdf_name: PDF文件名（用于元数据和检索过滤）

    Returns:
        DocumentChunk 列表，每个章节一个块，含 page_start / page_end 元数据（1-indexed）
    """
    if not pdf_name:
        pdf_name = Path(struct_doc.pdf_path).name

    chunks: List[DocumentChunk] = []
    flat_chapters = struct_doc.get_flat_chapters()

    for ch in flat_chapters:
        # 跳过空章节
        if ch.char_count < MIN_CHAPTER_CHARS:
            continue

        # 获取章节文本和表格
        text = struct_doc.get_chapter_text(ch.chapter_id, max_chars=MAX_CHAPTER_TEXT_CHARS)
        tables_md = struct_doc.get_chapter_tables_md(ch.chapter_id)

        if not text.strip():
            continue

        # 构建表格摘要
        table_summary = ""
        if tables_md and tables_md.strip():
            if len(tables_md) > MAX_TABLE_SUMMARY_CHARS:
                table_summary = tables_md[:MAX_TABLE_SUMMARY_CHARS] + "..."
            else:
                table_summary = tables_md

        # 组装完整内容（一个章节 = 一个块，不拆分）
        full_content = f"章节：{ch.title}\n"
        if ch.level:
            full_content += f"层级：L{ch.level}\n"
        full_content += f"\n{text}"
        if table_summary:
            full_content += f"\n\n{table_summary}"

        chunk_id = _gen_id(pdf_name, ch.chapter_id)
        meta = _build_metadata(pdf_name, ch)
        chunks.append(DocumentChunk(id=chunk_id, content=full_content, metadata=meta))

    return chunks


def _build_metadata(
    pdf_name: str,
    ch: ChapterIndex,
) -> ChunkMetadata:
    """构建块元数据，使用 PDF 专用字段携带页码/章节信息（1-indexed）"""
    return ChunkMetadata(
        chunk_type="pdf_chapter",
        source_file=pdf_name,
        pdf_name=pdf_name,
        chapter_id=ch.chapter_id,
        title=ch.title[:100],
        page_start=ch.page_start + 1,  # 1-indexed
        page_end=ch.page_end + 1,
        chapter_level=f"L{ch.level}",
    )


def _gen_id(pdf_name: str, chapter_id: str) -> str:
    key = f"{pdf_name}:{chapter_id}"
    return hashlib.md5(key.encode()).hexdigest()[:16]


def get_page_range_from_metadata(meta: dict) -> Tuple[int, int]:
    """从块元数据提取 (page_start, page_end)，返回 1-indexed

    Args:
        meta: ChunkMetadata.to_dict() 的输出

    Returns:
        (page_start, page_end) 1-indexed，解析失败返回 (0, 0)
    """
    # 优先使用新字段
    ps = meta.get("page_start", 0)
    pe = meta.get("page_end", 0)
    if ps or pe:
        return ps, pe
    # 兼容旧字段 resource_name: "page_50-55"（纯字符串操作，无正则）
    resource = meta.get("resource_name", "")
    prefix = "page_"
    if resource.startswith(prefix):
        rest = resource[len(prefix):]
        # 按连字符分割
        dash_idx = rest.find('-')
        if dash_idx > 0:
            try:
                return int(rest[:dash_idx]), int(rest[dash_idx + 1:])
            except ValueError:
                pass
    return 0, 0
