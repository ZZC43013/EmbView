"""
LLM 提取器 - 将 PDF 解析结果通过 LLM 转化为结构化芯片数据
与 PDF 解析层解耦，输入是 ParsedDocument，输出是 ChipDescription
"""
from __future__ import annotations

import re
import concurrent.futures
from typing import List, Dict, Optional, Tuple
from pathlib import Path

from extractors.pdf_parser import ParsedDocument, ChapterNode
from llm.client import LLMClient
from llm.prompts import (
    chapter_locate_prompt,
    register_extract_prompt,
    relation_infer_prompt,
    interaction_infer_prompt,
    config_sequence_prompt,
    chip_info_prompt,
)
from app.models.chip_model import (
    ChipDescription,
    ChipInfo,
    Peripheral,
    Register,
    BitField,
    ConfigRelations,
    PeripheralDependency,
    RegisterInteraction,
    ConfigSequence,
    ConfigStep,
    ExtractionMetadata,
)


class LLMExtractor:
    def __init__(self, llm_client: LLMClient):
        self.llm = llm_client
        self.warnings: List[str] = []
        self.tokens_used = 0

    def extract_chip(self, doc: ParsedDocument) -> ChipDescription:
        self.warnings = []
        self.tokens_used = 0

        print(f"  [提取] 芯片信息...", flush=True)
        chip_info = self._extract_chip_info(doc)
        print(f"  [提取] 芯片: {chip_info.name}", flush=True)

        print(f"  [提取] 定位外设章节...", flush=True)
        peripherals_info = self._locate_peripherals(doc)
        print(f"  [提取] 找到 {len(peripherals_info)} 个外设", flush=True)

        print(f"  [提取] 并行提取外设寄存器... (线程数: 3)", flush=True)
        peripherals = self._extract_peripherals_parallel(doc, peripherals_info)

        print(f"  [提取] 配置关系...", flush=True)
        config_relations = self._extract_relations(doc, peripherals)
        print(f"  [提取] 依赖: {len(config_relations.peripheral_dependencies)}, "
              f"联动: {len(config_relations.register_interactions)}, "
              f"序列: {len(config_relations.config_sequences)}", flush=True)

        metadata = ExtractionMetadata(
            source_file=Path(doc.pdf_path).name,
            llm_model=self.llm.config.model,
            total_tokens_used=self.tokens_used,
            extraction_steps=[
                "pdf_parse",
                "chip_info",
                "peripheral_locate",
                "register_extract",
                "relation_infer",
            ],
            warnings=self.warnings,
            confidence=self._calc_confidence(peripherals),
        )

        return ChipDescription(
            chip=chip_info,
            peripherals=peripherals,
            config_relations=config_relations,
            metadata=metadata,
        )

    def _extract_chip_info(self, doc: ParsedDocument) -> ChipInfo:
        first_text = ""
        for block in doc.text_blocks[:200]:
            first_text += block.text + "\n"
            if len(first_text) > 4000:
                break

        system, user = chip_info_prompt(first_text)
        try:
            data = self.llm.chat_json(system, user, max_tokens=1000)
            self.tokens_used += self._last_tokens()
            return ChipInfo(**data)
        except Exception as e:
            self.warnings.append(f"芯片信息提取失败: {e}")
            return ChipInfo(name=Path(doc.pdf_path).stem)

    def _locate_peripherals(self, doc: ParsedDocument) -> List[Dict]:
        toc = doc.get_toc_text(max_level=2)
        if not toc:
            self.warnings.append("未找到章节树，无法定位外设")
            return []

        system, user = chapter_locate_prompt(toc)
        try:
            data = self.llm.chat_json(system, user, max_tokens=12000)
            self.tokens_used += self._last_tokens()
            return data.get("peripherals", [])
        except Exception as e:
            self.warnings.append(f"外设章节定位失败: {e}")
            return []

    def _extract_peripheral(
        self, doc: ParsedDocument, periph_info: Dict
    ) -> Optional[Peripheral]:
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
            chapter_text = chapter_text[:15000]
        if len(tables_md) > 10000:
            tables_md = tables_md[:10000]

        system, user = register_extract_prompt(
            peripheral_name=name_normalized,
            peripheral_desc=chapter.title,
            chapter_text=chapter_text,
            tables_markdown=tables_md,
        )

        try:
            data = self.llm.chat_json(system, user, max_tokens=12000)
            self.tokens_used += self._last_tokens()
        except Exception as e:
            # JSON 修复失败，尝试分块提取
            print(f"  [提取] {name_normalized} 首次提取失败，尝试分块...", flush=True)
            registers = self._extract_peripheral_chunked(doc, chapter, reg_chapters, name_normalized)
            if registers:
                base_addr = self._find_base_address(doc, name_normalized)
                return Peripheral(
                    name=name_normalized,
                    base_address=base_addr,
                    description=chapter.title,
                    group=group or None,
                    registers=registers,
                )
            self.warnings.append(f"外设 {name_normalized} 寄存器提取失败: {e}")
            return None

        regs_data = data.get("registers", [])
        registers = []
        for rd in regs_data:
            try:
                reg = self._parse_register(rd)
                registers.append(reg)
            except Exception as e:
                self.warnings.append(f"{name_normalized} 寄存器 {rd.get('name','?')} 解析失败: {e}")

        base_addr = self._find_base_address(doc, name_normalized)

        return Peripheral(
            name=name_normalized,
            base_address=base_addr,
            description=chapter.title,
            group=group or None,
            registers=registers,
        )

    def _extract_peripheral_chunked(
        self, doc: ParsedDocument, chapter: ChapterNode, reg_chapters: List[ChapterNode], name: str
    ) -> List[Register]:
        """分块提取寄存器，适用于大章节导致 JSON 截断的情况。"""
        if reg_chapters:
            full_text = ""
            full_tables = ""
            for rc in reg_chapters:
                full_text += self._get_chapter_text(doc, rc) + "\n"
                full_tables += self._get_chapter_tables_md(doc, rc) + "\n\n"
        else:
            full_text = self._get_chapter_text(doc, chapter)
            full_tables = self._get_chapter_tables_md(doc, chapter)

        # 分成两半
        mid = len(full_text) // 2
        # 在 mid 附近找换行符
        split_pos = full_text.rfind('\n', 0, mid)
        if split_pos < 0:
            split_pos = mid

        chunk1_text = full_text[:split_pos]
        chunk2_text = full_text[split_pos:]
        mid_t = len(full_tables) // 2
        split_pos_t = full_tables.rfind('\n', 0, mid_t)
        if split_pos_t < 0:
            split_pos_t = mid_t
        chunk1_tables = full_tables[:split_pos_t]
        chunk2_tables = full_tables[split_pos_t:]

        all_registers = []

        for i, (chunk_text, chunk_tables) in enumerate([(chunk1_text, chunk1_tables), (chunk2_text, chunk2_tables)]):
            if len(chunk_text) > 12000:
                chunk_text = chunk_text[:12000]
            if len(chunk_tables) > 8000:
                chunk_tables = chunk_tables[:8000]

            system, user = register_extract_prompt(
                peripheral_name=name,
                peripheral_desc=f"{chapter.title} (part {i+1}/2)",
                chapter_text=chunk_text,
                tables_markdown=chunk_tables,
            )

            try:
                data = self.llm.chat_json(system, user, max_tokens=12000)
                self.tokens_used += self._last_tokens()
                regs_data = data.get("registers", [])
                for rd in regs_data:
                    try:
                        reg = self._parse_register(rd)
                        all_registers.append(reg)
                    except Exception as e:
                        self.warnings.append(f"{name} 寄存器 {rd.get('name','?')} 解析失败: {e}")
                print(f"  [提取] {name} 分块{i+1}/2: {len(regs_data)} 个寄存器", flush=True)
            except Exception as e:
                self.warnings.append(f"{name} 分块{i+1}/2 提取失败: {e}")

        # 去重（按寄存器名称）
        seen = set()
        unique = []
        for reg in all_registers:
            if reg.name not in seen:
                seen.add(reg.name)
                unique.append(reg)

        return unique

    def _extract_peripherals_parallel(
        self, doc: ParsedDocument, peripherals_info: List[Dict]
    ) -> Dict[str, Peripheral]:
        peripherals = {}
        valid_info = [p for p in peripherals_info if p.get("name")]

        def extract_one(p_info: Dict) -> Optional[Peripheral]:
            name = p_info.get("name", "")
            try:
                periph = self._extract_peripheral(doc, p_info)
                if periph:
                    print(f"  [提取] {name}: {len(periph.registers)} 个寄存器", flush=True)
                    return periph
            except Exception as e:
                self.warnings.append(f"并行提取 {name} 失败: {e}")
            return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
            future_to_info = {executor.submit(extract_one, p_info): p_info for p_info in valid_info}
            for future in concurrent.futures.as_completed(future_to_info):
                periph = future.result()
                if periph:
                    peripherals[periph.name] = periph

        print(f"  [提取] 并行提取完成，共 {len(peripherals)} 个外设", flush=True)
        return peripherals

    def _normalize_peripheral_name(self, name: str) -> str:
        patterns = [
            r"^(TIM[0-9]+(?:\s+and\s+TIM[0-9]+)?)\b",
            r"^(SPI[0-9]+)\b",
            r"^(I2C[0-9]+)\b",
            r"^(USART[0-9]+)\b",
            r"^(UART[0-9]+)\b",
            r"^(CAN[0-9]+)\b",
            r"^(ADC[0-9]+)\b",
            r"^(DAC[0-9]+)\b",
            r"^(GPIO[ABCDEFGH])\b",
            r"^(AFIO)\b",
            r"^(RCC)\b",
            r"^(NVIC)\b",
            r"^(EXTI)\b",
            r"^(DMA[0-9]?)\b",
            r"^(PWR)\b",
            r"^(BKP)\b",
            r"^(CRC)\b",
            r"^(RTC)\b",
            r"^(IWDG)\b",
            r"^(WWDG)\b",
            r"^(FSMC)\b",
            r"^(SDIO)\b",
            r"^(ETH)\b",
            r"^(USB)\b",
            r"^(OTG_FS)\b",
        ]
        for pat in patterns:
            m = re.match(pat, name, re.IGNORECASE)
            if m:
                return m.group(1).strip()

        # 处理 "GPIO/AFIO" 或 "GPIO and AFIO" 等组合名称
        slash_split = re.split(r"[/]", name)
        if len(slash_split) > 1:
            first = slash_split[0].strip()
            for pat in patterns:
                m = re.match(pat, first, re.IGNORECASE)
                if m:
                    return m.group(1).strip()
            if first.isupper():
                return first

        clean = re.sub(r"[()]", "", name)
        parts = clean.split()
        if len(parts) > 0:
            if parts[0].isupper():
                return parts[0]
        return name.strip()

    def _find_register_subchapters(
        self, doc: ParsedDocument, parent_chapter: ChapterNode, periph_name: str
    ) -> List[ChapterNode]:
        result = []
        keywords = ["registers", f"{periph_name} registers", "register map"]

        def search(node):
            for child in node.children:
                title_lower = child.title.lower()
                if any(k.lower() in title_lower for k in keywords):
                    result.append(child)
                search(child)

        search(parent_chapter)

        if not result and parent_chapter.children:
            for child in parent_chapter.children:
                if "register" in child.title.lower():
                    result.append(child)

        return result

    def _find_base_address(self, doc: ParsedDocument, periph_name: str) -> Optional[int]:
        # 构建搜索变体：GPIO -> GPIOA, GPIOB, GPIOx 等
        name_variants = [periph_name]
        if periph_name in ("GPIO", "SPI", "I2C", "USART", "UART", "CAN", "TIM", "ADC", "DAC"):
            name_variants.extend([
                periph_name + "A", periph_name + "B", periph_name + "C",
                periph_name + "D", periph_name + "E", periph_name + "F",
                periph_name + "x", periph_name + "1", periph_name + "2",
                periph_name + "3", periph_name + "4",
            ])

        # 尝试多个章节标题
        mem_map_chapter = None
        for title_kw in ["Memory map", "memory map", "register boundary", "address map", "Register boundary"]:
            mem_map_chapter = doc.get_chapter_by_title(title_kw)
            if mem_map_chapter:
                break

        search_texts = []
        if mem_map_chapter:
            search_texts.append(self._get_chapter_text(doc, mem_map_chapter))
            search_texts.append(self._get_chapter_tables_md(doc, mem_map_chapter))

        # 也搜索所有文本块
        all_text = "\n".join(b.text for b in doc.text_blocks)
        search_texts.append(all_text)

        for text in search_texts:
            for variant in name_variants:
                # 模式1: 地址在前，名称在后 (0x40010800 GPIOA)
                pat1 = re.compile(
                    r"(0x[0-9A-Fa-f]{8})\s*[-\s:]+?\s*" + re.escape(variant) + r"\b",
                    re.IGNORECASE,
                )
                m = pat1.search(text)
                if m:
                    return int(m.group(1), 16)
                # 模式2: 名称在前，地址在后 (GPIOA 0x40010800)
                pat2 = re.compile(
                    re.escape(variant) + r"\b\s*[-\s:]+?\s*(0x[0-9A-Fa-f]{8})",
                    re.IGNORECASE,
                )
                m = pat2.search(text)
                if m:
                    return int(m.group(1), 16)

        return None

    def _parse_register(self, rd: Dict) -> Register:
        offset_str = str(rd.get("offset", "0x00"))
        if offset_str.lower() in ("none", "null", "", "nan"):
            offset = 0
        elif offset_str.startswith(("0x", "0X")):
            offset = int(offset_str, 16)
        else:
            try:
                offset = int(offset_str)
            except ValueError:
                offset = 0

        access_val = rd.get("access")
        if access_val is None or str(access_val).strip().lower() in ("none", "null", ""):
            access = "RW"
        else:
            access_str = str(access_val).strip().lower()
            access_map = {
                "ro": "RO", "read-only": "RO", "readonly": "RO", "r": "RO",
                "wo": "WO", "write-only": "WO", "writeonly": "WO", "w": "WO",
                "rw": "RW", "read/write": "RW", "readwrite": "RW",
            }
            if access_str in access_map:
                access = access_map[access_str]
            elif any(k in access_str for k in ("rc_w1", "r_w1", "rw1", "read_clear", "write1", "w1c")):
                access = "mixed"
            else:
                access = "RW"

        reset_val = rd.get("reset_value")
        if reset_val is not None and str(reset_val).strip().lower() not in ("none", "null", "", "nan"):
            if isinstance(reset_val, str):
                reset_val = reset_val.strip().replace(" ", "")
                # 处理含 X 的复位值（如 0x0000XX83），将 X 替换为 0
                reset_val = reset_val.replace("X", "0").replace("x", "0")
                if reset_val.startswith(("0x", "0X")):
                    try:
                        reset_value = int(reset_val, 16)
                    except ValueError:
                        reset_value = None
                else:
                    try:
                        reset_value = int(reset_val)
                    except ValueError:
                        reset_value = None
            else:
                reset_value = int(reset_val)
        else:
            reset_value = None

        bitfields = []
        for bfd in rd.get("bitfields", []):
            bits = bfd.get("bits", [0, 0])
            if bits is None:
                bits = [0, 0]
            if isinstance(bits, int):
                bits = [bits, bits]
            if isinstance(bits, list) and len(bits) == 1:
                bits = [bits[0], bits[0]]
            if not isinstance(bits, list) or len(bits) < 2:
                bits = [0, 0]
            try:
                bit_lo = int(bits[0])
                bit_hi = int(bits[1])
            except (ValueError, TypeError):
                bit_lo, bit_hi = 0, 0

            enum_vals = bfd.get("enum_values")
            if enum_vals and isinstance(enum_vals, dict):
                enum_str_keys = {str(k): str(v) for k, v in enum_vals.items()}
            else:
                enum_str_keys = None

            bf_reset = bfd.get("reset_value")
            if bf_reset is not None and str(bf_reset).strip().lower() not in ("none", "null", "", "nan"):
                try:
                    bf_reset = int(bf_reset)
                except (ValueError, TypeError):
                    bf_reset = None
            else:
                bf_reset = None

            bf_access_val = bfd.get("access")
            if bf_access_val is None or str(bf_access_val).strip().lower() in ("none", "null", ""):
                bf_access = "RW"
            else:
                bf_access_str = str(bf_access_val).strip().lower()
                if bf_access_str in access_map:
                    bf_access = access_map[bf_access_str]
                elif any(k in bf_access_str for k in ("rc_w1", "r_w1", "rw1", "read_clear", "write1", "w1c")):
                    bf_access = "mixed"
                else:
                    bf_access = "RW"

            bitfields.append(BitField(
                name=bfd.get("name", "UNKNOWN"),
                bits=[bit_lo, bit_hi],
                description=str(bfd.get("description") or ""),
                access=bf_access,
                reset_value=bf_reset,
                enum_values=enum_str_keys,
            ))

        width_val = rd.get("width", 32)
        if width_val is None or str(width_val).strip().lower() in ("none", "null", ""):
            width_val = 32
        try:
            width_val = int(width_val)
        except (ValueError, TypeError):
            width_val = 32

        return Register(
            name=rd.get("name", "UNKNOWN"),
            offset=offset,
            description=str(rd.get("description") or ""),
            access=access,
            reset_value=reset_value,
            width=width_val,
            bitfields=bitfields,
        )

    def _extract_relations(
        self, doc: ParsedDocument, peripherals: Dict[str, Peripheral]
    ) -> ConfigRelations:
        deps = self._extract_dependencies(doc, peripherals)
        interactions = self._extract_interactions(doc, peripherals)
        sequences = self._extract_sequences(doc, peripherals)

        return ConfigRelations(
            peripheral_dependencies=deps,
            register_interactions=interactions,
            config_sequences=sequences,
        )

    def _extract_dependencies(
        self, doc: ParsedDocument, peripherals: Dict[str, Peripheral]
    ) -> List[PeripheralDependency]:
        periph_summary = ""
        for name, p in peripherals.items():
            reg_names = [r.name for r in p.registers[:10]]
            periph_summary += f"- {name} ({p.group or '?'}): {p.description}"
            if reg_names:
                periph_summary += f" [寄存器: {', '.join(reg_names)}]"
            if p.base_address:
                periph_summary += f" @0x{p.base_address:08X}"
            periph_summary += "\n"

        rcc_text = ""
        rcc_chapter = doc.get_chapter_by_title("RCC") or doc.get_chapter_by_title("Reset and clock")
        if rcc_chapter:
            rcc_text = self._get_chapter_text(doc, rcc_chapter)[:10000]
            rcc_tables = self._get_chapter_tables_md(doc, rcc_chapter)[:5000]
            rcc_text = rcc_text + "\n\n" + rcc_tables

        system, user = relation_infer_prompt(
            peripherals_summary=periph_summary,
            rcc_content=rcc_text,
        )

        try:
            data = self.llm.chat_json(system, user, max_tokens=8000)
            self.tokens_used += self._last_tokens()
            # 处理 LLM 返回裸数组的情况
            if isinstance(data, list):
                deps_list = data
            else:
                deps_list = data.get("peripheral_dependencies", [])
            result = []
            for dd in deps_list:
                try:
                    result.append(PeripheralDependency(**dd))
                except Exception as e:
                    self.warnings.append(f"依赖关系解析失败: {e}")
            return result
        except Exception as e:
            self.warnings.append(f"外设依赖关系提取失败: {e}")
            return []

    def _extract_interactions(
        self, doc: ParsedDocument, peripherals: Dict[str, Peripheral]
    ) -> List[RegisterInteraction]:
        all_interactions = []
        for name, periph in peripherals.items():
            chapter = doc.get_chapter_by_title(name)
            if not chapter:
                continue
            chapter_text = self._get_chapter_text(doc, chapter)[:6000]

            system, user = interaction_infer_prompt(name, chapter_text)
            try:
                data = self.llm.chat_json(system, user, max_tokens=6000)
                self.tokens_used += self._last_tokens()
                if isinstance(data, list):
                    inter_list = data
                else:
                    inter_list = data.get("interactions", [])
                for idata in inter_list:
                    try:
                        all_interactions.append(RegisterInteraction(**idata))
                    except Exception:
                        pass
            except Exception as e:
                self.warnings.append(f"{name} 联动关系提取失败: {e}")

        return all_interactions

    def _extract_sequences(
        self, doc: ParsedDocument, peripherals: Dict[str, Peripheral]
    ) -> List[ConfigSequence]:
        sequences = []
        for name, periph in peripherals.items():
            chapter = doc.get_chapter_by_title(name)
            if not chapter:
                continue
            chapter_text = self._get_chapter_text(doc, chapter)[:6000]

            system, user = config_sequence_prompt(chapter_text, name)
            try:
                data = self.llm.chat_json(system, user, max_tokens=6000)
                self.tokens_used += self._last_tokens()
                if isinstance(data, list):
                    seq_list = data
                else:
                    seq_list = data.get("sequences", [])
                for sd in seq_list:
                    try:
                        steps = []
                        for s in sd.get("steps", []):
                            steps.append(ConfigStep(**s))
                        sequences.append(ConfigSequence(
                            name=sd["name"],
                            description=sd.get("description", ""),
                            purpose=sd.get("purpose"),
                            steps=steps,
                        ))
                    except Exception as e:
                        self.warnings.append(f"配置序列解析失败: {e}")
            except Exception as e:
                self.warnings.append(f"{name} 配置序列提取失败: {e}")

        return sequences

    def _get_chapter_text(self, doc: ParsedDocument, chapter: ChapterNode) -> str:
        lines = []
        for page_num in range(chapter.page_start, chapter.page_end + 1):
            for block in doc.get_blocks_by_page(page_num):
                lines.append(block.text)
        return "\n".join(lines)

    def _get_chapter_tables_md(self, doc: ParsedDocument, chapter: ChapterNode) -> str:
        parts = []
        for page_num in range(chapter.page_start, chapter.page_end + 1):
            for tbl in doc.get_tables_by_page(page_num):
                md = tbl.to_markdown()
                if md:
                    parts.append(md)
        return "\n\n".join(parts)

    def _last_tokens(self) -> int:
        if self.llm.last_response:
            return self.llm.last_response.total_tokens
        return 0

    def _calc_confidence(self, peripherals: Dict) -> float:
        if not peripherals:
            return 0.0
        total_regs = sum(len(p.registers) for p in peripherals.values())
        if total_regs == 0:
            return 0.3
        warning_penalty = min(len(self.warnings) * 0.05, 0.3)
        return max(0.5, 0.95 - warning_penalty)
