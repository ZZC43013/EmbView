"""
Chip JSON Document Splitter

将 SVD JSON 文档切分成适合检索的小块，保留上下文元数据。

切分策略：
1. 外设级：每个外设作为一个独立文档块
2. 寄存器级：每个寄存器作为独立文档块（带外设上下文）
3. 全局资源级：内存映射/中断/DMA等作为独立块

每个块包含：
- content: 文本描述（用于嵌入）
- metadata: 元数据（芯片型号/外设名/资源类型等）
- id: 唯一标识符（用于去重）
"""
from __future__ import annotations

import json
import hashlib
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
from pathlib import Path


@dataclass
class ChunkMetadata:
    """文档块的元数据

    通用字段（JSON/PDF 共用）：
        chip_name: 芯片型号（JSON 切分器填充）
        chunk_type: 块类型（peripheral/register/memory_map/...）
        peripheral_name / peripheral_group / register_name: 外设与寄存器
        resource_name: 资源名称（如中断名、DMA 通道名）
        base_address: 基地址（十六进制字符串）
        source_file: 源文件路径

    PDF 专用字段（pdf_chunk_splitter 填充）：
        pdf_name: PDF 文件名
        chapter_id: 章节ID
        title: 章节标题
        page_start / page_end: 页码范围（1-indexed）
        chapter_level: 章节层级（如 "L2"）
    """
    chip_name: str = ""
    chunk_type: str = ""  # peripheral / register / memory_map / interrupt / dma / clock / flash / boot / power / group / pdf_chapter
    peripheral_name: str = ""
    peripheral_group: str = ""
    register_name: str = ""
    resource_name: str = ""
    base_address: str = ""
    source_file: str = ""
    # PDF 专用字段
    pdf_name: str = ""
    chapter_id: str = ""
    title: str = ""
    page_start: int = 0
    page_end: int = 0
    chapter_level: str = ""
    chunk_index: int = 0
    chunk_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "chip_name": self.chip_name,
            "chunk_type": self.chunk_type,
            "peripheral_name": self.peripheral_name,
            "peripheral_group": self.peripheral_group,
            "register_name": self.register_name,
            "resource_name": self.resource_name,
            "base_address": self.base_address,
            "source_file": self.source_file,
            "pdf_name": self.pdf_name,
            "chapter_id": self.chapter_id,
            "title": self.title,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "chapter_level": self.chapter_level,
            "chunk_index": self.chunk_index,
            "chunk_count": self.chunk_count,
        }


@dataclass
class DocumentChunk:
    """切分后的文档块"""
    id: str
    content: str
    metadata: ChunkMetadata

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "content": self.content,
            "metadata": self.metadata.to_dict(),
        }


