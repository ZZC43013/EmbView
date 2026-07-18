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
import concurrent.futures
from typing import Dict, List, Optional, Any, Callable
from pathlib import Path

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('llm', 'agent_team')
        except Exception:
            import logging
            _log = logging.getLogger('embview.llm.agent_team')
    return _log

from reliable_llm import ReliableLLM, LLMError, format_error_for_user

from extractors.svd_json_schema import (
    SvdJsonDocument, Device, Peripheral, Register, Field,
    EnumeratedValue, Description, Interrupt,
    Package, Pin, PinAlternateFunction,
    MemoryRegion, GlobalInterrupt, DmaChannel, ClockTree, ClockSource,
    BusTopology, FlashSector, ClockEnableBit, BootMode, PowerMode,
    PeripheralGroup, PeripheralRelation, AddressBlock,
)
from extractors.structured_pdf import (
    StructuredPdfDocument, ChapterIndex,
    parse_to_structured, get_cache_dir
)


class LangChainAgentTeam:
    def __init__(
        self,
        llm_model: str = "",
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
        self._chapter_types: Dict[str, str] = {}  # walker 章节类型映射
        self._resource_chapters: Dict[str, List[str]] = {
            "pinout": [],
            "interrupt": [],
            "clock": [],
            "dma": [],
            "memory_map": [],
        }  # walker 发现的各类资源章节 ID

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
        log = _get_log()
        log_msg = f"[{step}] {message}"
        if level == "warning":
            log.warning(log_msg)
        elif level == "error":
            log.error(log_msg)
        else:
            log.info(log_msg)

    def _report_warning(self, step: str, message: str):
        self.warnings.append(message)
        self._report(step, -1, message, "warning")

    def extract(self, pdf_path: str) -> SvdJsonDocument:
        """旧接口：从 PDF 路径端到端提取（保持兼容）"""
        self.warnings = []
        self.logs = []
        self._chapter_types = {}
        self._resource_chapters = {
            "pinout": [], "interrupt": [], "clock": [], "dma": [], "memory_map": [],
            "flash": [], "boot": [], "power": [],
        }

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

        return self.extract_from_structured(struct_doc)

    def extract_from_structured(self, struct_doc: StructuredPdfDocument) -> SvdJsonDocument:
        """新接口：接受已解析的 StructuredPdfDocument，避免重复解析 PDF"""
        self._report("device_info", 0.20, "正在提取芯片基本信息...")
        device_info = self._extract_device_info(struct_doc)
        self._report("device_info", 0.25, f"芯片信息: {device_info.get('name', '未知')}")

        # 阶段2：文本树遍历，自主发现外设和资源章节（ChapterWalker）
        # 优先用 walker（厂商无关），失败时回退到旧的关键词预筛
        peripheral_locations = self._locate_peripherals_via_walker(struct_doc)
        self._peripheral_locations = peripheral_locations

        if not peripheral_locations:
            self._report_warning("periph_locate", "未找到外设章节，返回空结果")
            return self._build_empty_svd(struct_doc, device_info)

        self._report("periph_extract", 0.35, "正在并行提取外设寄存器...")
        peripherals = self._extract_peripherals_parallel(struct_doc, peripheral_locations)
        self._report("periph_extract", 0.72, f"完成{len(peripherals)}个外设提取")

        self._report("base_addr", 0.72, "正在提取基地址...")
        self._resolve_base_addresses(struct_doc, peripherals)
        self._report("base_addr", 0.78, "基地址提取完成")

        # 资源提取阶段：内存映射 / 引脚 / 中断 / DMA / 时钟 / 总线拓扑
        memory_regions = self._extract_memory_map(struct_doc)
        packages = self._extract_pinouts(struct_doc)
        interrupts = self._extract_interrupts(struct_doc)
        dma_channels = self._extract_dma_channels(struct_doc)
        clock_tree = self._extract_clock_tree(struct_doc, peripherals)
        bus_topology = self._extract_bus_topology(struct_doc, peripherals)

        # 新增资源提取：Flash扇区 / 时钟使能位 / 启动模式 / 低功耗模式 / 外设关系
        flash_sectors = self._extract_flash_sectors(struct_doc)
        clock_enable_bits = self._extract_clock_enable_bits(struct_doc, peripherals)
        boot_modes = self._extract_boot_modes(struct_doc)
        power_modes = self._extract_power_modes(struct_doc)
        relations = self._extract_peripheral_relations(struct_doc, peripherals)

        if self.use_hybrid_mode:
            self._report("hybrid_verify", 0.92, "正在执行混合验证...")
            self._hybrid_verify(struct_doc, peripherals)
            self._report("hybrid_verify", 0.95, "混合验证完成")

        # 后处理（无 LLM）：分组聚合 / 地址块 / 中断回填 / 派生检测
        device_width = (device_info or {}).get("width", 32)
        groups, _ = self._post_process(peripherals, interrupts, device_width=device_width)

        self._report("finalize", 0.95, "正在生成SVD JSON...")
        svd_doc = self._build_svd_json(
            struct_doc, device_info, peripherals,
            memory_regions=memory_regions,
            packages=packages,
            interrupts=interrupts,
            dma_channels=dma_channels,
            clock_tree=clock_tree,
            bus_topology=bus_topology,
            flash_sectors=flash_sectors,
            clock_enable_bits=clock_enable_bits,
            boot_modes=boot_modes,
            power_modes=power_modes,
            groups=groups,
            relations=relations,
        )
        total_regs = sum(len(p.registers) for p in peripherals)
        total_pins = sum(len(p.pins) for p in packages)
        total_derived = sum(1 for p in peripherals if p.derived_from)
        total_periph_irq = sum(1 for p in peripherals if p.interrupts)
        self._report("done", 1.0,
            f"提取完成：{len(peripherals)}外设({total_derived}派生), "
            f"{total_regs}寄存器, {total_pins}引脚, "
            f"{len(memory_regions)}存储区, {len(flash_sectors)}Flash扇区, "
            f"{len(interrupts)}中断({total_periph_irq}外设回填), "
            f"{len(dma_channels)}DMA通道, {len(bus_topology)}总线, "
            f"{len(clock_enable_bits)}时钟使能位, "
            f"{len(boot_modes)}启动模式, {len(power_modes)}低功耗模式, "
            f"{len(groups)}分组, {len(relations)}关系")

        return svd_doc

    def _locate_peripherals_via_walker(
        self, struct_doc: StructuredPdfDocument,
    ) -> List[Dict[str, Any]]:
        """用 ChapterWalker 遍历文本树发现外设和资源章节，失败时回退到关键词预筛"""
        self._report("periph_locate", 0.25, "正在遍历章节树，自主发现外设...")

        try:
            from llm.chapter_walker import ChapterWalker
            walker = ChapterWalker(
                llm=self.llm,
                report_callback=lambda step, p, msg: self._report("periph_locate",
                    0.25 + p * 0.08, msg),
            )
            periph_queue, resource_chapters, chapter_types = walker.walk(struct_doc)

            # 保存遍历结果供后续阶段复用
            self._chapter_types = chapter_types
            self._resource_chapters = resource_chapters

            if periph_queue:
                # 补充：如果某些外设属于 Clock / DMA / GPIO 组，
                # 它们的章节也同时作为 clock / dma / pinout 资源章节使用
                for p in periph_queue:
                    grp = (p.get("group") or "").lower()
                    cid = p.get("chapter_id")
                    if not cid:
                        continue
                    if "clock" in grp or "rcc" in grp or "reset" in grp:
                        if cid not in self._resource_chapters["clock"]:
                            self._resource_chapters["clock"].append(cid)
                    if "dma" in grp:
                        if cid not in self._resource_chapters["dma"]:
                            self._resource_chapters["dma"].append(cid)
                    if "gpio" in grp or "i/o" in grp or "io" in grp:
                        if cid not in self._resource_chapters["pinout"]:
                            self._resource_chapters["pinout"].append(cid)

                self._report("periph_locate", 0.33,
                    f"Walker发现{len(periph_queue)}个外设，"
                    f"资源章节：pinout={len(self._resource_chapters['pinout'])} "
                    f"interrupt={len(self._resource_chapters['interrupt'])} "
                    f"clock={len(self._resource_chapters['clock'])} "
                    f"dma={len(self._resource_chapters['dma'])} "
                    f"memory_map={len(self._resource_chapters['memory_map'])} "
                    f"flash={len(self._resource_chapters['flash'])} "
                    f"boot={len(self._resource_chapters['boot'])} "
                    f"power={len(self._resource_chapters['power'])}")
                return periph_queue

            # walker 没发现外设，回退到关键词预筛
            self._report_warning("periph_locate",
                "Walker未发现外设，回退到关键词预筛模式")
        except Exception as e:
            self._report_warning("periph_locate",
                f"Walker遍历失败({e})，回退到关键词预筛模式")

        # 回退：旧的关键词预筛 + LLM 批量判断
        self._chapter_types = {}
        self._resource_chapters = {
            "pinout": [], "interrupt": [], "clock": [], "dma": [], "memory_map": [],
            "flash": [], "boot": [], "power": [],
        }
        return self._locate_peripherals(struct_doc)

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
  "width": MCU数据总线位宽(整数)，如 8/16/32/64。判断依据：ARM Cortex-M系列=32，8051=8，AVR=8，STM32=32，ESP32=32，
  "description_en": "英文描述，不超过100字",
  "description_zh": "中文翻译（必须填写，不能留空）"
}}

