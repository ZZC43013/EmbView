"""GraphRAG 模块 - 实体关系图 + 中英术语对齐

V6.3 新增。用于解决中英文跨语言检索问题：
- PDF 手册多为英文（USART/base address/register）
- 用户用中文提问（串口/基地址/寄存器）
- 传统向量检索在纯中文 query vs 纯英文 chunk 时召回率低

GraphRAG 方案：
1. 入库时用 LLM 从每个 chunk 抽取实体（外设名/寄存器名/地址/术语）
2. 构建实体关系图（belongs_to/contains/controls/synonym_of）
3. 同步建立中英术语对齐表（硬编码 + LLM 补充未知术语）
4. 图谱持久化到 data/chips/{chip}/graph.json，重启自动加载
5. 查询时从问题抽实体 → 图遍历找关联节点 → 返回相关 chunk_id 列表
6. GraphSpecialist 把这些 chunk 合并到 RAG 结果，提升跨语言召回

图节点 schema:
    {
        "id": "USART1",              # 实体名（统一用英文大写）
        "type": "peripheral",        # peripheral/register/field/address/term
        "zh": ["串口1", "异步收发器1"], # 中文别名列表
        "en": ["USART1", "usart1"],  # 英文别名列表
        "chunk_ids": ["pdf_123", ...]# 该实体出现的 chunk 列表
    }

图边 schema:
    {
        "src": "USART1",
        "dst": "CR1",
        "type": "contains",          # contains/belongs_to/controls/synonym_of
        "weight": 1.0
    }
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('rag', 'graph')
        except Exception:
            import logging
            _log = logging.getLogger('embview.rag.graph')
    return _log


# ───────────────────────── 图谱持久化路径 ─────────────────────────

def _resolve_chip_graph_path(chip_name: str) -> Path:
    """图谱持久化路径：data/chips/{chip}/graph.json"""
    try:
        from config import settings
        return settings.chips.chip_dir(chip_name) / "graph.json"
    except Exception:
        return Path(__file__).resolve().parent.parent.parent / "data" / "chips" / chip_name / "graph.json"


def _resolve_chip_term_align_path(chip_name: str) -> Path:
    """术语对齐表持久化路径：data/chips/{chip}/term_align.json"""
    try:
        from config import settings
        return settings.chips.chip_dir(chip_name) / "term_align.json"
    except Exception:
        return Path(__file__).resolve().parent.parent.parent / "data" / "chips" / chip_name / "term_align.json"


# ───────────────────────── 实体正则抽取 ─────────────────────────

# 外设名：GPIOA, USART1, TIM2, ADC1, DMA1, EXTI0, SPI1, I2C1, CAN1, USB
# V6.3.1: 后缀支持字母（GPIOA/GPIOB）或数字（USART1/TIM2），也匹配无后缀的通称（USART/TIM）
# 用 lookbehind/lookahead 代替 \b（Python 3 默认 Unicode 模式下，中文字符被当 word char，\b 在中英边界失效）
# V6.3.2: 添加 DBG（SVD 实际外设名）、FLASH/FIREWALL 大写形式（SVD 用大写）
_PERIPHERAL_PATTERN = re.compile(
    r'(?<![A-Za-z0-9_])'
    r'(AES|CAN|CRC|DAC|DBGMCU|DBG|DMA|ETH|EXTI|FIREWALL|Firewall|FLASH|Flash|FMC|GPIO|I2C|IWDG|LPTIM|LTDC|PWR|RCC|RTC|SAI|SDIO|SPI|SYSCFG|TIM|TSC|UART|USART|USB|WWDG)'
    r'([A-G]|[0-9]+)?'
    r'(?![A-Za-z])'
)
# 寄存器名：CR1, CR2, SR, DR, BRR, BSRR, MODER, OTYPER, PUPDR, IDR, ODR, AFRL, AFRH
# V6.3.1: 用 lookbehind/lookahead 代替 \b
_REGISTER_PATTERN = re.compile(
    r'(?<![A-Za-z0-9_])'
    r'(CR[1-4]|SR|DR|BRR|BSRR|MODER|OTYPER|OSPEEDR|PUPDR|IDR|ODR|LCKR|AFRL|AFRH|CFGR|CR|ISR|IFCR|CNDTR|CMAR|CPAR|CCER|CNT|PSC|ARR|SMCR|CCMR1|CCMR2|RCR|DIER|EGR|BDTR|DCR|DMAR|OR)'
    r'(?![A-Za-z0-9_])'
)
# 十六进制地址：0x40010800
# V6.3.1: 与外设/寄存器正则保持一致，用 lookbehind/lookahead 代替 \b
# （Python 3 Unicode 模式下中文是 word char，\b 在中英边界失效，如"基地址0x40010800"无法匹配）
_ADDRESS_PATTERN = re.compile(r'(?<![A-Za-z0-9_])0x[0-9A-Fa-f]{4,8}(?![A-Za-z0-9_])')


def extract_entities_from_text(text: str) -> List[Dict[str, str]]:
    """从文本中抽取实体（纯正则，无 LLM 成本）

    Returns:
        [{"name": "USART1", "type": "peripheral"}, ...]
    """
    entities = []
    seen = set()

    for m in _PERIPHERAL_PATTERN.finditer(text):
        name = m.group(0)
        if name not in seen:
            seen.add(name)
            entities.append({"name": name, "type": "peripheral"})

    for m in _REGISTER_PATTERN.finditer(text):
        name = m.group(0)
        if name not in seen:
            seen.add(name)
            entities.append({"name": name, "type": "register"})

    for m in _ADDRESS_PATTERN.finditer(text):
        addr = m.group(0)
        if addr not in seen:
            seen.add(addr)
            entities.append({"name": addr, "type": "address"})

    return entities


def extract_entities_from_query(query: str) -> List[str]:
    """从用户查询中抽取实体名（供图遍历用）

    Returns:
        ["USART1", "CR1", "0x40010800"]
    """
    entities = extract_entities_from_text(query)

    # 额外：用中文术语表反查英文缩写
    try:
        from .common import CN_TO_EN
        for cn, en in CN_TO_EN.items():
            if cn in query:
                entities.append({"name": en, "type": "term"})
    except ImportError:
        pass

    return [e["name"] for e in entities]


# ───────────────────────── LLM 实体关系抽取 ─────────────────────────

_EXTRACT_PROMPT = """你是嵌入式芯片领域的实体关系抽取专家。

