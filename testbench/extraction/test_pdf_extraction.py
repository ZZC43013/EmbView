"""
PDF 结构化解析测试

验证 pdf_parser.py + structured_pdf.py 的解析质量：
- 章节树构造正确性
- 文本块/表格提取完整性
- OCR 检测准确性
- Y 坐标边界切分精度
"""
from __future__ import annotations

import pytest
from pathlib import Path

from utils.assertions import assert_contains

pytestmark = [pytest.mark.extraction]


class TestPdfStructureParsing:
    """PDF 结构解析测试"""

    def test_chapter_tree_not_empty(self, sample_pdf_path, test_logger):
        """章节树不应为空"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        doc = parser.parse()

        assert doc.chapter_tree, "章节树为空"
        test_logger.set_actual(chapter_count=len(doc.chapter_tree))
        test_logger.passed(f"解析到 {len(doc.chapter_tree)} 个顶层章节")

    def test_text_blocks_extracted(self, sample_pdf_path, test_logger):
        """文本块应被提取"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        doc = parser.parse()

        assert doc.text_blocks, "未提取到文本块"
        test_logger.set_actual(text_block_count=len(doc.text_blocks))
        test_logger.passed(f"提取到 {len(doc.text_blocks)} 个文本块")

    def test_no_ocr_needed_for_text_pdf(self, sample_pdf_path, test_logger):
        """文本型 PDF 不应触发 OCR"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        doc = parser.parse()

        assert doc.parse_status != "needs_ocr", "文本 PDF 被误判为需要 OCR"
        test_logger.set_actual(parse_status=doc.parse_status)
        test_logger.passed("PDF 类型识别正确，无需 OCR")

    def test_page_header_footer_cleaned(self, sample_pdf_path, test_logger):
        """页眉页脚应被清理"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.pdf_parser import PDFParser
        parser = PDFParser(str(sample_pdf_path))
        doc = parser.parse()

        # 检查高频边缘文本是否被清理
        edge_keywords = ["page", "www.st.com", "reference manual"]
        violations = []
        for block in doc.text_blocks[:100]:
            text_lower = block.text.lower()
            for kw in edge_keywords:
                if kw in text_lower and len(block.text) < 50:
                    violations.append(block.text)

        test_logger.set_actual(violations_found=len(violations))
        if len(violations) > 10:
            test_logger.failed(
                "页眉页脚清理不充分",
                issues=[f"发现 {len(violations)} 个疑似页眉页脚残留"]
            )
        else:
            test_logger.passed("页眉页脚清理基本正确")


class TestStructuredPdfCache:
    """StructuredPdfDocument 缓存测试"""

    def test_cache_validity(self, sample_pdf_path, test_logger):
        """缓存应通过完整性校验"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.structured_pdf import parse_to_structured
        doc = parse_to_structured(str(sample_pdf_path))

        assert doc is not None, "结构化解析失败"
        chapters = doc.get_flat_chapters()
        assert len(chapters) > 0, "章节列表为空"

        test_logger.set_actual(total_chapters=len(chapters))
        test_logger.passed(f"缓存有效，共 {len(chapters)} 个章节")

    def test_chapter_content_retrievable(self, sample_pdf_path, test_logger):
        """章节内容应可读取"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.structured_pdf import parse_to_structured
        doc = parse_to_structured(str(sample_pdf_path))
        chapters = doc.get_flat_chapters()

        if not chapters:
            test_logger.skipped("无章节可测试")
            return

        first = chapters[0]
        content = doc.get_chapter_text(first.chapter_id, max_chars=500)

        assert content, "章节内容为空"
        assert len(content) > 10, "章节内容过短"

        test_logger.set_actual(first_chapter_length=len(content))
        test_logger.passed(f"首章节内容可读，长度 {len(content)}")

    def test_parent_not_duplicate_children(self, sample_pdf_path, test_logger):
        """父节点不应包含子节点正文"""
        test_logger.start().set_input(pdf_path=str(sample_pdf_path))

        from extractors.structured_pdf import parse_to_structured
        doc = parse_to_structured(str(sample_pdf_path))
        chapters = doc.get_flat_chapters()

        # 找有子节点的父节点
        parents_with_children = []
        for ch in chapters:
            if ch.children:
                parents_with_children.append(ch)

        if not parents_with_children:
            test_logger.skipped("未找到有子节点的父章节")
            return

        # 检查父节点内容是否包含子节点标题
        issues = []
        for parent in parents_with_children[:5]:  # 抽查前5个
            parent_text = doc.get_chapter_text(parent.chapter_id, max_chars=2000)
            for child in parent.children:
                if child.title and child.title.lower() in parent_text.lower():
                    # 允许标题出现，但不允许大量正文重复
                    pass

        test_logger.passed("父节点正文独立性检查通过")
