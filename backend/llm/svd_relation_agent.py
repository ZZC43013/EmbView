#!/usr/bin/env python3
"""
SVD 关联分析 Agent

在 SVD XML 解析完成后，通过 LLM Agent 进行智能关联分析：
1. 总线拓扑推理（AHB/APB1/APB2 归属）
2. 外设间依赖关系（如 USART→DMA→GPIO）
3. 功能相似性关联（如 TIM2/TIM3/TIM4）
4. 中断共享关联
5. 中文描述增强（为关联关系生成中英文说明）

使用 ReliableLLM 封装，支持重试/缓存/超时。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Any, Callable

sys.path.insert(0, str(Path(__file__).parent.parent / "extractors"))

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('llm', 'relation_agent')
        except Exception:
            import logging
            _log = logging.getLogger('embview.llm.relation_agent')
    return _log

from svd_json_schema import (
    SvdJsonDocument, Peripheral, PeripheralRelation, BusTopology,
    Description, PeripheralGroup,
)


# 地址区间 → 总线映射（STM32F1 系列）
# SVD 不直接包含总线信息，通过地址区间推断
BUS_ADDRESS_RANGES = [
    # (起始地址, 结束地址, 总线名, 总线类型)
    (0x40000000, 0x40007FFF, "APB1", "APB"),
    (0x40010000, 0x40013FFF, "APB2", "APB"),
    (0x40018000, 0x5003FFFF, "AHB",  "AHB"),
    (0x60000000, 0x6FFFFFFF, "FSMC", "AHB"),
    (0xE0000000, 0xE00FFFFF, "Cortex-M", "Core"),
]


def infer_bus_from_address(base_address: int) -> tuple:
    """根据基地址推断总线归属"""
    for start, end, bus_name, bus_type in BUS_ADDRESS_RANGES:
        if start <= base_address <= end:
            return bus_name, bus_type
    return "Unknown", "Unknown"


# 已知的总线描述
BUS_DESC = {
    "APB1": {"en": "Advanced Peripheral Bus 1 (low-speed, up to 36MHz)", "zh": "低速外设总线 (最高36MHz)"},
    "APB2": {"en": "Advanced Peripheral Bus 2 (high-speed, up to 72MHz)", "zh": "高速外设总线 (最高72MHz)"},
    "AHB": {"en": "Advanced High-performance Bus (system bus, up to 72MHz)", "zh": "高性能系统总线 (最高72MHz)"},
    "FSMC": {"en": "Flexible Static Memory Controller bus", "zh": "灵活静态存储器控制器总线"},
    "Cortex-M": {"en": "Cortex-M internal peripherals (NVIC, SCB, etc.)", "zh": "Cortex-M 内核外设 (NVIC, SCB 等)"},
    "Unknown": {"en": "Unknown bus", "zh": "未知总线"},
}


class SvdRelationAgent:
    """SVD 关联分析 Agent"""

    def __init__(
        self,
        llm=None,
        progress_callback: Optional[Callable[[str, float, str], None]] = None,
    ):
        """
        Args:
            llm: ReliableLLM 实例。如果为 None，则只做规则推理，不做 LLM 分析。
            progress_callback: 进度回调 (step, progress, message)
        """
        self.llm = llm
        self._progress = progress_callback or (lambda step, pct, msg: None)

    def analyze(self, doc: SvdJsonDocument) -> SvdJsonDocument:
        """
        对 SvdJsonDocument 进行关联分析，原地填充 relations 和 bus_topology。

        流程:
        1. 规则推理：总线拓扑 + 基础关联
        2. LLM 增强：依赖关系 + 功能相似 + 中文描述（如果 llm 可用）
        """
        self._progress("bus_topology", 0.1, "推理总线拓扑...")
        doc.bus_topology = self._infer_bus_topology(doc.peripherals)

        self._progress("relations", 0.3, "推理基础关联关系...")
        relations = self._infer_basic_relations(doc.peripherals)

        if self.llm is not None:
            self._progress("llm_relations", 0.5, "Agent 深度关联分析...")
            llm_relations = self._llm_analyze_relations(doc)
            relations.extend(llm_relations)

            self._progress("llm_desc", 0.8, "Agent 生成中文描述...")
            self._llm_enhance_group_descriptions(doc)

        # 去重
        doc.relations = self._deduplicate_relations(relations)

        self._progress("done", 1.0, f"关联分析完成: {len(doc.relations)} 条关系, {len(doc.bus_topology)} 条总线")
        return doc

    # ========== 规则推理 ==========

    def _infer_bus_topology(self, peripherals: List[Peripheral]) -> List[BusTopology]:
        """根据外设基地址推断总线拓扑"""
        bus_map: Dict[str, List[str]] = {}

        for p in peripherals:
            bus_name, bus_type = infer_bus_from_address(p.base_address)
            bus_map.setdefault(bus_name, []).append(p.name)

        result = []
        for bus_name, members in sorted(bus_map.items()):
            bus_type = "Core" if bus_name == "Cortex-M" else (
                "AHB" if bus_name in ("AHB", "FSMC") else "APB"
            )
            desc = BUS_DESC.get(bus_name, BUS_DESC["Unknown"])
            result.append(BusTopology(
                bus_name=bus_name,
                bus_type=bus_type,
                peripherals=sorted(members),
                description=Description(en=desc["en"], zh=desc["zh"]),
            ))

        return result

    def _infer_basic_relations(self, peripherals: List[Peripheral]) -> List[PeripheralRelation]:
        """规则推理基础关联"""
        relations = []

        # 1. instance_of 关联（同类实例）
        for p in peripherals:
            if p.instance_of:
                relations.append(PeripheralRelation(
                    source=p.name,
                    target=p.instance_of,
                    relation_type="similar_function",
                    description=Description(
                        en=f"{p.name} is an instance of {p.instance_of}",
                        zh=f"{p.name} 是 {p.instance_of} 的一个实例",
                    ),
                ))

        # 2. derived_from 关联（SVD 继承）
        for p in peripherals:
            if p.derived_from:
                relations.append(PeripheralRelation(
                    source=p.name,
                    target=p.derived_from,
                    relation_type="derived_from",
                    description=Description(
                        en=f"{p.name} inherits register definitions from {p.derived_from}",
                        zh=f"{p.name} 继承自 {p.derived_from} 的寄存器定义",
                    ),
                ))

        # 3. 共享中断关联
        interrupt_map: Dict[str, List[str]] = {}
        for p in peripherals:
            for irq in p.interrupts:
                if irq.value > 0:
                    irq_key = f"IRQ_{irq.value}"
                    interrupt_map.setdefault(irq_key, []).append(p.name)

        for irq_key, periphs in interrupt_map.items():
            if len(periphs) > 1:
                for i in range(len(periphs)):
                    for j in range(i + 1, len(periphs)):
                        relations.append(PeripheralRelation(
                            source=periphs[i],
                            target=periphs[j],
                            relation_type="shares_interrupt",
                            description=Description(
                                en=f"Shares interrupt {irq_key}",
                                zh=f"共享中断 {irq_key}",
                            ),
                        ))

        return relations

    # ========== LLM 深度分析 ==========

    def _llm_analyze_relations(self, doc: SvdJsonDocument) -> List[PeripheralRelation]:
        """通过 LLM 分析外设间依赖关系和功能关联"""
        # 准备外设摘要（只发关键信息，省 token）
        periph_summary = []
        for p in doc.peripherals:
            reg_names = [r.name for r in p.registers[:8]]  # 只取前8个寄存器名
            irq_names = [i.name for i in p.interrupts]
            periph_summary.append({
                "name": p.name,
                "group": p.group_name,
                "base_address": hex(p.base_address),
                "registers": reg_names,
                "interrupts": irq_names,
                "desc_en": p.description.en[:80] if p.description.en else "",
            })

        system_prompt = """你是嵌入式系统专家。分析芯片外设之间的关联关系。
