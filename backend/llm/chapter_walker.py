"""
章节树遍历器 - 让 Agent 自主在文本树上循环遍历，发现外设并提取

核心思想：完全不预设任何关键词、基地址表、外设名模式。
所有判断（什么是外设、什么是内存映射、什么该跳过、寄存器位域、
基地址关联）全部由 LLM 阅读章节内容后自主决定。

厂商无关：STM32 / GD32 / ESP32 / NXP 用同一套遍历逻辑，
差异由 LLM 的语义理解来吸收，人类不写任何厂商专属规则。
"""
from __future__ import annotations

from typing import List, Dict, Any, Tuple, Optional, Callable

from extractors.structured_pdf import StructuredPdfDocument, ChapterIndex


class ChapterWalker:
    """遍历章节树，自主发现外设章节

    使用方式：
        walker = ChapterWalker(llm, report_callback)
        periph_queue, mem_map_ids, chapter_types = walker.walk(doc)
        # periph_queue: [{name, group, chapter_id, chapter_title, ...}]
        # mem_map_ids: ["ch_005", ...]  供基地址提取用
        # chapter_types: {"ch_001": "intro", "ch_009": "peripheral", ...}
    """

    # 每批标题判断的最大节点数（控制单次 LLM token 量）
    BATCH_SIZE = 25
    # 遍历最大层级（太深的章节不太可能是外设顶层）
    MAX_WALK_LEVEL = 4

    def __init__(self, llm: Any, report_callback: Optional[Callable] = None):
        self._llm = llm
        self._report = report_callback or (lambda *a: None)

    def walk(
        self, doc: StructuredPdfDocument,
        vendor_hints: Optional[Dict[str, str]] = None,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, List[str]], Dict[str, str]]:
        """按层级广度优先遍历章节树，每层批量 LLM 判断

        策略：
        1. 从顶层章节开始，所有节点都交给 LLM 判断类型（不预设关键词）
        2. LLM 判断为 peripheral → 收集到队列，不展开子节点
        3. LLM 判断为 register_group / memory_map / unknown → 展开子节点进入下一层
        4. LLM 判断为 intro → 跳过（也展开，因为 intro 子节可能是正文外设）
        5. LLM 判断为 pinout / interrupt / clock / dma → 收集到资源章节表，展开子节点
        6. 重复直到没有待处理节点

        Args:
            doc: 结构化PDF文档
            vendor_hints: 厂商提示（可选，来自 VendorProfile.prompt_hints，可为空）

        Returns:
            (peripheral_queue, resource_chapters, chapter_types)
            - peripheral_queue: [{name, group, chapter_id, ...}]
            - resource_chapters: {"pinout": [...], "interrupt": [...], "clock": [...],
                                 "dma": [...], "memory_map": [...]}
            - chapter_types: {chapter_id: node_type}
        """
        peripheral_queue: List[Dict[str, Any]] = []
        chapter_types: Dict[str, str] = {}

        # 资源类章节收集：pinout / interrupt / clock / dma / memory_map
        resource_chapters: Dict[str, List[str]] = {
            "pinout": [],
            "interrupt": [],
            "clock": [],
            "dma": [],
            "memory_map": [],
            "flash": [],
            "boot": [],
            "power": [],
        }

        # 当前层待处理节点
        current_level: List[ChapterIndex] = list(doc.chapter_tree)
        total_llm_calls = 0
        level_idx = 0

        while current_level:
            level_idx += 1
            next_level: List[ChapterIndex] = []

            # 过滤已处理和超层级的节点
            to_process = [
                n for n in current_level
                if n.chapter_id not in chapter_types and n.level <= self.MAX_WALK_LEVEL
            ]
            if not to_process:
                current_level = next_level
                continue

            self._report(
                "chapter_walk", 0,
                f"层级{level_idx}：{len(to_process)}个节点待LLM判断",
            )

            # 分批交给 LLM 判断（不预设任何规则）
            for i in range(0, len(to_process), self.BATCH_SIZE):
                batch = to_process[i:i + self.BATCH_SIZE]
                total_llm_calls += 1
                classified = self._llm_classify_batch(batch, vendor_hints)
                batch_map = {n.chapter_id: n for n in batch}

                for cid, info in classified.items():
                    node = batch_map.get(cid)
                    if node is None:
                        continue
                    node_type = info.get("node_type", "unknown")
                    chapter_types[node.chapter_id] = node_type
                    node.node_type = node_type

                    if node_type == "peripheral":
                        peripheral_queue.append({
                            "name": info.get("name", node.title),
                            "group": info.get("group", "Other"),
                            "chapter_id": node.chapter_id,
                            "chapter_title": node.title,
                            "chapter_level": node.level,
                            "page_start": node.page_start + 1,
                            "template_for": info.get("template_for", ""),
                        })
                        # peripheral 不展开子节点（子节点是寄存器描述，由阶段3提取）
                    elif node_type in resource_chapters:
                        # 资源类章节（pinout / interrupt / clock / dma / memory_map）
                        resource_chapters[node_type].append(node.chapter_id)
                        next_level.extend(node.children)  # 可能有子章节，继续展开
                    else:
                        # register_group / intro / unknown → 展开子节点
                        # intro 也展开，因为目录等 intro 的子节点可能是正文外设章节
                        next_level.extend(node.children)

            current_level = next_level

        self._report(
            "chapter_walk", 1.0,
            f"遍历完成：{len(chapter_types)}节点，"
            f"发现{len(peripheral_queue)}个外设，"
            f"资源章节：pinout={len(resource_chapters['pinout'])} "
            f"interrupt={len(resource_chapters['interrupt'])} "
            f"clock={len(resource_chapters['clock'])} "
            f"dma={len(resource_chapters['dma'])} "
            f"memory_map={len(resource_chapters['memory_map'])} "
            f"flash={len(resource_chapters['flash'])} "
            f"boot={len(resource_chapters['boot'])} "
            f"power={len(resource_chapters['power'])}，"
            f"LLM调用{total_llm_calls}次",
        )
        return peripheral_queue, resource_chapters, chapter_types

    def _llm_classify_batch(
        self,
        nodes: List[ChapterIndex],
        vendor_hints: Optional[Dict[str, str]],
    ) -> Dict[str, Dict[str, Any]]:
        """LLM 批量判断节点类型，不预设任何规则

        Returns: {chapter_id: {"node_type": "...", "name": "...", ...}}
        """
        if not nodes:
            return {}

        # 构造节点列表文本（含标题+预览，让 LLM 看到实际内容而非只看标题）
        node_lines = []
        for i, node in enumerate(nodes):
            preview = (node.text_preview or "")[:200].replace("\n", " ")
            node_lines.append(
                f"[{i + 1}] 层级{node.level} 标题: \"{node.title}\""
                f"  内容预览: \"{preview}\""
            )
        nodes_text = "\n".join(node_lines)

        hint_text = ""
        if vendor_hints and vendor_hints.get("chapter_walk"):
            hint_text = f"\n补充提示: {vendor_hints['chapter_walk']}"

        system_prompt = """你是一位芯片手册结构分析专家，正在逐章翻阅一本芯片数据手册的目录。
你需要根据每个章节的标题和内容预览，自主判断该章节的类型。

判断标准（由你根据内容自行决定，不依赖任何预设关键词）：
- peripheral: 该章节直接描述一个具体外设（如某厂商的 GPIO/USART/SPI/Timer，或任何具有寄存器定义的功能模块），通常包含该外设的寄存器列表
- register_group: 该章节是一组同类外设的容器/总览（如 "Timers"），其子章节才是具体外设实例
- memory_map: 该章节包含内存映射表、Flash/RAM 地址范围、寄存器地址边界表、或地址分配表
- pinout: 该章节描述引脚定义、引脚排布、封装引脚图、引脚复用功能表
- interrupt: 该章节描述中断向量表、NVIC 配置、中断优先级、外部中断
- clock: 该章节描述时钟树、RCC 时钟控制、时钟源配置、PLL 配置
- dma: 该章节描述 DMA 控制器、DMA 通道映射、DMA 请求映射
- flash: 该章节描述 Flash 存储器的扇区/页组织、写保护、选项字节、Flash 擦除编程
- boot: 该章节描述启动模式、BOOT 配置、启动内存映射
- power: 该章节描述低功耗模式、Sleep/Stop/Standby、电源管理、功耗控制
- intro: 前言、概述、电气特性、封装信息（非引脚定义部分）、修订历史等非功能性内容
- unknown: 无法判断

判断时请阅读"内容预览"，它包含该章节的实际文本片段，比标题更能反映章节性质。

如果是 peripheral，还需提取：
- name: 外设实例名称（直接从内容中识别，如 GPIOA、USART1；如果是通用模板用 GPIOx、USARTx；如果是 ESP32 的 IO_MUX 就写 IO_MUX）
- group: 外设分组（根据内容自行归类，如 GPIO、Timer、UART、SPI、I2C、ADC、System、DMA、Connectivity、Clock、Debug）
- template_for: 如果是模板外设（代表一组实例），填写模板名；否则留空

只输出JSON数组，不要解释。"""

        user_prompt = f"""请判断以下{len(nodes)}个章节的类型：{hint_text}

章节列表:
{nodes_text}

输出JSON数组，每个元素对应一个章节（顺序一致）:
[
  {{"node_type": "peripheral", "name": "GPIOx", "group": "GPIO", "template_for": "GPIOx"}},
  {{"node_type": "register_group"}},
  {{"node_type": "intro"}}
]

只输出JSON，不要解释。"""

        try:
            result = self._llm.chat_json(system_prompt, user_prompt)
            # chat_json 可能返回 list 或 dict
            if isinstance(result, list):
                items = result
            elif isinstance(result, dict):
                # 可能包在某个 key 里
                items = result.get("chapters", result.get("results", result.get("items", [])))
                if not isinstance(items, list):
                    items = [result]
            else:
                items = []

            # 用 chapter_id 做 key（ChapterIndex 不可哈希）
            classified = {}
            for i, node in enumerate(nodes):
                if i < len(items) and isinstance(items[i], dict):
                    classified[node.chapter_id] = items[i]
                else:
                    classified[node.chapter_id] = {"node_type": "unknown"}
            return classified

        except Exception as e:
            self._report("chapter_walk", 0, f"LLM批量分类失败({len(nodes)}节点): {e}，标记为unknown")
            return {node.chapter_id: {"node_type": "unknown"} for node in nodes}
