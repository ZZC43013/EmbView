"""
PDF 到 SVD JSON 格式的自动提取器（纯 LLM 驱动，无正则）

功能：
1. 从芯片数据手册PDF中提取外设信息
2. 解析寄存器和位域定义（LLM 语义理解，无脆弱正则）
3. 识别中英文描述
4. 提取封装与引脚定义（LLM 解析表格）
5. 生成符合 SVD JSON 格式的数据

使用方法：
    python pdf_to_svd_json.py --input "stm32f103.pdf" --output "stm32f103.svd.json"
"""

from __future__ import annotations

import argparse
import json
import copy
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

# V6.2: 统一外设分组映射，复用 svd_converter 的权威映射表
from svd_converter import get_group_from_name as _get_group_from_name_external

# 日志（懒导入，避免在作为库被导入时强依赖）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('pdf', 'extractor')
        except Exception:
            import logging
            _log = logging.getLogger('embview.pdf.extractor')
    return _log

try:
    from .svd_json_schema import (
        SvdJsonDocument, Device, Peripheral, Register, Field,
        EnumeratedValue, Description, AddressBlock, Interrupt,
        Package, Pin, PinAlternateFunction
    )
except ImportError:
    from svd_json_schema import (
        SvdJsonDocument, Device, Peripheral, Register, Field,
        EnumeratedValue, Description, AddressBlock, Interrupt,
        Package, Pin, PinAlternateFunction
    )


