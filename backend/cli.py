"""
寄存器可视化工具 - CLI 入口
用法：
  python cli.py extract <pdf_path> [--provider deepseek] [--api-key KEY] [--no-save]
  python cli.py list
  python cli.py view <chip_id>
"""
from __future__ import annotations

import sys
import json
import argparse
from pathlib import Path

_BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(_BASE_DIR))

from llm.client import get_llm_client
from app.storage import ChipStorage
from pipeline.pipeline import run_pipeline
from extractors.pdf_parser import parse_pdf


CHIPS_DIR = _BASE_DIR.parent / "chips"


def cmd_extract(args):
    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print(f"错误: PDF 文件不存在: {pdf_path}")
        return 1

    print(f"📄 PDF: {pdf_path.name}")
    print(f"🤖 LLM: {args.provider} / {args.model or 'default'}")
    print(f"💾 保存: {'是' if not args.no_save else '否'}")
    print()

    llm = get_llm_client(
        provider=args.provider,
        api_key=args.api_key or "",
        model=args.model or "",
    )

    storage = None if args.no_save else ChipStorage(str(CHIPS_DIR))

    def on_progress(p):
        bar_len = 30
        filled = int(p.progress * bar_len)
        bar = "█" * filled + "░" * (bar_len - filled)
        print(f"\r[{bar}] {p.progress*100:5.1f}% | {p.step:15s} | {p.message}", end="", flush=True)

    try:
        chip = run_pipeline(
            pdf_path=str(pdf_path),
            llm_client=llm,
            storage=storage,
            progress_callback=on_progress,
            save=not args.no_save,
        )
        print()
        print()
        print("=" * 60)
        print("✅ 提取完成!")
        print("=" * 60)
        print(f"芯片: {chip.chip.name}")
        print(f"厂商: {chip.chip.vendor or '未知'}")
        print(f"外设数量: {len(chip.peripherals)}")

        total_regs = sum(len(p.registers) for p in chip.peripherals.values())
        total_bfs = sum(
            len(r.bitfields) for p in chip.peripherals.values() for r in p.registers
        )
        print(f"寄存器数量: {total_regs}")
        print(f"位域数量: {total_bfs}")
        print(f"外设依赖关系: {len(chip.config_relations.peripheral_dependencies)}")
        print(f"寄存器联动: {len(chip.config_relations.register_interactions)}")
        print(f"配置序列: {len(chip.config_relations.config_sequences)}")
        print(f"置信度: {chip.metadata.confidence:.2f}")

        if chip.metadata.warnings:
            print(f"\n⚠️  警告 ({len(chip.metadata.warnings)}):")
            for w in chip.metadata.warnings[:10]:
                print(f"  - {w}")
            if len(chip.metadata.warnings) > 10:
                print(f"  ... 还有 {len(chip.metadata.warnings) - 10} 条")

        if not args.no_save:
            print(f"\n💾 配置文件已保存到: {CHIPS_DIR}")

        return 0

    except Exception as e:
        print()
        print(f"❌ 提取失败: {e}")
        import traceback
        traceback.print_exc()
        return 1


def cmd_list(args):
    storage = ChipStorage(str(CHIPS_DIR))
    chips = storage.list_chips()
    if not chips:
        print("暂无已提取的芯片配置")
        return 0

    print(f"已提取的芯片 ({len(chips)} 个):")
    print("-" * 80)
    for c in chips:
        print(f"  {c.get('name', '?'):25s} "
              f"| {c.get('vendor', '?'):20s} "
              f"| 外设: {c.get('peripheral_count', 0):3d} "
              f"| 置信度: {c.get('confidence', 0):.2f}")
    return 0


def cmd_parse_pdf(args):
    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print(f"错误: PDF 文件不存在: {pdf_path}")
        return 1

    print(f"正在解析: {pdf_path}")
    doc = parse_pdf(str(pdf_path))
    print(f"总页数: {doc.total_pages}")
    print(f"文本块数: {len(doc.text_blocks)}")
    print(f"表格数: {len(doc.tables)}")
    print(f"\n章节树（前50行）:")
    toc = doc.get_toc_text()
    lines = toc.split("\n")[:50]
    for line in lines:
        print(line)
    if len(lines) < len(toc.split("\n")):
        print(f"... 还有 {len(toc.split(chr(10))) - 50} 行")

    if args.output:
        from backend.llm.extractor import LLMExtractor
        # 仅保存解析结果为 JSON（不调用 LLM）
        out_path = Path(args.output)
        data = {
            "total_pages": doc.total_pages,
            "text_blocks": [
                {"text": b.text, "page": b.page, "font_size": b.font_size, "is_bold": b.is_bold}
                for b in doc.text_blocks
            ],
            "tables": [t.to_markdown() for t in doc.tables],
            "toc": doc.get_toc_text(),
        }
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"\n解析结果已保存到: {out_path}")

    return 0


def main():
    parser = argparse.ArgumentParser(description="寄存器可视化工具")
    subparsers = parser.add_subparsers(dest="command", help="命令")

    extract_p = subparsers.add_parser("extract", help="从 PDF 提取芯片配置")
    extract_p.add_argument("pdf", help="PDF 文件路径")
    extract_p.add_argument("--provider", default="deepseek", help="LLM 提供商: deepseek/openai")
    extract_p.add_argument("--api-key", default="", help="API Key")
    extract_p.add_argument("--model", default="", help="模型名称")
    extract_p.add_argument("--no-save", action="store_true", help="不保存到芯片库")

    list_p = subparsers.add_parser("list", help="列出已提取的芯片")

    parse_p = subparsers.add_parser("parse-pdf", help="仅解析 PDF，不调用 LLM（调试用）")
    parse_p.add_argument("pdf", help="PDF 文件路径")
    parse_p.add_argument("--output", "-o", default="", help="输出解析结果的 JSON 路径")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return 1

    if args.command == "extract":
        return cmd_extract(args)
    elif args.command == "list":
        return cmd_list(args)
    elif args.command == "parse-pdf":
        return cmd_parse_pdf(args)

    return 0


if __name__ == "__main__":
    sys.exit(main())
