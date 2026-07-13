"""
LangChain Agent 团队 - 基于层次化PDF结构的芯片数据手册解析

架构设计：
- 文档分析Agent：分析PDF目录，定位外设章节（基于结构化PDF）
- 寄存器提取Agent：从外设章节提取寄存器、位域（分阶段提取）
- 地址解析Agent：从文档中提取基地址
- 数据整合Agent：将所有数据整合成SVD JSON格式

优化点：
1. 基于层次化结构精准提取，大幅节省token
2. 分阶段提取：先寄存器列表，再位域详情
3. LLM调用可靠性：重试、缓存、错误分类
4. 混合模式：正则初筛 + LLM验证补充
"""
from __future__ import annotations

import json
import re
import concurrent.futures
from typing import Dict, List, Optional, Any, Callable
from pathlib import Path

from reliable_llm import ReliableLLM, LLMError, format_error_for_user

from extractors.svd_json_schema import (
    SvdJsonDocument, Device, Peripheral, Register, Field,
    EnumeratedValue, Description
)
from extractors.structured_pdf import (
    StructuredPdfDocument, ChapterIndex,
    parse_to_structured, get_cache_dir
)


class LangChainAgentTeam:
    def __init__(
        self,
        llm_model: str = "deepseek-chat",
        api_key: str = "",
        base_url: str = "",
        temperature: float = 0.1,
        progress_callback: Optional[Callable[[str, float, str], None]] = None,
        cache_root: Optional[str] = None,
        use_hybrid_mode: bool = True,
    ):
        self.cache_root = cache_root
        self.use_hybrid_mode = use_hybrid_mode
        self.progress_callback = progress_callback or (lambda step, progress, msg: None)
        self.warnings: List[str] = []
        self.logs: List[Dict[str, Any]] = []
        
        self.llm = ReliableLLM(
            api_key=api_key,
            base_url=base_url,
            model=llm_model,
            temperature=temperature,
            max_retries=3,
            cache_dir=str(Path(cache_root) / "llm_cache") if cache_root else None,
            enable_cache=True,
        )

    def _report(self, step: str, progress: float, message: str, level: str = "info"):
        self.progress_callback(step, progress, message)
        self.logs.append({
            "step": step,
            "progress": progress,
            "message": message,
            "level": level,
        })
        print(f"  [{level}] [{step}] {message}", flush=True)

    def _report_warning(self, step: str, message: str):
        self.warnings.append(message)
        self._report(step, -1, message, "warning")

    def extract(self, pdf_path: str) -> SvdJsonDocument:
        self.warnings = []
        self.logs = []

        self._report("struct_parse", 0.02, "正在解析PDF为层次化结构...")
        
        def struct_progress(step, progress, msg):
            mapped_progress = 0.02 + progress * 0.18
            self._report("struct_parse", mapped_progress, msg)
        
        struct_doc = parse_to_structured(
            pdf_path,
            cache_root=self.cache_root,
            progress_callback=struct_progress,
        )
        self._report("struct_parse", 0.20,
            f"结构化完成：{struct_doc.total_chapters}章节, {struct_doc.total_text_chars // 1000}K字符")

        self._report("device_info", 0.20, "正在提取芯片基本信息...")
        device_info = self._extract_device_info(struct_doc)
        self._report("device_info", 0.25, f"芯片信息: {device_info.get('name', '未知')}")

        self._report("periph_locate", 0.25, "正在定位外设章节...")
        peripheral_locations = self._locate_peripherals(struct_doc)
        self._report("periph_locate", 0.35, f"找到{len(peripheral_locations)}个外设章节")

        if not peripheral_locations:
            self._report_warning("periph_locate", "未找到外设章节，返回空结果")
            return self._build_empty_svd(struct_doc, device_info)

        self._report("periph_extract", 0.35, "正在并行提取外设寄存器...")
        peripherals = self._extract_peripherals_parallel(struct_doc, peripheral_locations)
        self._report("periph_extract", 0.75, f"完成{len(peripherals)}个外设提取")

        self._report("base_addr", 0.75, "正在提取基地址...")
        self._resolve_base_addresses(struct_doc, peripherals)
        self._report("base_addr", 0.90, "基地址提取完成")

        if self.use_hybrid_mode:
            self._report("hybrid_verify", 0.90, "正在执行混合验证...")
            self._hybrid_verify(struct_doc, peripherals)
            self._report("hybrid_verify", 0.95, "混合验证完成")

        self._report("finalize", 0.95, "正在生成SVD JSON...")
        svd_doc = self._build_svd_json(struct_doc, device_info, peripherals)
        total_regs = sum(len(p.registers) for p in peripherals)
        self._report("done", 1.0, f"提取完成：{len(peripherals)}外设, {total_regs}寄存器")

        return svd_doc

    def _extract_device_info(self, doc: StructuredPdfDocument) -> Dict[str, Any]:
        first_chapters = doc.chapter_tree[:3] if doc.chapter_tree else []
        first_text = ""
        for ch in first_chapters:
            first_text += doc.get_chapter_text(ch.chapter_id, max_chars=2000) + "\n"

        if not first_text.strip():
            self._report_warning("device_info", "未获取到首页内容")
            return {
                "name": Path(doc.pdf_path).stem,
                "vendor": "Unknown",
                "family": "",
                "series": "",
                "core": "",
                "description_en": "",
                "description_zh": "",
            }

        system_prompt = """你是一位芯片手册分析专家，擅长从芯片数据手册中提取芯片基本信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的芯片手册前几章内容中，提取芯片基本信息。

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
            result = self.llm.chat_json(system_prompt, user_prompt)
            return result
        except LLMError as e:
            self._report_warning("device_info", f"芯片信息提取失败: {format_error_for_user(e)}")
            return {
                "name": Path(doc.pdf_path).stem,
                "vendor": "Unknown",
                "family": "",
                "series": "",
                "core": "",
                "description_en": "",
                "description_zh": "",
            }

    def _locate_peripherals(self, doc: StructuredPdfDocument) -> List[Dict[str, Any]]:
        candidate_chapters = self._find_peripheral_candidates(doc)
        
        if not candidate_chapters:
            self._report_warning("periph_locate", "未找到候选外设章节")
            return []

        toc_lines = []
        for ch in candidate_chapters:
            indent = "  " * (ch.level - 1)
            reg_mark = " [REG]" if ch.has_registers else ""
            toc_lines.append(f"{indent}{ch.title} (p.{ch.page_start + 1}){reg_mark}")
        toc_text = "\n".join(toc_lines)

        self._report("periph_locate", 0.28, f"候选章节{len(candidate_chapters)}个，调用LLM识别...")

        system_prompt = """你是一位芯片手册分析专家，擅长从芯片数据手册的目录中识别外设相关章节。