class PdfToSvdJsonExtractor:
    """从PDF提取并生成SVD JSON（纯 LLM 驱动，无正则）"""

    # ───────────────────────── 静态映射表 ─────────────────────────

    periph_base_addr_map = {
        'STM32F1': {
            'CRC': 0x40023000, 'PWR': 0x40007000, 'BKP': 0x40006C00,
            'RCC': 0x40021000,
            'GPIOA': 0x40010800, 'GPIOB': 0x40010C00,
            'GPIOC': 0x40011000, 'GPIOD': 0x40011400, 'GPIOE': 0x40011800,
            'AFIO': 0x40010000, 'EXTI': 0x40010400,
            'DMA1': 0x40020000, 'DMA2': 0x40020400,
            'NVIC': 0xE000E100, 'SCB': 0xE000ED00, 'STK': 0xE000E010,
            'FLASH': 0x40022000,
            'USART1': 0x40013800, 'USART2': 0x40004400, 'USART3': 0x40004800,
            'UART4': 0x40004C00, 'UART5': 0x40005000,
            'SPI1': 0x40013000, 'SPI2': 0x40003800, 'SPI3': 0x40003C00,
            'I2C1': 0x40005400, 'I2C2': 0x40005800,
            'TIM1': 0x40012C00, 'TIM2': 0x40000000, 'TIM3': 0x40000400,
            'TIM4': 0x40000800, 'TIM5': 0x40000C00, 'TIM6': 0x40001000,
            'TIM7': 0x40001400, 'TIM8': 0x40013400,
            'ADC1': 0x40012400, 'ADC2': 0x40012800, 'ADC3': 0x40013C00,
            'DAC': 0x40007400, 'CAN1': 0x40006400,
            'RTC': 0x40002800, 'IWDG': 0x40003000, 'WWDG': 0x40002C00,
            'FSMC': 0xA0000000, 'SDIO': 0x40018000, 'USB': 0x40005C00,
            'ETH': 0x40028000, 'DBGMCU': 0xE0042000,
        }
    }

    access_map = {
        'RW': 'read-write', 'ro': 'read-only', 'RO': 'read-only',
        'WO': 'write-only', 'wo': 'write-only', 'w': 'write-only', 'r': 'read-only',
        'read-write': 'read-write', 'read-only': 'read-only',
        'write-only': 'write-only', 'mixed': 'read-write'
    }

    def __init__(self, llm=None):
        """
        Args:
            llm: ReliableLLM 实例，用于语义提取。无 LLM 时提取结果为空。
        """
        self.llm = llm

    # ───────────────────────── 纯字符串工具方法 ─────────────────────────

    def _detect_family(self, text: str) -> str:
        for family in self.periph_base_addr_map:
            if family.lower() in text.lower():
                return family
        return 'STM32F1'

    def _get_group_name(self, periph_name: str) -> str:
        # V6.2: 复用 svd_converter 的权威映射表
        return _get_group_from_name_external(periph_name)

    def _parse_hex_value(self, text: str) -> Optional[int]:
        text = text.strip().upper().replace(' ', '')
        if text.startswith('0X'):
            text = text[2:]
        elif text.startswith('X'):
            text = text[1:]
        elif text.startswith('$'):
            text = text[1:]
        elif text.startswith('H'):
            text = text[1:]
        try:
            return int(text, 16)
        except ValueError:
            return None

    def _split_zh_en(self, text: str) -> Description:
        """分离中英文文本"""
        en_parts = []
        zh_parts = []
        buffer = []
        for char in text:
            if '\u4e00' <= char <= '\u9fff':
                if buffer:
                    en_parts.append(''.join(buffer))
                    buffer = []
                zh_parts.append(char)
            else:
                buffer.append(char)
        if buffer:
            en_parts.append(''.join(buffer))
        return Description(
            en=' '.join(en_parts).strip(),
            zh=''.join(zh_parts).strip()
        )

    def _find_periph_chapter(self, doc, periph_name: str):
        """查找外设对应的章节（纯字符串匹配）"""
        periph_upper = periph_name.upper()

        periph_base = periph_upper
        for suffix in ['A', 'B', 'C', 'D', 'E', '1', '2', '3', '4', '5', '6', '7', '8']:
            if periph_base.endswith(suffix):
                periph_base = periph_base[:-1]
            else:
                break

        best_chapter = None
        best_score = 0

        for chapter in doc.get_flat_chapters():
            title_upper = chapter.title.upper()
            score = 0

            if periph_upper in title_upper:
                score = 100
            elif periph_base + 'S' in title_upper or periph_base + 'S AND' in title_upper:
                score = 80
            elif periph_base in title_upper:
                score = 60

            if 'REGISTER' in title_upper and score > 0:
                score += 20

            if score > best_score:
                best_score = score
                best_chapter = chapter

        return best_chapter

    def _get_periph_base_name(self, periph_name: str) -> str:
        """获取外设的基础名称（去掉数字和字母后缀）"""
        name = periph_name.upper()
        while name and name[-1] in '0123456789ABCDE':
            name = name[:-1]
        return name

    def _collect_chapter_text(self, doc, chapter, max_chars: int = 12000) -> str:
        """收集章节所有页面文本，截断到合理长度"""
        parts = []
        total = 0
        for page_num in range(chapter.page_start, min(chapter.page_end + 1, doc.total_pages)):
            page_text = doc.get_page_text(page_num)
            if page_text:
                parts.append(page_text)
                total += len(page_text)
                if total >= max_chars:
                    break
        text = '\n'.join(parts)
        return text[:max_chars] if len(text) > max_chars else text

    # ───────────────────────── LLM 寄存器提取 ─────────────────────────

    _REGISTER_EXTRACTION_PROMPT = """你是芯片手册寄存器提取专家。从给定的章节文本中提取所有寄存器定义。

要求：
1. 识别每个寄存器的：名称、描述、地址偏移（十六进制）、复位值（十六进制，若有）、访问权限
2. 识别每个寄存器的位域（field）：名称、位偏移、位宽、访问权限、描述
3. 寄存器名通常是全大写字母+数字+下划线，如 CRL、CRH、IDR、ODR、BSRR、BRR、LCKR
4. 地址偏移格式如 0x00、0x04、0x0C
5. 复位值格式如 0x44444444、0x00000000
6. 访问权限：read-write / read-only / write-only
7. 位域位偏移和位宽为整数
8. 如果文本中没有寄存器信息，返回空数组

严格返回 JSON 格式：
{
  "registers": [
    {
      "name": "CRL",
      "description": "端口配置寄存器低",
      "address_offset": "0x00",
      "reset_value": "0x44444444",
      "access": "read-write",
      "fields": [
        {
          "name": "CNF0",
          "bit_offset": 0,
          "bit_width": 2,
          "access": "read-write",
          "description": "端口x配置位0"
        },
        {
          "name": "MODE0",
          "bit_offset": 2,
          "bit_width": 2,
          "access": "read-write",
          "description": "端口x模式位0"
        }
      ]
    }
  ]
}"""

    def _extract_registers_llm(self, doc, chapter) -> List[Register]:
        """用 LLM 从章节文本提取寄存器（无正则）"""
        if self.llm is None:
            return []

        chapter_text = self._collect_chapter_text(doc, chapter)
        if len(chapter_text.strip()) < 50:
            return []

        try:
            result = self.llm.chat_json(
                system_prompt=self._REGISTER_EXTRACTION_PROMPT,
                user_prompt=f"章节标题: {chapter.title}\n\n章节文本:\n{chapter_text}",
            )
        except Exception:
            return []

        registers = []
        seen_names = set()

        for reg_data in result.get("registers", []):
            reg_name = reg_data.get("name", "").strip()
            if not reg_name or reg_name in seen_names:
                continue
            seen_names.add(reg_name)

            # 解析地址偏移
            offset_str = str(reg_data.get("address_offset", "0x00"))
            offset = self._parse_hex_value(offset_str) or 0

            # 解析复位值
            reset_str = reg_data.get("reset_value")
            reset_value = None
            if reset_str:
                reset_value = self._parse_hex_value(str(reset_str))

            # 访问权限
            access = reg_data.get("access", "read-write")
            if access not in ('read-write', 'read-only', 'write-only'):
                access = 'read-write'

            # 描述
            desc_text = reg_data.get("description", "")

            # 位域
            fields = self._parse_fields_llm(reg_data.get("fields", []))

            registers.append(Register(
                name=reg_name,
                description=self._split_zh_en(desc_text),
                address_offset=offset,
                size=32,
                access=access,
                reset_value=reset_value,
                fields=fields,
            ))

        return registers

    def _parse_fields_llm(self, fields_data: List[Dict]) -> List[Field]:
        """解析 LLM 返回的位域列表"""
        fields = []
        for fd in fields_data:
            name = fd.get("name", "").strip()
            if not name:
                continue
            bit_offset = int(fd.get("bit_offset", 0))
            bit_width = int(fd.get("bit_width", 1))
            if bit_width < 1:
                bit_width = 1
            access = fd.get("access", "read-write")
            if access not in ('read-write', 'read-only', 'write-only'):
                access = 'read-write'
            desc_text = fd.get("description", "")

            fields.append(Field(
                name=name,
                description=self._split_zh_en(desc_text),
                bit_offset=bit_offset,
                bit_width=bit_width,
                access=access,
            ))
        return fields

    # ───────────────────────── LLM 引脚/封装提取 ─────────────────────────

    _PIN_EXTRACTION_PROMPT = """你是芯片引脚定义提取专家。从给定的表格内容中提取引脚定义。

要求：
1. 识别每个引脚的：引脚号、引脚名、引脚类型、端口、位号、描述、复用功能
2. 引脚类型分类：gpio / power / ground / reset / boot / debug / clock / analog
3. GPIO 引脚格式如 PA0、PB12、PC15，端口为 GPIOA/GPIOB 等，位号为 0-15
4. 电源引脚如 VDD、VDDA、VBAT；地引脚如 VSS、VSSA
5. 复位引脚如 NRST；启动引脚如 BOOT0
6. 调试引脚如 SWDIO、SWCLK；时钟引脚如 OSC_IN、OSC_OUT
7. 复用功能列出引脚的所有 alternate function 名称
8. 如果内容中没有引脚定义表，返回空数组

严格返回 JSON 格式：
{
  "packages": [
    {
      "name": "LQFP48",
      "package_type": "lqfp",
      "pin_count": 48,
      "pins": [
        {
          "number": 1,
          "name": "VBAT",
          "pin_type": "power",
          "port": "",
          "bit_position": -1,
          "analog_channel": "",
          "description": "电池供电",
          "alternate_functions": ["RTC"]
        },
        {
          "number": 10,
          "name": "PA0",
          "pin_type": "gpio",
          "port": "GPIOA",
          "bit_position": 0,
          "analog_channel": "ADC_IN0",
          "description": "通用IO",
          "alternate_functions": ["USART2_CTS", "TIM2_CH1", "ADC_IN0"]
        }
      ]
    }
  ]
}"""

    def _extract_packages_llm(self, doc, report=None) -> List[Package]:
        """用 LLM 从表格内容提取封装与引脚定义（无正则）"""
        if self.llm is None:
            return []

        # 收集候选表格内容
        table_texts = self._collect_pin_table_texts(doc)
        if not table_texts:
            if report:
                report("pin_extract", 0.97, "PDF 无表格，跳过引脚提取")
            return []

        packages = []
        for idx, table_text in enumerate(table_texts):
            if report:
                report("pin_extract", 0.96 + 0.01 * idx, f"LLM 解析第 {idx+1} 张候选表...")

            try:
                result = self.llm.chat_json(
                    system_prompt=self._PIN_EXTRACTION_PROMPT,
                    user_prompt=f"表格内容:\n{table_text}",
                )
            except Exception:
                continue

            for pkg_data in result.get("packages", []):
                pins = self._parse_pins_llm(pkg_data.get("pins", []))
                if len(pins) < 10:
                    continue

                # 去重：相同引脚数的封装只保留第一个
                if any(p.pin_count == len(pins) for p in packages):
                    continue

                pkg_name = pkg_data.get("name", f"Package{len(packages)+1}")
                pkg_type = pkg_data.get("package_type", "")

                package = Package(
                    name=pkg_name,
                    package_type=pkg_type,
                    pin_count=len(pins),
                    description=self._split_zh_en(f"{pkg_name} 封装引脚定义"),
                    pins=pins,
                )
                packages.append(package)

                if report:
                    report("pin_extract", 0.97, f"提取封装 {pkg_name}: {len(pins)} 引脚")

        if report:
            report("pin_extract", 0.99, f"引脚提取完成，共{len(packages)}个封装")
        return packages

    def _parse_pins_llm(self, pins_data: List[Dict]) -> List[Pin]:
        """解析 LLM 返回的引脚列表"""
        pins = []
        for pd in pins_data:
            name = pd.get("name", "").strip()
            if not name:
                continue

            pin_type = pd.get("pin_type", "gpio")
            if pin_type not in ('gpio', 'power', 'ground', 'reset', 'boot', 'debug', 'clock', 'analog'):
                pin_type = 'gpio'

            alt_funcs = []
            for af in pd.get("alternate_functions", []):
                af_str = str(af).strip()
                if af_str and af_str != name:
                    alt_funcs.append(PinAlternateFunction(
                        name=af_str,
                        peripheral=self._guess_peripheral_from_name(af_str),
                        description=self._split_zh_en(af_str),
                    ))

            pins.append(Pin(
                number=int(pd.get("number", 0) or 0),
                name=name,
                pin_type=pin_type,
                port=pd.get("port", ""),
                bit_position=int(pd.get("bit_position", -1) or -1),
                analog_channel=pd.get("analog_channel", ""),
                description=self._split_zh_en(pd.get("description", "")),
                alternate_functions=alt_funcs,
            ))
        return pins

    def _guess_peripheral_from_name(self, name: str) -> str:
        """从复用功能名猜测关联外设（纯字符串匹配）"""
        upper = name.upper()
        # 按前缀匹配常见外设
        prefixes = [
            'GPIO', 'USART', 'UART', 'SPI', 'I2C', 'TIM', 'ADC', 'DAC',
            'CAN', 'DMA', 'RCC', 'CRC', 'PWR', 'BKP', 'AFIO', 'EXTI',
            'FLASH', 'NVIC', 'SCB', 'STK', 'RTC', 'IWDG', 'WWDG',
            'FSMC', 'SDIO', 'USB', 'ETH', 'DBGMCU',
        ]
        for prefix in prefixes:
            if upper.startswith(prefix):
                # 提取外设名（前缀+数字）
                rest = upper[len(prefix):]
                num_part = ''
                for ch in rest:
                    if ch.isdigit():
                        num_part += ch
                    else:
                        break
                return prefix + num_part
        return ''

    def _collect_pin_table_texts(self, doc) -> List[str]:
        """收集可能是引脚定义表的表格内容，返回文本列表"""
        table_texts = []

        # 1. 已加载的表格
        all_tables = list(getattr(doc, 'tables', []) or [])

        # 2. 懒加载候选页表格
        candidate_pages = self._find_pin_table_pages(doc)
        if candidate_pages:
            get_tables_by_page = getattr(doc, 'get_tables_by_page', None)
            if get_tables_by_page:
                for pg in candidate_pages:
                    try:
                        for tbl in get_tables_by_page(pg):
                            if tbl not in all_tables:
                                all_tables.append(tbl)
                    except Exception:
                        continue

        # 将每张表格转为文本
        for tbl in all_tables:
            if tbl.rows < 2:
                continue
            # 表头含 "pin" 关键字才纳入
            header = tbl.get_row(0) if tbl.rows > 0 else []
            header_text = ' '.join(h.lower() for h in header)
            if 'pin' not in header_text:
                continue

            lines = []
            for row_idx in range(tbl.rows):
                row = tbl.get_row(row_idx)
                lines.append(' | '.join(str(c) for c in row))
            table_texts.append('\n'.join(lines))

        return table_texts

    def _find_pin_table_pages(self, doc) -> List[int]:
        """在文本块中搜索 pinout 关键字，返回候选页码（纯字符串匹配）"""
        keywords = [
            'pin definitions', 'pin description', 'pinout', 'pin assignment',
            'pin function', '引脚定义', '引脚描述', '引脚分配', '引脚功能',
        ]
        candidate_pages = set()
        text_blocks = getattr(doc, 'text_blocks', []) or []
        for blk in text_blocks:
            text_lower = blk.text.lower()
            for kw in keywords:
                if kw in text_lower:
                    candidate_pages.add(blk.page)
                    candidate_pages.add(blk.page - 1)
                    candidate_pages.add(blk.page + 1)
                    break
        total = getattr(doc, 'total_pages', 0) or 0
        return sorted(p for p in candidate_pages if 0 <= p < total)

    # ───────────────────────── 主提取流程 ─────────────────────────

    def extract_from_pdf(self, pdf_path: str) -> SvdJsonDocument:
        """从PDF提取数据并生成SVD JSON（旧接口，保持兼容）"""
        return self.extract_from_pdf_with_progress(pdf_path, None)

    def extract_from_pdf_with_progress(self, pdf_path: str, progress_callback=None) -> SvdJsonDocument:
        """从PDF提取数据并生成SVD JSON（带进度回调，旧接口）"""
        def report(step, progress, msg):
            if progress_callback:
                progress_callback(step, progress, msg)
        try:
            try:
                from .pdf_parser import PDFParser
            except ImportError:
                from pdf_parser import PDFParser
            parser = PDFParser(pdf_path)
            doc = parser.parse()
        except Exception as e:
            _get_log().error("PDF解析失败，使用模拟数据: %s", e, exc_info=True)
            return self._generate_sample_doc()

        return self.extract_from_parsed(doc, progress_callback)

    def extract_from_parsed(self, parsed_doc, progress_callback=None) -> SvdJsonDocument:
        """新接口：接受已解析的 ParsedDocument，纯 LLM 提取，无正则"""
        log = _get_log()
        def report(step, progress, msg):
            if progress_callback:
                progress_callback(step, progress, msg)
            log.info("[%s] %.0f%% %s", step, progress * 100, msg)

        doc = parsed_doc
        family = self._detect_family(doc.title)
        base_addr_map = self.periph_base_addr_map.get(family, {})

        device = Device(
            name=doc.title,
            vendor="STMicroelectronics",
            family=family,
            series=doc.title.split()[0] if doc.title else family,
            core="ARM Cortex-M3",
            core_revision="r2p0",
            address_unit_bits=8,
            width=32,
            description=self._split_zh_en(doc.title)
        )

        peripherals = []
        extracted_bases = {}

        total_periphs = len(base_addr_map)
        idx = 0

        for periph_name, base_addr in base_addr_map.items():
            idx += 1
            chapter = self._find_periph_chapter(doc, periph_name)
            if not chapter:
                continue

            base_name = self._get_periph_base_name(periph_name)

            if base_name in extracted_bases:
                registers = copy.deepcopy(extracted_bases[base_name])
            else:
                registers = self._extract_registers_llm(doc, chapter)
                if registers:
                    extracted_bases[base_name] = registers

            if registers:
                max_offset = max(r.address_offset for r in registers)
                address_block = AddressBlock(offset=0, size=max_offset + 4, usage="registers")
                group_name = self._get_group_name(periph_name)

                peripheral = Peripheral(
                    name=periph_name,
                    version="1.0",
                    description=self._split_zh_en(chapter.title),
                    group_name=group_name,
                    base_address=base_addr,
                    address_block=address_block,
                    registers=registers
                )
                peripherals.append(peripheral)

                prog = 0.4 + 0.55 * (idx / max(1, total_periphs))
                report("llm_extract", prog, f"提取外设 {len(peripherals)}: {periph_name} ({len(registers)}个寄存器)")

        peripherals.sort(key=lambda p: p.base_address)
        report("llm_extract", 0.95, f"提取完成，共{len(peripherals)}个外设")

        # 提取引脚/封装定义
        packages = self._extract_packages_llm(doc, report)

        return SvdJsonDocument(device=device, peripherals=peripherals, packages=packages)

    def _generate_sample_doc(self) -> SvdJsonDocument:
        """生成示例文档（当 PDF 解析失败时使用）"""
        device = Device(
            name="STM32F103C8T6",
            vendor="STMicroelectronics",
            family="STM32F1",
            series="STM32F103",
            core="ARM Cortex-M3",
            width=32,
            description=Description(en="STM32F103C8T6", zh="STM32F103C8T6 微控制器")
        )

        gpio_a = Peripheral(
            name="GPIOA",
            version="1.0",
            description=Description(en="General-purpose I/O port A", zh="通用I/O端口A"),
            group_name="GPIO",
            base_address=0x40010800,
            address_block=AddressBlock(offset=0, size=0x28, usage="registers"),
            registers=[
                Register(
                    name="CRL",
                    description=Description(en="Port configuration register low", zh="端口配置寄存器低"),
                    address_offset=0x00, size=32, access="read-write",
                    reset_value=0x44444444,
                    fields=[
                        Field(name="CNF0", description=Description(en="Port x config bits 0", zh="端口x配置位0"),
                              bit_offset=0, bit_width=2, access="read-write"),
                        Field(name="MODE0", description=Description(en="Port x mode bits 0", zh="端口x模式位0"),
                              bit_offset=2, bit_width=2, access="read-write"),
                    ]
                ),
                Register(
                    name="CRH",
                    description=Description(en="Port configuration register high", zh="端口配置寄存器高"),
                    address_offset=0x04, size=32, access="read-write",
                    reset_value=0x44444444,
                ),
                Register(
                    name="IDR",
                    description=Description(en="Port input data register", zh="端口输入数据寄存器"),
                    address_offset=0x08, size=32, access="read-only",
                ),
                Register(
                    name="ODR",
                    description=Description(en="Port output data register", zh="端口输出数据寄存器"),
                    address_offset=0x0C, size=32, access="read-write",
                ),
            ]
        )

        return SvdJsonDocument(device=device, peripherals=[gpio_a])


