"""
层次化 PDF 解析结构 - 保存为可复用的结构化文件

设计目标：
1. 将PDF解析为章节树结构，每个节点包含文本、表格、元数据
2. 支持增量加载和按需加载（懒加载）
3. 支持缓存，避免重复解析同一份PDF
4. 为LLM提取提供精准的章节级文本，大幅节省token

存储格式：
- 主索引文件：<pdf_name>.struct.json（目录结构+元数据）
- 章节内容文件：chapters/<chapter_id>.json（按需加载）
"""
from __future__ import annotations

import json
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Dict, Any

try:
    from .pdf_parser import PDFParser, ParsedDocument, ChapterNode
except ImportError:
    from pdf_parser import PDFParser, ParsedDocument, ChapterNode


@dataclass
class ChapterContent:
    """单章节内容（可独立加载）"""
    chapter_id: str
    title: str
    level: int
    page_start: int
    page_end: int
    text: str = ""
    text_length: int = 0
    tables: List[Dict[str, Any]] = field(default_factory=list)
    table_count: int = 0
    word_count: int = 0
    char_count: int = 0

    def to_dict(self):
        return {
            "chapter_id": self.chapter_id,
            "title": self.title,
            "level": self.level,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "text": self.text,
            "text_length": self.text_length,
            "tables": self.tables,
            "table_count": self.table_count,
            "word_count": self.word_count,
            "char_count": self.char_count,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ChapterContent":
        return cls(
            chapter_id=data["chapter_id"],
            title=data["title"],
            level=data["level"],
            page_start=data["page_start"],
            page_end=data["page_end"],
            text=data.get("text", ""),
            text_length=data.get("text_length", 0),
            tables=data.get("tables", []),
            table_count=data.get("table_count", 0),
            word_count=data.get("word_count", 0),
            char_count=data.get("char_count", 0),
        )


@dataclass
class ChapterIndex:
    """章节索引节点（轻量，用于目录树）"""
    chapter_id: str
    title: str
    level: int
    page_start: int
    page_end: int
    children: List["ChapterIndex"] = field(default_factory=list)
    parent_id: Optional[str] = None
    content_file: str = ""
    text_preview: str = ""
    char_count: int = 0
    word_count: int = 0
    table_count: int = 0
    has_registers: bool = False
    register_hint: str = ""
    node_type: str = ""  # walker填充: peripheral / register_group / memory_map / intro / unknown

    def to_dict(self):
        return {
            "chapter_id": self.chapter_id,
            "title": self.title,
            "level": self.level,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "children": [c.to_dict() for c in self.children],
            "parent_id": self.parent_id,
            "content_file": self.content_file,
            "text_preview": self.text_preview,
            "char_count": self.char_count,
            "word_count": self.word_count,
            "table_count": self.table_count,
            "has_registers": self.has_registers,
            "register_hint": self.register_hint,
            "node_type": self.node_type,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ChapterIndex":
        node = cls(
            chapter_id=data["chapter_id"],
            title=data["title"],
            level=data["level"],
            page_start=data["page_start"],
            page_end=data["page_end"],
            parent_id=data.get("parent_id"),
            content_file=data.get("content_file", ""),
            text_preview=data.get("text_preview", ""),
            char_count=data.get("char_count", 0),
            word_count=data.get("word_count", 0),
            table_count=data.get("table_count", 0),
            has_registers=data.get("has_registers", False),
            register_hint=data.get("register_hint", ""),
            node_type=data.get("node_type", ""),
        )
        node.children = [cls.from_dict(c) for c in data.get("children", [])]
        return node


@dataclass
class StructuredPdfDocument:
    """结构化PDF文档（主索引）"""
    pdf_path: str
    pdf_hash: str
    total_pages: int
    title: str
    author: str = ""
    subject: str = ""
    chapter_tree: List[ChapterIndex] = field(default_factory=list)
    total_chapters: int = 0
    total_text_chars: int = 0
    total_tables: int = 0
    parse_time: float = 0.0
    version: str = "1.0"

    _base_dir: Optional[Path] = field(default=None, repr=False)
    _content_cache: Dict[str, ChapterContent] = field(default_factory=dict, repr=False)
    _parsed_doc: Optional[Any] = field(default=None, repr=False)  # 持有底层 ParsedDocument（不序列化，供正则补充复用）

    def to_dict(self, include_chapter_contents: bool = False):
        data = {
            "pdf_path": self.pdf_path,
            "pdf_hash": self.pdf_hash,
            "total_pages": self.total_pages,
            "title": self.title,
            "author": self.author,
            "subject": self.subject,
            "chapter_tree": [c.to_dict() for c in self.chapter_tree],
            "total_chapters": self.total_chapters,
            "total_text_chars": self.total_text_chars,
            "total_tables": self.total_tables,
            "parse_time": self.parse_time,
            "version": self.version,
        }
        if include_chapter_contents:
            contents = {}
            for ch in self.get_flat_chapters():
                content = self.load_chapter_content(ch.chapter_id)
                if content:
                    contents[ch.chapter_id] = content.to_dict()
            data["chapter_contents"] = contents
        return data

    @classmethod
    def from_dict(cls, data: dict, base_dir: Optional[Path] = None) -> "StructuredPdfDocument":
        doc = cls(
            pdf_path=data["pdf_path"],
            pdf_hash=data["pdf_hash"],
            total_pages=data["total_pages"],
            title=data.get("title", ""),
            author=data.get("author", ""),
            subject=data.get("subject", ""),
            total_chapters=data.get("total_chapters", 0),
            total_text_chars=data.get("total_text_chars", 0),
            total_tables=data.get("total_tables", 0),
            parse_time=data.get("parse_time", 0.0),
            version=data.get("version", "1.0"),
        )
        doc.chapter_tree = [ChapterIndex.from_dict(c) for c in data.get("chapter_tree", [])]
        doc._base_dir = Path(base_dir) if base_dir else None
        # 若 data 内联了章节内容，直接载入内存缓存，脱离磁盘
        chapter_contents = data.get("chapter_contents")
        if chapter_contents:
            doc._content_cache = {
                cid: ChapterContent.from_dict(c) for cid, c in chapter_contents.items()
            }
        return doc

    def get_flat_chapters(self) -> List[ChapterIndex]:
        result = []
        def walk(nodes):
            for n in nodes:
                result.append(n)
                walk(n.children)
        walk(self.chapter_tree)
        return result

    def find_chapter_by_title(self, keyword: str) -> Optional[ChapterIndex]:
        keyword_lower = keyword.lower()
        for ch in self.get_flat_chapters():
            if keyword_lower in ch.title.lower():
                return ch
        return None

    def find_chapters_by_keywords(self, keywords: List[str]) -> List[ChapterIndex]:
        results = []
        keyword_lowers = [k.lower() for k in keywords]
        for ch in self.get_flat_chapters():
            title_lower = ch.title.lower()
            if any(kw in title_lower for kw in keyword_lowers):
                results.append(ch)
        return results

    def load_chapter_content(self, chapter_id: str) -> Optional[ChapterContent]:
        if chapter_id in self._content_cache:
            return self._content_cache[chapter_id]

        if not self._base_dir:
            return None

        chapter = self._find_chapter_by_id(chapter_id)
        if not chapter or not chapter.content_file:
            return None

        content_path = self._base_dir / chapter.content_file
        if not content_path.exists():
            return None

        try:
            with open(content_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            content = ChapterContent.from_dict(data)
            self._content_cache[chapter_id] = content
            return content
        except Exception:
            return None

    def _find_chapter_by_id(self, chapter_id: str) -> Optional[ChapterIndex]:
        for ch in self.get_flat_chapters():
            if ch.chapter_id == chapter_id:
                return ch
        return None

    def get_chapter_text(self, chapter_id: str, max_chars: int = 0) -> str:
        content = self.load_chapter_content(chapter_id)
        if not content:
            return ""
        text = content.text
        if max_chars and len(text) > max_chars:
            return text[:max_chars] + "\n... (truncated)"
        return text

    def get_chapter_tables_md(self, chapter_id: str) -> str:
        content = self.load_chapter_content(chapter_id)
        if not content:
            return ""
        return "\n\n".join(t.get("markdown", "") for t in content.tables if t.get("markdown"))

    def get_subtree_text(self, chapter_id: str, max_chars: int = 15000) -> str:
        chapter = self._find_chapter_by_id(chapter_id)
        if not chapter:
            return ""

        texts = []
        total = 0

        def collect(node: ChapterIndex):
            nonlocal total
            if total >= max_chars:
                return
            content = self.load_chapter_content(node.chapter_id)
            if content and content.text:
                if total + len(content.text) > max_chars:
                    remaining = max_chars - total
                    texts.append(content.text[:remaining])
                    total = max_chars
                else:
                    texts.append(content.text)
                    total += len(content.text)
            for child in node.children:
                if total < max_chars:
                    collect(child)

        collect(chapter)
        return "\n".join(texts)

    def get_subtree_tables_md(self, chapter_id: str, max_tables: int = 20) -> str:
        chapter = self._find_chapter_by_id(chapter_id)
        if not chapter:
            return ""

        tables_md = []
        count = 0

        def collect(node: ChapterIndex):
            nonlocal count
            if count >= max_tables:
                return
            content = self.load_chapter_content(node.chapter_id)
            if content:
                for t in content.tables:
                    if count >= max_tables:
                        return
                    if t.get("markdown"):
                        tables_md.append(t["markdown"])
                        count += 1
            for child in node.children:
                if count < max_tables:
                    collect(child)

        collect(chapter)
        return "\n\n".join(tables_md)


def compute_pdf_hash(pdf_path: str) -> str:
    """计算PDF文件的hash，用于缓存判断"""
    path = Path(pdf_path)
    stat = path.stat()
    content = f"{path.name}_{stat.st_size}_{stat.st_mtime}"
    return hashlib.md5(content.encode()).hexdigest()[:16]


def get_cache_dir(pdf_path: str, cache_root: Optional[str] = None) -> Path:
    """获取缓存目录"""
    pdf_path_obj = Path(pdf_path)
    if cache_root:
        base = Path(cache_root)
    else:
        base = pdf_path_obj.parent / ".pdf_cache"
    
    pdf_hash = compute_pdf_hash(pdf_path)
    cache_dir = base / f"{pdf_path_obj.stem}_{pdf_hash}"
    return cache_dir


def parse_to_structured(
    pdf_path: str,
    cache_root: Optional[str] = None,
    force_reparse: bool = False,
    progress_callback: Optional[callable] = None,
) -> StructuredPdfDocument:
    """
    将PDF解析为层次化结构
    
    Args:
        pdf_path: PDF文件路径
        cache_root: 缓存根目录（默认与PDF同目录下的.pdf_cache）
        force_reparse: 强制重新解析，忽略缓存
        progress_callback: 进度回调函数(step, progress, message)
    
    Returns:
        StructuredPdfDocument 对象
    """
    import time
    start_time = time.time()

    cache_dir = get_cache_dir(pdf_path, cache_root)
    index_file = cache_dir / "index.json"
    
    if not force_reparse and index_file.exists():
        try:
            with open(index_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            doc = StructuredPdfDocument.from_dict(data)
            doc._base_dir = cache_dir
            if progress_callback:
                progress_callback("cache_load", 0.1, "从缓存加载结构化PDF")
            return doc
        except Exception:
            pass

    if progress_callback:
        progress_callback("pdf_parse", 0.0, "正在解析PDF...")

    parser = PDFParser(pdf_path)
    parsed = parser.parse()

    if progress_callback:
        progress_callback("pdf_parse", 0.3, f"PDF解析完成，共{parsed.total_pages}页")

    chapters_dir = cache_dir / "chapters"
    chapters_dir.mkdir(parents=True, exist_ok=True)

    flat_chapters = parsed.get_flat_chapters()
    chapter_indices: Dict[str, ChapterIndex] = {}
    total_text_chars = 0
    total_tables = 0

    for i, ch in enumerate(flat_chapters):
        chapter_id = f"ch_{i:04d}"
        
        chapter_text = _extract_chapter_text(parsed, ch)
        chapter_tables = _extract_chapter_tables(parsed, ch)
        
        text_preview = chapter_text[:200].replace("\n", " ").strip()
        char_count = len(chapter_text)
        word_count = len(chapter_text.split())
        table_count = len(chapter_tables)
        
        has_registers = _detect_register_content(chapter_text, chapter_tables)
        register_hint = _get_register_hint(chapter_text) if has_registers else ""
        
        content = ChapterContent(
            chapter_id=chapter_id,
            title=ch.title,
            level=ch.level,
            page_start=ch.page_start,
            page_end=ch.page_end,
            text=chapter_text,
            text_length=char_count,
            tables=chapter_tables,
            table_count=table_count,
            word_count=word_count,
            char_count=char_count,
        )
        
        content_file = f"chapters/{chapter_id}.json"
        content_path = cache_dir / content_file
        with open(content_path, 'w', encoding='utf-8') as f:
            json.dump(content.to_dict(), f, ensure_ascii=False)
        
        index_node = ChapterIndex(
            chapter_id=chapter_id,
            title=ch.title,
            level=ch.level,
            page_start=ch.page_start,
            page_end=ch.page_end,
            content_file=content_file,
            text_preview=text_preview,
            char_count=char_count,
            word_count=word_count,
            table_count=table_count,
            has_registers=has_registers,
            register_hint=register_hint,
        )
        chapter_indices[chapter_id] = index_node
        
        total_text_chars += char_count
        total_tables += table_count
        
        if progress_callback and i % 10 == 0:
            progress = 0.3 + 0.6 * (i / max(1, len(flat_chapters)))
            progress_callback("chapter_extract", progress, f"提取章节 {i}/{len(flat_chapters)}")

    def build_tree(nodes: List[ChapterNode], parent_id: Optional[str] = None) -> List[ChapterIndex]:
        result = []
        for node in nodes:
            idx = None
            for cid, ci in chapter_indices.items():
                if ci.title == node.title and ci.page_start == node.page_start:
                    idx = ci
                    break
            if idx:
                idx.parent_id = parent_id
                idx.children = build_tree(node.children, idx.chapter_id)
                result.append(idx)
        return result

    chapter_tree = build_tree(parsed.chapter_tree)

    parse_time = time.time() - start_time

    doc = StructuredPdfDocument(
        pdf_path=str(Path(pdf_path).resolve()),
        pdf_hash=compute_pdf_hash(pdf_path),
        total_pages=parsed.total_pages,
        title=parsed.title,
        chapter_tree=chapter_tree,
        total_chapters=len(flat_chapters),
        total_text_chars=total_text_chars,
        total_tables=total_tables,
        parse_time=parse_time,
    )
    doc._base_dir = cache_dir
    doc._parsed_doc = parsed  # 保留底层 ParsedDocument，供正则补充复用，避免重复解析

    with open(index_file, 'w', encoding='utf-8') as f:
        json.dump(doc.to_dict(), f, ensure_ascii=False, indent=2)

    if progress_callback:
        progress_callback("done", 1.0, f"结构化解析完成：{len(flat_chapters)}章节, {total_text_chars}字符")

    return doc


def _extract_chapter_text(parsed: ParsedDocument, chapter: ChapterNode) -> str:
    texts = []
    for page_num in range(chapter.page_start, min(chapter.page_end + 1, parsed.total_pages)):
        for block in parsed.text_blocks:
            if block.page == page_num:
                texts.append(block.text)
    return "\n".join(texts)


def _extract_chapter_tables(parsed: ParsedDocument, chapter: ChapterNode) -> List[Dict[str, Any]]:
    tables = []
    for page_num in range(chapter.page_start, min(chapter.page_end + 1, parsed.total_pages)):
        for tbl in parsed.get_tables_by_page(page_num):
            tables.append({
                "page": tbl.page,
                "rows": tbl.rows,
                "cols": tbl.cols,
                "markdown": tbl.to_markdown(),
            })
    return tables


def _detect_register_content(text: str, tables: List[Dict[str, Any]]) -> bool:
    """检测章节是否包含寄存器内容"""
    register_keywords = [
        "register", "寄存器", "Address offset", "Reset value",
        "offset",
        "CRL", "CRH", "IDR", "ODR", "BSRR", "BRR", "LCKR",
        "DR", "SR", "CR1", "CR2", "CR3",
    ]
    text_lower = text.lower()
    for kw in register_keywords:
        if kw.lower() in text_lower:
            return True
    
    for t in tables:
        md = t.get("markdown", "").lower()
        if "register" in md or "offset" in md or "地址" in md or "复位" in md:
            return True
    
    return False


def _get_register_hint(text: str) -> str:
    """获取寄存器相关的提示信息"""
    hints = []
    if "Address offset" in text or "address offset" in text:
        hints.append("有地址偏移")
    if "Reset value" in text or "reset value" in text:
        hints.append("有复位值")
    if "register map" in text.lower():
        hints.append("有寄存器映射表")

    # 提取示例寄存器名（纯字符串操作：大写字母+下划线模式）
    reg_names = set()
    for word in text[:5000].split():
        cleaned = word.strip('.,;:()[]{}')
        # 形如 XXXX_YYYY（至少2大写字母 + 下划线 + 字母数字）
        if '_' in cleaned and len(cleaned) >= 5:
            parts = cleaned.split('_')
            if len(parts) >= 2 and parts[0].isupper() and len(parts[0]) >= 2:
                reg_names.add(cleaned)
                if len(reg_names) >= 5:
                    break
    if reg_names:
        hints.append(f"示例: {', '.join(list(reg_names)[:5])}")
    
    return "; ".join(hints)