你需要严格按照JSON格式输出，不要任何解释文字。

外设分组规则：
- GPIO: GPIO相关
- Timer: 定时器相关 (TIM, RTC, WWDG, IWDG)
- UART: 串口相关 (USART, UART)
- SPI: SPI相关
- I2C: I2C相关
- ADC: 模数转换相关
- DAC: 数模转换相关
- System: 系统控制相关 (RCC, PWR, NVIC, SysTick, SCB)
- Watchdog: 看门狗相关
- Connectivity: 连接相关 (USB, CAN, ETH, Ethernet)
- Memory: 存储器相关 (CRC, FSMC, SDIO, Flash interface)
- Analog: 模拟相关 (ADC, DAC, COMP, OPAMP)
- Other: 其他外设

注意：
1. 只选择确实是外设的章节
2. 章节标题中括号内的缩写通常是外设名称
3. 优先选择标注了[REG]的章节"""

        user_prompt = f"""以下是芯片数据手册的候选章节列表，请从中识别出所有描述外设（peripheral）的章节。

候选章节（[REG]表示可能包含寄存器）：
{toc_text}

请输出JSON格式：
{{
  "peripherals": [
    {{
      "name": "外设名称，如 GPIOA 或 CRC",
      "group": "外设分组，如 GPIO, Timer, System",
      "chapter_title": "对应的章节标题",
      "chapter_level": 章节层级数字(1-4),
      "page_start": 起始页(从1开始)
    }}
  ]
}}