从下面的文本中抽取实体和实体间关系，用于构建知识图谱。

实体类型：
- peripheral: 外设（如 GPIOA, USART1, TIM2, DMA1）
- register: 寄存器（如 CR1, SR, DR, MODER）
- field: 位域（如 CNF0, MODE0, UE）
- address: 地址（如 0x40010800）
- term: 术语/功能（如 base_address, clock_enable, interrupt）

关系类型：
- contains: A 包含 B（如 USART1 contains CR1）
- belongs_to: A 属于 B（如 CR1 belongs_to USART1，与 contains 互逆）
- controls: A 控制 B（如 RCC controls GPIOA）
- synonym_of: A 与 B 同义（如 串口 synonym_of USART）

输出严格 JSON：
{
  "entities": [{"name": "USART1", "type": "peripheral", "zh": "串口1"}, ...],
  "relations": [{"src": "USART1", "dst": "CR1", "type": "contains"}, ...]
}

只输出 JSON，不要其他内容。

文本：
{text}
"""


def llm_extract_entities(
    text: str,
    llm: Any,
    max_chars: int = 2000,
) -> Optional[Dict[str, Any]]:
    """用 LLM 从文本抽取实体和关系

    Args:
        text: 文本内容
        llm: ReliableLLM 或 ChatOpenAI 实例
        max_chars: 截断长度（控制 Token 成本）

    Returns:
        {"entities": [...], "relations": [...]} 或 None
    """
    if not llm or not text:
        return None

    # 截断
    snippet = text[:max_chars]

    # 兼容 ReliableLLM 和 ChatOpenAI
    if hasattr(llm, 'invoke') and hasattr(llm, 'chat_json'):
        # ReliableLLM
        try:
            return llm.chat_json(
                system_prompt="你是嵌入式领域的实体关系抽取专家。",
                # 提示词中含 JSON 示例花括号，不能用 str.format，
                # 否则会在真正调用 LLM 之前触发 KeyError。
                user_prompt=_EXTRACT_PROMPT.replace("{text}", snippet),
                temperature=0.1,
            )
        except Exception as e:
            _get_log().warning("LLM 实体抽取失败: %s", e)
            return None
    elif hasattr(llm, 'invoke'):
        # ChatOpenAI
        try:
            from langchain_core.messages import SystemMessage, HumanMessage
            messages = [
                SystemMessage(content="你是嵌入式领域的实体关系抽取专家。"),
                HumanMessage(content=_EXTRACT_PROMPT.replace("{text}", snippet)),
            ]
            response = llm.invoke(messages)
            output = response.content if hasattr(response, 'content') else str(response)
            from .common import parse_json_robust
            return parse_json_robust(output)
        except Exception as e:
            _get_log().warning("ChatOpenAI 实体抽取失败: %s", e)
            return None
    return None


# ───────────────────────── 术语对齐表 ─────────────────────────

def load_term_align(chip_name: str) -> Dict[str, str]:
    """加载术语对齐表：硬编码 + 芯片专属补充

    Returns:
        {中文术语: 英文术语}
    """
    # 1. 硬编码表
    from .common import CN_TO_EN
    result = dict(CN_TO_EN)

    # 2. 芯片专属补充
    path = _resolve_chip_term_align_path(chip_name)
    if path.exists():
        try:
            with open(path, 'r', encoding='utf-8') as f:
                chip_terms = json.load(f)
            if isinstance(chip_terms, dict):
                result.update(chip_terms)
        except Exception as e:
            _get_log().warning("加载芯片术语表失败 %s: %s", path, e)

    return result


def save_term_align(chip_name: str, terms: Dict[str, str]):
    """保存芯片专属术语对齐表"""
    path = _resolve_chip_term_align_path(chip_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(terms, f, ensure_ascii=False, indent=2)
        _get_log().info("芯片术语表已保存: %s (%d 条)", path.name, len(terms))
    except Exception as e:
        _get_log().error("保存术语表失败: %s", e)


def augment_term_align_with_llm(
    chip_name: str,
    chunks: List[Dict[str, Any]],
    llm: Any,
    max_chunks: int = 50,
) -> Dict[str, str]:
    """用 LLM 从 chunk 中补充未知中英术语对

    扫描 chunk 内容，用 LLM 识别硬编码表中没有的中英术语对，
    持久化到 data/chips/{chip}/term_align.json 供后续复用。

    Args:
        chip_name: 芯片名
        chunks: chunk 列表，每个含 content 字段
        llm: LLM 实例
        max_chunks: 最多扫描多少 chunk（控制成本）

    Returns:
        更新后的完整术语表
    """
    if not llm or not chunks:
        return load_term_align(chip_name)

    existing = load_term_align(chip_name)
    existing_en_values = set(existing.values())

    # 从 chunk 中抽样（取前 max_chunks 个，优先 PDF）
    pdf_chunks = [c for c in chunks if c.get("source_type") == "pdf"][:max_chunks]
    if not pdf_chunks:
        pdf_chunks = chunks[:max_chunks]

    # 批量让 LLM 抽取术语
    sample_text = "\n---\n".join(
        c.get("content", "")[:500] for c in pdf_chunks[:20]
    )

    prompt = f"""从以下嵌入式芯片手册文本中，抽取中文术语和对应的英文缩写/全称。