注意：
- width是MCU的数据总线位宽，也即寄存器的默认位宽
- 手册标题或简介中的"32-bit MCU""16-bit MCU"就是width
- ARM Cortex-M0/M3/M4/M7都是32位，Cortex-A都是32/64位
- 不要因为某个外设是"16位定时器"或"8位ADC"就把width填成16或8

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

        # 外设中英文描述：英文用章节标题（清理前缀），中文由LLM翻译
        clean_en = self._clean_chapter_title(chapter_title)
        zh_desc = self._translate_peripheral_description(name_normalized, clean_en, group or "")

        return Peripheral(
            name=name_normalized,
            base_address=0,
            description=Description(
                en=clean_en,
                zh=zh_desc
            ),
            group_name=group or "",
            registers=registers,
        )

    def _clean_chapter_title(self, title: str) -> str:
        """清理章节标题前缀（如 '4 CRC calculation unit' → 'CRC calculation unit'）

        纯字符串操作，无正则。
        """
        if not title:
            return ""
        cleaned = title.strip()

        # 去除开头的章节编号（如 "4 " / "9.3.8 "）
        # 找到第一个非数字非点的字符
        idx = 0
        while idx < len(cleaned) and (cleaned[idx].isdigit() or cleaned[idx] == '.'):
            idx += 1
        if idx > 0:
            # 跳过编号后的空格
            while idx < len(cleaned) and cleaned[idx] == ' ':
                idx += 1
            cleaned = cleaned[idx:]

        # 去除 "Table N." 前缀
        if cleaned.lower().startswith('table '):
            rest = cleaned[6:]  # skip "table "
            # 跳过数字
            idx = 0
            while idx < len(rest) and (rest[idx].isdigit() or rest[idx] == '.'):
                idx += 1
            while idx < len(rest) and rest[idx] == ' ':
                idx += 1
            if idx > 0:
                cleaned = rest[idx:]

        return cleaned.strip()

    def _translate_peripheral_description(
        self, periph_name: str, en_desc: str, group: str,
    ) -> str:
        """用LLM将外设英文描述翻译为中文"""
        if not en_desc:
            return ""
        system_prompt = """你是一位嵌入式芯片手册翻译专家。请将英文外设描述翻译为简洁的中文。
请以JSON格式输出，格式为 {"zh": "中文翻译"}。不要任何解释、不要拼音、不要英文原文。"""
        user_prompt = f"""外设名称: {periph_name}
外设分组: {group}
英文描述: {en_desc}

请翻译为中文（不超过30字），以JSON格式输出:
{{"zh": "中文翻译"}}"""
        try:
            result = self.llm.chat_json(
                system_prompt,
                user_prompt,
                use_cache=True,
            )
            # LLM返回JSON，尝试解析
            if isinstance(result, dict):
                zh = result.get("zh") or result.get("translation") or result.get("中文") or ""
                if zh:
                    return str(zh).strip()
            # 如果返回的不是预期格式，取第一个字符串值
            if isinstance(result, dict):
                for v in result.values():
                    if isinstance(v, str) and v.strip():
                        return v.strip()
            return ""
        except LLMError as e:
            self._report_warning("periph_translate", f"外设 {periph_name} 翻译失败: {e}")
            return ""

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
4. 寄存器名称通常是大写字母组合，如 CRL, CRH, IDR, ODR 等
5. description_en 和 description_zh 必须同时填写：en填英文原文，zh填中文翻译
6. 如果手册中只有英文，你必须自行翻译为中文填入description_zh，不能留空
7. size是寄存器的位宽（不是字节数！），遵循CMSIS-SVD标准。ARM Cortex-M芯片寄存器通常是32位
8. 不要因为"16位定时器""8位ADC"等外设特性就把size填成16或8，寄存器size取决于总线宽度，STM32寄存器基本都是32"""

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
      "description_en": "英文描述（来自手册原文）",
      "description_zh": "中文翻译（必须填写，将英文描述翻译为中文，不能留空）",
      "access": "访问方式: read-only/read-write/write-only",
      "reset_value": 复位值十进制整数,
      "reset_mask": 复位掩码十进制整数（复位后哪些位有定义，默认4294967295即0xFFFFFFFF）,
      "size": 寄存器位宽(位)，通常是32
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
4. 位域名称通常是大写字母，如 MODE, CNF, PE 等
5. description_en 和 description_zh 必须同时填写：en填英文原文，zh填中文翻译
6. 如果手册中只有英文，你必须自行翻译为中文填入description_zh，不能留空
7. 枚举值的 description_zh 也必须填写中文翻译"""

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
        "description_en": "英文描述（来自手册原文）",
        "description_zh": "中文翻译（必须填写，将英文描述翻译为中文，不能留空）",
        "bit_offset": 起始位(从0开始的整数),
        "bit_width": 位宽(整数),
        "access": "访问方式: read-only/read-write/write-only",
        "write_constraint": "写入约束类型: none/read-only/write-only/write-1-to-clear/write-0-to-clear/write-1-to-toggle",
        "enumerated_values": [
          {{
            "name": "枚举值名称",
            "value": 十进制整数数值,
            "description_en": "英文描述",
            "description_zh": "中文翻译（必须填写，不能留空）"
          }}
        ]
      }}
    ]
  }}
}}