只输出JSON，不要任何解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            peripherals = result.get("peripherals", [])
            
            for p in peripherals:
                ch = doc.find_chapter_by_title(p.get("chapter_title", ""))
                if ch:
                    p["chapter_id"] = ch.chapter_id
            
            return peripherals
        except LLMError as e:
            self._report_warning("periph_locate", f"外设定位失败: {format_error_for_user(e)}")
            return []

    def _find_peripheral_candidates(self, doc: StructuredPdfDocument) -> List[ChapterIndex]:
        keywords = [
            "GPIO", "USART", "UART", "SPI", "I2C", "TIM", "Timer",
            "ADC", "DAC", "RCC", "PWR", "CRC", "RTC", "WWDG", "IWDG",
            "USB", "CAN", "ETH", "Ethernet", "SDIO", "FSMC", "DMA",
            "NVIC", "SysTick", "EXTI", "AFIO", "Flash", "寄存器",
            "register", "peripheral",
        ]
        
        candidates = []
        for ch in doc.get_flat_chapters():
            title_lower = ch.title.lower()
            if any(kw.lower() in title_lower for kw in keywords):
                if ch.level <= 3:
                    candidates.append(ch)
        
        return candidates

    def _extract_peripherals_parallel(
        self,
        doc: StructuredPdfDocument,
        locations: List[Dict[str, Any]]
    ) -> List[Peripheral]:
        if not locations:
            return []

        peripherals = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
            futures = []
            for i, loc in enumerate(locations):
                futures.append(executor.submit(
                    self._extract_peripheral_safe, doc, loc, i, len(locations)
                ))

            for future in concurrent.futures.as_completed(futures):
                result = future.result()
                if result:
                    peripherals.append(result)

        return peripherals

    def _extract_peripheral_safe(
        self,
        doc: StructuredPdfDocument,
        periph_info: Dict[str, Any],
        index: int,
        total: int,
    ) -> Optional[Peripheral]:
        try:
            periph = self._extract_peripheral(doc, periph_info)
            if periph:
                self._report(
                    "periph_extract",
                    0.35 + 0.40 * ((index + 1) / total),
                    f"[{index + 1}/{total}] {periph.name}: {len(periph.registers)}个寄存器"
                )
            return periph
        except Exception as e:
            name = periph_info.get("name", "未知")
            self._report_warning("periph_extract", f"外设 {name} 提取失败: {e}")
            return None

    def _extract_peripheral(
        self,
        doc: StructuredPdfDocument,
        periph_info: Dict[str, Any],
    ) -> Optional[Peripheral]:
        name = periph_info.get("name", "")
        group = periph_info.get("group", "")
        chapter_id = periph_info.get("chapter_id", "")

        if not chapter_id:
            chapter_title = periph_info.get("chapter_title", "")
            ch = doc.find_chapter_by_title(chapter_title)
            if not ch and name:
                ch = doc.find_chapter_by_title(name)
            if ch:
                chapter_id = ch.chapter_id

        if not chapter_id:
            self._report_warning("periph_extract", f"未找到外设 {name} 的章节ID")
            return None

        name_normalized = self._normalize_peripheral_name(name)

        reg_chapters = self._find_register_chapters(doc, chapter_id)
        if reg_chapters:
            chapter_text = "\n".join(
                doc.get_chapter_text(cid, max_chars=8000) for cid in reg_chapters
            )
            tables_md = "\n\n".join(
                doc.get_chapter_tables_md(cid) for cid in reg_chapters
            )
        else:
            chapter_text = doc.get_subtree_text(chapter_id, max_chars=15000)
            tables_md = doc.get_subtree_tables_md(chapter_id, max_tables=15)

        if len(chapter_text) > 20000:
            chapter_text = chapter_text[:20000] + "\n... (truncated)"

        registers = self._extract_registers_two_phase(
            name_normalized,
            chapter_text,
            tables_md,
        )

        if not registers:
            self._report_warning("periph_extract", f"外设 {name_normalized} 未提取到寄存器")
            registers = []

        ch_node = doc._find_chapter_by_id(chapter_id)
        chapter_title = ch_node.title if ch_node else name_normalized

        return Peripheral(
            name=name_normalized,
            base_address=0,
            description=Description(
                en=chapter_title,
                zh=""
            ),
            group_name=group or "",
            registers=registers,
        )

    def _find_register_chapters(self, doc: StructuredPdfDocument, parent_id: str) -> List[str]:
        parent = doc._find_chapter_by_id(parent_id)
        if not parent:
            return []

        result = []
        for child in parent.children:
            title_lower = child.title.lower()
            if "register" in title_lower or "寄存器" in title_lower:
                result.append(child.chapter_id)
            if child.children:
                result.extend(self._find_register_chapters_recursive(doc, child.chapter_id))
        return result

    def _find_register_chapters_recursive(self, doc: StructuredPdfDocument, node_id: str) -> List[str]:
        node = doc._find_chapter_by_id(node_id)
        if not node:
            return []
        result = []
        for child in node.children:
            title_lower = child.title.lower()
            if "register" in title_lower or "寄存器" in title_lower:
                result.append(child.chapter_id)
            result.extend(self._find_register_chapters_recursive(doc, child.chapter_id))
        return result

    def _extract_registers_two_phase(
        self,
        periph_name: str,
        chapter_text: str,
        tables_md: str,
    ) -> List[Register]:
        phase1_result = self._phase1_extract_register_list(
            periph_name, chapter_text, tables_md
        )

        if not phase1_result:
            return []

        registers = []
        for reg_info in phase1_result:
            try:
                reg = self._phase2_extract_register_detail(
                    periph_name, reg_info, chapter_text, tables_md
                )
                if reg:
                    registers.append(reg)
            except Exception as e:
                reg_name = reg_info.get("name", "?")
                self._report_warning("reg_extract", f"寄存器 {periph_name}.{reg_name} 详情提取失败: {e}")

        return registers

    def _phase1_extract_register_list(
        self,
        periph_name: str,
        chapter_text: str,
        tables_md: str,
    ) -> List[Dict[str, Any]]:
        system_prompt = """你是一位芯片手册分析专家，擅长从外设寄存器描述中提取寄存器列表。
请严格按照JSON格式输出，不要任何解释文字。

注意：
1. 只提取寄存器名称、地址偏移、复位值、访问方式等基本信息
2. 不要提取位域详情（位域在第二阶段提取）
3. 地址偏移(offset)必须是十进制整数
4. 寄存器名称通常是大写字母组合，如 CRL, CRH, IDR, ODR 等"""

        user_prompt = f"""从下面的 {periph_name} 外设文档中，提取所有寄存器的基本信息列表。

文档内容（仅用于提取寄存器列表）：
{chapter_text[:12000]}

相关表格：
{tables_md[:8000]}

请输出JSON格式（只包含寄存器基本信息，不要位域）：
{{
  "registers": [
    {{
      "name": "寄存器名称，如 CRL",
      "address_offset": 十进制地址偏移整数,
      "description_en": "英文描述",
      "description_zh": "中文描述（如果有）",
      "access": "访问方式: read-only/read-write/write-only",
      "reset_value": 复位值十进制整数,
      "size": 寄存器大小(字节)，通常是4
    }}
  ]
}}

只输出JSON，不要任何解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt, use_cache=True)
            return result.get("registers", [])
        except LLMError as e:
            self._report_warning("phase1_extract", f"{periph_name} 寄存器列表提取失败: {e}")
            return []

    def _phase2_extract_register_detail(
        self,
        periph_name: str,
        reg_info: Dict[str, Any],
        chapter_text: str,
        tables_md: str,
    ) -> Optional[Register]:
        reg_name = reg_info.get("name", "")
        if not reg_name:
            return None

        relevant_text = self._extract_relevant_text(chapter_text, reg_name, context_chars=3000)
        relevant_tables = self._extract_relevant_tables(tables_md, reg_name, max_tables=5)

        system_prompt = """你是一位芯片手册分析专家，擅长从寄存器描述中提取位域详细信息。