根据外设名称、寄存器列表、中断和地址，推理以下类型的关联:
- depends_on: A 依赖 B 才能工作（如 SPI 需要 GPIO 引脚, DAC 需要 RCC 时钟使能）
- shares_dma: A 和 B 都可能使用同一个 DMA 通道
- similar_function: A 和 B 功能相似（如 USART1 和 USART2）
- clock_dependency: A 的时钟由 B (通常是 RCC) 控制

只输出确定的关系，不要猜测。输出 JSON 格式。"""

        user_prompt = f"""芯片: {doc.device.name}
外设列表 ({len(periph_summary)} 个):

{json.dumps(periph_summary, ensure_ascii=False, indent=2)}

请分析这些外设之间的关联关系，输出 JSON:
{{{{
  "relations": [
    {{{{
      "source": "外设名",
      "target": "外设名",
      "relation_type": "depends_on | shares_dma | similar_function | clock_dependency",
      "description_zh": "中文说明"
    }}}}
  ]
}}}}

最多输出 30 条最重要的关系。"""

        try:
            result = self.llm.chat_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=0.1,
            )

            relations = []
            for r in result.get("relations", []):
                source = r.get("source", "")
                target = r.get("target", "")
                rtype = r.get("relation_type", "")
                desc_zh = r.get("description_zh", "")

                if source and target and rtype:
                    relations.append(PeripheralRelation(
                        source=source,
                        target=target,
                        relation_type=rtype,
                        description=Description(
                            en=f"{source} {rtype} {target}",
                            zh=desc_zh,
                        ),
                    ))

            return relations

        except Exception as e:
            _get_log().warning("LLM 关联分析失败: %s", e, exc_info=True)
            return []

    def _llm_enhance_group_descriptions(self, doc: SvdJsonDocument) -> None:
        """通过 LLM 增强分组描述（补充中文说明）"""
        if not doc.groups:
            return

        groups_needing_desc = [g for g in doc.groups if not g.description.zh]
        if not groups_needing_desc:
            return

        group_info = [{"name": g.name, "members": g.members[:10]} for g in groups_needing_desc]

        system_prompt = "你是嵌入式专家。为外设分组生成简洁的中文描述。"
        user_prompt = f"""为以下外设分组生成中文描述:

{json.dumps(group_info, ensure_ascii=False, indent=2)}

输出 JSON:
{{{{
  "descriptions": [
    {{{{"name": "分组名", "zh": "中文描述"}}}}
  ]
}}}}"""

        try:
            result = self.llm.chat_json(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                temperature=0.1,
            )

            desc_map = {d["name"]: d["zh"] for d in result.get("descriptions", [])}
            for g in groups_needing_desc:
                if g.name in desc_map:
                    g.description.zh = desc_map[g.name]

        except Exception as e:
            _get_log().warning("LLM 分组描述增强失败: %s", e, exc_info=True)

    # ========== 工具方法 ==========

    def _deduplicate_relations(self, relations: List[PeripheralRelation]) -> List[PeripheralRelation]:
        """去重：相同 source+target+type 只保留一条"""
        seen = set()
        result = []
        for r in relations:
            key = (r.source, r.target, r.relation_type)
            if key not in seen:
                seen.add(key)
                result.append(r)
        return result