class ChipJsonSplitter:
    """SVD JSON 文档切分器"""

    def __init__(
        self,
        max_register_per_chunk: int = 10,
        include_examples: bool = True,
    ):
        self.max_register_per_chunk = max_register_per_chunk
        self.include_examples = include_examples

    def split_json_file(self, json_path: str) -> List[DocumentChunk]:
        """从JSON文件切分"""
        with open(json_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return self.split_json_data(data, source_file=json_path)

    def split_json_data(
        self,
        data: Dict[str, Any],
        source_file: str = "",
    ) -> List[DocumentChunk]:
        """从已解析的JSON数据切分"""
        chunks: List[DocumentChunk] = []

        # 提取芯片基本信息
        device = data.get("device", {})
        chip_name = device.get("name", "Unknown")
        vendor = device.get("vendor", "")
        family = device.get("family", "")
        core = device.get("core", "")

        # 1. 芯片概览块（全局信息）
        overview_content = self._build_chip_overview(device, data)
        if overview_content:
            chunks.append(DocumentChunk(
                id=self._generate_id(chip_name, "overview", "", source_file),
                content=overview_content,
                metadata=ChunkMetadata(
                    chip_name=chip_name,
                    chunk_type="overview",
                    source_file=source_file,
                ),
            ))

        # 2. 外设块（每个外设一个）
        for periph in data.get("peripherals", []):
            periph_chunks = self._split_peripheral(periph, chip_name, source_file)
            chunks.extend(periph_chunks)

        # 3. 全局资源块
        chunks.extend(self._split_memory_map(data, chip_name, source_file))
        chunks.extend(self._split_interrupts(data, chip_name, source_file))
        chunks.extend(self._split_dma_channels(data, chip_name, source_file))
        chunks.extend(self._split_clock_tree(data, chip_name, source_file))
        chunks.extend(self._split_bus_topology(data, chip_name, source_file))
        chunks.extend(self._split_flash_sectors(data, chip_name, source_file))
        chunks.extend(self._split_clock_enable_bits(data, chip_name, source_file))
        chunks.extend(self._split_boot_modes(data, chip_name, source_file))
        chunks.extend(self._split_power_modes(data, chip_name, source_file))
        chunks.extend(self._split_groups(data, chip_name, source_file))
        chunks.extend(self._split_relations(data, chip_name, source_file))

        return chunks

    def _build_chip_overview(self, device: Dict, data: Dict) -> str:
        """构建芯片概览描述"""
        chip_name = device.get("name", "Unknown")
        vendor = device.get("vendor", "")
        family = device.get("family", "")
        core = device.get("core", "")
        series = device.get("series", "")

        periph_count = len(data.get("peripherals", []))
        reg_count = sum(len(p.get("registers", [])) for p in data.get("peripherals", []))
        mem_count = len(data.get("memory_map", []))
        irq_count = len(data.get("interrupts", []))
        dma_count = len(data.get("dma_channels", []))

        parts = [
            f"芯片型号：{chip_name}",
            f"厂商：{vendor}" if vendor else None,
            f"系列：{family}" if family else None,
            f"子系列：{series}" if series else None,
            f"内核：{core}" if core else None,
            "",
            f"资源统计：",
            f"- 外设数量：{periph_count}",
            f"- 寄存器总数：{reg_count}",
            f"- 存储区域：{mem_count}",
            f"- 全局中断：{irq_count}",
            f"- DMA通道：{dma_count}",
        ]

        return "\n".join(p for p in parts if p)

    def _split_peripheral(
        self,
        periph: Dict,
        chip_name: str,
        source_file: str,
    ) -> List[DocumentChunk]:
        """切分单个外设"""
        chunks: List[DocumentChunk] = []

        periph_name = periph.get("name", "")
        group_name = periph.get("group_name", "")
        base_addr = periph.get("base_address", 0)
        base_addr_hex = f"0x{base_addr:x}" if base_addr else ""

        # 外设概览块
        desc = periph.get("description", {})
        desc_en = desc.get("en", "") if isinstance(desc, dict) else str(desc)

        registers = periph.get("registers", [])
        reg_count = len(registers)

        overview_parts = [
            f"外设：{periph_name}",
            f"分组：{group_name}" if group_name else None,
            f"基地址：{base_addr_hex}" if base_addr_hex else None,
            f"描述：{desc_en}" if desc_en else None,
            f"寄存器数量：{reg_count}",
        ]

        if registers and self.include_examples:
            # 示例寄存器（前3个）
            overview_parts.append("")
            overview_parts.append("寄存器列表：")
            for reg in registers[:3]:
                reg_name = reg.get("name", "")
                reg_offset = reg.get("address_offset", 0)
                overview_parts.append(f"  - {reg_name} (偏移 0x{reg_offset:x})")
            if reg_count > 3:
                overview_parts.append(f"  ... 还有 {reg_count - 3} 个寄存器")

        overview_content = "\n".join(p for p in overview_parts if p)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "peripheral", periph_name, source_file),
            content=overview_content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="peripheral",
                peripheral_name=periph_name,
                peripheral_group=group_name,
                base_address=base_addr_hex,
                source_file=source_file,
            ),
        ))

        # 寄存器块（每个寄存器一个）
        for reg in registers:
            reg_chunk = self._build_register_chunk(
                reg, periph_name, group_name, chip_name, base_addr_hex, source_file
            )
            if reg_chunk:
                chunks.append(reg_chunk)

        return chunks

    def _build_register_chunk(
        self,
        reg: Dict,
        periph_name: str,
        group_name: str,
        chip_name: str,
        base_addr: str,
        source_file: str,
    ) -> Optional[DocumentChunk]:
        """构建寄存器文档块"""
        reg_name = reg.get("name", "")
        if not reg_name:
            return None

        offset = reg.get("address_offset", 0)
        size = reg.get("size", 32)
        access = reg.get("access", "read-write")
        reset_val = reg.get("reset_value")

        desc = reg.get("description", {})
        desc_en = desc.get("en", "") if isinstance(desc, dict) else str(desc)

        parts = [
            f"寄存器：{periph_name}.{reg_name}",
            f"所属外设：{periph_name}",
            f"偏移地址：0x{offset:x}",
            f"绝对地址：{base_addr} + 0x{offset:x}" if base_addr else None,
            f"位宽：{size} bits",
            f"访问权限：{access}",
            f"复位值：0x{reset_val:x}" if reset_val is not None else None,
            f"描述：{desc_en}" if desc_en else None,
        ]

        # 位域信息
        fields = reg.get("fields", [])
        if fields:
            parts.append("")
            parts.append("位域：")
            # 结构化查询需要完整位域，不在入库阶段丢弃第 6 个以后的字段。
            for field in fields:
                field_name = field.get("name", "")
                bit_offset = field.get("bit_offset", 0)
                bit_width = field.get("bit_width", 1)
                field_access = field.get("access", "")
                parts.append(
                    f"  - {field_name} [{bit_offset}:{bit_offset + bit_width - 1}] ({field_access})"
                )
        content = "\n".join(p for p in parts if p)

        return DocumentChunk(
            id=self._generate_id(chip_name, "register", f"{periph_name}.{reg_name}", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="register",
                peripheral_name=periph_name,
                peripheral_group=group_name,
                register_name=reg_name,
                base_address=base_addr,
                source_file=source_file,
            ),
        )

    def _split_memory_map(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分内存映射"""
        chunks: List[DocumentChunk] = []
        regions = data.get("memory_map", [])

        if not regions:
            return chunks

        parts = [f"芯片 {chip_name} 的内存映射：", ""]

        for region in regions:
            name = region.get("name", "")
            rtype = region.get("region_type", "")
            base = region.get("base_address", 0)
            size = region.get("size", 0)
            access = region.get("access", "")

            parts.append(f"- {name} ({rtype}): 0x{base:x} ~ 0x{base + size:x}, {size // 1024}KB, {access}")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "memory_map", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="memory_map",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_interrupts(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分中断向量表"""
        chunks: List[DocumentChunk] = []
        interrupts = data.get("interrupts", [])

        if not interrupts:
            return chunks

        parts = [f"芯片 {chip_name} 的中断向量表：", ""]

        for irq in interrupts[:20]:
            name = irq.get("name", "")
            irq_num = irq.get("irq_num", 0)
            periph = irq.get("peripheral", "")
            parts.append(f"- IRQ {irq_num}: {name} ({periph})")

        if len(interrupts) > 20:
            parts.append(f"... 还有 {len(interrupts) - 20} 个中断")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "interrupt", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="interrupt",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_dma_channels(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分DMA通道映射"""
        chunks: List[DocumentChunk] = []
        channels = data.get("dma_channels", [])

        if not channels:
            return chunks

        parts = [f"芯片 {chip_name} 的DMA通道映射：", ""]

        for ch in channels[:15]:
            dma_name = ch.get("dma_name", "")
            channel = ch.get("channel", 0)
            request = ch.get("request_source", "")
            periph = ch.get("peripheral", "")
            parts.append(f"- {dma_name} ch{channel}: {request} -> {periph}")

        if len(channels) > 15:
            parts.append(f"... 还有 {len(channels) - 15} 个通道")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "dma", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="dma",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_clock_tree(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分时钟树"""
        chunks: List[DocumentChunk] = []
        clock_tree = data.get("clock_tree", {})

        if not clock_tree:
            return chunks

        sources = clock_tree.get("sources", [])
        bus_clocks = clock_tree.get("bus_clocks", {})

        parts = [f"芯片 {chip_name} 的时钟树：", ""]

        if sources:
            parts.append("时钟源：")
            for src in sources:
                name = src.get("name", "")
                stype = src.get("type", "")
                freq = src.get("frequency", 0)
                freq_mhz = freq / 1e6 if freq else 0
                parts.append(f"- {name} ({stype}): {freq_mhz:.3f} MHz")

        if bus_clocks:
            parts.append("")
            parts.append("总线时钟：")
            for bus, freq in bus_clocks.items():
                freq_mhz = freq / 1e6 if freq else 0
                parts.append(f"- {bus}: {freq_mhz:.0f} MHz")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "clock", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="clock",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_bus_topology(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分总线拓扑"""
        chunks: List[DocumentChunk] = []
        topology = data.get("bus_topology", [])

        if not topology:
            return chunks

        parts = [f"芯片 {chip_name} 的总线拓扑：", ""]

        for bus in topology:
            bus_name = bus.get("bus_name", "")
            bus_type = bus.get("bus_type", "")
            peripherals = bus.get("peripherals", [])
            parts.append(f"- {bus_name} ({bus_type}): {', '.join(peripherals[:10])}")
            if len(peripherals) > 10:
                parts.append(f"  ... 还有 {len(peripherals) - 10} 个外设")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "bus_topology", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="bus_topology",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_flash_sectors(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分Flash扇区信息"""
        chunks: List[DocumentChunk] = []
        sectors = data.get("flash_sectors", [])

        if not sectors:
            return chunks

        parts = [f"芯片 {chip_name} 的Flash扇区组织：", ""]

        for sector in sectors[:10]:
            name = sector.get("name", "")
            stype = sector.get("sector_type", "")
            offset = sector.get("offset", 0)
            size = sector.get("size", 0)
            parts.append(f"- {name} ({stype}): offset=0x{offset:x}, size={size} bytes")

        if len(sectors) > 10:
            parts.append(f"... 还有 {len(sectors) - 10} 个扇区")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "flash", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="flash",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_clock_enable_bits(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分时钟使能位映射"""
        chunks: List[DocumentChunk] = []
        enable_bits = data.get("clock_enable_bits", [])

        if not enable_bits:
            return chunks

        parts = [f"芯片 {chip_name} 的外设时钟使能位：", ""]

        for bit in enable_bits[:10]:
            periph = bit.get("peripheral", "")
            reg = bit.get("register", "")
            bit_name = bit.get("bit_name", "")
            pos = bit.get("bit_position", 0)
            bus = bit.get("bus", "")
            parts.append(f"- {periph}: {reg}.{bit_name} (bit{pos}, {bus})")

        if len(enable_bits) > 10:
            parts.append(f"... 还有 {len(enable_bits) - 10} 个")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "clock_enable", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="clock_enable",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_boot_modes(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分启动模式"""
        chunks: List[DocumentChunk] = []
        modes = data.get("boot_modes", [])

        if not modes:
            return chunks

        parts = [f"芯片 {chip_name} 的启动模式：", ""]

        for mode in modes:
            name = mode.get("name", "")
            mtype = mode.get("mode", "")
            config = mode.get("config", {})
            cfg_str = ", ".join(f"{k}={v}" for k, v in config.items()) if config else ""
            parts.append(f"- {name} ({mtype}){': ' + cfg_str if cfg_str else ''}")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "boot", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="boot",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_power_modes(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分低功耗模式"""
        chunks: List[DocumentChunk] = []
        modes = data.get("power_modes", [])

        if not modes:
            return chunks

        parts = [f"芯片 {chip_name} 的低功耗模式：", ""]

        for mode in modes:
            name = mode.get("name", "")
            mtype = mode.get("mode", "")
            entry = mode.get("entry", "")
            wkup = mode.get("wakeup_sources", [])
            parts.append(f"- {name} ({mtype}): entry={entry}, wakeup={', '.join(wkup)}")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "power", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="power",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_groups(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分外设分组"""
        chunks: List[DocumentChunk] = []
        groups = data.get("groups", [])

        if not groups:
            return chunks

        parts = [f"芯片 {chip_name} 的外设分组：", ""]

        for group in groups:
            name = group.get("name", "")
            members = group.get("members", [])
            parts.append(f"- {name}: {', '.join(members)}")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "groups", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="groups",
                source_file=source_file,
            ),
        ))

        return chunks

    def _split_relations(self, data: Dict, chip_name: str, source_file: str) -> List[DocumentChunk]:
        """切分外设关系"""
        chunks: List[DocumentChunk] = []
        relations = data.get("relations", [])

        if not relations:
            return chunks

        parts = [f"芯片 {chip_name} 的外设关联关系：", ""]

        for rel in relations[:20]:
            source = rel.get("source", "")
            target = rel.get("target", "")
            rtype = rel.get("relation_type", "")
            parts.append(f"- {source} -> {target} ({rtype})")

        if len(relations) > 20:
            parts.append(f"... 还有 {len(relations) - 20} 个关系")

        content = "\n".join(parts)

        chunks.append(DocumentChunk(
            id=self._generate_id(chip_name, "relations", "", source_file),
            content=content,
            metadata=ChunkMetadata(
                chip_name=chip_name,
                chunk_type="relations",
                source_file=source_file,
            ),
        ))

        return chunks

    def _generate_id(self, chip_name: str, chunk_type: str, identifier: str,
                     source_file: str = "") -> str:
        """生成唯一ID

        V6.1: 加入 source_file 维度，避免多 JSON 文件（registers.json /
        pins.json / electrical.json）生成同类型空 identifier 的 chunk 时
        ID 冲突（ChromaDB add() 要求 ID 唯一）。
        """
        src_tag = Path(source_file).stem if source_file else ""
        key = f"{chip_name}:{chunk_type}:{identifier}:{src_tag}"
        return hashlib.md5(key.encode()).hexdigest()