注意：
- write_constraint 仅在手册中明确说明该位域有特殊写入语义时填写，否则填 "none"
- 所有 description_zh 字段必须填写中文翻译，不能留空
- 只输出JSON，不要任何解释。"""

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
            size=reg_info.get("size", 32),
            access=reg_info.get("access", "read-write"),
            reset_value=reg_info.get("reset_value", 0),
            reset_mask=reg_info.get("reset_mask"),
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

        # 基地址章节来源：优先用 walker 发现的 memory_map 章节
        # 若 walker 未运行或未发现，则遍历全部章节交给 LLM 在 prompt 中自行识别
        memory_chapter_ids = self._resource_chapters.get("memory_map", [])
        memory_chapters = []
        if memory_chapter_ids:
            for cid in memory_chapter_ids:
                ch = doc._find_chapter_by_id(cid)
                if ch:
                    memory_chapters.append(ch)

        search_text = ""
        if memory_chapters:
            for ch in memory_chapters[:3]:
                search_text += doc.get_subtree_text(ch.chapter_id, max_chars=8000) + "\n"
        else:
            # walker 未发现 memory_map，取前几个大章节让 LLM 自己找地址表
            for ch in doc.chapter_tree[:5]:
                search_text += doc.get_subtree_text(ch.chapter_id, max_chars=6000) + "\n"

        if not search_text.strip():
            self._report_warning("base_addr", "未找到基地址相关内容")
            return

        system_prompt = """你是一位芯片手册分析专家，擅长从芯片数据手册中提取外设基地址。
请严格按照JSON格式输出，不要任何解释文字。

基地址来源（由你自行从内容中识别，不依赖固定关键词）：
1. 内存映射表（Memory map）中的地址范围
2. 寄存器边界表（Register boundary）中的外设边界
3. 外设章节开头标注的基地址
4. 任何包含外设名与地址对应关系的内容

你需要自主判断外设名与地址表中条目的对应关系。
例如：外设列表中的 "GPIOx" 可能对应地址表中的 "GPIOA-GPIOG" 或 "GPIO" 通用条目；
不同厂商命名方式不同，请根据语义自行匹配，不要依赖固定后缀规则。"""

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
      "peripheral": "外设名称（与外设列表中的名称一致）",
      "base_address_dec": 十进制基地址整数,
      "base_address_hex": "十六进制基地址，如0x40010800"
    }}
  ]
}}

注意：每个外设列表中的名称都应在结果中出现。如果某外设是模板（如 GPIOx 代表多个实例），
请给出该模板对应的基地址（通常是第一个实例或通用条目的地址）。

只输出JSON，不要任何解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt, use_cache=True)
            addr_map = {
                item["peripheral"]: item["base_address_dec"]
                for item in result.get("base_addresses", [])
                if isinstance(item.get("base_address_dec"), (int, float))
            }

            # 先精确匹配，再做大小写无关匹配（不使用厂商专属的 rstrip 规则）
            addr_map_lower = {k.lower(): v for k, v in addr_map.items()}
            found_count = 0
            for periph in peripherals:
                if periph.name in addr_map:
                    periph.base_address = addr_map[periph.name]
                    found_count += 1
                elif periph.name.lower() in addr_map_lower:
                    periph.base_address = addr_map_lower[periph.name.lower()]
                    found_count += 1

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
            # 优先复用已解析的 ParsedDocument，避免重复解析 PDF（LLM 模式只解析 1 次）
            if doc._parsed_doc is not None:
                regex_result = extractor.extract_from_parsed(doc._parsed_doc)
            else:
                # 缓存命中路径无 parsed_doc，回退到从路径解析（仅 1 次）
                regex_result = extractor.extract_from_pdf(doc.pdf_path)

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
        memory_regions: Optional[List[MemoryRegion]] = None,
        packages: Optional[List[Package]] = None,
        interrupts: Optional[List[GlobalInterrupt]] = None,
        dma_channels: Optional[List[DmaChannel]] = None,
        clock_tree: Optional[ClockTree] = None,
        bus_topology: Optional[List[BusTopology]] = None,
        flash_sectors: Optional[List[FlashSector]] = None,
        clock_enable_bits: Optional[List[ClockEnableBit]] = None,
        boot_modes: Optional[List[BootMode]] = None,
        power_modes: Optional[List[PowerMode]] = None,
        groups: Optional[List[PeripheralGroup]] = None,
        relations: Optional[List[PeripheralRelation]] = None,
    ) -> SvdJsonDocument:
        svd_doc = SvdJsonDocument(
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
            groups=groups or [],
            relations=relations or [],
            memory_map=memory_regions or [],
            flash_sectors=flash_sectors or [],
            packages=packages or [],
            interrupts=interrupts or [],
            dma_channels=dma_channels or [],
            clock_tree=clock_tree or ClockTree(),
            bus_topology=bus_topology or [],
            clock_enable_bits=clock_enable_bits or [],
            boot_modes=boot_modes or [],
            power_modes=power_modes or [],
        )
        return svd_doc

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

    def _get_resource_text(self, doc: StructuredPdfDocument,
                           resource_type: str, max_chars: int = 15000) -> str:
        """从 walker 标记的资源章节中提取文本；若没有则回退到全文搜索"""
        chapter_ids = self._resource_chapters.get(resource_type, [])
        text = ""
        if chapter_ids:
            for cid in chapter_ids[:3]:
                text += doc.get_subtree_text(cid, max_chars=max_chars) + "\n"
        return text

    def _extract_memory_map(self, doc: StructuredPdfDocument) -> List[MemoryRegion]:
        """从内存映射表中提取 Flash/RAM/外设等存储区域"""
        self._report("memory_map", 0.78, "正在提取内存映射...")

        chapter_ids = self._resource_chapters.get("memory_map", [])
        search_text = ""
        if chapter_ids:
            for cid in chapter_ids[:3]:
                search_text += doc.get_subtree_text(cid, max_chars=10000) + "\n"
                search_text += doc.get_subtree_tables_md(cid, max_tables=10) + "\n"

        if not search_text.strip():
            self._report_warning("memory_map", "未找到内存映射章节")
            return []

        system_prompt = """你是一位芯片手册分析专家，擅长从内存映射表中提取存储器区域信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的内存映射表内容中，提取所有存储器区域（Flash、RAM、ROM、外设寄存器空间、OTP、选项字节等）。

内容：
{search_text[:12000]}

请输出JSON对象（不要输出数组），格式如下：
{{
  "regions": [
    {{
      "name": "区域名称，如 Flash / SRAM / Peripherals / Option bytes",
      "region_type": "flash / ram / rom / peripheral / otp / option_bytes",
      "base_address": "起始地址，如 536870912 或 0x20000000",
      "size": "大小（字节数），如 65536 或 0x10000",
      "access": "read-only / write-only / read-write",
      "description_en": "英文描述",
      "description_zh": "中文描述"
    }}
  ]
}}