已有术语表（不要重复）：
{json.dumps(list(existing.items())[:30], ensure_ascii=False, indent=2)}

文本：
{sample_text}

输出 JSON 格式：
{{"中文术语1": "English Term 1", "中文术语2": "English Term 2"}}

要求：
1. 只抽取嵌入式领域专业术语（外设/寄存器/功能/模式）
2. 中英文必须是真正的同义对应
3. 不要抽取常见动词/形容词
4. 不要与已有术语表重复

只输出 JSON："""

    try:
        if hasattr(llm, 'chat_json'):
            new_terms = llm.chat_json(
                system_prompt="你是嵌入式领域的术语翻译专家。",
                user_prompt=prompt,
                temperature=0.1,
            )
        elif hasattr(llm, 'invoke'):
            from langchain_core.messages import SystemMessage, HumanMessage
            response = llm.invoke([
                SystemMessage(content="你是嵌入式领域的术语翻译专家。"),
                HumanMessage(content=prompt),
            ])
            output = response.content if hasattr(response, 'content') else str(response)
            from .common import parse_json_robust
            new_terms = parse_json_robust(output)
        else:
            new_terms = None

        if not isinstance(new_terms, dict):
            new_terms = {}

    except Exception as e:
        _get_log().warning("LLM 术语抽取失败: %s", e)
        new_terms = {}

    # 合并：过滤掉已有英文值，避免覆盖硬编码
    chip_specific = {}
    existing_path = _resolve_chip_term_align_path(chip_name)
    if existing_path.exists():
        try:
            with open(existing_path, 'r', encoding='utf-8') as f:
                chip_specific = json.load(f)
        except Exception:
            chip_specific = {}

    added = 0
    for cn, en in new_terms.items():
        if not isinstance(cn, str) or not isinstance(en, str):
            continue
        cn = cn.strip()
        en = en.strip()
        if not cn or not en:
            continue
        if cn in existing:
            continue  # 硬编码已有
        if cn in chip_specific:
            continue  # 之前已保存
        chip_specific[cn] = en
        added += 1

    if added > 0:
        save_term_align(chip_name, chip_specific)
        _get_log().info("[GraphRAG] LLM 补充 %d 条术语 → %s", added, existing_path.name)

    return load_term_align(chip_name)


# ───────────────────────── 知识图谱 ─────────────────────────

class ChipKnowledgeGraph:
    """芯片知识图谱

    节点：实体（peripheral/register/field/address/term）
    边：关系（contains/belongs_to/controls/synonym_of）

    持久化到 data/chips/{chip}/graph.json，进程重启自动加载。
    """

    def __init__(self, chip_name: str = ""):
        self.chip_name = chip_name
        self.nodes: Dict[str, Dict[str, Any]] = {}  # {entity_name: node_dict}
        self.edges: List[Dict[str, Any]] = []       # [{src, dst, type, weight}]
        self._edge_index: Dict[str, List[Dict]] = {}  # {src: [edge_dict, ...]}
        # V6.4.3: 反向边索引（dst → edges），加速 find_neighbors 的反向遍历
        self._edge_index_by_dst: Dict[str, List[Dict]] = {}
        # V6.4.3: 边去重集合，O(1) 判断是否已存在
        self._edge_dedup: set = set()
        self._loaded = False

    def load(self) -> bool:
        """从磁盘加载图谱"""
        if self._loaded:
            return True
        path = _resolve_chip_graph_path(self.chip_name)
        if not path.exists():
            return False
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            self.nodes = data.get("nodes") or {}
            self.edges = data.get("edges") or []
            # V6.4.3: 字段归一化，防止旧版本或人工编辑写入 null 导致下游崩溃
            for node in self.nodes.values():
                if not isinstance(node, dict):
                    continue
                node["zh"] = node.get("zh") or []
                node["en"] = node.get("en") or []
                node["chunk_ids"] = node.get("chunk_ids") or []
            self._rebuild_edge_index()
            self._loaded = True
            _get_log().info("[GraphRAG] 从磁盘加载图谱: %d 节点, %d 边 (chip=%s)",
                            len(self.nodes), len(self.edges), self.chip_name)
            return True
        except Exception as e:
            _get_log().warning("加载图谱失败 %s: %s", path, e)
            return False

    def save(self):
        """持久化到磁盘"""
        path = _resolve_chip_graph_path(self.chip_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump({
                    "chip_name": self.chip_name,
                    "nodes": self.nodes,
                    "edges": self.edges,
                }, f, ensure_ascii=False, indent=2)
            _get_log().info("[GraphRAG] 图谱已保存: %s (%d 节点, %d 边)",
                            path.name, len(self.nodes), len(self.edges))
        except Exception as e:
            _get_log().error("保存图谱失败: %s", e)

    def _rebuild_edge_index(self):
        """重建边索引（src → edges）和反向索引（dst → edges）"""
        self._edge_index = {}
        self._edge_index_by_dst = {}
        self._edge_dedup = set()
        for e in self.edges:
            src = e.get("src", "")
            dst = e.get("dst", "")
            etype = e.get("type", "")
            # 正向索引
            self._edge_index.setdefault(src, []).append(e)
            # 反向索引
            self._edge_index_by_dst.setdefault(dst, []).append(e)
            # 去重集合
            self._edge_dedup.add((src, dst, etype))

    def add_node(self, name: str, node_type: str = "term",
                 zh: Optional[List[str]] = None,
                 en: Optional[List[str]] = None,
                 chunk_ids: Optional[List[str]] = None):
        """添加节点（已存在则合并）"""
        name = name.strip()
        if not name:
            return

        if name in self.nodes:
            node = self.nodes[name]
            if zh:
                node_zh = node.get("zh") or []
                for z in zh:
                    if z and z not in node_zh:
                        node.setdefault("zh", []).append(z)
            if en:
                node_en = node.get("en") or []
                for e in en:
                    if e and e not in node_en:
                        node.setdefault("en", []).append(e)
            if chunk_ids:
                node_cids = node.get("chunk_ids") or []
                for cid in chunk_ids:
                    if cid and cid not in node_cids:
                        node.setdefault("chunk_ids", []).append(cid)
        else:
            self.nodes[name] = {
                "id": name,
                "type": node_type,
                "zh": list(zh or []),
                "en": list(en or [name]),
                "chunk_ids": list(chunk_ids or []),
            }

    def add_edge(self, src: str, dst: str, edge_type: str = "contains",
                 weight: float = 1.0):
        """添加边（去重）"""
        src = src.strip()
        dst = dst.strip()
        if not src or not dst or src == dst:
            return

        # 去重：O(1) 集合查找（V6.4.3 替代原 O(N) 线性扫描）
        dedup_key = (src, dst, edge_type)
        if dedup_key in self._edge_dedup:
            return

        self._edge_dedup.add(dedup_key)
        edge_dict = {
            "src": src,
            "dst": dst,
            "type": edge_type,
            "weight": weight,
        }
        self.edges.append(edge_dict)
        self._edge_index.setdefault(src, []).append(edge_dict)
        self._edge_index_by_dst.setdefault(dst, []).append(edge_dict)

    def find_node(self, name: str) -> Optional[Dict[str, Any]]:
        """查找节点（支持中英别名匹配）

        匹配优先级：
        1. 精确匹配 id
        2. 大小写不敏感匹配 id
        3. 中英别名匹配

        通称前缀展开由 find_nodes_by_prefix 专门处理，避免只返回第一个实例。
        V6.4.3: 入参做 strip，与 add_node 保持对称，避免带空格的查询命中失败
        """
        if not name:
            return None
        name = name.strip()
        if not name:
            return None

        # 1. 直接匹配
        if name in self.nodes:
            return self.nodes[name]

        # 2. 大小写不敏感匹配
        name_lower = name.lower()
        for node_id, node in self.nodes.items():
            if node_id.lower() == name_lower:
                return node
            # 3. 中英别名匹配（V6.4.3: 防御 null，用 or []）
            for alias in (node.get("zh") or []) + (node.get("en") or []):
                if alias.lower() == name_lower:
                    return node

        return None

    def find_nodes_by_prefix(self, name: str, limit: int = 20) -> List[Dict[str, Any]]:
        """前缀 + 包含匹配返回多个节点

        V6.3.1: 同时支持两种扩展模式：
        - 前缀匹配："USART" → USART1/USART2/...
        - 包含匹配："WDG" → IWDG/WWDG（WDG 是 IWDG/WWDG 的子串）

        用于图遍历时扩展通称到所有具体实例。
        """
        results: List[Dict[str, Any]] = []
        if not name or not name.isupper() or len(name) < 3 or not name.isalpha():
            return results

        seen_ids = set()
        # 1. 前缀匹配（USART → USART1）
        for node_id, node in self.nodes.items():
            if node_id.startswith(name) and len(node_id) > len(name):
                suffix = node_id[len(name):]
                if suffix and suffix[0].isalnum():
                    if node_id not in seen_ids:
                        results.append(node)
                        seen_ids.add(node_id)
                        if len(results) >= limit:
                            break
        # 2. 包含匹配（WDG → IWDG/WWDG），仅当 name 长度 >= 3 且前缀匹配未填满
        if len(results) < limit:
            for node_id, node in self.nodes.items():
                if node_id in seen_ids:
                    continue
                # name 是 node_id 的子串，且 node_id 比 name 长（避免精确匹配）
                if name in node_id and len(node_id) > len(name):
                    # 排除误匹配：要求 name 在 node_id 中要么是前缀（已处理），要么前后都是字母
                    idx = node_id.find(name)
                    if idx > 0:
                        # 前一个字符必须是字母（如 I+WDG, W+WDG），不能是数字
                        prev_char = node_id[idx - 1]
                        if prev_char.isalpha():
                            results.append(node)
                            seen_ids.add(node_id)
                            if len(results) >= limit:
                                break
        return results

    def find_neighbors(self, entity: str, max_depth: int = 1) -> List[Dict[str, Any]]:
        """图遍历：从 entity 出发，找 max_depth 跳内的邻居节点

        Args:
            entity: 起始实体名（支持中英别名）
            max_depth: 最大跳数（1=直接邻居，2=邻居的邻居）

        Returns:
            [{"node": node_dict, "depth": 1, "via_edge": edge_dict}, ...]
        """
        start_node = self.find_node(entity)
        if not start_node:
            return []

        visited = {start_node["id"]}
        result = []
        current_level = [start_node["id"]]
        depth = 0

        while depth < max_depth and current_level:
            depth += 1
            next_level = []
            for node_id in current_level:
                # 正向边
                for edge in self._edge_index.get(node_id, []):
                    dst = edge.get("dst", "")
                    if dst and dst not in visited:
                        visited.add(dst)
                        if dst in self.nodes:
                            result.append({
                                "node": self.nodes[dst],
                                "depth": depth,
                                "via_edge": edge,
                            })
                            next_level.append(dst)
                # 反向边（belongs_to 的反向就是 contains）
                # V6.4.3: 用反向索引 O(1) 查找，替代原 O(N) 全量扫描
                for edge in self._edge_index_by_dst.get(node_id, []):
                    src_id = edge.get("src", "")
                    if src_id and src_id not in visited:
                        visited.add(src_id)
                        if src_id in self.nodes:
                            result.append({
                                "node": self.nodes[src_id],
                                "depth": depth,
                                "via_edge": {**edge, "reverse": True},
                            })
                            next_level.append(src_id)
            current_level = next_level

        return result

    def find_chunks_by_entity(self, entity: str, max_depth: int = 1) -> List[str]:
        """根据实体找相关 chunk_id 列表（含邻居）

        V6.3.1: 支持前缀扩展——查 "USART" 时合并 USART1/USART2/... 的 chunk
        """
        chunk_ids: List[str] = []

        start_node = self.find_node(entity)
        if start_node:
            chunk_ids.extend(start_node.get("chunk_ids") or [])
            # 图遍历找邻居
            for neighbor in self.find_neighbors(entity, max_depth=max_depth):
                chunk_ids.extend(neighbor["node"].get("chunk_ids") or [])
        else:
            # 精确匹配失败 → 前缀扩展（如 "USART" → USART1/USART2/...）
            prefix_nodes = self.find_nodes_by_prefix(entity)
            for node in prefix_nodes:
                chunk_ids.extend(node.get("chunk_ids") or [])
                # 也取每个实例的邻居（如 USART1 contains CR1）
                for neighbor in self.find_neighbors(node["id"], max_depth=max_depth):
                    chunk_ids.extend(neighbor["node"].get("chunk_ids") or [])

        # 去重保序
        seen = set()
        uniq = []
        for cid in chunk_ids:
            if cid and cid not in seen:
                seen.add(cid)
                uniq.append(cid)
        return uniq

    def build_from_chunks(
        self,
        chunks: List[Dict[str, Any]],
        llm: Any = None,
        use_llm: bool = True,
        max_llm_chunks: int = 0,
    ) -> Dict[str, int]:
        """从 chunk 列表构建知识图谱

        Args:
            chunks: [{"id": "pdf_123", "content": "...", "source_type": "pdf", ...}]
            llm: LLM 实例（可选）
            use_llm: 是否用 LLM 抽取（False 则纯正则）
            max_llm_chunks: 本次最多调用 LLM 的 chunk 数，0 表示禁用

        Returns:
            {"nodes": N, "edges": M, "chunks_processed": K}
        """
        stats = {"nodes": 0, "edges": 0, "chunks_processed": 0}
        llm_chunks_processed = 0

        # 加载已有图谱
        self.load()

        for chunk in chunks:
            chunk_id = chunk.get("id", "")
            content = chunk.get("content", "")
            if not content:
                continue

            # 1. 正则抽取（快）
            entities = extract_entities_from_text(content)
            for ent in entities:
                name = ent["name"]
                ent_type = ent["type"]
                self.add_node(
                    name=name,
                    node_type=ent_type,
                    en=[name],
                    chunk_ids=[chunk_id] if chunk_id else None,
                )
                stats["nodes"] += 1

            # 2. 建立实体间关系（同 chunk 内的实体互相关联）
            for i, e1 in enumerate(entities):
                for e2 in entities[i+1:]:
                    if e1["type"] == "peripheral" and e2["type"] == "register":
                        self.add_edge(e1["name"], e2["name"], "contains")
                        stats["edges"] += 1
                    elif e1["type"] == "register" and e2["type"] == "peripheral":
                        self.add_edge(e1["name"], e2["name"], "belongs_to")
                        stats["edges"] += 1

            # 3. LLM 抽取（慢，可选）
            if (use_llm and llm and max_llm_chunks > 0
                    and llm_chunks_processed < max_llm_chunks and len(content) > 100):
                result = llm_extract_entities(content, llm, max_chars=1500)
                llm_chunks_processed += 1
                if result and isinstance(result, dict):
                    llm_entities = result.get("entities", [])
                    llm_relations = result.get("relations", [])

                    for ent in llm_entities:
                        name = ent.get("name", "").strip()
                        if not name:
                            continue
                        zh_list = ent.get("zh", [])
                        if isinstance(zh_list, str):
                            zh_list = [zh_list]
                        self.add_node(
                            name=name,
                            node_type=ent.get("type", "term"),
                            zh=zh_list,
                            en=[name],
                            chunk_ids=[chunk_id] if chunk_id else None,
                        )
                        stats["nodes"] += 1

                    for rel in llm_relations:
                        src = rel.get("src", "").strip()
                        dst = rel.get("dst", "").strip()
                        rel_type = rel.get("type", "contains")
                        if src and dst:
                            self.add_edge(src, dst, rel_type)
                            stats["edges"] += 1

            stats["chunks_processed"] += 1

        # 持久化
        self.save()
        # V6.4.3: 重建后清缓存，避免下游 get_graph() 拿到旧实例
        clear_graph_cache(self.chip_name)
        _get_log().info("[GraphRAG] 图谱构建完成: %d 节点, %d 边, %d chunk (chip=%s)",
                        len(self.nodes), len(self.edges), stats["chunks_processed"],
                        self.chip_name)
        return stats


# ───────────────────────── 模块级缓存 ─────────────────────────

_graph_cache: Dict[str, ChipKnowledgeGraph] = {}


def get_graph(chip_name: str) -> ChipKnowledgeGraph:
    """获取芯片图谱（带缓存）"""
    if chip_name in _graph_cache:
        return _graph_cache[chip_name]

    graph = ChipKnowledgeGraph(chip_name=chip_name)
    graph.load()
    _graph_cache[chip_name] = graph
    return graph


def clear_graph_cache(chip_name: str = ""):
    """清空图谱缓存（重建时调用）"""
    if chip_name:
        _graph_cache.pop(chip_name, None)
    else:
        _graph_cache.clear()
