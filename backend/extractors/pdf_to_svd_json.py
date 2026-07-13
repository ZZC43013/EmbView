"""
PDF 到 SVD JSON 格式的自动提取器

功能：
1. 从芯片数据手册PDF中提取外设信息
2. 解析寄存器和位域定义（基于STM32参考手册文本模式）
3. 识别中英文描述
4. 生成符合 SVD JSON 格式的数据

使用方法：
    python pdf_to_svd_json.py --input "stm32f103.pdf" --output "stm32f103.svd.json"
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

from svd_json_schema import (
    SvdJsonDocument, Device, Peripheral, Register, Field,
    EnumeratedValue, Description, AddressBlock, Interrupt
)


class PdfToSvdJsonExtractor:
    """从PDF提取并生成SVD JSON"""

    def __init__(self):
        self.periph_base_addr_map = {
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

        self.group_name_map = {
            'GPIO': 'GPIO', 'AFIO': 'GPIO', 'EXTI': 'GPIO',
            'RCC': 'System', 'CRC': 'System', 'PWR': 'System', 'BKP': 'System',
            'NVIC': 'System', 'SCB': 'System', 'STK': 'System', 'FLASH': 'System',
            'USART': 'Connectivity', 'UART': 'Connectivity', 'SPI': 'Connectivity',
            'I2C': 'Connectivity', 'CAN': 'Connectivity', 'ETH': 'Connectivity',
            'USB': 'Connectivity', 'SDIO': 'Connectivity',
            'TIM': 'Timer',
            'ADC': 'Analog', 'DAC': 'Analog',
            'IWDG': 'Watchdog', 'WWDG': 'Watchdog',
            'DMA': 'System',
            'FSMC': 'Memory', 'RTC': 'System',
            'DBGMCU': 'Debug',
        }

        self.access_map = {
            'RW': 'read-write', 'ro': 'read-only', 'RO': 'read-only',
            'WO': 'write-only', 'wo': 'write-only', 'w': 'write-only', 'r': 'read-only',
            'read-write': 'read-write', 'read-only': 'read-only',
            'write-only': 'write-only', 'mixed': 'read-write'
        }

        self.periph_name_patterns = [
            re.compile(r'(GPIO[ABCDE])', re.IGNORECASE),
            re.compile(r'(USART\d+)', re.IGNORECASE),
            re.compile(r'(UART\d+)', re.IGNORECASE),
            re.compile(r'(SPI\d+)', re.IGNORECASE),
            re.compile(r'(I2C\d+)', re.IGNORECASE),
            re.compile(r'(TIM\d+)', re.IGNORECASE),
            re.compile(r'(ADC\d+)', re.IGNORECASE),
            re.compile(r'(CAN\d+)', re.IGNORECASE),
            re.compile(r'(DMA\d+)', re.IGNORECASE),
            re.compile(r'(RCC|CRC|PWR|BKP|AFIO|EXTI|FLASH|NVIC|SCB|STK|DAC|RTC|IWDG|WWDG|FSMC|SDIO|USB|ETH|DBGMCU)', re.IGNORECASE),
        ]

    def _detect_family(self, text: str) -> str:
        for family in self.periph_base_addr_map:
            if family.lower() in text.lower():
                return family
        return 'STM32F1'

    def _extract_periph_name(self, text: str) -> Optional[str]:
        for pattern in self.periph_name_patterns:
            match = pattern.search(text)
            if match:
                return match.group(1).upper()
        return None

    def _get_group_name(self, periph_name: str) -> str:
        for prefix, group in self.group_name_map.items():
            if periph_name.upper().startswith(prefix.upper()):
                return group
        return "Other"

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

    def _parse_decimal_value(self, text: str) -> Optional[int]:
        try:
            return int(text.strip())
        except ValueError:
            return None

    def _parse_bit_range(self, text: str) -> Tuple[int, int]:
        text = text.strip().upper()
        match = re.search(r'(\d+)\s*[~:：-]\s*(\d+)', text)
        if match:
            high = max(int(match.group(1)), int(match.group(2)))
            low = min(int(match.group(1)), int(match.group(2)))
            return high, low
        match = re.search(r'BIT\s*(\d+)', text)
        if match:
            return int(match.group(1)), int(match.group(1))
        match = re.search(r'^\s*(\d+)\s*$', text)
        if match:
            return int(match.group(1)), int(match.group(1))
        return 0, 0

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

    def _is_single_bit_number(self, line: str) -> bool:
        """判断是否是单个位号行，如 '31' 或 '16'"""
        line = line.strip()
        if not line or not line.isdigit():
            return False
        n = int(line)
        return 0 <= n <= 31

    def _find_bit_number_start(self, lines: List[str], start_idx: int) -> Optional[int]:
        """查找位号序列的起始位置（从31或高位开始递减）"""
        i = start_idx
        while i < len(lines):
            if self._is_single_bit_number(lines[i]):
                num = int(lines[i].strip())
                count = 1
                j = i + 1
                while j < len(lines) and j < i + 20 and self._is_single_bit_number(lines[j]):
                    next_num = int(lines[j].strip())
                    if next_num == num - count:
                        count += 1
                        j += 1
                    else:
                        break
                if count >= 4:
                    return i
            i += 1
        return None

    def _parse_bit_diagram_vertical(self, lines: List[str], start_idx: int) -> Tuple[List[str], int]:
        """解析垂直排列的位域图（每个位号一行，然后是位域名，然后是访问类型）
        
        返回: (位域描述行, 结束索引)
        """
        fields_info = []
        i = start_idx
        
        while i < len(lines):
            if not self._is_single_bit_number(lines[i]):
                break
            
            high_bit = int(lines[i].strip())
            
            count = 1
            j = i + 1
            while j < len(lines) and self._is_single_bit_number(lines[j]):
                count += 1
                j += 1
            
            low_bit = int(lines[j-1].strip())
            
            field_name = ''
            if j < len(lines):
                field_name = lines[j].strip()
                j += 1
            
            access = ''
            if j < len(lines) and lines[j].strip().lower() in ['rw', 'ro', 'wo', 'r', 'w']:
                access = lines[j].strip().lower()
                j += 1
            
            if field_name and field_name != 'Reserved':
                fields_info.append({
                    'name': field_name,
                    'high_bit': high_bit,
                    'low_bit': low_bit,
                    'access': access
                })
            
            i = j
        
        return fields_info, i

    def _find_register_sections(self, page_text: str) -> List[Dict[str, Any]]:
        """从页面文本中找出所有寄存器段落"""
        registers = []
        
        lines = [l.strip() for l in page_text.split('\n')]
        i = 0
        while i < len(lines):
            line = lines[i]
            
            section_num = None
            if re.match(r'^[\d.]+$', line):
                section_num = line
                if i + 1 < len(lines):
                    title_line = lines[i + 1]
                else:
                    i += 1
                    continue
                title_start_idx = i + 1
            else:
                title_line = line
                title_start_idx = i
            
            reg_title_match = re.match(
                r'^(.*?register.*?)\s*\(([A-Z][A-Z0-9_]+)\)',
                title_line, re.IGNORECASE
            )
            if not reg_title_match:
                reg_title_match = re.match(
                    r'^(.*?)\s*\(([A-Z][A-Z0-9_]+_[A-Z0-9_]+)\)',
                    title_line, re.IGNORECASE
                )
            
            if reg_title_match and ('register' in title_line.lower() or section_num is not None):
                reg_desc_title = reg_title_match.group(1).strip()
                reg_name_full = reg_title_match.group(2).strip()
                
                if '_' not in reg_name_full:
                    i += 1
                    continue
                
                addr_offset = None
                reset_value = None
                j = title_start_idx + 1
                
                while j < len(lines) and j < title_start_idx + 12:
                    next_line = lines[j]
                    
                    offset_match = re.search(r'Address\s+offset:\s*(0x[0-9A-Fa-f]+)', next_line, re.IGNORECASE)
                    if offset_match:
                        addr_offset = self._parse_hex_value(offset_match.group(1))
                    
                    reset_match = re.search(r'Reset\s+value:\s*(0x[0-9A-Fa-f\s]+)', next_line, re.IGNORECASE)
                    if reset_match:
                        reset_value = self._parse_hex_value(reset_match.group(1))
                    
                    if addr_offset is not None and reset_value is not None:
                        break
                    j += 1
                
                if addr_offset is None:
                    i = title_start_idx + 1
                    continue
                
                bit_start = self._find_bit_number_start(lines, j + 1)
                
                fields = []
                if bit_start is not None:
                    fields_info, bit_end = self._parse_bit_diagram_vertical(lines, bit_start)
                    
                    desc_start = bit_end
                    desc_lines = []
                    k = desc_start
                    while k < len(lines) and k < desc_start + 60:
                        if re.match(r'^[\d.]+$', lines[k]) and k > title_start_idx + 20:
                            break
                        if re.match(r'^[A-Z][A-Z0-9_]+_register', lines[k], re.IGNORECASE) and k > title_start_idx + 20:
                            break
                        desc_lines.append(lines[k])
                        k += 1
                    
                    fields = self._build_fields_from_diagram_and_desc(fields_info, desc_lines)
                    
                    end_idx = k
                else:
                    end_idx = j + 5
                
                base_reg_name = reg_name_full
                if '_' in reg_name_full:
                    parts = reg_name_full.split('_')
                    if len(parts) >= 2:
                        first_part = parts[0].upper()
                        if first_part.startswith('GPIO') or first_part in ['PWR', 'RCC', 'CRC', 'ADC', 'DAC', 'SPI', 'I2C', 'USART', 'UART', 'TIM', 'DMA', 'EXTI', 'AFIO', 'FLASH', 'RTC', 'IWDG', 'WWDG', 'FSMC', 'SDIO', 'USB', 'ETH', 'DBGMCU']:
                            base_reg_name = '_'.join(parts[1:])
                
                registers.append({
                    'name': base_reg_name,
                    'full_name': reg_name_full,
                    'description': reg_desc_title,
                    'address_offset': addr_offset,
                    'reset_value': reset_value,
                    'fields': fields
                })
                
                i = end_idx if end_idx > i else title_start_idx + 1
            else:
                i += 1
        
        return registers

    def _build_fields_from_diagram_and_desc(self, fields_info: List[Dict], desc_lines: List[str]) -> List[Field]:
        """根据位图信息和描述文本构建位域"""
        fields = []
        
        desc_text = '\n'.join(desc_lines)
        
        bit_range_pattern = re.compile(
            r'Bits?\s+(\d+(?:\s*[:~-]\s*\d+)?)',
            re.IGNORECASE
        )
        
        for finfo in fields_info:
            name = finfo['name']
            clean_name = re.sub(r'\[\d+:\d+\]', '', name).strip()
            
            bit_offset = finfo['low_bit']
            bit_width = finfo['high_bit'] - finfo['low_bit'] + 1
            
            access = self.access_map.get(finfo['access'].upper(), 'read-write') if finfo['access'] else 'read-write'
            
            description_text = ''
            search_pattern = re.escape(clean_name)
            name_match = re.search(search_pattern + r'\s*[:：]', desc_text)
            if name_match:
                start = name_match.end()
                next_bit_match = bit_range_pattern.search(desc_text, start)
                if next_bit_match:
                    end = next_bit_match.start()
                else:
                    end = min(start + 500, len(desc_text))
                description_text = desc_text[start:end].strip()
            
            if not description_text:
                description_text = clean_name
            
            field = Field(
                name=clean_name,
                description=self._split_zh_en(description_text),
                bit_offset=bit_offset,
                bit_width=bit_width,
                access=access
            )
            fields.append(field)
        
        return fields

    def _parse_bit_fields_from_text(self, diagram_text: str, desc_text: str) -> List[Field]:
        """从位域图和描述文本中解析位域"""
        fields = []
        field_info = {}
        
        desc_lines = desc_text.split('\n')
        
        bit_range_pattern = re.compile(
            r'Bits?\s+(\d+(?:\s*[:~-]\s*\d+)?)',
            re.IGNORECASE
        )
        
        i = 0
        while i < len(desc_lines):
            line = desc_lines[i].strip()
            if not line:
                i += 1
                continue
            
            match = bit_range_pattern.match(line)
            if match:
                bit_range_str = match.group(1)
                high_bit, low_bit = self._parse_bit_range(bit_range_str)
                
                rest = line[match.end():].strip()
                
                field_name = None
                field_desc_lines = []
                
                name_match = re.match(r'([A-Z][A-Z0-9_]+(?:\[\d+:\d+\])?)\s*[:：]', rest)
                if name_match:
                    field_name = name_match.group(1).strip()
                    rest = rest[name_match.end():].strip()
                
                if field_name:
                    field_desc_lines.append(rest)
                    
                    j = i + 1
                    while j < len(desc_lines):
                        next_line = desc_lines[j].strip()
                        if bit_range_pattern.match(next_line):
                            break
                        if next_line and not next_line[0].isdigit() and len(next_line) > 0:
                            field_desc_lines.append(next_line)
                        j += 1
                    
                    clean_name = re.sub(r'\[\d+:\d+\]', '', field_name).strip()
                    clean_name = re.sub(r'y', '0', clean_name)
                    
                    full_desc = ' '.join(field_desc_lines).strip()
                    
                    access_type = 'read-write'
                    access_match = re.search(r'\b(rw|ro|wo|r|w)\b', full_desc, re.IGNORECASE)
                    if access_match:
                        access_type = self.access_map.get(access_match.group(1).upper(), 'read-write')
                    
                    field = Field(
                        name=clean_name,
                        description=self._split_zh_en(full_desc),
                        bit_offset=low_bit,
                        bit_width=high_bit - low_bit + 1,
                        access=access_type
                    )
                    fields.append(field)
                    
                    i = j
                    continue
            
            i += 1
        
        return fields

    def _extract_registers_from_chapter(self, doc, chapter) -> List[Register]:
        """从章节中提取所有寄存器"""
        all_registers = []
        seen_names = set()
        
        for page_num in range(chapter.page_start, min(chapter.page_end + 1, doc.total_pages)):
            try:
                page = doc._fitz_doc[page_num]
                page_text = page.get_text()
            except:
                continue
            
            reg_sections = self._find_register_sections(page_text)
            
            for reg_info in reg_sections:
                reg_name = reg_info['name']
                if reg_name in seen_names:
                    continue
                seen_names.add(reg_name)
                
                register = Register(
                    name=reg_name,
                    description=self._split_zh_en(reg_info['description']),
                    address_offset=reg_info['address_offset'],
                    size=32,
                    access="read-write",
                    reset_value=reg_info['reset_value'],
                    fields=reg_info['fields']
                )
                all_registers.append(register)
        
        return all_registers

    def _find_periph_chapter(self, doc, periph_name: str):
        """查找外设对应的章节"""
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

    def extract_from_pdf(self, pdf_path: str) -> SvdJsonDocument:
        """从PDF提取数据并生成SVD JSON"""
        return self.extract_from_pdf_with_progress(pdf_path, None)
    
    def extract_from_pdf_with_progress(self, pdf_path: str, progress_callback=None) -> SvdJsonDocument:
        """从PDF提取数据并生成SVD JSON（带进度回调）"""
        def report(step, progress, msg):
            if progress_callback:
                progress_callback(step, progress, msg)
        try:
            from pdf_parser import PDFParser
            parser = PDFParser(pdf_path)
            doc = parser.parse()
        except Exception as e:
            print(f"PDF解析失败，使用模拟数据: {e}")
            return self._generate_sample_doc()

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
                template_registers = extracted_bases[base_name]
                import copy
                registers = copy.deepcopy(template_registers)
            else:
                registers = self._extract_registers_from_chapter(doc, chapter)
                
                if not registers:
                    registers = self._extract_registers_fallback(doc, chapter, periph_name)
                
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
                report("regex_extract", prog, f"提取外设 {len(peripherals)}: {periph_name} ({len(registers)}个寄存器)")

        peripherals.sort(key=lambda p: p.base_address)
        report("regex_extract", 0.98, f"提取完成，共{len(peripherals)}个外设")

        return SvdJsonDocument(device=device, peripherals=peripherals)

    def _extract_registers_fallback(self, doc, chapter, periph_name: str) -> List[Register]:
        """备用提取方法：从寄存器映射表中提取"""
        registers = []
        seen_names = set()
        
        for page_num in range(chapter.page_start, min(chapter.page_end + 1, doc.total_pages)):
            try:
                page = doc._fitz_doc[page_num]
                page_text = page.get_text()
            except:
                continue
            
            lines = page_text.split('\n')
            for i, line in enumerate(lines):
                line = line.strip()
                
                offset_match = re.match(r'^(0x[0-9A-Fa-f]{2})\s+(\w+)', line)
                if offset_match:
                    offset_str = offset_match.group(1)
                    reg_name = offset_match.group(2)
                    
                    if reg_name in seen_names:
                        continue
                    
                    offset = self._parse_hex_value(offset_str)
                    if offset is None:
                        continue
                    
                    if not re.match(r'^[A-Z][A-Z0-9_]+$', reg_name):
                        continue
                    
                    desc_text = ''
                    for j in range(i+1, min(i+5, len(lines))):
                        next_line = lines[j].strip()
                        if next_line and not next_line.startswith('0x'):
                            desc_text += next_line + ' '
                    
                    seen_names.add(reg_name)
                    register = Register(
                        name=reg_name,
                        description=self._split_zh_en(desc_text.strip() or reg_name),
                        address_offset=offset,
                        size=32,
                        access="read-write",
                        reset_value=None,
                        fields=[]
                    )
                    registers.append(register)
        
        return registers

    def _generate_sample_doc(self) -> SvdJsonDocument:
        """生成示例文档用于测试"""
        device = Device(
            name="STM32F103C8T6",
            vendor="STMicroelectronics",
            family="STM32F1",
            series="STM32F103",
            core="ARM Cortex-M3",
            core_revision="r2p0",
            address_unit_bits=8,
            width=32,
            description=Description(
                en="STM32F103C8T6 ARM Cortex-M3 Microcontroller with 64KB Flash",
                zh="STM32F103C8T6 ARM Cortex-M3 微控制器，64KB Flash"
            )
        )

        gpioa_periph = Peripheral(
            name="GPIOA",
            version="1.0",
            description=Description(
                en="General-purpose I/O port A",
                zh="通用I/O端口A"
            ),
            group_name="GPIO",
            base_address=0x40010800,
            address_block=AddressBlock(offset=0, size=0x20, usage="registers"),
            registers=[
                Register(
                    name="CRL",
                    description=Description(
                        en="Port configuration register low",
                        zh="端口配置寄存器低"
                    ),
                    address_offset=0x00,
                    size=32,
                    access="read-write",
                    reset_value=0x44444444,
                    fields=[
                        Field(
                            name="CNF0",
                            description=Description(
                                en="Port A configuration bits 0",
                                zh="端口A配置位0"
                            ),
                            bit_offset=0,
                            bit_width=2,
                            access="read-write",
                            enumerated_values=[
                                EnumeratedValue(
                                    name="ANALOG", value=0,
                                    description=Description(en="Analog mode", zh="模拟模式")
                                ),
                                EnumeratedValue(
                                    name="FLOATING", value=1,
                                    description=Description(en="Floating input", zh="浮空输入")
                                ),
                                EnumeratedValue(
                                    name="PULL", value=2,
                                    description=Description(en="Input with pull-up/pull-down", zh="上拉/下拉输入")
                                ),
                                EnumeratedValue(
                                    name="ALT_PUSH_PULL", value=3,
                                    description=Description(en="Alternate function push-pull", zh="复用推挽输出")
                                )
                            ]
                        ),
                        Field(
                            name="MODE0",
                            description=Description(
                                en="Port A mode bits 0",
                                zh="端口A模式位0"
                            ),
                            bit_offset=2,
                            bit_width=2,
                            access="read-write"
                        )
                    ]
                ),
                Register(
                    name="CRH",
                    description=Description(
                        en="Port configuration register high",
                        zh="端口配置寄存器高"
                    ),
                    address_offset=0x04,
                    size=32,
                    access="read-write",
                    reset_value=0x44444444
                ),
                Register(
                    name="IDR",
                    description=Description(
                        en="Port input data register",
                        zh="端口输入数据寄存器"
                    ),
                    address_offset=0x08,
                    size=32,
                    access="read-only",
                    reset_value=None
                ),
                Register(
                    name="ODR",
                    description=Description(
                        en="Port output data register",
                        zh="端口输出数据寄存器"
                    ),
                    address_offset=0x0C,
                    size=32,
                    access="read-write",
                    reset_value=0x00000000
                ),
                Register(
                    name="BSRR",
                    description=Description(
                        en="Port bit set/reset register",
                        zh="端口位设置/复位寄存器"
                    ),
                    address_offset=0x10,
                    size=32,
                    access="write-only",
                    reset_value=0x00000000
                )
            ]
        )

        rcc_periph = Peripheral(
            name="RCC",
            version="1.0",
            description=Description(
                en="Reset and clock control",
                zh="复位和时钟控制"
            ),
            group_name="System",
            base_address=0x40021000,
            address_block=AddressBlock(offset=0, size=0x100, usage="registers"),
            registers=[
                Register(
                    name="CR",
                    description=Description(
                        en="Clock control register",
                        zh="时钟控制寄存器"
                    ),
                    address_offset=0x00,
                    size=32,
                    access="read-write",
                    reset_value=0x00000083,
                    fields=[
                        Field(
                            name="HSION",
                            description=Description(
                                en="Internal high-speed clock enable",
                                zh="内部高速时钟使能"
                            ),
                            bit_offset=0,
                            bit_width=1,
                            access="read-write",
                            enumerated_values=[
                                EnumeratedValue(name="DISABLE", value=0,
                                    description=Description(en="HSI oscillator OFF", zh="HSI振荡器关闭")),
                                EnumeratedValue(name="ENABLE", value=1,
                                    description=Description(en="HSI oscillator ON", zh="HSI振荡器开启"))
                            ]
                        ),
                        Field(
                            name="HSIRDY",
                            description=Description(
                                en="Internal high-speed clock ready flag",
                                zh="内部高速时钟就绪标志"
                            ),
                            bit_offset=1,
                            bit_width=1,
                            access="read-only"
                        ),
                        Field(
                            name="HSEON",
                            description=Description(
                                en="External high-speed clock enable",
                                zh="外部高速时钟使能"
                            ),
                            bit_offset=16,
                            bit_width=1,
                            access="read-write"
                        ),
                        Field(
                            name="HSERDY",
                            description=Description(
                                en="External high-speed clock ready flag",
                                zh="外部高速时钟就绪标志"
                            ),
                            bit_offset=17,
                            bit_width=1,
                            access="read-only"
                        )
                    ]
                ),
                Register(
                    name="CFGR",
                    description=Description(
                        en="Clock configuration register",
                        zh="时钟配置寄存器"
                    ),
                    address_offset=0x04,
                    size=32,
                    access="read-write",
                    reset_value=0x00000000
                )
            ]
        )

        tim2_periph = Peripheral(
            name="TIM2",
            version="1.0",
            description=Description(
                en="Timer 2",
                zh="定时器2"
            ),
            group_name="Timer",
            base_address=0x40000000,
            address_block=AddressBlock(offset=0, size=0x40, usage="registers"),
            registers=[
                Register(
                    name="CR1",
                    description=Description(
                        en="Control register 1",
                        zh="控制寄存器1"
                    ),
                    address_offset=0x00,
                    size=32,
                    access="read-write",
                    reset_value=0x0000,
                    fields=[
                        Field(
                            name="CEN",
                            description=Description(
                                en="Counter enable",
                                zh="计数器使能"
                            ),
                            bit_offset=0,
                            bit_width=1,
                            access="read-write"
                        ),
                        Field(
                            name="DIR",
                            description=Description(
                                en="Direction",
                                zh="计数方向"
                            ),
                            bit_offset=4,
                            bit_width=1,
                            access="read-write",
                            enumerated_values=[
                                EnumeratedValue(name="UP", value=0,
                                    description=Description(en="Counter counts up", zh="计数器向上计数")),
                                EnumeratedValue(name="DOWN", value=1,
                                    description=Description(en="Counter counts down", zh="计数器向下计数"))
                            ]
                        )
                    ]
                ),
                Register(
                    name="ARR",
                    description=Description(
                        en="Auto-reload register",
                        zh="自动重装载寄存器"
                    ),
                    address_offset=0x2C,
                    size=32,
                    access="read-write",
                    reset_value=0xFFFF
                )
            ]
        )

        return SvdJsonDocument(device=device, peripherals=[gpioa_periph, rcc_periph, tim2_periph])

    def convert_old_json(self, old_json_path: str) -> SvdJsonDocument:
        """将旧格式JSON转换为新格式"""
        with open(old_json_path, 'r', encoding='utf-8') as f:
            old_data = json.load(f)

        chip_info = old_data.get('chip', {})
        family = chip_info.get('family', 'STM32F1')
        base_addr_map = self.periph_base_addr_map.get(family, {})

        device = Device(
            name=chip_info.get('name', ''),
            vendor=chip_info.get('vendor', ''),
            family=family,
            series=chip_info.get('series', ''),
            core=chip_info.get('core', ''),
            core_revision="r2p0",
            address_unit_bits=8,
            width=32,
            description=Description(
                en=chip_info.get('description', ''),
                zh=''
            )
        )

        peripherals = []
        for p_name, p_data in old_data.get('peripherals', {}).items():
            base_addr = p_data.get('base_address') or base_addr_map.get(p_name)
            if not base_addr:
                continue

            group_name = p_data.get('group', 'Other')
            description = p_data.get('description', '')

            registers = []
            for r_data in p_data.get('registers', []):
                fields = []
                for bf_data in r_data.get('bitfields', []):
                    enumerated_values = []
                    if bf_data.get('enum_values'):
                        for val, desc in bf_data['enum_values'].items():
                            try:
                                if val.startswith('0x'):
                                    enum_val = int(val, 16)
                                else:
                                    enum_val = int(val)
                            except ValueError:
                                enum_val = 0
                            enumerated_values.append(EnumeratedValue(
                                name=f"VALUE_{val}",
                                value=enum_val,
                                description=self._split_zh_en(str(desc))
                            ))

                    bits = bf_data.get('bits', [0, 0])
                    bit_offset = min(bits)
                    bit_width = max(bits) - min(bits) + 1

                    fields.append(Field(
                        name=bf_data.get('name', ''),
                        description=self._split_zh_en(bf_data.get('description', '')),
                        bit_offset=bit_offset,
                        bit_width=bit_width,
                        access=self.access_map.get(bf_data.get('access', 'RW'), 'read-write'),
                        enumerated_values=enumerated_values
                    ))

                registers.append(Register(
                    name=r_data.get('name', ''),
                    description=self._split_zh_en(r_data.get('description', '')),
                    address_offset=r_data.get('offset', 0),
                    size=r_data.get('width', 32),
                    access=self.access_map.get(r_data.get('access', 'RW'), 'read-write'),
                    reset_value=r_data.get('reset_value'),
                    fields=fields
                ))

            if registers:
                max_offset = max(r.address_offset for r in registers)
                address_block = AddressBlock(offset=0, size=max_offset + 4, usage="registers")

                peripheral = Peripheral(
                    name=p_name,
                    version="1.0",
                    description=self._split_zh_en(description),
                    group_name=group_name,
                    base_address=base_addr,
                    address_block=address_block,
                    registers=registers
                )
                peripherals.append(peripheral)

        return SvdJsonDocument(device=device, peripherals=peripherals)


def main():
    parser = argparse.ArgumentParser(description='PDF到SVD JSON格式转换器')
    parser.add_argument('--input', '-i', help='输入PDF文件路径')
    parser.add_argument('--old-json', help='输入旧格式JSON文件路径')
    parser.add_argument('--output', '-o', required=True, help='输出SVD JSON文件路径')
    args = parser.parse_args()

    extractor = PdfToSvdJsonExtractor()

    if args.input:
        print(f"从PDF提取: {args.input}")
        doc = extractor.extract_from_pdf(args.input)
    elif args.old_json:
        print(f"转换旧JSON: {args.old_json}")
        doc = extractor.convert_old_json(args.old_json)
    else:
        print("生成示例文档...")
        doc = extractor._generate_sample_doc()

    doc.save(args.output)
    print(f"输出到: {args.output}")
    print(f"外设数量: {len(doc.peripherals)}")
    total_regs = sum(len(p.registers) for p in doc.peripherals)
    print(f"寄存器总数: {total_regs}")


if __name__ == "__main__":
    main()
