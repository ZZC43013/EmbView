"""
测试层次化PDF解析
"""
import sys
import os
from pathlib import Path

ROOT_DIR = Path(__file__).parent
sys.path.insert(0, str(ROOT_DIR / 'backend'))
sys.path.insert(0, str(ROOT_DIR / 'backend' / 'extractors'))

from structured_pdf import parse_to_structured

test_pdf = None
for f in Path('data/samples').glob('*.pdf'):
    test_pdf = str(f)
    break

if not test_pdf:
    uploads = Path('backend/uploads')
    if uploads.exists():
        for f in uploads.glob('*.pdf'):
            test_pdf = str(f)
            break

if not test_pdf:
    print("未找到测试PDF")
    sys.exit(1)

print(f"测试PDF: {test_pdf}")
print("=" * 60)

def progress(step, p, msg):
    print(f"[{step}] {p*100:.0f}% - {msg}")

doc = parse_to_structured(test_pdf, progress_callback=progress)

print("=" * 60)
print(f"总页数: {doc.total_pages}")
print(f"总章节: {doc.total_chapters}")
print(f"总字符数: {doc.total_text_chars}")
print(f"总表格数: {doc.total_tables}")
print(f"解析耗时: {doc.parse_time:.2f}s")
print()

print("一级目录:")
for ch in doc.chapter_tree:
    reg_mark = " [REG]" if ch.has_registers else ""
    print(f"  {ch.title} (p.{ch.page_start+1}, {ch.char_count}字){reg_mark}")

print()
print("包含寄存器的章节:")
reg_chapters = [c for c in doc.get_flat_chapters() if c.has_registers]
for ch in reg_chapters[:15]:
    print(f"  L{ch.level} {ch.title} - {ch.register_hint}")
print(f"  ... 共 {len(reg_chapters)} 个")

print()
print("测试加载章节内容:")
first_reg = reg_chapters[0] if reg_chapters else doc.get_flat_chapters()[0]
content = doc.load_chapter_content(first_reg.chapter_id)
if content:
    print(f"  章节: {content.title}")
    print(f"  字符数: {content.char_count}")
    print(f"  表格数: {content.table_count}")
    print(f"  文本前200字: {content.text[:200]}...")

print()
print("测试子树文本获取:")
subtree_text = doc.get_subtree_text(doc.chapter_tree[0].chapter_id, max_chars=500)
print(f"  第一章子树文本(前500字): {len(subtree_text)}字")
print(f"  {subtree_text[:200]}...")

print("\n✅ 层次化PDF解析测试通过!")
