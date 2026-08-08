"""
PDF 解析三层架构可视化测试

展示 EmbView 的 PDF 解析三层架构：
  第一层：物理解析层 (pdf_parser.py) - PyMuPDF 提取文本块/表格
  第二层：结构化章节层 (structured_pdf.py) - 识别章节树，归并正文和表格
  第三层：检索切分层 (pdf_chunk_splitter.py) - 按章节切分 chunk，保留元数据

使用方法：
    cd d:\桌面\嵌入式可视化工具
    venv\Scripts\python.exe testbench\extraction\test_pdf_three_layer.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))


PDF_PATH = r"d:\桌面\嵌入式可视化工具\data\chips\STM32F103xx\rm.pdf"

SEP = "=" * 70
SUB_SEP = "-" * 70


def print_header(title: str):
    print(f"\n{SEP}")
    print(f"  {title}")
    print(SEP)


def print_sub(title: str):
    print(f"\n{SUB_SEP}")
    print(f"  {title}")
    print(SUB_SEP)


# ═══════════════════════════════════════════════════════════════
# 第一层：物理解析层
# ═══════════════════════════════════════════════════════════════
def test_layer1_physical():
    print_header("第一层：物理解析层 (pdf_parser.py)")
    print("  工具：PyMuPDF (fitz)")
    print("  输出：TextBlock + Table，纯确定性解析，无 LLM")
    print()

    from extractors.pdf_parser import PDFParser

    t0 = time.time()
    parser = PDFParser(PDF_PATH)
    doc = parser.parse()
    t1 = time.time()

    # 基本信息
    print(f"  PDF 文件: {Path(PDF_PATH).name}")
    print(f"  总页数:   {doc.total_pages}")
    print(f"  文本页数: {doc.text_page_count} ({doc.text_page_count / doc.total_pages:.1%})")
    print(f"  纯图片页: {len(doc.image_only_pages)} 页")
    print(f"  解析状态: {doc.parse_status}")
    print(f"  解析耗时: {t1 - t0:.2f}s")
    print()

    # 文本块统计
    print_sub("1.1 文本块 (TextBlock) 统计")
    blocks = doc.text_blocks
    print(f"  文本块总数: {len(blocks):,}")

    # 字号分布
    from collections import Counter
    size_dist = Counter(b.font_size for b in blocks)
    top_sizes = size_dist.most_common(8)
    print(f"  字号分布 (Top 8):")
    for size, count in top_sizes:
        bar = "█" * min(40, count // max(1, top_sizes[0][1] // 40))
        print(f"    {size:>5.1f}pt  {count:>6,} 个  {bar}")

    # 加粗统计
    bold_count = sum(1 for b in blocks if b.is_bold)
    print(f"  加粗文本块: {bold_count:,} ({bold_count / len(blocks):.1%})")
    print()

    # 抽样展示：前 2 页的文本块
    print_sub("1.2 抽样：第 30 页的文本块（前 15 个）")
    page_blocks = doc.get_blocks_by_page(29)  # 0-indexed
    for i, b in enumerate(page_blocks[:15]):
        bold_mark = " [B]" if b.is_bold else "    "
        text_preview = b.text[:70] + "..." if len(b.text) > 70 else b.text
        print(f"  [{i:2d}] {b.font_size:>5.1f}pt{bold_mark}  ({b.bbox[0]:>6.1f}, {b.bbox[1]:>6.1f})  {text_preview}")

    if len(page_blocks) > 15:
        print(f"  ... 共 {len(page_blocks)} 个文本块")

    # 表格提取
    print_sub("1.3 表格 (Table) 提取")
    sample_page = 29
    tables = doc.get_tables_by_page(sample_page)
    print(f"  第 {sample_page + 1} 页表格数: {len(tables)}")

    if tables:
        t = tables[0]
        print(f"  第一个表格: {t.rows} 行 × {t.cols} 列")
        print(f"  位置: bbox=({t.bbox[0]:.1f}, {t.bbox[1]:.1f}, {t.bbox[2]:.1f}, {t.bbox[3]:.1f})")
        print()
        print("  Markdown 预览 (前 5 行):")
        md_lines = t.to_markdown().split("\n")
        for line in md_lines[:7]:
            print(f"    {line}")
        if len(md_lines) > 7:
            print(f"    ... (共 {len(md_lines)} 行)")

    print()
    print("  物理解析层完成：提取了原始文本块和表格，但还没有章节结构。")
    print()
    return doc


# ═══════════════════════════════════════════════════════════════
# 第二层：结构化章节层
# ═══════════════════════════════════════════════════════════════
def test_layer2_structured():
    print_header("第二层：结构化章节层 (structured_pdf.py)")
    print("  输入：第一层的 TextBlock + Table")
    print("  核心：识别章节树，归并正文和表格到各章节")
    print("  方法：PDF内置书签优先 + 字号/加粗/编号正则兜底")
    print()

    from extractors.structured_pdf import parse_to_structured

    t0 = time.time()
    struct_doc = parse_to_structured(PDF_PATH, force_reparse=False)
    t1 = time.time()

    print(f"  总章节数: {struct_doc.total_chapters}")
    print(f"  总字符数: {struct_doc.total_text_chars:,}")
    print(f"  总表格数: {struct_doc.total_tables}")
    print(f"  解析耗时: {t1 - t0:.2f}s (含缓存加载更快)")
    print()

    # 章节树预览（前 3 层）
    print_sub("2.1 章节树（前 3 层，展示前 15 个）")

    def print_tree(nodes, indent=0, max_level=3, count=[0]):
        for n in nodes:
            if count[0] >= 15:
                return
            if n.level > max_level:
                continue
            count[0] += 1
            prefix = "  " * indent + "├─ "
            page_info = f" (p.{n.page_start + 1}-{n.page_end + 1})"
            title_preview = n.title[:50] + "..." if len(n.title) > 50 else n.title
            print(f"    {prefix}L{n.level} {title_preview}{page_info}")
            print_tree(n.children, indent + 1, max_level, count)

    print_tree(struct_doc.chapter_tree)
    total_flat = len(struct_doc.get_flat_chapters())
    print(f"    ... 共 {total_flat} 个章节节点（含全部层级）")
    print()

    # 层级分布
    print_sub("2.2 章节层级分布")
    from collections import Counter
    level_dist = Counter(ch.level for ch in struct_doc.get_flat_chapters())
    for level in sorted(level_dist.keys()):
        count = level_dist[level]
        bar = "█" * min(50, count * 2)
        print(f"    L{level}: {count:>4} 个  {bar}")

    # 找一个 SPI 相关的章节做详细展示
    print_sub("2.3 抽样：SPI 章节详情")
    spi_chapter = struct_doc.find_chapter_by_title("Serial peripheral interface")
    if not spi_chapter:
        # 试试其他关键词
        for kw in ["SPI", "serial peripheral", "Serial peripheral"]:
            spi_chapter = struct_doc.find_chapter_by_title(kw)
            if spi_chapter:
                break

    if spi_chapter:
        print(f"  章节ID:   {spi_chapter.chapter_id}")
        print(f"  标题:     {spi_chapter.title}")
        print(f"  层级:     L{spi_chapter.level}")
        print(f"  页码:     第 {spi_chapter.page_start + 1} - {spi_chapter.page_end + 1} 页")
        print(f"  子章节数: {len(spi_chapter.children)}")
        print(f"  字符数:   {spi_chapter.char_count:,}")
        print(f"  表格数:   {spi_chapter.table_count}")
        print()

        # 加载正文内容
        content = struct_doc.load_chapter_content(spi_chapter.chapter_id)
        if content:
            text_preview = content.text[:400] + "\n..." if len(content.text) > 400 else content.text
            print("  正文预览 (前 400 字):")
            for line in text_preview.split("\n"):
                print(f"    {line}")

            if content.tables:
                print()
                print(f"  表格数: {len(content.tables)}")
                # 展示第一个表格的前几行
                tbl = content.tables[0]
                print(f"  表格 1 ({tbl.get('rows', 0)} 行 × {tbl.get('cols', 0)} 列):")
                md = tbl.get('markdown', '')
                md_lines = md.split('\n') if md else []
                for line in md_lines[:6]:
                    print(f"    {line}")
                if len(md_lines) > 6:
                    print(f"    ...")
    else:
        print("  未找到 SPI 章节，用第一章节代替:")
        first = struct_doc.get_flat_chapters()[0]
        content = struct_doc.load_chapter_content(first.chapter_id)
        if content:
            print(f"  标题: {first.title}")
            text_preview = content.text[:300]
            print(f"  正文: {text_preview}...")

    print()
    print("  结构化层完成：原始文本块已经组织成有层级的章节树。")
    print()
    return struct_doc


# ═══════════════════════════════════════════════════════════════
# 第三层：检索切分层
# ═══════════════════════════════════════════════════════════════
def test_layer3_chunking(struct_doc):
    print_header("第三层：检索切分层 (pdf_chunk_splitter.py)")
    print("  输入：第二层的 StructuredPdfDocument（章节树）")
    print("  规则：按章节边界切，绝不跨章节；Token 预算窗口 + 重叠")
    print("  默认：max_tokens=420, overlap_tokens=60")
    print()

    from rag.pdf_chunk_splitter import split_pdf_to_chunks, estimate_tokens

    t0 = time.time()
    chunks = split_pdf_to_chunks(struct_doc, pdf_name="rm.pdf")
    t1 = time.time()

    print(f"  总 chunk 数: {len(chunks):,}")
    print(f"  切分耗时:   {t1 - t0:.2f}s")
    print()

    # chunk 元数据统计
    print_sub("3.1 Chunk 元数据统计")

    from collections import Counter
    # 各层级章节的 chunk 数
    level_chunks = Counter()
    for c in chunks:
        lv = c.metadata.chapter_level or "L?"
        level_chunks[lv] += 1
    print(f"  各层级 chunk 分布:")
    for lv in sorted(level_chunks.keys()):
        print(f"    {lv}: {level_chunks[lv]:>5,} 个")

    # chunk 长度分布
    sizes = [len(c.content) for c in chunks]
    print(f"  字符数范围: {min(sizes):,} - {max(sizes):,}")
    print(f"  平均字符数: {sum(sizes) // len(sizes):,}")

    # Token 估算分布
    token_counts = [estimate_tokens(c.content) for c in chunks]
    avg_tokens = sum(token_counts) / len(token_counts)
    over_budget = sum(1 for t in token_counts if t > 500)
    print(f"  Token 估算: 平均 {avg_tokens:.0f}, 最大 {max(token_counts)}")
    print(f"  超预算(>500): {over_budget} 个 ({over_budget / len(chunks):.2%})")
    print()

    # 元数据字段展示
    print_sub("3.2 Chunk 元数据字段（以第一个 chunk 为例）")
    first = chunks[0]
    meta = first.metadata
    print(f"    chunk_id:       {first.id[:40]}...")
    print(f"    pdf_name:       {meta.pdf_name}")
    print(f"    chapter_id:     {meta.chapter_id}")
    print(f"    title:          {meta.title}")
    print(f"    chapter_level:  {meta.chapter_level}")
    print(f"    page_start:     第 {meta.page_start + 1} 页")
    print(f"    page_end:       第 {meta.page_end + 1} 页")
    print(f"    chunk_index:    {meta.chunk_index + 1} / {meta.chunk_count}")
    print()

    # 抽样：找 SPI 章节的 chunk（先找 SPI 章节，再拿它的 chunk）
    print_sub("3.3 抽样：SPI 章节的 chunk (前 3 个)")

    # 先找到 SPI 章节
    spi_chapter_id = None
    for ch in struct_doc.get_flat_chapters():
        if "Serial peripheral interface" in ch.title or ch.title.startswith("25 "):
            spi_chapter_id = ch.chapter_id
            break

    spi_chunks = []
    if spi_chapter_id:
        spi_chunks = [c for c in chunks if c.metadata.chapter_id == spi_chapter_id][:5]

    if not spi_chunks:
        # 兜底：随便找一个有实际内容的章节
        for c in chunks:
            if c.metadata.chapter_level in ("L3", "L4") and len(c.content) > 500:
                spi_chunks = [c]
                break

    for i, ch in enumerate(spi_chunks[:3]):
        m = ch.metadata
        print(f"  [{i + 1}] {m.title}")
        print(f"      章节: {m.chapter_level}, 页码: 第 {m.page_start + 1}-{m.page_end + 1} 页")
        print(f"      位置: chunk {m.chunk_index + 1}/{m.chunk_count}")
        print(f"      估算 Token: {estimate_tokens(ch.content)}")
        print(f"      内容预览:")
        lines = ch.content.split("\n")
        for line in lines[:8]:
            print(f"        {line[:90]}")
        if len(lines) > 8:
            print(f"        ... (共 {len(lines)} 行)")
        print()

    # 验证：绝不跨章节
    print_sub("3.4 验证：chunk 绝不跨章节")
    chapter_groups = {}
    for c in chunks:
        key = c.metadata.chapter_id
        chapter_groups.setdefault(key, []).append(c)

    cross_chapter = 0
    for cid, c_list in chapter_groups.items():
        # 同一个 chapter_id 的所有 chunk 应该在同一个章节内
        # 验证：所有 chunk 的 title 一致
        titles = set(c.metadata.title for c in c_list)
        if len(titles) > 1:
            cross_chapter += 1

    print(f"  涉及章节数: {len(chapter_groups)}")
    print(f"  跨章节 chunk: {cross_chapter} 个 (应为 0)")
    if cross_chapter == 0:
        print(f"  ✓ 验证通过：所有 chunk 都在单一章节内，不跨章节")
    else:
        print(f"  ✗ 验证失败：发现 {cross_chapter} 个跨章节 chunk")

    # 验证：重叠机制
    print_sub("3.5 验证：Token 重叠机制")
    # 找一个 chunk 数 >= 3 且内容较多的章节
    multi_chunks = [(cid, clist) for cid, clist in chapter_groups.items() if len(clist) >= 3 and len(clist[0].content) > 200]
    multi_chunks = sorted(multi_chunks, key=lambda x: -len(x[1]))
    if multi_chunks:
        cid, clist = multi_chunks[0]
        print(f"  示例章节: {clist[0].metadata.title}")
        print(f"  该章节 chunk 数: {len(clist)}")
        print(f"  第 1 个 chunk 字符数: {len(clist[0].content)}")
        print(f"  第 2 个 chunk 字符数: {len(clist[1].content)}")

        # 检查 chunk 0 和 chunk 1 是否有重叠
        c0_end = clist[0].content[-150:]
        c1_start = clist[1].content[:150]

        # 找最长公共后缀/前缀
        shared_chars = 0
        for i in range(10, min(150, len(c0_end), len(c1_start))):
            if c0_end[-i:] == c1_start[:i]:
                shared_chars = i
        print(f"  chunk0 末尾与 chunk1 开头共享字符数: {shared_chars}")
        if shared_chars > 20:
            print(f"  ✓ 验证通过：相邻 chunk 之间有重叠，避免边界信息丢失")
        else:
            print(f"  （重叠较少，可能该章节每块内容本身较短或边界恰好是段落边界）")

        # 再展示一个实际重叠内容
        if shared_chars > 20:
            print()
            print(f"  重叠内容预览:")
            overlap_text = c1_start[:shared_chars]
            lines = overlap_text.split("\n")
            for line in lines[:4]:
                print(f"    {line[:80]}")

    print()
    print("  检索切分层完成：章节内容已切成适合向量检索的 chunk，保留完整元数据。")
    print()

    # 导出切分结果到文件
    _export_chunks(chunks, struct_doc)

    return chunks


def _export_chunks(chunks, struct_doc):
    """把切分结果导出为可读文件"""
    import json
    from datetime import datetime

    results_dir = Path(__file__).resolve().parent.parent / "results" / "20260723"
    results_dir.mkdir(parents=True, exist_ok=True)

    # 1. 完整 JSON（机器可读，包含所有 chunk 的 content + metadata）
    json_path = results_dir / "pdf_chunks_full.json"
    full_data = {
        "export_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "pdf_name": "rm.pdf",
        "total_chunks": len(chunks),
        "total_chapters": struct_doc.total_chapters,
        "chunks": [
            {
                "id": c.id,
                "content": c.content,
                "metadata": c.metadata.to_dict(),
            }
            for c in chunks
        ],
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(full_data, f, ensure_ascii=False, indent=2)
    print(f"  ✓ 完整 JSON 已保存: {json_path}")
    print(f"    文件大小: {json_path.stat().st_size / 1024:.1f} KB")

    # 2. 可读文本摘要（人工查看，每章节前 2 个 chunk 的预览）
    txt_path = results_dir / "pdf_chunks_preview.txt"
    from rag.pdf_chunk_splitter import estimate_tokens
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("=" * 80 + "\n")
        f.write("  PDF 切分结果预览 - STM32F103xx 参考手册\n")
        f.write(f"  导出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"  总 chunk 数: {len(chunks):,}\n")
        f.write("=" * 80 + "\n\n")

        # 按章节分组
        chapter_groups = {}
        for c in chunks:
            key = c.metadata.chapter_id
            chapter_groups.setdefault(key, []).append(c)

        f.write(f"涉及章节数: {len(chapter_groups)}\n")
        f.write(f"平均每章节 chunk 数: {len(chunks) / len(chapter_groups):.1f}\n\n")

        # 按页码排序输出每章节的 chunk 概要
        sorted_chapters = sorted(chapter_groups.items(),
                                  key=lambda x: x[1][0].metadata.page_start)

        for cid, clist in sorted_chapters:
            m = clist[0].metadata
            f.write("-" * 80 + "\n")
            f.write(f"章节: {m.title}\n")
            f.write(f"  层级: {m.chapter_level}  页码: 第 {m.page_start + 1}-{m.page_end + 1} 页  ")
            f.write(f"chunk 数: {len(clist)}\n")
            f.write("-" * 80 + "\n")

            # 每章节展示前 2 个 chunk 的完整内容
            for i, c in enumerate(clist[:2]):
                f.write(f"\n  [chunk {c.metadata.chunk_index + 1}/{c.metadata.chunk_count}] ")
                f.write(f"Token 估算: {estimate_tokens(c.content)}\n")
                f.write("  " + "·" * 60 + "\n")
                # 内容缩进显示
                for line in c.content.split("\n"):
                    f.write(f"  {line}\n")
                f.write("  " + "·" * 60 + "\n")

            if len(clist) > 2:
                f.write(f"\n  ... 还有 {len(clist) - 2} 个 chunk 未展示\n")

            f.write("\n")

    print(f"  ✓ 可读预览已保存: {txt_path}")
    print(f"    文件大小: {txt_path.stat().st_size / 1024:.1f} KB")
    print()


# ═══════════════════════════════════════════════════════════════
# 三层总览
# ═══════════════════════════════════════════════════════════════
def print_summary(doc, struct_doc, chunks):
    print_header("三层架构总结")

    print()
    print("  ┌──────────────────────────────────────────────────────────┐")
    print("  │  第三层：检索切分层  (pdf_chunk_splitter.py)              │")
    print("  │  输入：结构化章节树                                        │")
    print(f"  │  输出：{len(chunks):>5,} 个 chunk，带完整元数据             │")
    print("  │  规则：按章节边界切 + Token 窗口 + 重叠                    │")
    print("  ├──────────────────────────────────────────────────────────┤")
    print("  │  第二层：结构化章节层 (structured_pdf.py)                 │")
    print("  │  输入：文本块 + 表格                                       │")
    print(f"  │  输出：{struct_doc.total_chapters:>5} 个章节的层级树         │")
    print("  │  方法：书签优先 + 字号/加粗/编号正则兜底                   │")
    print("  ├──────────────────────────────────────────────────────────┤")
    print("  │  第一层：物理解析层  (pdf_parser.py)                      │")
    print("  │  工具：PyMuPDF (fitz)                                     │")
    print(f"  │  输出：{len(doc.text_blocks):>6,} 个 TextBlock + 表格       │")
    print("  │  特点：纯确定性，无 LLM，快                                │")
    print("  └──────────────────────────────────────────────────────────┘")
    print()
    print("  设计原则：")
    print("    1. 规则优先：能确定性解决的绝不交给 LLM")
    print("    2. 分层解耦：每一层职责单一，可独立替换/优化")
    print("    3. 语义完整：按章节边界切分，不破坏语义单元")
    print("    4. 元数据丰富：每个 chunk 带页码/章节/层级，可追溯")
    print()


def main():
    print("\n" + "=" * 70)
    print("  EmbView PDF 解析三层架构演示")
    print("  测试文件：STM32F103xx 参考手册 (rm.pdf)")
    print("=" * 70)

    # 第一层
    doc = test_layer1_physical()

    # 第二层
    struct_doc = test_layer2_structured()

    # 第三层
    chunks = test_layer3_chunking(struct_doc)

    # 总结
    print_summary(doc, struct_doc, chunks)


if __name__ == "__main__":
    main()
