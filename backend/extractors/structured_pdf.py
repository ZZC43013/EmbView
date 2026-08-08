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
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Dict, Any


PDF_CACHE_VERSION = "2.0"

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
    start_y: float = 0.0
    content_page_end: int = 0
    content_end_y: float = 0.0
    text: str = ""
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
            "start_y": self.start_y,
            "content_page_end": self.content_page_end,
            "content_end_y": self.content_end_y,
            "text": self.text,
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
            start_y=float(data.get("start_y", 0.0)),
            content_page_end=data.get("content_page_end", data["page_end"]),
            content_end_y=float(data.get("content_end_y", 0.0)),
            text=data.get("text", ""),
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
    start_y: float = 0.0
    content_page_end: int = 0
    content_end_y: float = 0.0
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
            "start_y": self.start_y,
            "content_page_end": self.content_page_end,
            "content_end_y": self.content_end_y,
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
            start_y=float(data.get("start_y", 0.0)),
            content_page_end=data.get("content_page_end", data["page_end"]),
            content_end_y=float(data.get("content_end_y", 0.0)),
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
    chapter_tree: List[ChapterIndex] = field(default_factory=list)
    total_chapters: int = 0
    total_text_chars: int = 0
    total_tables: int = 0
    parse_time: float = 0.0
    version: str = PDF_CACHE_VERSION
    parse_status: str = "success"
    parse_warnings: List[str] = field(default_factory=list)
    text_page_count: int = 0
    image_only_pages: List[int] = field(default_factory=list)

    _base_dir: Optional[Path] = field(default=None, repr=False)
    _content_cache: Dict[str, ChapterContent] = field(default_factory=dict, repr=False)
    _parsed_doc: Optional[Any] = field(default=None, repr=False)  # 持有底层 ParsedDocument（不序列化，供正则补充复用）

    def to_dict(self, include_chapter_contents: bool = False):
        data = {
            "pdf_path": self.pdf_path,
            "pdf_hash": self.pdf_hash,
            "total_pages": self.total_pages,
            "title": self.title,
            "chapter_tree": [c.to_dict() for c in self.chapter_tree],
            "total_chapters": self.total_chapters,
            "total_text_chars": self.total_text_chars,
            "total_tables": self.total_tables,
            "parse_time": self.parse_time,
            "version": self.version,
            "parse_status": self.parse_status,
            "parse_warnings": self.parse_warnings,
            "text_page_count": self.text_page_count,
            "image_only_pages": self.image_only_pages,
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
            total_chapters=data.get("total_chapters", 0),
            total_text_chars=data.get("total_text_chars", 0),
            total_tables=data.get("total_tables", 0),
            parse_time=data.get("parse_time", 0.0),
            version=data.get("version", "1.0"),
            parse_status=data.get("parse_status", "success"),
            parse_warnings=list(data.get("parse_warnings", [])),
            text_page_count=int(data.get("text_page_count", 0)),
            image_only_pages=list(data.get("image_only_pages", [])),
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
        """按标题查找章节

        V6.4.3: 引入匹配优先级，避免子串匹配返回错误章节
        优先级：精确匹配 > 前缀匹配 > 单词边界子串匹配 > 普通子串匹配
        """
        if not keyword:
            return None
        keyword_lower = keyword.lower().strip()

        exact_match = None
        prefix_match = None
        word_boundary_match = None
        substring_match = None

        import re as _re
        # 单词边界正则（对短关键词 <4 字符强制要求单词边界，避免 "io" 匹配 "GPIO"）
        short_keyword = len(keyword_lower) < 4
        boundary_pattern = None
        if short_keyword:
            try:
                boundary_pattern = _re.compile(
                    r'(?<![A-Za-z0-9_])' + _re.escape(keyword_lower) + r'(?![A-Za-z0-9_])',
                    _re.IGNORECASE
                )
            except _re.error:
                boundary_pattern = None

        for ch in self.get_flat_chapters():
            title_lower = ch.title.lower()
            if title_lower == keyword_lower:
                exact_match = ch
                break  # 精确匹配最高优先级，直接返回
            if title_lower.startswith(keyword_lower):
                if prefix_match is None:
                    prefix_match = ch
            if boundary_pattern and boundary_pattern.search(ch.title):
                if word_boundary_match is None:
                    word_boundary_match = ch
            if keyword_lower in title_lower:
                if substring_match is None:
                    substring_match = ch

        return exact_match or prefix_match or word_boundary_match or substring_match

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
            self.parse_warnings.append(f"章节缓存缺失: {chapter.content_file}")
            return None

        try:
            with open(content_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            content = ChapterContent.from_dict(data)
            self._content_cache[chapter_id] = content
            return content
        except Exception as exc:
            self.parse_warnings.append(f"章节缓存读取失败 {chapter.content_file}: {exc}")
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
    """流式计算 PDF 内容哈希，避免同名同大小文件复用错误缓存。"""
    path = Path(pdf_path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()[:20]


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
    
    expected_hash = compute_pdf_hash(pdf_path)
    if not force_reparse and index_file.exists():
        try:
            with open(index_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            doc = StructuredPdfDocument.from_dict(data, base_dir=cache_dir)
            if not _is_cache_valid(doc, cache_dir, expected_hash):
                raise ValueError("PDF 缓存版本、内容哈希或章节文件不完整")
            if progress_callback:
                progress_callback("cache_load", 0.1, "从缓存加载结构化PDF")
            return doc
        except Exception:
            # 旧 schema、内容变更或不完整缓存均重新生成。
            pass

    if progress_callback:
        progress_callback("pdf_parse", 0.0, "正在解析PDF...")

    parser = PDFParser(pdf_path)
    parsed = parser.parse()

    if progress_callback:
        progress_callback("pdf_parse", 0.3, f"PDF解析完成，共{parsed.total_pages}页")

    chapters_dir = cache_dir / "chapters"
    # 索引最后原子发布；重建中断时不能让旧索引指向半成品章节目录。
    index_file.unlink(missing_ok=True)
    if chapters_dir.exists():
        shutil.rmtree(chapters_dir)
    chapters_dir.mkdir(parents=True, exist_ok=True)

    def write_content(chapter_id: str, content: ChapterContent) -> str:
        content_file = f"chapters/{chapter_id}.json"
        content_path = cache_dir / content_file
        content_tmp = content_path.with_suffix(".json.tmp")
        with open(content_tmp, 'w', encoding='utf-8') as f:
            json.dump(content.to_dict(), f, ensure_ascii=False)
        content_tmp.replace(content_path)
        return content_file

    def chapter_progress(index: int, total: int):
        if progress_callback and index % 10 == 0:
            progress = 0.3 + 0.6 * (index / max(1, total))
            progress_callback("chapter_extract", progress, f"提取章节 {index}/{total}")

    chapter_tree, _, total_chapters, total_text_chars, total_tables = _build_chapter_records(
        parsed,
        content_writer=write_content,
        progress_callback=chapter_progress,
    )

    parse_time = time.time() - start_time

    doc = StructuredPdfDocument(
        pdf_path=str(Path(pdf_path).resolve()),
        pdf_hash=expected_hash,
        total_pages=parsed.total_pages,
        title=parsed.title,
        chapter_tree=chapter_tree,
        total_chapters=total_chapters,
        total_text_chars=total_text_chars,
        total_tables=total_tables,
        parse_time=parse_time,
        parse_status=parsed.parse_status,
        parse_warnings=list(parsed.parse_warnings),
        text_page_count=parsed.text_page_count,
        image_only_pages=list(parsed.image_only_pages),
    )
    doc._base_dir = cache_dir
    parsed.close()
    doc._parsed_doc = parsed  # 保留已脱离文件句柄的数据，供正则补充复用

    index_tmp = index_file.with_suffix(".json.tmp")
    with open(index_tmp, 'w', encoding='utf-8') as f:
        json.dump(doc.to_dict(), f, ensure_ascii=False, indent=2)
    index_tmp.replace(index_file)

    if progress_callback:
        progress_callback("done", 1.0, f"结构化解析完成：{total_chapters}章节, {total_text_chars}字符")

    return doc


def structured_from_parsed(parsed: ParsedDocument) -> StructuredPdfDocument:
    """将内存 ParsedDocument 显式适配为 StructuredPdfDocument，不依赖磁盘缓存。"""
    chapter_tree, contents, total_chapters, total_text_chars, total_tables = _build_chapter_records(parsed)

    path = Path(parsed.pdf_path)
    if path.is_file():
        pdf_hash = compute_pdf_hash(str(path))
        resolved_path = str(path.resolve())
    else:
        identity = f"{parsed.pdf_path}:{parsed.total_pages}:{total_text_chars}"
        pdf_hash = hashlib.sha256(identity.encode()).hexdigest()[:20]
        resolved_path = parsed.pdf_path

    doc = StructuredPdfDocument(
        pdf_path=resolved_path,
        pdf_hash=pdf_hash,
        total_pages=parsed.total_pages,
        title=parsed.title,
        chapter_tree=chapter_tree,
        total_chapters=total_chapters,
        total_text_chars=total_text_chars,
        total_tables=total_tables,
        parse_status=parsed.parse_status,
        parse_warnings=list(parsed.parse_warnings),
        text_page_count=parsed.text_page_count,
        image_only_pages=list(parsed.image_only_pages),
    )
    doc._content_cache = contents
    doc._parsed_doc = parsed
    return doc


def _build_chapter_records(
    parsed: ParsedDocument,
    content_writer=None,
    progress_callback=None,
):
    """统一构建章节内容和索引；磁盘与内存路径仅在内容存储方式上不同。"""
    flat_chapters = parsed.get_flat_chapters()
    index_by_node: Dict[int, ChapterIndex] = {}
    contents: Dict[str, ChapterContent] = {}
    total_text_chars = 0
    total_tables = 0

    for index, chapter in enumerate(flat_chapters):
        chapter_id = f"ch_{index:04d}"
        text = _extract_chapter_text(parsed, chapter)
        tables = _extract_chapter_tables(parsed, chapter)
        char_count = len(text)
        word_count = len(text.split())
        table_count = len(tables)
        has_registers = _detect_register_content(text, tables)
        register_hint = _get_register_hint(text) if has_registers else ""
        content = ChapterContent(
            chapter_id=chapter_id,
            title=chapter.title,
            level=chapter.level,
            page_start=chapter.page_start,
            page_end=chapter.page_end,
            start_y=chapter.start_y,
            content_page_end=chapter.content_page_end,
            content_end_y=chapter.content_end_y,
            text=text,
            tables=tables,
            table_count=table_count,
            word_count=word_count,
            char_count=char_count,
        )
        content_file = content_writer(chapter_id, content) if content_writer else ""
        if not content_writer:
            contents[chapter_id] = content
        index_by_node[id(chapter)] = ChapterIndex(
            chapter_id=chapter_id,
            title=chapter.title,
            level=chapter.level,
            page_start=chapter.page_start,
            page_end=chapter.page_end,
            start_y=chapter.start_y,
            content_page_end=chapter.content_page_end,
            content_end_y=chapter.content_end_y,
            content_file=content_file,
            text_preview=text[:200].replace("\n", " ").strip(),
            char_count=char_count,
            word_count=word_count,
            table_count=table_count,
            has_registers=has_registers,
            register_hint=register_hint,
        )
        total_text_chars += char_count
        total_tables += table_count
        if progress_callback:
            progress_callback(index, len(flat_chapters))

    def build_tree(nodes: List[ChapterNode], parent_id: Optional[str] = None) -> List[ChapterIndex]:
        result = []
        for node in nodes:
            item = index_by_node[id(node)]
            item.parent_id = parent_id
            item.children = build_tree(node.children, item.chapter_id)
            result.append(item)
        return result

    return (
        build_tree(parsed.chapter_tree),
        contents,
        len(flat_chapters),
        total_text_chars,
        total_tables,
    )


def _extract_chapter_text(parsed: ParsedDocument, chapter: ChapterNode) -> str:
    texts = []
    end_page = min(chapter.content_page_end, parsed.total_pages - 1)
    for page_num in range(chapter.page_start, end_page + 1):
        for block in parsed.get_blocks_by_page(page_num):
            block_y = (block.bbox[1] + block.bbox[3]) / 2
            if page_num == chapter.page_start and chapter.start_y and block_y < chapter.start_y - 5:
                continue
            # V6.4.3: content_end_y > 0 显式判断（0.0 作为"无过滤"哨兵，避免 falsy 判断在 y≈0 时失效）
            if page_num == end_page and chapter.content_end_y > 0 and block_y >= chapter.content_end_y - 5:
                continue
            texts.append(block.text)
    return "\n".join(texts)


def _extract_chapter_tables(parsed: ParsedDocument, chapter: ChapterNode) -> List[Dict[str, Any]]:
    tables = []
    end_page = min(chapter.content_page_end, parsed.total_pages - 1)
    for page_num in range(chapter.page_start, end_page + 1):
        for tbl in parsed.get_tables_by_page(page_num):
            table_y = (tbl.bbox[1] + tbl.bbox[3]) / 2
            if page_num == chapter.page_start and chapter.start_y and table_y < chapter.start_y - 5:
                continue
            if page_num == end_page and chapter.content_end_y > 0 and table_y >= chapter.content_end_y - 5:
                continue
            tables.append({
                "page": tbl.page,
                "rows": tbl.rows,
                "cols": tbl.cols,
                "markdown": tbl.to_markdown(),
            })
    return tables


def _is_cache_valid(doc: StructuredPdfDocument, cache_dir: Path, expected_hash: str) -> bool:
    if doc.version != PDF_CACHE_VERSION or doc.pdf_hash != expected_hash:
        return False
    chapters = doc.get_flat_chapters()
    if len(chapters) != doc.total_chapters:
        return False
    root = cache_dir.resolve()
    for chapter in chapters:
        if not chapter.content_file:
            return False
        content_path = (cache_dir / chapter.content_file).resolve()
        if root not in content_path.parents or not content_path.is_file():
            return False
    return True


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