注意：
- base_address 和 size 可以是十进制数字或十六进制字符串
- 只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            items = result.get("regions", []) if isinstance(result, dict) else (result if isinstance(result, list) else [])
            regions = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                base = item.get("base_address", 0)
                if isinstance(base, str):
                    base = int(base, 0)
                sz = item.get("size", 0)
                if isinstance(sz, str):
                    sz = int(sz, 0)
                regions.append(MemoryRegion(
                    name=item.get("name", ""),
                    region_type=item.get("region_type", ""),
                    base_address=base,
                    size=sz,
                    access=item.get("access", "read-write"),
                    description=Description(
                        en=item.get("description_en", ""),
                        zh=item.get("description_zh", ""),
                    ),
                ))
            self._report("memory_map", 0.80, f"提取到{len(regions)}个存储区域")
            return regions
        except LLMError as e:
            self._report_warning("memory_map", f"内存映射提取失败: {format_error_for_user(e)}")
            return []

    def _extract_pinouts(self, doc: StructuredPdfDocument) -> List[Package]:
        """从引脚定义/GPIO/AFIO章节提取引脚功能和复用映射"""
        self._report("pinout", 0.80, "正在提取引脚定义...")

        # 引脚信息来源：pinout 章节 + GPIO/AFIO 外设章节
        chapter_ids = list(self._resource_chapters.get("pinout", []))
        # 补充：从外设分组中找 GPIO/AFIO 相关章节
        for p in self._peripheral_locations or []:
            grp = (p.get("group") or "").lower()
            name = (p.get("name") or "").lower()
            cid = p.get("chapter_id")
            if cid and cid not in chapter_ids:
                if "gpio" in grp or "gpio" in name or "afio" in name or "i/o" in name:
                    chapter_ids.append(cid)

        search_text = ""
        tables_text = ""
        if chapter_ids:
            for cid in chapter_ids[:4]:
                search_text += doc.get_subtree_text(cid, max_chars=8000) + "\n"
                tables_text += doc.get_subtree_tables_md(cid, max_tables=15) + "\n"

        if not search_text.strip() and not tables_text.strip():
            self._report_warning("pinout", "未找到引脚定义章节")
            return []

        combined = f"文本内容:\n{search_text[:6000]}\n\n表格内容:\n{tables_text[:10000]}"

        system_prompt = """你是一位芯片手册分析专家，擅长从GPIO和AFIO章节中提取引脚功能和复用映射信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的内容中，提取所有GPIO引脚及其复用功能。

重要提示：
- 参考手册中可能没有物理引脚号（引脚排布表在数据手册中）
- 但参考手册中有GPIO引脚名（如PA0、PB3）和它们的复用功能映射
- 请提取所有能识别到的引脚，引脚号(number)如果无法确定就填0

内容：
{combined[:16000]}

请输出JSON对象：
{{
  "packages": [
    {{
      "name": "芯片型号或默认封装名",
      "package_type": "unknown",
      "pin_count": 引脚总数（如果不确定填0）,
      "description_en": "",
      "description_zh": "",
      "pins": [
        {{
          "number": 引脚号（不确定填0）,
          "name": "引脚名，如 PA0 / PB3 / VDD / NRST",
          "pin_type": "gpio / power / ground / reset / clock / debug / analog / boot / nc",
          "port": "端口名，如 GPIOA / GPIOB，非GPIO引脚留空",
          "bit_position": 端口位号0-15（非GPIO填-1）,
          "analog_channel": "模拟通道，如 ADC1_IN0，无则留空",
          "description_en": "",
          "description_zh": "",
          "alternate_functions": [
            {{"name": "复用功能名，如 USART2_CTS", "peripheral": "所属外设，如 USART2", "function_num": 复用号, "description_en": "", "description_zh": ""}}
          ]
        }}
      ]
    }}
  ]
}}

引脚类型说明：power/ground/gpio/reset/clock/debug/analog/boot/nc

只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            pkgs_data = result.get("packages", []) if isinstance(result, dict) else []
            packages = []
            for pd in pkgs_data:
                if not isinstance(pd, dict):
                    continue
                pins = []
                for pin_data in pd.get("pins", []):
                    if not isinstance(pin_data, dict):
                        continue
                    afs = []
                    for af in pin_data.get("alternate_functions", []):
                        if not isinstance(af, dict):
                            continue
                        afs.append(PinAlternateFunction(
                            name=af.get("name", ""),
                            peripheral=af.get("peripheral", ""),
                            function_num=af.get("function_num", 0),
                            description=Description(
                                en=af.get("description_en", ""),
                                zh=af.get("description_zh", ""),
                            ),
                        ))
                    pins.append(Pin(
                        number=pin_data.get("number", 0),
                        name=pin_data.get("name", ""),
                        pin_type=pin_data.get("pin_type", "gpio"),
                        port=pin_data.get("port", ""),
                        bit_position=pin_data.get("bit_position", -1),
                        analog_channel=pin_data.get("analog_channel", ""),
                        description=Description(
                            en=pin_data.get("description_en", ""),
                            zh=pin_data.get("description_zh", ""),
                        ),
                        alternate_functions=afs,
                    ))
                if not pins:
                    continue
                packages.append(Package(
                    name=pd.get("name", ""),
                    package_type=pd.get("package_type", ""),
                    pin_count=pd.get("pin_count", len(pins)),
                    description=Description(
                        en=pd.get("description_en", ""),
                        zh=pd.get("description_zh", ""),
                    ),
                    pins=pins,
                ))
            total_pins = sum(len(p.pins) for p in packages)
            self._report("pinout", 0.84, f"提取到{len(packages)}个封装, {total_pins}个引脚")
            return packages
        except LLMError as e:
            self._report_warning("pinout", f"引脚提取失败: {format_error_for_user(e)}")
            return []

    def _extract_interrupts(self, doc: StructuredPdfDocument) -> List[GlobalInterrupt]:
        """从中断向量表中提取全局中断"""
        self._report("interrupt", 0.84, "正在提取中断向量表...")

        chapter_ids = self._resource_chapters.get("interrupt", [])
        search_text = ""
        tables_text = ""
        if chapter_ids:
            for cid in chapter_ids[:3]:
                search_text += doc.get_subtree_text(cid, max_chars=8000) + "\n"
                tables_text += doc.get_subtree_tables_md(cid, max_tables=10) + "\n"

        if not search_text.strip() and not tables_text.strip():
            self._report_warning("interrupt", "未找到中断章节")
            return []

        combined = f"文本内容:\n{search_text[:6000]}\n\n表格内容:\n{tables_text[:8000]}"

        system_prompt = """你是一位芯片手册分析专家，擅长从中断向量表中提取中断信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的中断向量表内容中，提取所有中断。

{combined[:15000]}

请输出JSON对象：
{{
  "interrupts": [
    {{
      "irq_num": 中断号（十进制数字，外部中断从0开始）,
      "name": "中断名称，如 EXTI0_IRQn",
      "peripheral": "关联外设名，如 EXTI / USART1 / DMA1_Channel1",
      "position": 在向量表中的位置,
      "description_en": "英文描述",
      "description_zh": "中文描述"
    }}
  ]
}}

