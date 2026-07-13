"""
提取流水线 - 编排整个 PDF → 芯片配置文件 的流程
负责调用 PDF 解析器、LLM 提取器，管理进度和状态
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional, List
from pathlib import Path

from extractors.pdf_parser import parse_pdf, ParsedDocument
from llm.client import LLMClient
from llm.extractor import LLMExtractor
from app.models.chip_model import ChipDescription
from app.storage import ChipStorage


@dataclass
class PipelineProgress:
    step: str = "idle"
    progress: float = 0.0
    message: str = ""
    detail: str = ""


ProgressCallback = Callable[[PipelineProgress], None]


class ExtractionPipeline:
    def __init__(
        self,
        llm_client: LLMClient,
        storage: Optional[ChipStorage] = None,
        progress_callback: Optional[ProgressCallback] = None,
    ):
        self.llm_client = llm_client
        self.storage = storage
        self.progress_callback = progress_callback or (lambda p: None)
        self.warnings: List[str] = []

    def _report(self, step: str, progress: float, message: str, detail: str = ""):
        p = PipelineProgress(
            step=step,
            progress=progress,
            message=message,
            detail=detail,
        )
        self.progress_callback(p)

    def run(self, pdf_path: str, save: bool = True) -> ChipDescription:
        self.warnings = []
        pdf_path = str(Path(pdf_path).resolve())

        self._report("pdf_parse", 0.05, "正在解析 PDF...", Path(pdf_path).name)
        doc = self._parse_pdf(pdf_path)

        self._report("pdf_parse", 0.15, f"PDF 解析完成，共 {doc.total_pages} 页",
                     f"{len(doc.text_blocks)} 文本块, {len(doc.tables)} 表格, {len(doc.chapter_tree)} 顶级章节")

        self._report("llm_extract", 0.20, "正在提取芯片基本信息...")
        chip = self._extract_chip(doc)

        if save and self.storage:
            chip_id = self.storage.save(chip)
            self._report("done", 1.0, f"提取完成，已保存为 {chip_id}",
                         f"外设: {len(chip.peripherals)} 个, "
                         f"寄存器: {sum(len(p.registers) for p in chip.peripherals.values())} 个, "
                         f"置信度: {chip.metadata.confidence:.2f}")
        else:
            self._report("done", 1.0, "提取完成",
                         f"外设: {len(chip.peripherals)} 个, "
                         f"寄存器: {sum(len(p.registers) for p in chip.peripherals.values())} 个")

        return chip

    def _parse_pdf(self, pdf_path: str) -> ParsedDocument:
        doc = parse_pdf(pdf_path)
        return doc

    def _extract_chip(self, doc: ParsedDocument) -> ChipDescription:
        extractor = LLMExtractor(self.llm_client)
        chip = extractor.extract_chip(doc)
        self.warnings.extend(extractor.warnings)
        return chip


def run_pipeline(
    pdf_path: str,
    llm_client: LLMClient,
    storage: Optional[ChipStorage] = None,
    progress_callback: Optional[ProgressCallback] = None,
    save: bool = True,
) -> ChipDescription:
    pipeline = ExtractionPipeline(
        llm_client=llm_client,
        storage=storage,
        progress_callback=progress_callback,
    )
    return pipeline.run(pdf_path, save=save)