请严格按照JSON格式输出，不要任何解释文字。

提取规则：
1. 位域的bit_offset和bit_width必须准确
2. 枚举值的value必须是十进制整数
3. access字段只能是: read-only, read-write, write-only
4. 位域名称通常是大写字母，如 MODE, CNF, PE 等"""

        user_prompt = f"""从下面的文档片段中，提取 {periph_name} 外设的 {reg_name} 寄存器的所有位域详细信息。

寄存器基本信息：
- 名称: {reg_name}
- 地址偏移: {reg_info.get('address_offset', '?')}
- 描述: {reg_info.get('description_en', '')}

相关文档片段：
{relevant_text}

相关表格：
{relevant_tables}

请输出JSON格式：
{{
  "register": {{
    "name": "{reg_name}",
    "fields": [
      {{
        "name": "位域名称",
        "description_en": "英文描述",
        "description_zh": "中文描述（如果有）",
        "bit_offset": 起始位(从0开始的整数),
        "bit_width": 位宽(整数),
        "access": "访问方式: read-only/read-write/write-only",
        "enumerated_values": [
          {{
            "name": "枚举值名称",
            "value": 十进制整数数值,
            "description_en": "英文描述",
            "description_zh": "中文描述"
          }}
        ]
      }}
    ]
  }}
}}

