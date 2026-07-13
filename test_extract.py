import sys
from pathlib import Path

ROOT_DIR = Path(__file__).parent
sys.path.insert(0, str(ROOT_DIR / 'backend'))
sys.path.insert(0, str(ROOT_DIR / 'backend' / 'extractors'))

from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor

pdf_path = r'D:\桌面\嵌入式可视化工具\backend\uploads\e3e54762_cd00171190-stm32f101xx-stm32f102xx-stm32f103xx-stm32f105xx-and-stm32f107xx-advanced-arm-based-32-bit-mcus-stmicroelectronics.pdf'

print('正在解析...')
extractor = PdfToSvdJsonExtractor()
doc_result = extractor.extract_from_pdf(pdf_path)
print('外设数:', len(doc_result.peripherals))
for p in doc_result.peripherals[:10]:
    print(f'  {p.name}: {len(p.registers)} 寄存器, group={p.group_name}')