只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            items = result if isinstance(result, list) else result.get("interrupts", [])
            interrupts = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                interrupts.append(GlobalInterrupt(
                    irq_num=item.get("irq_num", 0),
                    name=item.get("name", ""),
                    peripheral=item.get("peripheral", ""),
                    position=item.get("position", 0),
                    description=Description(
                        en=item.get("description_en", ""),
                        zh=item.get("description_zh", ""),
                    ),
                ))
            self._report("interrupt", 0.87, f"提取到{len(interrupts)}个中断")
            return interrupts
        except LLMError as e:
            self._report_warning("interrupt", f"中断提取失败: {format_error_for_user(e)}")
            return []

    def _extract_dma_channels(self, doc: StructuredPdfDocument) -> List[DmaChannel]:
        """从 DMA 章节中提取 DMA 通道映射"""
        self._report("dma", 0.87, "正在提取DMA通道映射...")

        chapter_ids = self._resource_chapters.get("dma", [])
        search_text = ""
        tables_text = ""
        if chapter_ids:
            for cid in chapter_ids[:3]:
                search_text += doc.get_subtree_text(cid, max_chars=8000) + "\n"
                tables_text += doc.get_subtree_tables_md(cid, max_tables=10) + "\n"

        if not search_text.strip() and not tables_text.strip():
            self._report_warning("dma", "未找到DMA章节")
            return []

        combined = f"文本内容:\n{search_text[:6000]}\n\n表格内容:\n{tables_text[:8000]}"

        system_prompt = """你是一位芯片手册分析专家，擅长从DMA请求映射表中提取DMA通道信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的DMA章节内容中，提取DMA通道与外设的映射关系（请求映射表）。

{combined[:15000]}

请输出JSON对象：
{{
  "channels": [
    {{
      "dma_name": "DMA控制器名称，如 DMA1 / DMA2",
      "channel": 通道号（数字，从1开始）,
      "request_source": "请求来源，如 SPI2_RX / USART1_TX / ADC1",
      "peripheral": "关联外设名，如 SPI2 / USART1 / ADC1",
      "direction": "peripheral_to_memory / memory_to_peripheral / memory_to_memory",
      "priority": "low / medium / high / very_high",
      "description_en": "英文描述",
      "description_zh": "中文描述"
    }}
  ]
}}

只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            items = result if isinstance(result, list) else result.get("channels", [])
            channels = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                ch = item.get("channel", 0)
                if isinstance(ch, str):
                    ch = int(ch) if ch.isdigit() else 0
                channels.append(DmaChannel(
                    dma_name=item.get("dma_name", ""),
                    channel=ch,
                    request_source=item.get("request_source", ""),
                    peripheral=item.get("peripheral", ""),
                    direction=item.get("direction", ""),
                    priority=item.get("priority", ""),
                    description=Description(
                        en=item.get("description_en", ""),
                        zh=item.get("description_zh", ""),
                    ),
                ))
            self._report("dma", 0.89, f"提取到{len(channels)}个DMA通道")
            return channels
        except LLMError as e:
            self._report_warning("dma", f"DMA提取失败: {format_error_for_user(e)}")
            return []

    def _extract_clock_tree(
        self, doc: StructuredPdfDocument, peripherals: List[Peripheral],
    ) -> ClockTree:
        """从时钟章节中提取时钟树信息"""
        self._report("clock", 0.89, "正在提取时钟树...")

        chapter_ids = self._resource_chapters.get("clock", [])
        search_text = ""
        if chapter_ids:
            for cid in chapter_ids[:3]:
                search_text += doc.get_subtree_text(cid, max_chars=10000) + "\n"
                search_text += doc.get_subtree_tables_md(cid, max_tables=10) + "\n"

        if not search_text.strip():
            self._report_warning("clock", "未找到时钟章节")
            return ClockTree()

        system_prompt = """你是一位芯片手册分析专家，擅长从时钟树章节中提取时钟配置信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        periph_names = [p.name for p in peripherals[:30]]
        periph_list_str = ", ".join(periph_names)

        user_prompt = f"""从下面的时钟树内容中，提取时钟源、总线时钟频率、以及外设时钟信息。

外设列表（用于匹配时钟使能）:
{periph_list_str}

内容：
{search_text[:12000]}

请输出JSON格式：
{{
  "sources": [
    {{"name": "HSE", "frequency": 8000000, "type": "external", "description_en": "", "description_zh": ""}},
    {{"name": "HSI", "frequency": 8000000, "type": "internal", "description_en": "", "description_zh": ""}}
  ],
  "core_clock": 72000000,
  "bus_clocks": {{
    "AHB": 72000000,
    "APB1": 36000000,
    "APB2": 72000000
  }},
  "peripheral_clocks": {{
    "GPIOA": 72000000,
    "USART1": 72000000
  }},
  "description_en": "",
  "description_zh": ""
}}

注意：
- frequency 单位是 Hz（赫兹）
- type 可选: internal / external / pll / rtc / audio
- bus_clocks 的 key 用总线名（AHB / APB1 / APB2 等）
- peripheral_clocks 的 key 用外设名（如 GPIOA, USART1）

只输出JSON，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            sources = []
            for s in result.get("sources", []):
                if not isinstance(s, dict):
                    continue
                freq = s.get("frequency", 0)
                if isinstance(freq, str):
                    freq = int(freq)
                sources.append(ClockSource(
                    name=s.get("name", ""),
                    frequency=freq,
                    type=s.get("type", ""),
                    description=Description(
                        en=s.get("description_en", ""),
                        zh=s.get("description_zh", ""),
                    ),
                ))
            bus_clocks = {}
            for k, v in result.get("bus_clocks", {}).items():
                bus_clocks[k] = int(v) if isinstance(v, (int, float)) else (int(v) if str(v).isdigit() else 0)
            periph_clocks = {}
            for k, v in result.get("peripheral_clocks", {}).items():
                periph_clocks[k] = int(v) if isinstance(v, (int, float)) else (int(v) if str(v).isdigit() else 0)
            core = result.get("core_clock", 0)
            if isinstance(core, str):
                core = int(core) if core.isdigit() else 0
            clock_tree = ClockTree(
                sources=sources,
                core_clock=core,
                bus_clocks=bus_clocks,
                peripheral_clocks=periph_clocks,
                description=Description(
                    en=result.get("description_en", ""),
                    zh=result.get("description_zh", ""),
                ),
            )
            self._report("clock", 0.92,
                f"提取到{len(sources)}个时钟源, {len(bus_clocks)}个总线时钟, {len(periph_clocks)}个外设时钟")
            return clock_tree
        except LLMError as e:
            self._report_warning("clock", f"时钟提取失败: {format_error_for_user(e)}")
            return ClockTree()

    def _extract_bus_topology(
        self, doc: StructuredPdfDocument, peripherals: List[Peripheral],
    ) -> List[BusTopology]:
        """从内存映射/总线架构章节提取总线拓扑"""
        self._report("bus_topology", 0.91, "正在提取总线拓扑...")

        # 总线拓扑信息通常在 memory_map 章节里
        chapter_ids = self._resource_chapters.get("memory_map", [])
        search_text = ""
        if chapter_ids:
            for cid in chapter_ids[:2]:
                search_text += doc.get_subtree_text(cid, max_chars=8000) + "\n"
                search_text += doc.get_subtree_tables_md(cid, max_tables=10) + "\n"

        if not search_text.strip():
            self._report_warning("bus_topology", "未找到总线架构章节")
            return []

        periph_names = [p.name for p in peripherals]

        system_prompt = """你是一位芯片手册分析专家，擅长从总线架构和内存映射章节中提取总线拓扑信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的内容中，提取总线拓扑信息（哪些外设挂在哪条总线上）。

外设列表：{", ".join(periph_names[:40])}

内容：
{search_text[:12000]}

请输出JSON对象：
{{
  "buses": [
    {{
      "bus_name": "总线名称，如 AHB / APB1 / APB2",
      "bus_type": "总线类型，如 AHB / APB",
      "peripherals": ["挂在该总线上的外设名，如 GPIOA, GPIOB, USART1"],
      "description_en": "英文描述",
      "description_zh": "中文描述"
    }}
  ]
}}