只输出JSON，不要任何解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt, use_cache=True)
            reg_data = result.get("register", {})
            fields_data = reg_data.get("fields", [])
        except LLMError as e:
            self._report_warning("phase2_extract", f"{periph_name}.{reg_name} 位域提取失败: {e}")
            fields_data = []

        fields = []
        for fd in fields_data:
            try:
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
            except Exception as e:
                self._report_warning("field_parse", f"位域 {fd.get('name','?')} 解析失败: {e}")

        return Register(
            name=reg_info.get("name", ""),
            description=Description(
                en=reg_info.get("description_en", ""),
                zh=reg_info.get("description_zh", "")
            ),
            address_offset=reg_info.get("address_offset", 0),
            size=reg_info.get("size", 4),
            access=reg_info.get("access", "read-write"),
            reset_value=reg_info.get("reset_value", 0),
            fields=fields,
        )

    def _extract_relevant_text(self, full_text: str, keyword: str, context_chars: int = 2000) -> str:
        idx = full_text.lower().find(keyword.lower())
        if idx < 0:
            return full_text[:context_chars * 2]
        
        start = max(0, idx - context_chars // 2)
        end = min(len(full_text), idx + len(keyword) + context_chars // 2)
        return full_text[start:end]

    def _extract_relevant_tables(self, tables_md: str, keyword: str, max_tables: int = 5) -> str:
        tables = tables_md.split("\n\n")
        relevant = []
        keyword_lower = keyword.lower()
        for t in tables:
            if keyword_lower in t.lower():
                relevant.append(t)
                if len(relevant) >= max_tables:
                    break
        return "\n\n".join(relevant)

    def _resolve_base_addresses(self, doc: StructuredPdfDocument, peripherals: List[Peripheral]):
        if not peripherals:
            return

        memory_chapters = doc.find_chapters_by_keywords([
            "Memory map", "memory map", "存储器映射", "地址映射",
            "Register boundary", "register boundary",
        ])

        search_text = ""
        for ch in memory_chapters[:3]:
            search_text += doc.get_subtree_text(ch.chapter_id, max_chars=8000) + "\n"

        if not search_text.strip():
            first_text = doc.get_subtree_text(doc.chapter_tree[0].chapter_id if doc.chapter_tree else "", max_chars=10000)
            search_text = first_text

        if not search_text.strip():
            self._report_warning("base_addr", "未找到基地址相关内容")
            return

        system_prompt = """你是一位芯片手册分析专家，擅长从芯片数据手册中提取外设基地址。
请严格按照JSON格式输出，不要任何解释文字。

基地址来源：
1. Memory map（存储器映射）表格
2. Register boundary（寄存器边界）表格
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
            result = self.llm.chat_json(system_prompt, user_prompt, use_cache=True)
            addr_map = {
                item["peripheral"]: item["base_address_dec"]
                for item in result.get("base_addresses", [])
            }

            found_count = 0
            for periph in peripherals:
                if periph.name in addr_map:
                    periph.base_address = addr_map[periph.name]
                    found_count += 1
                else:
                    for alias, addr in addr_map.items():
                        if periph.name.rstrip('x').rstrip('s') in alias or alias in periph.name:
                            periph.base_address = addr
                            found_count += 1
                            break
            
            self._report("base_addr", 0.88, f"找到 {found_count}/{len(peripherals)} 个外设的基地址")
        except LLMError as e:
            self._report_warning("base_addr", f"基地址提取失败: {format_error_for_user(e)}")

    def _hybrid_verify(self, doc: StructuredPdfDocument, peripherals: List[Peripheral]):
        from extractors.pdf_to_svd_json import PdfToSvdJsonExtractor
        
        missing_periphs = [p for p in peripherals if not p.registers]
        if not missing_periphs:
            return
        
        self._report("hybrid_verify", 0.92, f"用正则补充{len(missing_periphs)}个空外设...")
        
        try:
            extractor = PdfToSvdJsonExtractor()
            regex_result = extractor.extract(doc.pdf_path)
            
            regex_periph_map = {p.name.lower(): p for p in regex_result.peripherals}
            
            for periph in missing_periphs:
                key = periph.name.lower()
                if key in regex_periph_map:
                    regex_p = regex_periph_map[key]
                    periph.registers = regex_p.registers
                    periph.base_address = regex_p.base_address or periph.base_address
        except Exception as e:
            self._report_warning("hybrid_verify", f"正则补充失败: {e}")

    def _build_svd_json(
        self,
        doc: StructuredPdfDocument,
        device_info: Dict[str, Any],
        peripherals: List[Peripheral],
    ) -> SvdJsonDocument:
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

    def _build_empty_svd(
        self,
        doc: StructuredPdfDocument,
        device_info: Dict[str, Any],
    ) -> SvdJsonDocument:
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
            peripherals=[],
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

    def get_llm_stats(self) -> Dict[str, Any]:
        return self.llm.get_stats()
