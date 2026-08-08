"""
PDF 解析器 - 从芯片手册 PDF 中提取结构化文档
纯解析层，不涉及 LLM，输出标准的文档结构供后续处理
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Dict
from collections import Counter
import re

import fitz  # PyMuPDF


@dataclass
class TextBlock:
    text: str
    page: int
    font_size: float
    is_bold: bool
    bbox: tuple  # (x0, y0, x1, y1)

    def to_dict(self) -> dict:
        return {
            'text': self.text,
            'page': self.page,
            'font_size': self.font_size,
            'is_bold': self.is_bold,
            'bbox': list(self.bbox) if self.bbox else [0, 0, 0, 0],
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'TextBlock':
        bbox = data.get('bbox', [0, 0, 0, 0])
        return cls(
            text=data['text'],
            page=data['page'],
            font_size=data['font_size'],
            is_bold=data['is_bold'],
            bbox=tuple(bbox) if bbox else (0, 0, 0, 0),
        )


@dataclass
class TableCell:
    text: str
    row: int
    col: int

    def to_dict(self) -> dict:
        return {'text': self.text, 'row': self.row, 'col': self.col}

    @classmethod
    def from_dict(cls, data: dict) -> 'TableCell':
        return cls(text=data['text'], row=data['row'], col=data['col'])


@dataclass
class Table:
    rows: int
    cols: int
    cells: List[TableCell] = field(default_factory=list)
    page: int = 0
    bbox: tuple = (0, 0, 0, 0)

    def to_dict(self) -> dict:
        return {
            'page': self.page,
            'rows': self.rows,
            'cols': self.cols,
            'cells': [c.to_dict() for c in self.cells],
            'bbox': list(self.bbox) if self.bbox else [0, 0, 0, 0],
            'markdown': self.to_markdown(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'Table':
        t = cls(
            page=data.get('page', 0),
            rows=data['rows'],
            cols=data['cols'],
            bbox=tuple(data.get('bbox', [0, 0, 0, 0])) or (0, 0, 0, 0),
        )
        t.cells = [TableCell.from_dict(c) for c in data.get('cells', [])]
        return t

    def to_markdown(self) -> str:
        if not self.cells:
            return ""
        grid = [["" for _ in range(self.cols)] for _ in range(self.rows)]
        for cell in self.cells:
            if 0 <= cell.row < self.rows and 0 <= cell.col < self.cols:
                grid[cell.row][cell.col] = cell.text.strip()
        lines = []
        if grid:
            lines.append("| " + " | ".join(grid[0]) + " |")
            lines.append("| " + " | ".join(["---"] * self.cols) + " |")
            for row in grid[1:]:
                lines.append("| " + " | ".join(row) + " |")
        return "\n".join(lines)

    def get_row(self, row_idx: int) -> List[str]:
        return [c.text for c in self.cells if c.row == row_idx]

@dataclass
class ChapterNode:
    title: str
    level: int
    page_start: int
    page_end: int = 0
    start_y: float = 0.0
    content_page_end: int = 0
    content_end_y: float = 0.0
    children: List["ChapterNode"] = field(default_factory=list)
    parent: Optional["ChapterNode"] = None

    def to_dict(self) -> dict:
        # parent 不序列化，避免循环引用；反序列化后重建
        return {
            'title': self.title,
            'level': self.level,
            'page_start': self.page_start,
            'page_end': self.page_end,
            'start_y': self.start_y,
            'content_page_end': self.content_page_end,
            'content_end_y': self.content_end_y,
            'children': [c.to_dict() for c in self.children],
        }

    @classmethod
    def from_dict(cls, data: dict, parent: Optional["ChapterNode"] = None) -> "ChapterNode":
        node = cls(
            title=data['title'],
            level=data['level'],
            page_start=data['page_start'],
            page_end=data.get('page_end', 0),
            start_y=float(data.get('start_y', 0.0)),
            content_page_end=data.get('content_page_end', data.get('page_end', 0)),
            content_end_y=float(data.get('content_end_y', 0.0)),
            parent=parent,
        )
        node.children = [cls.from_dict(c, parent=node) for c in data.get('children', [])]
        return node

@dataclass
class ParsedDocument:
    pdf_path: str
    total_pages: int
    text_blocks: List[TextBlock] = field(default_factory=list)
    tables: List[Table] = field(default_factory=list)
    chapter_tree: List[ChapterNode] = field(default_factory=list)
    title: str = ""
    parse_status: str = "success"
    parse_warnings: List[str] = field(default_factory=list)
    text_page_count: int = 0
    image_only_pages: List[int] = field(default_factory=list)
    _page_index: Dict[int, List[TextBlock]] = field(default_factory=dict, repr=False)
    _table_page_index: Dict[int, List[Table]] = field(default_factory=dict, repr=False)
    _fitz_doc: Optional[object] = field(default=None, repr=False)
    _table_pages_extracted: set = field(default_factory=set, repr=False)

    def close(self):
        """释放 PyMuPDF 文件句柄；已提取的文本和表格仍可继续使用。"""
        if self._fitz_doc is not None:
            try:
                self._fitz_doc.close()
            except Exception:
                pass
            finally:
                self._fitz_doc = None

    def _build_page_index(self):
        if self._page_index:
            return
        for b in self.text_blocks:
            self._page_index.setdefault(b.page, []).append(b)

    def _build_table_index(self):
        if self._table_page_index:
            return
        for table in self.tables:
            self._table_page_index.setdefault(table.page, []).append(table)
            self._table_pages_extracted.add(table.page)

    def get_blocks_by_page(self, page: int) -> List[TextBlock]:
        self._build_page_index()
        return self._page_index.get(page, [])

    def _extract_tables_for_page(self, page_idx: int):
        """延迟提取单页表格"""
        if page_idx in self._table_pages_extracted:
            return
        self._table_pages_extracted.add(page_idx)
        if self._fitz_doc is None:
            return
        try:
            page = self._fitz_doc[page_idx]
            tabs = page.find_tables()
            for tab in tabs:
                data = tab.extract()
                if data and data[0]:
                    rows = len(data)
                    cols = len(data[0])
                    cells = []
                    for r, row in enumerate(data):
                        for c, val in enumerate(row):
                            cells.append(TableCell(text=str(val or ""), row=r, col=c))
                    if cells:
                        tbl = Table(rows=rows, cols=cols, cells=cells, page=page_idx, bbox=tab.bbox)
                        self.tables.append(tbl)
                        self._table_page_index.setdefault(page_idx, []).append(tbl)
        except Exception as exc:
            self.parse_warnings.append(f"第 {page_idx + 1} 页表格提取失败: {exc}")

    def get_tables_by_page(self, page: int) -> List[Table]:
        self._build_table_index()
        if page not in self._table_pages_extracted:
            self._extract_tables_for_page(page)
        return self._table_page_index.get(page, [])

    def get_page_text(self, page: int) -> str:
        """获取单页文本。优先用 fitz 句柄（更准确），否则用已解析的 text_blocks 拼接。"""
        if self._fitz_doc is not None:
            try:
                return self._fitz_doc[page].get_text()
            except Exception:
                pass
        # 回退：用 text_blocks 按页拼接
        self._build_page_index()
        blocks = self._page_index.get(page, [])
        return "\n".join(b.text for b in blocks)

    def to_dict(self) -> dict:
        """序列化，脱离 fitz 句柄"""
        return {
            'pdf_path': self.pdf_path,
            'total_pages': self.total_pages,
            'title': self.title,
            'parse_status': self.parse_status,
            'parse_warnings': self.parse_warnings,
            'text_page_count': self.text_page_count,
            'image_only_pages': self.image_only_pages,
            'text_blocks': [b.to_dict() for b in self.text_blocks],
            'tables': [t.to_dict() for t in self.tables],
            'chapter_tree': [c.to_dict() for c in self.chapter_tree],
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'ParsedDocument':
        """从字典重建，无需 fitz"""
        doc = cls.__new__(cls)
        doc.pdf_path = data['pdf_path']
        doc.total_pages = data['total_pages']
        doc.title = data.get('title', '')
        doc.parse_status = data.get('parse_status', 'success')
        doc.parse_warnings = list(data.get('parse_warnings', []))
        doc.text_page_count = int(data.get('text_page_count', 0))
        doc.image_only_pages = list(data.get('image_only_pages', []))
        doc.text_blocks = [TextBlock.from_dict(b) for b in data.get('text_blocks', [])]
        doc.tables = [Table.from_dict(t) for t in data.get('tables', [])]
        doc.chapter_tree = [ChapterNode.from_dict(c) for c in data.get('chapter_tree', [])]
        doc._page_index = {}
        doc._table_page_index = {}
        doc._fitz_doc = None  # 重建后无 fitz 句柄
        doc._table_pages_extracted = set()
        return doc

    def get_flat_chapters(self) -> List[ChapterNode]:
        result = []
        def walk(nodes):
            for n in nodes:
                result.append(n)
                walk(n.children)
        walk(self.chapter_tree)
        return result

    def get_toc_text(self, max_level: int = 0) -> str:
        lines = []
        def walk(nodes, indent=0):
            for n in nodes:
                if max_level and n.level > max_level:
                    continue
                lines.append("  " * indent + f"{n.title} (p.{n.page_start + 1})")
                walk(n.children, indent + 1)
        walk(self.chapter_tree)
        return "\n".join(lines)


class PDFParser:
    def __init__(self, pdf_path: str):
        self.pdf_path = pdf_path
        self.doc = fitz.open(pdf_path)
        self.parsed = ParsedDocument(
            pdf_path=pdf_path,
            total_pages=len(self.doc),
            title=Path(pdf_path).stem,
        )

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        # V6.4.3: 上下文管理器，确保异常时也关闭 fitz 文件句柄
        # 仅当 self.doc 还未转移给 ParsedDocument 时才关闭
        if self.doc is not None and getattr(self.parsed, '_fitz_doc', None) is not self.doc:
            try:
                self.doc.close()
            except Exception:
                pass
            self.doc = None
        return False

    def close(self):
        """显式关闭（与上下文管理器等价）"""
        if self.doc is not None and getattr(self.parsed, '_fitz_doc', None) is not self.doc:
            try:
                self.doc.close()
            except Exception:
                pass
            self.doc = None

    @classmethod
    def from_stream(cls, pdf_bytes: bytes, pdf_path: str = "<stream>") -> 'PDFParser':
        """从字节流解析，不依赖文件路径"""
        parser = cls.__new__(cls)
        parser.pdf_path = pdf_path
        parser.doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        parser.parsed = ParsedDocument(
            pdf_path=pdf_path,
            total_pages=len(parser.doc),
            title=Path(pdf_path).stem,
        )
        return parser

    def parse(self) -> ParsedDocument:
        try:
            self._extract_text_blocks()
            if not self.parsed.text_blocks:
                self.parsed.parse_status = "needs_ocr"
                raise ValueError("PDF 未提取到可用文本；文件可能是扫描件，需要先执行 OCR")
            self._build_chapter_tree()
            # 表格延迟提取，不再批量提取
            self.parsed._fitz_doc = self.doc
        except Exception:
            # V6.4.3: 异常时关闭文件句柄，避免泄漏
            if self.doc is not None:
                try:
                    self.doc.close()
                except Exception:
                    pass
                self.doc = None
            raise
        return self.parsed

    def _extract_text_blocks(self):
        extracted = []
        edge_candidates = []
        for page_idx in range(len(self.doc)):
            page = self.doc[page_idx]
            blocks = page.get_text("dict")["blocks"]
            page_has_text = False
            page_has_images = False
            for block in blocks:
                if block["type"] != 0:
                    page_has_images = True
                    continue
                for line in block["lines"]:
                    for span in line["spans"]:
                        text = span["text"].strip()
                        if not text:
                            continue
                        page_has_text = True
                        text_block = TextBlock(
                            text=text,
                            page=page_idx,
                            font_size=round(span["size"], 1),
                            is_bold="bold" in span["font"].lower(),
                            bbox=(span["bbox"][0], span["bbox"][1],
                                  span["bbox"][2], span["bbox"][3]),
                        )
                        extracted.append(text_block)
                        y0, y1 = text_block.bbox[1], text_block.bbox[3]
                        if y0 < 55 or y1 > page.rect.height - 45:
                            edge_candidates.append(self._edge_key(text))
            if page_has_text:
                self.parsed.text_page_count += 1
            elif page_has_images:
                self.parsed.image_only_pages.append(page_idx)

        # 去掉跨页高频页眉/页脚，避免型号、修订号、页码污染每个章节。
        threshold = max(5, int(len(self.doc) * 0.15))
        repeated_edges = {
            key for key, count in Counter(edge_candidates).items()
            if key and count >= threshold
        }
        self.parsed.text_blocks = [
            block for block in extracted
            if not ((block.bbox[1] < 55 or block.bbox[3] > self.doc[block.page].rect.height - 45)
                    and self._edge_key(block.text) in repeated_edges)
        ]

        coverage = self.parsed.text_page_count / max(1, len(self.doc))
        if coverage < 0.1:
            self.parsed.parse_status = "needs_ocr"
            self.parsed.parse_warnings.append(
                f"仅 {coverage:.1%} 的页面包含文本层，建议对 PDF 执行 OCR"
            )

    @staticmethod
    def _edge_key(text: str) -> str:
        normalized = re.sub(r"\d+", "#", text.strip().lower())
        return re.sub(r"\s+", " ", normalized)

    def _build_chapter_tree(self):
        # 优先使用 PDF 内置目录（书签），准确度最高
        builtin_toc = self.doc.get_toc(simple=False)
        if builtin_toc and len(builtin_toc) >= 5:
            self._build_from_builtin_toc(builtin_toc)
            if self.parsed.chapter_tree:
                return

        # 回退到自动检测
        heading_blocks = self._detect_headings()
        if not heading_blocks:
            fallback = ChapterNode(
                title=self.parsed.title or "全文",
                level=1,
                page_start=0,
                page_end=len(self.doc) - 1,
                content_page_end=len(self.doc) - 1,
            )
            self.parsed.chapter_tree = [fallback]
            return

        self.parsed.chapter_tree = self._create_chapter_tree(heading_blocks)

    def _build_from_builtin_toc(self, toc: list):
        """从 PDF 内置目录（书签）构建章节树。
        toc 格式: [[level, title, page_1indexed], ...]
        """
        # 过滤掉无用条目，保留章节和寄存器条目
        filtered = []
        for entry in toc:
            level, title, page = entry[:3]
            destination = entry[3] if len(entry) > 3 and isinstance(entry[3], dict) else {}
            point = destination.get("to")
            start_y = float(getattr(point, "y", 0.0) or 0.0)
            page_0idx = page - 1
            if page_0idx < 0:
                page_0idx = 0

            title_clean = title.strip()
            if not title_clean:
                continue

            skip_keywords = ["table of contents", "list of tables", "list of figures",
                           "copyright", "cover", "title page", "foreword", "preface",
                           "index", "abbreviations"]
            if any(kw in title_clean.lower() for kw in skip_keywords):
                if level <= 2:
                    continue

            filtered.append({
                "level": level,
                "title": title_clean,
                "page": page_0idx,
                "y": start_y,
            })

        if not filtered:
            return

        self.parsed.chapter_tree = self._create_chapter_tree(filtered)

    def _create_chapter_tree(self, headings: List[Dict]) -> List[ChapterNode]:
        """将统一标题记录构建为章节树，并计算逻辑范围和正文边界。"""
        root: List[ChapterNode] = []
        stack: List[ChapterNode] = []

        for heading in headings:
            node = ChapterNode(
                title=heading["title"],
                level=heading["level"],
                page_start=heading["page"],
                start_y=heading.get("y", 0.0),
            )
            while stack and stack[-1].level >= node.level:
                popped = stack.pop()
                popped.page_end = max(popped.page_end, node.page_start - 1)

            if stack:
                node.parent = stack[-1]
                stack[-1].children.append(node)
            else:
                root.append(node)
            stack.append(node)

        for node in stack:
            node.page_end = len(self.doc) - 1

        def fix_end(nodes):
            for i, node in enumerate(nodes):
                if node.children:
                    fix_end(node.children)
                    node.page_end = node.children[-1].page_end
                if i + 1 < len(nodes):
                    node.page_end = min(node.page_end, nodes[i + 1].page_start - 1)
                node.page_end = max(node.page_start, min(node.page_end, len(self.doc) - 1))

        fix_end(root)
        if root and root[0].page_start > 0:
            root.insert(0, ChapterNode(
                title="文档前置内容",
                level=1,
                page_start=0,
                page_end=root[0].page_start - 1,  # V6.4.3: 与其他章节保持一致（page_end = next.page_start - 1）
            ))
        self._assign_content_boundaries(root)
        return root

    def _assign_content_boundaries(self, roots: List[ChapterNode]):
        """为每个节点设置自身正文边界，父章节不重复包含子章节正文。"""
        ordered: List[ChapterNode] = []

        def walk(nodes):
            for node in nodes:
                ordered.append(node)
                walk(node.children)

        walk(roots)
        for index, node in enumerate(ordered):
            if index + 1 < len(ordered):
                next_node = ordered[index + 1]
                node.content_page_end = next_node.page_start
                node.content_end_y = next_node.start_y
            else:
                node.content_page_end = len(self.doc) - 1
                node.content_end_y = 0.0

    def _detect_headings(self) -> List[Dict]:
        numbered_headings = self._detect_numbered_headings()
        if len(numbered_headings) >= 5:
            return numbered_headings
        font_headings = self._detect_font_headings()
        return font_headings

    def _detect_numbered_headings(self) -> List[Dict]:
        """检测编号标题（纯字符串操作，无正则）

        识别格式：
        - "N.N.N 标题文本" （编号章节，至少1个点）
        - "Appendix X 标题文本" （附录）
        """
        headings = []
        seen = set()
        for block in self.parsed.text_blocks:
            text = block.text.strip()
            if len(text) < 5 or len(text) > 200:
                continue
            if text.endswith('.') or text.endswith(','):
                continue

            level = None

            # 尝试解析编号标题 "N.N.N 标题"
            # 收集开头的数字和点
            idx = 0
            has_dot = False
            while idx < len(text) and (text[idx].isdigit() or text[idx] == '.'):
                if text[idx] == '.':
                    has_dot = True
                idx += 1

            if has_dot and idx > 2 and idx < len(text) and text[idx] == ' ':
                num = text[:idx]
                level = num.count('.') + 1
                if level > 5 or level < 2:
                    level = None
                else:
                    title_text = text[idx + 1:].strip()
                    if title_text and title_text[0].islower() and not title_text[0].isdigit():
                        level = None

            # 尝试解析附录标题 "Appendix X 标题"
            if level is None:
                lower_text = text.lower()
                if lower_text.startswith('appendix '):
                    rest = text[9:]  # skip "appendix "
                    # 跳过附录标识（字母+空格）
                    sp_idx = rest.find(' ')
                    if sp_idx > 0 and sp_idx < len(rest) - 1:
                        level = 1

            if level is None:
                continue
            key = (block.page, text[:80])
            if key in seen:
                continue
            seen.add(key)
            headings.append({
                "title": text,
                "level": level,
                "page": block.page,
                "font_size": block.font_size,
                "y": block.bbox[1],
            })
        return headings

    def _detect_font_headings(self) -> List[Dict]:
        font_sizes = {}
        for block in self.parsed.text_blocks:
            fs = block.font_size
            font_sizes[fs] = font_sizes.get(fs, 0) + 1
        size_counts = sorted(font_sizes.items(), key=lambda x: -x[0])
        heading_sizes = []
        for fs, cnt in size_counts:
            if cnt < 3:
                continue
            if cnt > len(self.parsed.text_blocks) * 0.3:
                continue
            heading_sizes.append(fs)
            if len(heading_sizes) >= 5:
                break
        heading_sizes.sort(reverse=True)
        size_to_level = {fs: i + 1 for i, fs in enumerate(heading_sizes)}
        headings = []
        seen_pages = {}
        for block in self.parsed.text_blocks:
            text = block.text.strip()
            if len(text) < 3 or len(text) > 150:
                continue
            if block.font_size not in size_to_level:
                continue
            if not block.is_bold and size_to_level[block.font_size] > 2:
                continue
            level = size_to_level[block.font_size]
            page_key = (block.page, level)
            if page_key in seen_pages and seen_pages[page_key] == text:
                continue
            seen_pages[page_key] = text
            headings.append({
                "title": text,
                "level": level,
                "page": block.page,
                "font_size": block.font_size,
                "y": block.bbox[1],
            })
        return headings


def parse_pdf(pdf_path: str) -> ParsedDocument:
    parser = PDFParser(pdf_path)
    return parser.parse()


if __name__ == "__main__":
    import sys
    pdf_path = sys.argv[1] if len(sys.argv) > 1 else None
    if not pdf_path:
        print("Usage: python pdf_parser.py <pdf_path>")
        sys.exit(1)

    print(f"正在解析: {pdf_path}")
    doc = parse_pdf(pdf_path)
    print(f"总页数: {doc.total_pages}")
    print(f"文本块数: {len(doc.text_blocks)}")
    print(f"表格数: {len(doc.tables)}")
    print(f"\n章节树:")
    print(doc.get_toc_text()[:3000])
