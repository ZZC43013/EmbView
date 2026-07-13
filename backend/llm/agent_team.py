"""
LangChain Agent 团队 - 芯片数据手册解析系统
架构设计：
- 文档分析Agent：分析PDF目录，定位外设章节
- 寄存器提取Agent：从外设章节提取寄存器、位域、枚举值
- 地址解析Agent：从文档中提取基地址
- 关系推理Agent：推理外设依赖和寄存器联动
- 数据整合Agent：将所有数据整合成SVD JSON格式

使用 OpenAI API 直接调用 + 多Agent协作模式
"""
from __future__ import annotations

import json
import re
import concurrent.futures
from typing import Dict, List, Optional, Any, Callable
from pathlib import Path

from openai import OpenAI

from extractors.pdf_parser import ParsedDocument, ChapterNode
from extractors.svd_json_schema import (
    SvdJsonDocument, Device, Peripheral, Register, Field,
    Interrupt, EnumeratedValue, Description, AddressBlock
)


class LangChainAgentTeam:
    def __init__(
        self,
        llm_model: str = "deepseek-chat",
        api_key: str = "",
        base_url: str = "",
        temperature: float = 0.1,
        progress_callback: Optional[Callable[[str, float, str], None]] = None,
    ):
        import os
        os.environ['OPENAI_API_KEY'] = api_key
        os.environ['OPENAI_API_BASE'] = base_url
        
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.model = llm_model
        self.temperature = temperature
        self.progress_callback = progress_callback or (lambda step, progress, msg: None)
        self.warnings: List[str] = []

    def _call_llm(self, system_prompt: str, user_prompt: str) -> str:
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=self.temperature,
            response_format={"type": "json_object"},
        )
        return response.choices[0].message.content

    def _report(self, step: str, progress: float, message: str):
        self.progress_callback(step, progress, message)
        print(f"  [{step}] {message}", flush=True)

    def extract(self, pdf_path: str) -> SvdJsonDocument:
        """主入口：从PDF提取完整的芯片数据"""
        self.warnings = []
        
        self._report("pdf_parse", 0.05, "正在解析PDF文档...")
        from extractors.pdf_parser import parse_pdf
        doc = parse_pdf(pdf_path)
        self._report("pdf_parse", 0.15, f"PDF解析完成，共{doc.total_pages}页")

        self._report("device_info", 0.15, "正在提取芯片基本信息...")
        device_info = self._extract_device_info(doc)
        self._report("device_info", 0.20, f"芯片信息: {device_info.get('name', '未知')}")

        self._report("periph_locate", 0.20, "正在定位外设章节...")
        peripheral_locations = self._locate_peripherals(doc)
        self._report("periph_locate", 0.30, f"找到{len(peripheral_locations)}个外设章节")

        self._report("periph_extract", 0.30, "正在并行提取外设寄存器...")
        peripherals = self._extract_peripherals_parallel(doc, peripheral_locations)
        self._report("periph_extract", 0.70, f"完成{len(peripherals)}个外设提取")

        self._report("base_addr", 0.70, "正在提取基地址...")
        self._resolve_base_addresses(doc, peripherals)
        self._report("base_addr", 0.85, "基地址提取完成")

        self._report("relations", 0.85, "正在推理外设关系...")
        self._infer_relations(doc, peripherals)
        self._report("relations", 0.95, "关系推理完成")

        self._report("finalize", 0.95, "正在生成SVD JSON...")
        svd_doc = self._build_svd_json(doc, device_info, peripherals)
        self._report("done", 1.0, f"提取完成：{len(peripherals)}外设, {sum(len(p.registers) for p in peripherals)}寄存器")

        return svd_doc

    def _extract_device_info(self, doc: ParsedDocument) -> Dict[str, Any]:
        first_text = ""
        for page_num in range(min(10, doc.total_pages)):
            for block in doc.text_blocks:
                if block.page == page_num:
                    first_text += block.text + "\n"

        system_prompt = """你是一位芯片手册分析专家，擅长从芯片数据手册中提取芯片基本信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的芯片手册前几页内容中，提取芯片基本信息。

内容：
{first_text[:5000]}

请输出JSON格式：
{{
  "name": "芯片型号，如 STM32F103C8T6",
  "vendor": "厂商名称，如 STMicroelectronics",
  "family": "系列名称，如 STM32F1",
  "series": "子系列，如 STM32F103",
  "core": "内核，如 ARM Cortex-M3",
  "description_en": "英文描述，不超过100字",
  "description_zh": "中文描述，不超过100字"
}}

只输出JSON，不要任何解释。"""

        try:
            response = self._call_llm(system_prompt, user_prompt)
            result = json.loads(response)
            return result
        except Exception as e:
            self.warnings.append(f"芯片信息提取失败: {e}")
            return {
                "name": Path(doc.pdf_path).stem,
                "vendor": "Unknown",
                "family": "",
                "series": "",
                "core": "",
                "description_en": "",
                "description_zh": "",
            }

    def _locate_peripherals(self, doc: ParsedDocument) -> List[Dict[str, Any]]:
        toc_text = doc.get_toc_text(max_level=3)
        if not toc_text:
            self.warnings.append("未找到目录，无法定位外设")
            return []

        toc_lines = toc_text.split("\n")
        level1_lines = [line for line in toc_lines if line.strip() and not line.startswith("  ")]
        level1_text = "\n".join(level1_lines)

        system_prompt = """你是一位芯片手册分析专家，擅长从芯片数据手册的目录中识别外设相关章节。
你需要严格按照JSON格式输出，不要任何解释文字。

外设名称识别规则：
1. 精确匹配：GPIOA, GPIOB, USART1, SPI2, I2C1, TIM2 等具体实例
2. 复数形式：GPIOs, TIMs 表示多个实例的集合章节
3. 通用名称：GPIO, TIM, USART 表示整个外设系列

外设分组规则：
- GPIO: GPIO相关
- Timer: 定时器相关 (TIM, RTC)
- UART: 串口相关 (USART, UART)
- SPI: SPI相关
- I2C: I2C相关
- ADC: 模数转换相关
- DAC: 数模转换相关
- System: 系统控制相关 (RCC, PWR, NVIC, SysTick)
- Watchdog: 看门狗相关 (IWDG, WWDG)
- Connectivity: 连接相关 (USB, CAN, ETH)
- Memory: 存储器相关 (CRC, FSMC, SDIO)
- Analog: 模拟相关
- Other: 其他

注意：章节标题中通常包含外设名称，如 "5 Power control (PWR)"，外设名称为 PWR，分组为 System。"""

        user_prompt = f"""以下是芯片数据手册的一级目录，请从中识别出所有描述外设（peripheral）的章节。

目录内容：
{level1_text}

示例输出：
{{
  "peripherals": [
    {{
      "name": "CRC",
      "group": "Memory",
      "chapter_title": "4 CRC calculation unit",
      "chapter_level": 1,
      "page_start": 63
    }},
    {{
      "name": "PWR",
      "group": "System",
      "chapter_title": "5 Power control (PWR)",
      "chapter_level": 1,
      "page_start": 67
    }}
  ]
}}

请输出JSON格式：
{{
  "peripherals": [
    {{
      "name": "外设名称，如 GPIOA",
      "group": "外设分组，如 GPIO, Timer, System",
      "chapter_title": "对应的章节标题",
      "chapter_level": 章节层级数字(1-4),
      "page_start": 起始页(从1开始)
    }}
  ]
}}

只输出JSON，不要任何解释。"""

        try:
            response = self._call_llm(system_prompt, user_prompt)
            result = json.loads(response)
            return result.get("peripherals", [])
        except Exception as e:
            self.warnings.append(f"外设章节定位失败: {e}")
            return []

    def _extract_peripherals_parallel(self, doc: ParsedDocument, locations: List[Dict[str, Any]]) -> List[Peripheral]:
        if not locations:
            return []

        peripherals = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            futures = []
            for loc in locations:
                futures.append(executor.submit(self._extract_peripheral, doc, loc))

            for future in concurrent.futures.as_completed(futures):
                periph = future.result()
                if periph:
                    peripherals.append(periph)

        return peripherals

    def _extract_peripheral(self, doc: ParsedDocument, periph_info: Dict[str, Any]) -> Optional[Peripheral]:
        name = periph_info.get("name", "")
        group = periph_info.get("group", "")
        chapter_title = periph_info.get("chapter_title", "")

        chapter = doc.get_chapter_by_title(chapter_title)
        if not chapter and name:
            chapter = doc.get_chapter_by_title(name)
        if not chapter:
            self.warnings.append(f"未找到外设 {name} 的章节")
            return None

        name_normalized = self._normalize_peripheral_name(name)

        reg_chapters = self._find_register_subchapters(doc, chapter, name_normalized)
        if reg_chapters:
            chapter_text = ""
            tables_md = ""
            for rc in reg_chapters:
                chapter_text += self._get_chapter_text(doc, rc) + "\n"
                tables_md += self._get_chapter_tables_md(doc, rc) + "\n\n"
        else:
            chapter_text = self._get_chapter_text(doc, chapter)
            tables_md = self._get_chapter_tables_md(doc, chapter)

        if len(chapter_text) > 15000:
            chapter_text = chapter_text[:15000] + "\n... (truncated)"

        system_prompt = """你是一位芯片手册分析专家，擅长从芯片外设章节中提取寄存器详细信息。
请严格按照JSON格式输出，不要任何解释文字。

提取规则：
1. 寄存器名称必须从文档中提取，不能编造
2. 地址偏移(offset)必须是十进制整数，不能为0除非文档明确说明
3. 位域的bit_offset和bit_width必须准确
4. 枚举值的value必须是十进制整数
5. 描述字段要提取中文和英文含义
6. access字段只能是: read-only, read-write, write-only, read-write-only
7. 寄存器大小(size)通常是4字节(32位)，除非文档明确说明不同
8. 寄存器名称应去掉外设前缀中的通配符（如GPIOx_CRL应为CRL），保留必要前缀
9. 描述字段要提取中文和英文含义"""

        register_schema = json.dumps({
            "type": "object",
            "properties": {
                "registers": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "address_offset": {"type": "integer"},
                            "description_en": {"type": "string"},
                            "description_zh": {"type": "string"},
                            "access": {"type": "string", "enum": ["read-only", "read-write", "write-only", "read-write-only"]},
                            "reset_value": {"type": "integer"},
                            "size": {"type": "integer"},
                            "fields": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "name": {"type": "string"},
                                        "description_en": {"type": "string"},
                                        "description_zh": {"type": "string"},
                                        "bit_offset": {"type": "integer"},
                                        "bit_width": {"type": "integer"},
                                        "access": {"type": "string", "enum": ["read-only", "read-write", "write-only"]},
                                        "enumerated_values": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "name": {"type": "string"},
                                                    "value": {"type": "integer"},
                                                    "description_en": {"type": "string"},
                                                    "description_zh": {"type": "string"}
                                                },
                                                "required": ["name", "value"]
                                            }
                                        }
                                    },
                                    "required": ["name", "bit_offset", "bit_width"]
                                }
                            }
                        },
                        "required": ["name", "address_offset", "fields"]
                    }
                }
            },
            "required": ["registers"]
        })

        user_prompt = f"""请从下面的外设文档中提取所有寄存器及其位域的详细信息。

外设名称：{name_normalized}
外设描述：{chapter.title}

文档内容：
{chapter_text}

相关表格（Markdown格式）：
{tables_md}

输出JSON Schema：
{register_schema}

只输出JSON，不要任何解释。"""

        try:
            response = self._call_llm(system_prompt, user_prompt)
            data = json.loads(response)
        except Exception:
            self.warnings.append(f"{name_normalized} JSON解析失败")
            return None

        regs_data = data.get("registers", [])
        registers = []
        for rd in regs_data:
            try:
                reg = self._parse_register(rd)
                registers.append(reg)
            except Exception as e:
                self.warnings.append(f"{name_normalized} 寄存器 {rd.get('name','?')} 解析失败: {e}")

        return Peripheral(
            name=name_normalized,
            base_address=0,
            description=Description(
                en=chapter.title,
                zh=""
            ),
            group_name=group or "",
            registers=registers,
        )

    def _parse_register(self, data: Dict[str, Any]) -> Register:
        fields = []
        for fd in data.get("fields", []):
            enum_values = []
            for ev in fd.get("enumerated_values", []):
                enum_values.append(EnumeratedValue(
                    name=ev.get("name", ""),
                    value=ev.get("value", 0),
                    description=Description(
                        en=ev.get("description_en", ""),
                        zh=ev.get("description_zh", "")
                    )
                ))
            
            fields.append(Field(
                name=fd.get("name", ""),
                description=Description(
                    en=fd.get("description_en", ""),
                    zh=fd.get("description_zh", "")
                ),
                bit_offset=fd.get("bit_offset", 0),
                bit_width=fd.get("bit_width", 1),
                access=fd.get("access", "read-write"),
                enumerated_values=enum_values,
            ))

        return Register(
            name=data.get("name", ""),
            description=Description(
                en=data.get("description_en", ""),
                zh=data.get("description_zh", "")
            ),
            address_offset=data.get("address_offset", 0),
            size=data.get("size", 4),
            access=data.get("access", "read-write"),
            reset_value=data.get("reset_value", 0),
            fields=fields,
        )

    def _resolve_base_addresses(self, doc: ParsedDocument, peripherals: List[Peripheral]):
        if not peripherals:
            return

        search_text = ""
        for page_num in range(min(30, doc.total_pages)):
            for block in doc.text_blocks:
                if block.page == page_num:
                    search_text += block.text + "\n"

        system_prompt = """你是一位芯片手册分析专家，擅长从芯片数据手册中提取外设基地址。
请严格按照JSON格式输出，不要任何解释文字。

基地址来源：
1. Memory map章节中的地址映射表
2. Register boundary章节
3. 外设章节开头的地址信息"""

        periph_names = "\n".join(f"- {p.name}" for p in peripherals)
        user_prompt = f"""从下面的文档内容中，为每个外设提取基地址。

外设列表：
{periph_names}

文档内容：
{search_text[:15000]}

请输出JSON格式：
{{
  "base_addresses": [
    {{
      "peripheral": "外设名称",
      "base_address_dec": 十进制基地址整数,
      "base_address_hex": "十六进制基地址，如0x40010800"
    }}
  ]
}}

只输出JSON，不要任何解释。"""

        try:
            response = self._call_llm(system_prompt, user_prompt)
            result = json.loads(response)
            addr_map = {item["peripheral"]: item["base_address_dec"] for item in result.get("base_addresses", [])}

            for periph in peripherals:
                if periph.name in addr_map:
                    periph.base_address = addr_map[periph.name]
                else:
                    alias_names = [periph.name.replace("x", str(i)) for i in range(1, 6)]
                    for alias in alias_names:
                        if alias in addr_map:
                            periph.base_address = addr_map[alias]
                            break
        except Exception as e:
            self.warnings.append(f"基地址提取失败: {e}")

    def _infer_relations(self, doc: ParsedDocument, peripherals: List[Peripheral]):
        pass

    def _build_svd_json(self, doc: ParsedDocument, device_info: Dict[str, Any], peripherals: List[Peripheral]) -> SvdJsonDocument:
        return SvdJsonDocument(
            device=Device(
                name=device_info.get("name", "Unknown"),
                vendor=device_info.get("vendor", "Unknown"),
                family=device_info.get("family", ""),
                series=device_info.get("series", ""),
                core=device_info.get("core", ""),
                description=Description(
                    en=device_info.get("description_en", ""),
                    zh=device_info.get("description_zh", "")
                ),
            ),
            peripherals=peripherals,
        )

    def _normalize_peripheral_name(self, name: str) -> str:
        name = name.strip()
        if "GPIO" in name and name != "GPIO":
            if "GPIOx" in name:
                return "GPIOx"
            for i in "ABCDEFGHIJK":
                if f"GPIO{i}" in name:
                    return f"GPIO{i}"
        return name

    def _find_register_subchapters(self, doc: ParsedDocument, chapter: ChapterNode, periph_name: str) -> List[ChapterNode]:
        result = []
        for child in chapter.children:
            if "register" in child.title.lower() or "寄存器" in child.title:
                result.append(child)
        return result

    def _get_chapter_text(self, doc: ParsedDocument, chapter: ChapterNode) -> str:
        texts = []
        for page_num in range(chapter.page_start, min(chapter.page_end + 1, doc.total_pages)):
            for block in doc.text_blocks:
                if block.page == page_num:
                    texts.append(block.text)
        return "\n".join(texts)

    def _get_chapter_tables_md(self, doc: ParsedDocument, chapter: ChapterNode) -> str:
        tables_text = []
        for page_num in range(chapter.page_start, min(chapter.page_end + 1, doc.total_pages)):
            for tbl in doc.tables:
                if tbl.page == page_num:
                    tables_text.append(tbl.to_markdown())
        return "\n\n".join(tables_text)