只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            buses_data = result.get("buses", []) if isinstance(result, dict) else []
            buses = []
            for bd in buses_data:
                if not isinstance(bd, dict):
                    continue
                buses.append(BusTopology(
                    bus_name=bd.get("bus_name", ""),
                    bus_type=bd.get("bus_type", ""),
                    peripherals=bd.get("peripherals", []),
                    description=Description(
                        en=bd.get("description_en", ""),
                        zh=bd.get("description_zh", ""),
                    ),
                ))
            self._report("bus_topology", 0.92, f"提取到{len(buses)}条总线")
            return buses
        except LLMError as e:
            self._report_warning("bus_topology", f"总线拓扑提取失败: {format_error_for_user(e)}")
            return []

    # ===== 后处理（无 LLM 调用，纯数据组装） =====

    def _post_process_groups(self, peripherals: List[Peripheral]) -> List[PeripheralGroup]:
        """从 peripheral.group_name 聚合成分组列表"""
        group_map: Dict[str, List[str]] = {}
        for p in peripherals:
            gname = p.group_name or "Other"
            group_map.setdefault(gname, []).append(p.name)
        groups = []
        for gname, members in group_map.items():
            groups.append(PeripheralGroup(
                name=gname,
                members=members,
            ))
        return groups

    def _post_process_address_blocks(self, peripherals: List[Peripheral]):
        """根据寄存器列表自动计算每个外设的 address_block

        注意：寄存器 size 是位宽（bit），地址块 size 是字节数，需转换。
        """
        for p in peripherals:
            if not p.registers:
                continue
            max_end = 0
            for r in p.registers:
                # size 是位宽，转字节（至少4字节，覆盖32位寄存器）
                reg_bytes = max(4, (r.size or 32) // 8)
                end = r.address_offset + reg_bytes
                if end > max_end:
                    max_end = end
            p.address_block = AddressBlock(offset=0, size=max_end, usage="registers")

    def _back_fill_peripheral_interrupts(
        self, peripherals: List[Peripheral], interrupts: List[GlobalInterrupt],
    ):
        """将全局中断表回填到每个外设的 interrupts 字段"""
        irq_map: Dict[str, List[GlobalInterrupt]] = {}
        for irq in interrupts:
            periph_name = (irq.peripheral or "").strip()
            if periph_name:
                irq_map.setdefault(periph_name, []).append(irq)

        for p in peripherals:
            # 精确匹配
            irqs = irq_map.get(p.name, [])
            # 模糊匹配：外设名包含在中断的 peripheral 字段中
            if not irqs:
                for irq_periph, irq_list in irq_map.items():
                    if p.name.lower() in irq_periph.lower() or irq_periph.lower() in p.name.lower():
                        irqs.extend(irq_list)
            if irqs:
                p.interrupts = [
                    Interrupt(name=irq.name, value=irq.irq_num,
                              description=Description(en=irq.description.en, zh=irq.description.zh))
                    for irq in irqs
                ]

    def _detect_derived_peripherals(self, peripherals: List[Peripheral]):
        """检测寄存器结构相同的外设，自动设置 derived_from / instance_of"""
        # 用寄存器名列表作为结构指纹
        struct_map: Dict[str, List[Peripheral]] = {}
        for p in peripherals:
            if not p.registers:
                continue
            fingerprint = "|".join(r.name for r in p.registers)
            struct_map.setdefault(fingerprint, []).append(p)

        for fingerprint, group in struct_map.items():
            if len(group) < 2:
                continue
            # 选第一个作为模板
            template = group[0]
            template.instance_of = template.name
            for other in group[1:]:
                other.derived_from = template.name

    def _fix_register_sizes(self, peripherals: List[Peripheral], device_width: int = 32):
        """校验并修正寄存器size字段（位宽，遵循CMSIS-SVD标准）

        size 单位为位（bit），如 8/16/32/64。
        根据：位域最大bit位置、同外设一致性、MCU位宽 判断真实位宽。
        """
        # MCU默认寄存器位宽（如32位MCU→32位）
        default_size = device_width or 32
        # 字节对齐阈值：32位MCU→4字节对齐
        align_bytes = max(1, default_size // 8)
        fixed_count = 0
        for p in peripherals:
            # 第一遍：根据位域max_bit修正过小的size
            for reg in p.registers:
                if not reg.fields:
                    continue
                max_bit = 0
                for f in reg.fields:
                    end = (f.bit_offset or 0) + (f.bit_width or 0)
                    if end > max_bit:
                        max_bit = end
                current_size = reg.size or default_size
                if max_bit > current_size:
                    # 位域用到的最高位超过当前size，向上取整到最近的常见位宽
                    if max_bit <= 8:
                        new_size = 8
                    elif max_bit <= 16:
                        new_size = 16
                    elif max_bit <= 32:
                        new_size = 32
                    elif max_bit <= 64:
                        new_size = 64
                    else:
                        new_size = ((max_bit + 7) // 8) * 8
                    self._report_warning("reg_size_fix",
                        f"寄存器 {p.name}.{reg.name} size={current_size}位 "
                        f"但位域最高到bit{max_bit-1}，修正为size={new_size}位")
                    reg.size = new_size
                    fixed_count += 1

            # 第二遍：同一外设下，如果存在size=32的寄存器，把所有size<32的统一为32
            # （同一外设的寄存器通常位宽一致，都在同一条总线上）
            sizes_in_periph = {reg.size or default_size for reg in p.registers}
            if 32 in sizes_in_periph:
                for reg in p.registers:
                    cur = reg.size or default_size
                    if cur < 32:
                        self._report_warning("reg_size_fix",
                            f"寄存器 {p.name}.{reg.name} size={cur} 与同外设其他寄存器(size=32)不一致，修正为32")
                        reg.size = 32
                        fixed_count += 1

            # 第三遍：如果外设下所有寄存器size都相同且<32，但address_offset都是4的倍数
            # （4字节对齐说明按32位总线访问，应修正为32位）
            elif sizes_in_periph and max(sizes_in_periph) < 32:
                all_aligned_4 = all(
                    (reg.address_offset or 0) % 4 == 0 for reg in p.registers
                )
                if all_aligned_4 and len(p.registers) > 1:
                    for reg in p.registers:
                        cur = reg.size or default_size
                        if cur < 32:
                            self._report_warning("reg_size_fix",
                                f"寄存器 {p.name}.{reg.name} size={cur} 但地址4字节对齐，修正为32")
                            reg.size = 32
                            fixed_count += 1

            # 第四遍：MCU位宽兜底——仅当寄存器没有位域证据时，才用MCU位宽兜底
            # （有位域的寄存器，位域已经明确指出了真实使用的位宽，不应强制修正）
            for reg in p.registers:
                cur = reg.size or default_size
                if cur < default_size and not reg.fields:
                    # 没有位域信息，且地址对齐到MCU位宽，用MCU默认位宽兜底
                    if (reg.address_offset or 0) % align_bytes == 0:
                        self._report_warning("reg_size_fix",
                            f"寄存器 {p.name}.{reg.name} size={cur} 小于MCU位宽({device_width}位)，"
                            f"无位域证据且地址对齐到{align_bytes}字节，修正为{default_size}")
                        reg.size = default_size
                        fixed_count += 1

        if fixed_count:
            self._report("reg_size_fix", 0.957,
                f"寄存器size校验：修正了 {fixed_count} 个size异常的寄存器")

    def _enforce_bilingual_descriptions(self, peripherals: List[Peripheral]):
        """双语校验：扫描所有peripheral/register/field/enumerated_value，
        对 zh 为空但 en 不为空的项，批量调用LLM补翻译"""
        # 收集所有需要补翻译的 Description 对象引用
        pending: List[Description] = []

        for p in peripherals:
            if p.description.en and not p.description.zh:
                pending.append(p.description)
            for reg in p.registers:
                if reg.description.en and not reg.description.zh:
                    pending.append(reg.description)
                for fd in reg.fields:
                    if fd.description.en and not fd.description.zh:
                        pending.append(fd.description)
                    for ev in fd.enumerated_values:
                        if ev.description.en and not ev.description.zh:
                            pending.append(ev.description)

        if not pending:
            self._report("bilingual", 0.955, "双语校验：所有描述均已包含中文，无需补翻译")
            return

        self._report("bilingual", 0.955,
            f"双语校验：发现 {len(pending)} 个描述缺失中文，正在批量补翻译...")

        # 分批调用LLM翻译（每批最多20条，避免token过长）
        BATCH_SIZE = 20
        total_translated = 0
        for batch_start in range(0, len(pending), BATCH_SIZE):
            batch = pending[batch_start:batch_start + BATCH_SIZE]
            try:
                translations = self._batch_translate([d.en for d in batch])
                for desc, zh in zip(batch, translations):
                    if zh:
                        desc.zh = zh
                        total_translated += 1
            except Exception as e:
                self._report_warning("bilingual", f"批量翻译第{batch_start//BATCH_SIZE+1}批失败: {e}")

        self._report("bilingual", 0.96,
            f"双语校验完成：补翻译 {total_translated}/{len(pending)} 条")

    def _batch_translate(self, en_texts: List[str]) -> List[str]:
        """批量翻译英文列表为中文，返回与输入等长的中文列表"""
        if not en_texts:
            return []

        # 构造带编号的输入，便于LLM返回对应顺序
        lines = []
        for i, text in enumerate(en_texts):
            # 截断过长的描述，避免token爆炸
            truncated = text[:200] if len(text) > 200 else text
            lines.append(f"[{i}] {truncated}")
        numbered_input = "\n".join(lines)

        system_prompt = """你是一位嵌入式芯片手册翻译专家。请将下列英文术语/描述翻译为简洁的中文。
严格按JSON格式输出，key为序号字符串，value为中文翻译。
只输出JSON，不要任何解释。"""
        user_prompt = f"""请翻译以下{len(en_texts)}条英文描述为中文：

{numbered_input}

输出JSON格式（key必须与输入序号一致）：
{{
  "0": "中文翻译1",
  "1": "中文翻译2",
  ...
}}

注意：
- 翻译要简洁专业，符合嵌入式领域术语习惯
- 如 "Control register" → "控制寄存器"，"Data register" → "数据寄存器"
- 只输出JSON"""

        result = self.llm.chat_json(system_prompt, user_prompt, use_cache=True)

        # 按输入顺序提取翻译结果
        translations = []
        for i in range(len(en_texts)):
            zh = ""
            if isinstance(result, dict):
                zh = result.get(str(i)) or result.get(i) or ""
            translations.append(str(zh).strip() if zh else "")
        return translations

    def _post_process(
        self, peripherals: List[Peripheral], interrupts: List[GlobalInterrupt],
        device_width: int = 32,
    ) -> tuple:
        """后处理入口：返回 (groups, relations)"""
        self._report("post_process", 0.95, "正在执行后处理（分组/地址块/中断回填/派生检测/size校验/双语校验）...")
        groups = self._post_process_groups(peripherals)
        self._post_process_address_blocks(peripherals)
        self._back_fill_peripheral_interrupts(peripherals, interrupts)
        self._detect_derived_peripherals(peripherals)
        # 寄存器size校验：根据位域最大bit位置和MCU位宽修正过小的size
        self._fix_register_sizes(peripherals, device_width=device_width)
        # 双语校验：对所有zh为空的描述批量补翻译
        self._enforce_bilingual_descriptions(peripherals)
        # relations 由 LLM 提取，这里返回空列表占位
        relations: List[PeripheralRelation] = []
        self._report("post_process", 0.96,
            f"后处理完成：{len(groups)}分组, "
            f"{sum(1 for p in peripherals if p.interrupts)}个外设有中断回填, "
            f"{sum(1 for p in peripherals if p.derived_from)}个派生外设")
        return groups, relations

    # ===== 新增 LLM 提取阶段 =====

    def _extract_flash_sectors(self, doc: StructuredPdfDocument) -> List[FlashSector]:
        """从 Flash 章节提取扇区/页组织"""
        self._report("flash", 0.96, "正在提取 Flash 扇区组织...")

        chapter_ids = self._resource_chapters.get("flash", [])
        search_text = ""
        tables_text = ""
        if chapter_ids:
            for cid in chapter_ids[:3]:
                search_text += doc.get_subtree_text(cid, max_chars=8000) + "\n"
                tables_text += doc.get_subtree_tables_md(cid, max_tables=10) + "\n"
        else:
            # 回退：从 memory_map 章节中搜索 Flash 相关内容
            for cid in self._resource_chapters.get("memory_map", [])[:2]:
                search_text += doc.get_subtree_text(cid, max_chars=6000) + "\n"
                tables_text += doc.get_subtree_tables_md(cid, max_tables=5) + "\n"

        combined = f"文本内容:\n{search_text[:8000]}\n\n表格内容:\n{tables_text[:8000]}"
        if not combined.strip():
            self._report_warning("flash", "未找到 Flash 章节内容")
            return []

        system_prompt = """你是一位芯片手册分析专家，擅长从 Flash 存储器章节中提取扇区和页的组织信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的内容中，提取 Flash 存储器的扇区/页组织信息。

内容：
{combined[:15000]}

请输出JSON对象：
{{
  "sectors": [
    {{
      "name": "扇区/页名称，如 Sector 0 / Page 0",
      "sector_type": "sector / page / block",
      "offset": 相对Flash基地址的偏移（字节数）,
      "size": 扇区大小（字节数）,
      "address": 绝对地址（如果已知）,
      "protection": "none / read_protected / write_protected / read_write_protected",
      "description_en": "英文描述",
      "description_zh": "中文描述"
    }}
  ]
}}

只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            items = result.get("sectors", []) if isinstance(result, dict) else []
            sectors = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                sectors.append(FlashSector(
                    name=item.get("name", ""),
                    sector_type=item.get("sector_type", ""),
                    offset=item.get("offset", 0),
                    size=item.get("size", 0),
                    address=item.get("address", 0),
                    protection=item.get("protection", ""),
                    description=Description(
                        en=item.get("description_en", ""),
                        zh=item.get("description_zh", ""),
                    ),
                ))
            self._report("flash", 0.96, f"提取到{len(sectors)}个Flash扇区")
            return sectors
        except LLMError as e:
            self._report_warning("flash", f"Flash扇区提取失败: {format_error_for_user(e)}")
            return []

    def _extract_clock_enable_bits(
        self, doc: StructuredPdfDocument, peripherals: List[Peripheral],
    ) -> List[ClockEnableBit]:
        """从时钟章节提取外设时钟使能位映射"""
        self._report("clock_enable", 0.96, "正在提取时钟使能位映射...")

        chapter_ids = self._resource_chapters.get("clock", [])
        search_text = ""
        tables_text = ""
        if chapter_ids:
            for cid in chapter_ids[:2]:
                search_text += doc.get_subtree_text(cid, max_chars=10000) + "\n"
                tables_text += doc.get_subtree_tables_md(cid, max_tables=15) + "\n"

        if not search_text.strip():
            self._report_warning("clock_enable", "未找到时钟章节内容")
            return []

        periph_names = [p.name for p in peripherals]
        combined = f"外设列表: {', '.join(periph_names[:40])}\n\n文本:\n{search_text[:8000]}\n\n表格:\n{tables_text[:8000]}"

        system_prompt = """你是一位芯片手册分析专家，擅长从时钟控制寄存器章节中提取外设时钟使能位的映射关系。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的时钟控制章节内容中，提取每个外设的时钟使能位信息（哪个寄存器的哪个 bit 控制哪个外设的时钟）。

内容：
{combined[:15000]}

请输出JSON对象：
{{
  "enable_bits": [
    {{
      "peripheral": "外设名，如 USART1",
      "register": "时钟使能寄存器名，如 RCC_APB2ENR",
      "bit_position": bit位置（0-31的整数）,
      "bit_name": "bit名称，如 USART1EN",
      "bus": "所在总线，如 APB2 / AHB / APB1",
      "description_en": "英文描述",
      "description_zh": "中文描述"
    }}
  ]
}}

只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            items = result.get("enable_bits", []) if isinstance(result, dict) else []
            bits = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                bits.append(ClockEnableBit(
                    peripheral=item.get("peripheral", ""),
                    register=item.get("register", ""),
                    bit_position=item.get("bit_position", 0),
                    bit_name=item.get("bit_name", ""),
                    bus=item.get("bus", ""),
                    description=Description(
                        en=item.get("description_en", ""),
                        zh=item.get("description_zh", ""),
                    ),
                ))
            self._report("clock_enable", 0.96, f"提取到{len(bits)}个时钟使能位")
            return bits
        except LLMError as e:
            self._report_warning("clock_enable", f"时钟使能位提取失败: {format_error_for_user(e)}")
            return []

    def _extract_boot_modes(self, doc: StructuredPdfDocument) -> List[BootMode]:
        """从启动模式章节提取启动配置"""
        self._report("boot", 0.97, "正在提取启动模式...")

        chapter_ids = self._resource_chapters.get("boot", [])
        search_text = ""
        if chapter_ids:
            for cid in chapter_ids[:2]:
                search_text += doc.get_subtree_text(cid, max_chars=6000) + "\n"
                search_text += doc.get_subtree_tables_md(cid, max_tables=5) + "\n"

        if not search_text.strip():
            self._report_warning("boot", "未找到启动模式章节")
            return []

        system_prompt = """你是一位芯片手册分析专家，擅长从启动配置章节中提取启动模式信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的内容中，提取芯片的启动模式信息。

内容：
{search_text[:12000]}

请输出JSON对象：
{{
  "modes": [
    {{
      "name": "启动模式名称，如 Flash boot / System memory boot",
      "mode": "flash / system_memory / sram / usb / none",
      "config": {{"BOOT0": 0, "BOOT1": 0}},
      "description_en": "英文描述",
      "description_zh": "中文描述"
    }}
  ]
}}

只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            items = result.get("modes", []) if isinstance(result, dict) else []
            modes = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                modes.append(BootMode(
                    name=item.get("name", ""),
                    mode=item.get("mode", ""),
                    config=item.get("config", {}),
                    description=Description(
                        en=item.get("description_en", ""),
                        zh=item.get("description_zh", ""),
                    ),
                ))
            self._report("boot", 0.97, f"提取到{len(modes)}种启动模式")
            return modes
        except LLMError as e:
            self._report_warning("boot", f"启动模式提取失败: {format_error_for_user(e)}")
            return []

    def _extract_power_modes(self, doc: StructuredPdfDocument) -> List[PowerMode]:
        """从低功耗章节提取低功耗模式"""
        self._report("power", 0.97, "正在提取低功耗模式...")

        chapter_ids = self._resource_chapters.get("power", [])
        search_text = ""
        if chapter_ids:
            for cid in chapter_ids[:2]:
                search_text += doc.get_subtree_text(cid, max_chars=6000) + "\n"
                search_text += doc.get_subtree_tables_md(cid, max_tables=5) + "\n"

        if not search_text.strip():
            self._report_warning("power", "未找到低功耗章节")
            return []

        system_prompt = """你是一位芯片手册分析专家，擅长从电源管理章节中提取低功耗模式信息。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""从下面的内容中，提取芯片的低功耗模式信息。

内容：
{search_text[:12000]}

请输出JSON对象：
{{
  "modes": [
    {{
      "name": "模式名称，如 Sleep / Stop / Standby",
      "mode": "sleep / stop / standby / shutdown / deep_sleep",
      "entry": "进入方式，如 WFI / WFE / SLEEPDEEP",
      "wakeup_sources": ["唤醒源列表，如 EXTI, RTC, WDGT"],
      "description_en": "英文描述",
      "description_zh": "中文描述"
    }}
  ]
}}

只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            items = result.get("modes", []) if isinstance(result, dict) else []
            modes = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                modes.append(PowerMode(
                    name=item.get("name", ""),
                    mode=item.get("mode", ""),
                    entry=item.get("entry", ""),
                    wakeup_sources=item.get("wakeup_sources", []),
                    description=Description(
                        en=item.get("description_en", ""),
                        zh=item.get("description_zh", ""),
                    ),
                ))
            self._report("power", 0.97, f"提取到{len(modes)}种低功耗模式")
            return modes
        except LLMError as e:
            self._report_warning("power", f"低功耗模式提取失败: {format_error_for_user(e)}")
            return []

    def _extract_peripheral_relations(
        self, doc: StructuredPdfDocument, peripherals: List[Peripheral],
    ) -> List[PeripheralRelation]:
        """用 LLM 推理外设间关系"""
        self._report("relation", 0.97, "正在推理外设关系...")

        periph_summary = "\n".join(
            f"- {p.name} (group={p.group_name}, base={p.base_address:#x}, {len(p.registers)}个寄存器)"
            for p in peripherals
        )

        system_prompt = """你是一位芯片架构分析专家，擅长根据外设信息推理外设之间的关联关系。
请严格按照JSON格式输出，不要任何解释文字。"""

        user_prompt = f"""根据以下外设信息，推理外设之间的关联关系。

外设列表：
{periph_summary[:8000]}

关系类型说明：
- shares_interrupt: 共享中断
- shares_dma: 共享DMA通道
- similar_function: 功能相似（如多个UART）
- depends_on: 依赖关系（如外设A需要外设B的时钟）

请输出JSON对象：
{{
  "relations": [
    {{
      "source": "源外设名",
      "target": "目标外设名",
      "relation_type": "shares_interrupt / shares_dma / similar_function / depends_on",
      "description_en": "英文描述",
      "description_zh": "中文描述"
    }}
  ]
}}

只输出JSON对象，不要解释。"""

        try:
            result = self.llm.chat_json(system_prompt, user_prompt)
            items = result.get("relations", []) if isinstance(result, dict) else []
            relations = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                relations.append(PeripheralRelation(
                    source=item.get("source", ""),
                    target=item.get("target", ""),
                    relation_type=item.get("relation_type", ""),
                    description=Description(
                        en=item.get("description_en", ""),
                        zh=item.get("description_zh", ""),
                    ),
                ))
            self._report("relation", 0.97, f"推理到{len(relations)}条外设关系")
            return relations
        except LLMError as e:
            self._report_warning("relation", f"外设关系推理失败: {format_error_for_user(e)}")
            return []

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
