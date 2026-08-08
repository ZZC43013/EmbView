from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import fitz


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from extractors.pdf_parser import PDFParser, ParsedDocument, Table, TableCell
from extractors.structured_pdf import (
    ChapterContent,
    ChapterIndex,
    StructuredPdfDocument,
    compute_pdf_hash,
    parse_to_structured,
    structured_from_parsed,
)
from rag.pdf_chunk_splitter import estimate_tokens, split_pdf_to_chunks


class PdfParsingTests(unittest.TestCase):
    def _single_page_pdf(self, lines):
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        for text, y in lines:
            page.insert_text((72, y), text, fontsize=11)
        data = doc.tobytes()
        doc.close()
        return data

    def test_same_page_toc_uses_y_boundaries_without_parent_duplication(self):
        data = self._single_page_pdf([
            ("Root", 50), ("root intro", 80),
            ("Child", 150), ("child evidence", 180),
            ("Next", 250), ("next evidence", 280),
        ])
        parser = PDFParser.from_stream(data, "same-page.pdf")
        parser._extract_text_blocks()
        parser._build_from_builtin_toc([
            [1, "Root", 1, {"to": fitz.Point(72, 40)}],
            [2, "Child", 1, {"to": fitz.Point(72, 140)}],
            [1, "Next", 1, {"to": fitz.Point(72, 240)}],
        ])
        parser.parsed._fitz_doc = parser.doc

        structured = structured_from_parsed(parser.parsed)
        chapters = structured.get_flat_chapters()
        self.assertTrue(all(ch.page_end >= ch.page_start for ch in chapters))
        root_text = structured.get_chapter_text(chapters[0].chapter_id)
        child_text = structured.get_chapter_text(chapters[1].chapter_id)
        next_text = structured.get_chapter_text(chapters[2].chapter_id)
        self.assertIn("root intro", root_text)
        self.assertNotIn("Child", root_text)
        self.assertNotIn("child evidence", root_text)
        self.assertIn("child evidence", child_text)
        self.assertNotIn("next evidence", child_text)
        self.assertIn("next evidence", next_text)

    def test_pdf_without_toc_or_headings_falls_back_to_full_document(self):
        data = self._single_page_pdf([("plain document text", 100)])
        parsed = PDFParser.from_stream(data, "plain.pdf").parse()
        self.assertEqual(len(parsed.chapter_tree), 1)
        structured = structured_from_parsed(parsed)
        self.assertIn("plain document text", structured.get_chapter_text("ch_0000"))

    def test_empty_text_pdf_reports_ocr_requirement(self):
        doc = fitz.open()
        doc.new_page()
        data = doc.tobytes()
        doc.close()
        with self.assertRaisesRegex(ValueError, "OCR"):
            PDFParser.from_stream(data, "scan.pdf").parse()

    def test_content_hash_changes_for_equal_size_files(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "a.pdf"
            second = Path(directory) / "b.pdf"
            first.write_bytes(b"abcd")
            second.write_bytes(b"abce")
            self.assertNotEqual(compute_pdf_hash(first), compute_pdf_hash(second))

    def test_serialized_tables_rebuild_page_index(self):
        original = ParsedDocument(
            pdf_path="memory.pdf",
            total_pages=1,
            tables=[Table(rows=1, cols=1, cells=[TableCell("CR1", 0, 0)], page=0)],
        )
        restored = ParsedDocument.from_dict(original.to_dict())
        self.assertEqual(restored.get_tables_by_page(0)[0].cells[0].text, "CR1")

    def test_incomplete_structured_cache_is_rebuilt(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf_path = Path(directory) / "manual.pdf"
            pdf_path.write_bytes(self._single_page_pdf([("cache integrity text", 100)]))
            cache_root = Path(directory) / "cache"
            first = parse_to_structured(str(pdf_path), cache_root=str(cache_root))
            cache_dir = first._base_dir
            content_path = cache_dir / first.get_flat_chapters()[0].content_file
            content_path.unlink()

            rebuilt = parse_to_structured(str(pdf_path), cache_root=str(cache_root))
            self.assertTrue(content_path.is_file())
            self.assertEqual(rebuilt.version, "2.0")

    def test_memory_and_disk_structured_builds_share_the_same_records(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf_path = Path(directory) / "same.pdf"
            pdf_path.write_bytes(self._single_page_pdf([("shared builder text", 100)]))
            parsed = PDFParser(str(pdf_path)).parse()
            memory_doc = structured_from_parsed(parsed)
            disk_doc = parse_to_structured(
                str(pdf_path), cache_root=str(Path(directory) / "cache")
            )
            try:
                self.assertEqual(memory_doc.total_chapters, disk_doc.total_chapters)
                self.assertEqual(memory_doc.total_text_chars, disk_doc.total_text_chars)
                self.assertEqual(
                    memory_doc.get_chapter_text("ch_0000"),
                    disk_doc.get_chapter_text("ch_0000"),
                )
            finally:
                parsed.close()

    def test_token_chunks_keep_long_and_table_only_content(self):
        chapter = ChapterIndex(
            chapter_id="ch_0000", title="USART", level=1,
            page_start=0, page_end=1, content_page_end=1, char_count=0,
        )
        document = StructuredPdfDocument(
            pdf_path="manual.pdf", pdf_hash="hash-a", total_pages=2,
            title="manual", chapter_tree=[chapter], total_chapters=1,
        )
        long_text = "。\n\n".join(f"寄存器段落{i} " + "configuration " * 15 for i in range(30))
        document._content_cache["ch_0000"] = ChapterContent(
            chapter_id="ch_0000", title="USART", level=1,
            page_start=0, page_end=1, content_page_end=1,
            text=long_text, tables=[{"markdown": "| CR1 | 0x00 |"}],
        )
        chunks = split_pdf_to_chunks(document, max_tokens=120, overlap_tokens=20)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(any("CR1" in chunk.content for chunk in chunks))
        self.assertTrue(all(estimate_tokens(chunk.content) <= 120 for chunk in chunks))
        self.assertEqual([c.metadata.chunk_index for c in chunks], list(range(len(chunks))))
        self.assertEqual(len({c.id for c in chunks}), len(chunks))


if __name__ == "__main__":
    unittest.main()