def main():
    parser = argparse.ArgumentParser(description="PDF 转 SVD JSON 提取器（纯 LLM 驱动）")
    parser.add_argument("--input", "-i", required=True, help="输入 PDF 文件路径")
    parser.add_argument("--output", "-o", required=True, help="输出 JSON 文件路径")
    parser.add_argument("--api-key", default="", help="LLM API Key")
    parser.add_argument("--base-url", default="", help="LLM API Base URL")
    parser.add_argument("--model", default="", help="LLM 模型名")
    args = parser.parse_args()

    # 初始化 LLM
    llm = None
    if args.api_key and args.base_url and args.model:
        try:
            from reliable_llm import ReliableLLM
            llm = ReliableLLM(
                api_key=args.api_key,
                base_url=args.base_url,
                model=args.model,
                temperature=0.1,
            )
        except ImportError:
            pass

    extractor = PdfToSvdJsonExtractor(llm=llm)
    doc = extractor.extract_from_pdf_with_progress(args.input)

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(doc.to_dict(), f, ensure_ascii=False, indent=2)

    print(f"提取完成: {output_path}")
    print(f"  外设数: {len(doc.peripherals)}")
    print(f"  寄存器数: {sum(len(p.registers) for p in doc.peripherals)}")
    print(f"  封装数: {len(doc.packages)}")


if __name__ == "__main__":
    main()
