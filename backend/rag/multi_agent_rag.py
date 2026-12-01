"""
多Agent RAG 引擎 (V3 + V4)

V3: 三Agent架构
  - CoordinatorAgent: 问题分析、任务分解、结果汇总
  - PdfSpecialistAgent: PDF章节深度检索专家
  - JsonSpecialistAgent: JSON结构化数据查询专家

V4: 答案验证闭环
  - AnswerVerifier: 关键断言提取、多源交叉验证、置信度评分

工作流程：
  用户问题 → 协调Agent分析 → 简单问题直接路由 / 复杂问题分解
    → 专家Agent检索 → 结果汇总 → 答案验证 → 返回（含置信度）
"""
from __future__ import annotations

import os
import re
import traceback
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Generator

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('chat', 'multi_agent')
        except Exception:
            import logging
            _log = logging.getLogger('embview.chat.multi_agent')
    return _log

from langchain_openai import ChatOpenAI
from langchain_core.messages import SystemMessage, HumanMessage

from .agentic_rag import (
    PdfKnowledgeIndex,
    JsonKnowledgeIndex,
    AgentEvent,
    extract_exact_keywords,
)
from .common import (
    create_chat_openai,
    parse_json_robust,
    rewrite_query_cn_to_en,
    clean_stop_words,
)


# ───────────────────────── 数据结构 ─────────────────────────

@dataclass
class SubTask:
    """子任务"""
    agent: str          # "pdf" / "pdf_keyword" / "json" / "graph"
    query: str          # 子查询
    reason: str = ""    # 分配原因


@dataclass
class SpecialistResult:
    """专家Agent检索结果"""
    agent: str          # "pdf" / "pdf_keyword" / "json" / "graph"
    query: str
    output: str = ""    # 检索结果文本
    sources: List[Dict] = field(default_factory=list)
    top_score: float = 0.0
    success: bool = False
    evidence_count: int = 0
    retrieval_mode: str = ""
    failure_reason: str = ""


def _estimate_tokens(text: str) -> int:
    """使用中文字符约 1 token、ASCII 约 4 字符 1 token 的保守估算。"""
    cjk = sum(1 for char in text if '\u4e00' <= char <= '\u9fff')
    return cjk + max(1, (len(text) - cjk + 3) // 4)


def _truncate_to_token_budget(text: str, max_tokens: int) -> str:
    """在估算 Token 预算内保留尽可能多的完整文本。"""
    if not text or max_tokens <= 0:
        return ""
    if _estimate_tokens(text) <= max_tokens:
        return text
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        if _estimate_tokens(text[:mid]) <= max_tokens:
            low = mid
        else:
            high = mid - 1
    return text[:low].rstrip() + "\n……[已按 Token 预算截断]"


class _ContextBudget:
    """专家证据上下文预算，防止固定字符截断丢失大量信息。"""

    def __init__(self, total_tokens: int = 2600, per_item_tokens: int = 900):
        self.remaining = total_tokens
        self.per_item_tokens = per_item_tokens

    def take(self, text: str) -> str:
        allowance = min(self.remaining, self.per_item_tokens)
        if allowance <= 0:
            return ""
        value = _truncate_to_token_budget(text, allowance)
        self.remaining = max(0, self.remaining - _estimate_tokens(value))
        return value


@dataclass
class VerificationResult:
    """V4 答案验证结果"""
    confidence: float = 0.0          # 0-1
    level: str = "medium"            # high / medium / low
    assertions: List[Dict] = field(default_factory=list)  # 提取的断言
    verified_count: int = 0
    unverified_count: int = 0
    cross_verified: bool = False     # 是否多源交叉验证通过
    issues: List[str] = field(default_factory=list)


# ───────────────────────── V3: 协调Agent ─────────────────────────

class CoordinatorAgent:
    """协调Agent - 问题分析、任务分解、结果汇总"""

    ANALYZE_PROMPT = """你是一个嵌入式芯片手册查询系统的协调Agent。

你的任务是分析用户问题，决定如何分配检索任务。

分析规则：
1. 简单问题（单一事实查询，如"GPIOA基地址"）→ 直接路由到合适的专家
2. 复杂问题（多方面查询，如"GPIOA有哪些寄存器及各自作用"）→ 分解为子任务
3. 关键词查询（含明确外设名/寄存器名/型号/地址/标识符，如"USART1的CR1寄存器"、"EXTI0"、"0x40010800"）→ 同时路由到 pdf_keyword 做精确匹配

可分配的专家：
- pdf: 语义检索，擅长查找手册章节、功能描述、原理说明（带页码）
- pdf_keyword: 关键词精确匹配，擅长定位含特定外设名/寄存器名/型号/地址的章节
- json: 擅长查询精确的寄存器地址、位域定义、外设列表等结构化数据
- graph: 图谱检索，擅长中英跨语言关联（如中文问"串口"查英文"USART"）、实体关系查询

分配建议：
- 含明确标识符（如 USART1、GPIOA、CR1、EXTI0、0x40010800）→ 加 pdf_keyword
- 模糊概念/原理性问题（如"时钟树如何工作"）→ 用 pdf 语义检索
- 精确数据查询（地址/位域/寄存器列表）→ 用 json
- 含中文术语问外设/寄存器（如"串口的基地址"、"定时器配置"、"看门狗"）→ 加 graph 做跨语言检索
- 实体关系查询（如"GPIOA 有哪些寄存器"、"谁控制 GPIOA"）→ 加 graph
- 复杂问题可同时分配多个专家

输出格式（严格JSON）：
{
  "type": "simple" | "complex",
  "tasks": [
    {"agent": "pdf" | "pdf_keyword" | "json" | "graph", "query": "子查询内容", "reason": "分配原因"}
  ]
}

示例：
问题: "GPIOA基地址是多少"
输出: {"type": "simple", "tasks": [{"agent": "json", "query": "GPIOA基地址", "reason": "精确地址查询"}]}

问题: "USART1的CR1寄存器在第几页，作用是什么"
输出: {"type": "complex", "tasks": [
  {"agent": "json", "query": "USART1 CR1寄存器", "reason": "查寄存器结构"},
  {"agent": "pdf", "query": "USART1 CR1寄存器功能描述", "reason": "语义查手册作用"},
  {"agent": "pdf_keyword", "query": "USART1 CR1", "reason": "关键词精确定位含USART1和CR1的章节"},
  {"agent": "graph", "query": "USART1 CR1", "reason": "图谱找USART1和CR1的关联chunk"}
]}

问题: "串口的基地址是多少"
输出: {"type": "simple", "tasks": [
  {"agent": "graph", "query": "串口 基地址", "reason": "中文术语，图谱跨语言查USART"},
  {"agent": "json", "query": "USART基地址", "reason": "精确地址查询"}
]}

问题: "EXTI0中断怎么配置"
输出: {"type": "complex", "tasks": [
  {"agent": "pdf", "query": "EXTI0中断配置方法", "reason": "语义查配置流程"},
  {"agent": "pdf_keyword", "query": "EXTI0", "reason": "关键词定位EXTI0相关章节"},
  {"agent": "graph", "query": "EXTI0", "reason": "图谱找EXTI0关联实体"}
]}

只输出JSON，不要其他内容。"""

    AGGREGATE_PROMPT = """你是一个嵌入式芯片手册查询系统的助手。请基于以下检索结果，用自然流畅的中文回答用户问题。

回答要求：
1. **自然语言回答**：像专业工程师解答问题一样，组织通顺的语句，不要罗列检索片段
2. **只使用检索结果中的信息**：不要凭记忆编造，不要添加检索结果中没有的内容
3. **引用页码**：提到手册内容时附上页码，格式 [第N页] 或 [第N-M页]。**重要：只有标注了页码的 PDF 专家结果才能附页码；JSON/数据专家结果是结构化数据，没有页码信息，绝对不要为这些信息附页码（不要编造页码）**
4. **结构清晰**：复杂问题用分点/小标题组织，简单问题直接回答
5. **冲突标注**：不同来源信息有冲突时，明确标注差异
6. **诚实说明**：信息不完整时，明确说明哪些部分未找到，不要臆测
7. **聚焦问题**：回答要紧扣用户问题，不要泛泛而谈

用户问题: {question}

检索结果:
{results}

请基于以上检索结果生成最终回答（中文）："""

    def __init__(self, llm: ChatOpenAI):
        self.llm = llm

    def analyze(self, query: str, chip_name: str = "", pdf_name: str = "") -> List[SubTask]:
        """分析问题，返回子任务列表"""
        context = ""
        if chip_name:
            context += f"\n当前芯片: {chip_name}"
        if pdf_name:
            context += f"\n当前PDF: {pdf_name}"

        messages = [
            SystemMessage(content=self.ANALYZE_PROMPT),
            HumanMessage(content=f"问题: {query}{context}"),
        ]

        try:
            response = self.llm.invoke(messages)
            output = response.content if hasattr(response, 'content') else str(response)
            data = parse_json_robust(output)

            if data and "tasks" in data:
                tasks = []
                for t in data["tasks"]:
                    tasks.append(SubTask(
                        agent=t.get("agent", "pdf"),
                        query=t.get("query", query),
                        reason=t.get("reason", ""),
                    ))
                if tasks:
                    return tasks

            _get_log().warning("[Coordinator] 任务解析失败，使用默认双路检索")
        except Exception as e:
            _get_log().error("[Coordinator] 分析异常: %s", e, exc_info=True)

        # 默认 fallback：pdf + json + (含明确关键词时) pdf_keyword
        return self._default_tasks(query)

    @staticmethod
    def _default_tasks(query: str) -> List[SubTask]:
        """LLM 分析失败时的默认任务分配

        策略：
        - 总是 pdf + json 双路检索
        - 若 query 含明确关键词（外设名/寄存器名/地址/型号），追加 pdf_keyword
        """
        tasks = [
            SubTask(agent="pdf", query=query, reason="默认PDF语义检索"),
            SubTask(agent="json", query=query, reason="默认JSON检索"),
        ]
        # 简单关键词检测：含大写英文标识符或十六进制地址时，追加关键词检索
        # 注意：用 lookbehind/lookahead 代替 \b（\b 在 Unicode 下把中文当单词字符）
        has_identifier = bool(query and (
            re.search(r'(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]{1,}(?![A-Za-z0-9_])', query)  # GPIOA, USART1, CR1
            or re.search(r'0x[0-9A-Fa-f_]+', query)       # 0x40010800
        ))
        if has_identifier:
            tasks.append(SubTask(
                agent="pdf_keyword",
                query=query,
                reason="检测到明确标识符，关键词精确定位",
            ))

        # V6.3: 检测中文术语 → 追加 graph 跨语言检索
        # 含中文字符且属于外设/功能术语时，用图谱做中英关联
        if query and re.search(r'[\u4e00-\u9fff]', query):
            # 简单策略：只要含中文就加 graph（图谱内部会判断是否有对应实体）
            tasks.append(SubTask(
                agent="graph",
                query=query,
                reason="含中文，图谱做中英跨语言检索",
            ))
        return tasks

    def aggregate(self, query: str, results: List[SpecialistResult]) -> str:
        """汇总专家结果，生成最终答案（V6: 总是用 LLM 合成，不直接返回原始检索输出）

        非流式版本：内部调用 aggregate_stream 并拼接完整字符串。
        """
        full = []
        for chunk in self.aggregate_stream(query, results):
            full.append(chunk)
        return "".join(full)

    def aggregate_stream(self, query: str, results: List[SpecialistResult]) -> Generator[str, None, None]:
        """V6.4: 流式汇总——逐 token yield 最终答案

        调用 LLM 的 stream() 接口，让前端实现打字机效果。
        失败时回退到非流式（yield 完整字符串）。
        """
        if not results:
            yield "未找到相关信息。"
            return

        # 使用结构化状态判断，不再解析“未找到”等自然语言。
        valid_results = [r for r in results if r.success and r.evidence_count > 0]
        if not valid_results:
            yield "未找到相关信息。"
            return

        # V6.2: 标注每个专家来源是否有页码信息，防止 LLM 为 JSON 数据幻觉页码
        # V6.3: graph 专家返回的也是 PDF chunk，带页码可引用
        results_text = ""
        for i, r in enumerate(valid_results, 1):
            if r.agent in ("pdf", "pdf_keyword"):
                src_note = "PDF手册内容（含页码，可引用）"
            elif r.agent == "graph":
                src_note = "图谱关联证据（可来自 PDF 或 JSON，仅 PDF 证据可引用页码）"
            elif r.agent == "json":
                src_note = "结构化数据（无页码信息，禁止附页码）"
            else:
                src_note = "其他来源"
            results_text += f"\n--- 专家{i}: {r.agent.upper()} (查询: {r.query}) [{src_note}] ---\n"
            results_text += r.output + "\n"

        messages = [
            SystemMessage(content=self.AGGREGATE_PROMPT.format(
                question=query,
                results=results_text,
            )),
        ]

        try:
            # 优先尝试 stream() 接口
            collected: List[str] = []
            for chunk in self.llm.stream(messages):
                token = ""
                if hasattr(chunk, 'content'):
                    token = chunk.content or ""
                elif isinstance(chunk, str):
                    token = chunk
                else:
                    token = str(chunk)
                if token:
                    collected.append(token)
                    yield token
            # 若流式返回为空，回退到 invoke
            if not collected:
                response = self.llm.invoke(messages)
                output = response.content if hasattr(response, 'content') else str(response)
                yield output
        except Exception as e:
            _get_log().warning("[Coordinator] 流式汇总失败，回退非流式: %s", e, exc_info=True)
            # V6.4.3: 已有部分流式输出时，不重复生成完整答案，仅补提示后继续
            if collected:
                yield "\n\n[流式中断，以上为部分回复]"
                return
            try:
                response = self.llm.invoke(messages)
                output = response.content if hasattr(response, 'content') else str(response)
                yield output
            except Exception as e2:
                _get_log().warning("[Coordinator] 非流式也失败: %s", e2, exc_info=True)
                yield "\n\n".join(r.output for r in valid_results if r.output)


# ───────────────────────── V3: PDF专家Agent ─────────────────────────

class PdfSpecialistAgent:
    """PDF专家Agent - 深度章节检索（直接调用索引，无 LLM ReAct 循环）"""

    def __init__(self, pdf_index: PdfKnowledgeIndex):
        self.pdf_index = pdf_index

    def search(self, query: str, pdf_name: str = "") -> SpecialistResult:
        """执行PDF检索"""
        result = SpecialistResult(agent="pdf", query=query)

        # 第一轮：优先使用语义+精确标识符融合排序。
        if hasattr(self.pdf_index, "hybrid_search"):
            results = self.pdf_index.hybrid_search(query, top_k=5, pdf_filter=pdf_name)
            result.retrieval_mode = "hybrid"
        else:
            results = self.pdf_index.search(query, top_k=5, pdf_filter=pdf_name)
            result.retrieval_mode = "semantic"
        if not results:
            result.output = "【PDF专家】未找到相关章节。"
            result.failure_reason = "no_semantic_evidence"
            return result

        top_score = results[0].get("score", 0.0)

        # 低分时自动改写再搜一次
        if top_score < 0.5:
            rewritten = self._rewrite_query(query)
            if rewritten != query:
                if hasattr(self.pdf_index, "hybrid_search"):
                    results2 = self.pdf_index.hybrid_search(rewritten, top_k=5, pdf_filter=pdf_name)
                else:
                    results2 = self.pdf_index.search(rewritten, top_k=5, pdf_filter=pdf_name)
                by_id = {item.get("id"): item for item in results if item.get("id")}
                for item in results2:
                    cid = item.get("id")
                    if cid and (cid not in by_id or item.get("score", 0) > by_id[cid].get("score", 0)):
                        by_id[cid] = item
                results = sorted(by_id.values(), key=lambda item: -item.get("score", 0))[:5]

        result.top_score = results[0].get("score", 0.0)
        budget = _ContextBudget()
        lines = [
            f"【PDF专家】查询: {query}", f"命中数: {len(results)}",
            f"最高融合分: {result.top_score:.2f}", "",
        ]
        for i, item in enumerate(results, 1):
            title = item.get("title", "未知")
            ps = item.get("page_start", 0)
            pe = item.get("page_end", 0)
            content = budget.take(item.get("content", ""))
            if not content:
                continue
            page_str = f"第{ps}-{pe}页" if ps != pe else f"第{ps}页"
            lines.append(f"[{i}] {title} ({page_str})\n{content}")
            result.sources.append({
                "title": title, "page_start": ps, "page_end": pe,
                "pdf_name": item.get("pdf_name", pdf_name),
                "chapter_id": item.get("chapter_id", ""),
                "content": item.get("content", ""),
                "score": round(item.get("score", 0), 3),
                "match_type": item.get("match_type", result.retrieval_mode),
            })

        result.output = "\n".join(lines)
        result.evidence_count = len(result.sources)
        result.success = result.evidence_count > 0
        if not result.success:
            result.failure_reason = "context_budget_empty"
        return result

    def _rewrite_query(self, query: str) -> str:
        """改写query（使用公共术语映射表）"""
        expanded = rewrite_query_cn_to_en(query)
        if expanded != query:
            return expanded
        return query + " register"


# ───────────────────────── V3: JSON专家Agent ─────────────────────────

class JsonSpecialistAgent:
    """JSON专家Agent - 结构化数据查询（直接调用索引，无 LLM ReAct 循环）"""

    def __init__(self, json_index: JsonKnowledgeIndex):
        self.json_index = json_index

    def search(self, query: str, chip_name: str = "") -> SpecialistResult:
        """执行JSON检索"""
        result = SpecialistResult(agent="json", query=query)

        # 地址/列表/复位值/位域等明确意图优先走确定性查询。
        results = self.json_index.structured_search(query, chip_filter=chip_name)
        result.retrieval_mode = "structured" if results else "semantic"

        if not results:
            clean_query = self._clean_query(query)
            results = self.json_index.hybrid_search(clean_query, top_k=8, chip_filter=chip_name)
            if not results and clean_query != query:
                results = self.json_index.hybrid_search(query, top_k=8, chip_filter=chip_name)

        if not results:
            result.output = "【数据专家】未找到相关结构化数据。"
            result.failure_reason = "no_structured_or_semantic_evidence"
            return result

        top_score = results[0].get("score", 0.0)
        result.top_score = top_score

        lines = [
            f"【数据专家】查询: {query}",
            f"检索方式: {result.retrieval_mode}",
            f"证据数: {len(results)}",
            f"最高相关度: {top_score:.2f}", "",
        ]

        # 列表问题先给出紧凑的完整实体名单，避免被上下文预算截掉。
        if result.retrieval_mode == "structured":
            register_groups: Dict[str, List[str]] = {}
            for item in results:
                meta = item.get("metadata", {}) or {}
                if meta.get("chunk_type") == "register" and meta.get("register_name"):
                    register_groups.setdefault(meta.get("peripheral_name", ""), []).append(meta["register_name"])
            for peripheral, names in register_groups.items():
                unique_names = list(dict.fromkeys(names))
                lines.append(f"{peripheral} 寄存器列表（{len(unique_names)}）: {', '.join(unique_names)}")
            if register_groups:
                lines.append("")

        budget = _ContextBudget(total_tokens=2600, per_item_tokens=650)
        for i, r in enumerate(results, 1):
            meta = r.get("metadata", {})
            ctype = meta.get("chunk_type", "")
            periph = meta.get("peripheral_name", "")
            reg = meta.get("register_name", "")
            content = budget.take(r.get("content", ""))
            if not content:
                if budget.remaining <= 0:
                    break  # 预算耗尽，停止
                continue  # V6.4.3: content 本身为空时跳过该项，继续处理后续
            label = ctype
            if periph:
                label += f"/{periph}"
            if reg:
                label += f"/{reg}"
            lines.append(f"[{i}] {label}\n    {content}")
            result.sources.append({
                "type": ctype,
                "source_type": "json",
                "source_file": meta.get("source_file", ""),
                "peripheral": periph,
                "register": reg,
                "content": r.get("content", ""),
                "score": round(r.get("score", 0), 3),
                "source_file": meta.get("source_file", ""),
                "match_type": r.get("match_type", result.retrieval_mode),
            })

        result.output = "\n".join(lines)
        result.evidence_count = len(result.sources)  # V6.4.3: 用实际采用的 sources 数，非原始检索结果数
        result.success = result.evidence_count > 0
        return result

    def _clean_query(self, query: str) -> str:
        """去除冗余词，提高JSON检索精度"""
        return clean_stop_words(query)


# ───────────────────────── V6.1: PDF关键词专家Agent ─────────────────────────

class PdfKeywordSpecialist:
    """PDF关键词检索专家（V6.1 新增）

    与 PdfSpecialistAgent（语义检索）互补：
    - 语义检索擅长模糊概念匹配（如"时钟树如何工作"）
    - 关键词检索擅长精确标识符匹配（如"USART1"、"CR1"、"0x40010800"）

    工作流程：
    1. 从用户 query 中抽取关键词（外设名/寄存器名/地址/型号/英文标识符）
    2. 调用 PdfKnowledgeIndex.keyword_search() 做精确字符串包含匹配
    3. 返回命中的章节块，按命中关键词数排序
    """

    def __init__(self, pdf_index: PdfKnowledgeIndex):
        self.pdf_index = pdf_index

    def search(self, query: str, pdf_name: str = "") -> SpecialistResult:
        """执行关键词检索

        Args:
            query: 用户子查询（已由 Coordinator 分配，通常含明确标识符）
            pdf_name: PDF 名过滤（仅全局库生效）
        """
        result = SpecialistResult(agent="pdf_keyword", query=query)
        result.retrieval_mode = "keyword"

        # 抽取关键词
        keywords = self._extract_keywords(query)
        if not keywords:
            result.output = "【关键词专家】未从查询中抽取出可用关键词。"
            result.failure_reason = "no_exact_keywords"
            return result

        # 调用关键词检索（mode=best：按命中数排序）
        hits = self.pdf_index.keyword_search(
            keywords=keywords,
            top_k=5,
            pdf_filter=pdf_name,
            mode="best",
        )

        if not hits:
            result.output = f"【关键词专家】关键词 {keywords} 未命中任何章节。"
            result.failure_reason = "no_keyword_evidence"
            return result

        top_score = hits[0].get("score", 0.0)
        result.top_score = top_score

        lines = [
            f"【关键词专家】查询: {query}",
            f"抽取关键词: {keywords}",
            f"命中数: {len(hits)}",
            f"最高命中分: {top_score:.2f}",
            "",
        ]
        budget = _ContextBudget(total_tokens=2600, per_item_tokens=900)
        for i, r in enumerate(hits, 1):
            title = r.get("title", "未知")
            ps = r.get("page_start", 0)
            pe = r.get("page_end", 0)
            content = budget.take(r.get("content", ""))
            if not content:
                if budget.remaining <= 0:
                    break  # 预算耗尽
                continue  # V6.4.3: content 为空时跳过该项
            hit_kws = r.get("hit_keywords", [])
            hit_count = r.get("hit_count", 0)
            page_str = f"第{ps}-{pe}页" if ps != pe else f"第{ps}页"
            lines.append(
                f"[{i}] {title} ({page_str}) 命中{hit_count}/{len(keywords)}词: {hit_kws}\n"
                f"    摘要: {content}"
            )
            result.sources.append({
                "title": title,
                "page_start": ps,
                "page_end": pe,
                "pdf_name": r.get("pdf_name", pdf_name),
                "chapter_id": r.get("chapter_id", ""),
                "content": r.get("content", ""),
                "score": round(r.get("score", top_score), 2),
                "hit_keywords": hit_kws,
                "match_type": "keyword",
            })

        result.output = "\n".join(lines)
        result.success = bool(result.sources)
        result.evidence_count = len(result.sources)
        result.retrieval_mode = "keyword"
        return result

    def _extract_keywords(self, query: str) -> List[str]:
        """从查询中抽取关键词（纯规则，无 LLM）

        抽取策略：
        1. 十六进制地址（0x40010800）
        2. 芯片型号（STM32F103C8T6）
        3. 英文标识符（GPIOA, USART1, CR1, EXTI0）
        4. 寄存器名（GPIOx_CRL, USART_CR1）
        5. 中文术语中嵌入的英文缩写（如"GPIOA的基地址"中的 GPIOA）

        Returns:
            去重后的关键词列表（按长度降序）
        """
        return extract_exact_keywords(query)


# ───────────────────────── V6.3: GraphRAG 专家 ─────────────────────────

class GraphSpecialist:
    """GraphRAG 专家（V6.3 新增）

    跨语言实体关联检索：
    - 从中文问题抽实体 → 查中英术语对齐表得英文实体名
    - 图遍历找关联节点（contains/belongs_to/controls）
    - 返回相关 chunk_id 列表 + 关联实体描述

    与 PdfSpecialistAgent（语义检索）互补：
    - 语义检索：query 和 chunk 都向量化，算相似度
    - 图检索：query 抽实体 → 图遍历找关联实体 → 直接取这些实体出现的 chunk

    适合场景：
    - 用户用中文问 "串口的基地址" → 图里查 "USART" → 找到所有含 USART 的 chunk
    - 用户问 "GPIOA 的 CR1 寄存器" → 图里找 GPIOA contains CR1 → 取该关系涉及的 chunk
    """

    def __init__(
        self,
        pdf_index: "PdfKnowledgeIndex",
        json_index: Optional["JsonKnowledgeIndex"] = None,
        chip_name: str = "",
    ):
        self.pdf_index = pdf_index
        self.json_index = json_index
        self.chip_name = chip_name

    def search(self, query: str, pdf_name: str = "") -> SpecialistResult:
        """执行图检索"""
        result = SpecialistResult(agent="graph", query=query)
        result.retrieval_mode = "graph"

        try:
            from .graph_rag import (
                get_graph,
                extract_entities_from_query,
                load_term_align,
            )
        except ImportError:
            result.output = "【图谱专家】GraphRAG 模块未安装。"
            return result

        # 加载图谱
        graph = get_graph(self.chip_name)
        if not graph.nodes:
            result.output = "【图谱专家】图谱为空，请先构建知识图谱。"
            result.failure_reason = "empty_graph"
            return result

        # 加载术语对齐表
        term_align = load_term_align(self.chip_name)

        # 1. 从问题抽实体（正则 + 中文术语反查）
        raw_entities = extract_entities_from_query(query)

        # 2. 中文 → 英文扩展
        expanded_entities: List[str] = []
        for ent in raw_entities:
            expanded_entities.append(ent)
            # 如果是中文，查表得英文
            if ent in term_align:
                en = term_align[ent]
                if en not in expanded_entities:
                    expanded_entities.append(en)
            # 如果是英文，反查中文别名
            for cn, en in term_align.items():
                if en.lower() == ent.lower() and cn not in expanded_entities:
                    expanded_entities.append(cn)

        if not expanded_entities:
            result.output = "【图谱专家】未从查询中抽取到实体。"
            result.failure_reason = "no_graph_entities"
            return result

        # 3. 图遍历找关联 chunk
        all_chunk_ids: List[str] = []
        entity_nodes: List[Dict] = []
        for ent in expanded_entities:
            node = graph.find_node(ent)
            if node:
                entity_nodes.append(node)
            else:
                # USART/GPIO/TIM 等通称必须展开为所有实例，不只取第一个。
                entity_nodes.extend(graph.find_nodes_by_prefix(ent))
            chunk_ids = graph.find_chunks_by_entity(ent, max_depth=1)
            all_chunk_ids.extend(chunk_ids)

        # 去重
        seen = set()
        uniq_chunk_ids = []
        for cid in all_chunk_ids:
            if cid and cid not in seen:
                seen.add(cid)
                uniq_chunk_ids.append(cid)

        if not uniq_chunk_ids:
            result.output = f"【图谱专家】抽取实体 {expanded_entities} 但图谱中无对应节点。"
            result.failure_reason = "no_graph_chunks"
            return result

        # 4. 从 PDF 索引按 chunk_id 取原文
        lines = [
            f"【图谱专家】查询: {query}",
            f"抽取实体: {expanded_entities}",
            f"图谱关联节点: {len(entity_nodes)}",
            f"关联 chunk: {len(uniq_chunk_ids)}",
            "",
        ]

        # 列出关联实体
        for i, node in enumerate(entity_nodes[:5], 1):
            name = node.get("id", "")
            ntype = node.get("type", "")
            zh_aliases = node.get("zh", [])
            en_aliases = node.get("en", [])
            chunk_count = len(node.get("chunk_ids", []))
            zh_str = "/".join(zh_aliases[:2]) if zh_aliases else "-"
            lines.append(
                f"[实体{i}] {name} ({ntype}) | 中:{zh_str} | 英:{','.join(en_aliases[:2])} | 涉及{chunk_count}chunk"
            )

        # 按 chunk_id 分别回查 PDF/JSON 索引，只对真实取到的证据计分。
        lines.append("")
        budget = _ContextBudget(total_tokens=2600, per_item_tokens=850)
        for cid in uniq_chunk_ids:
            chunk = self.pdf_index.get_chunk_by_id(cid)
            source_type = "pdf"
            if not chunk and self.json_index is not None:
                chunk = self.json_index.get_chunk_by_id(cid)
                source_type = "json"
            if not chunk:
                continue
            content = budget.take(chunk.get("content", ""))
            if not content:
                if budget.remaining <= 0:
                    break  # 预算耗尽
                continue  # V6.4.3: content 为空时跳过该项
            evidence_index = len(result.sources) + 1
            if source_type == "pdf":
                title = chunk.get("title", "未知")
                ps = chunk.get("page_start", 0)
                pe = chunk.get("page_end", 0)
                page_str = f"第{ps}-{pe}页" if ps != pe else f"第{ps}页"
                lines.append(f"[PDF证据{evidence_index}] {title} ({page_str})\n{content}")
                source = {
                    "title": title, "page_start": ps, "page_end": pe,
                    "pdf_name": chunk.get("pdf_name", pdf_name),
                    "chapter_id": chunk.get("chapter_id", ""),
                }
            else:
                meta = chunk.get("metadata", {}) or {}
                label = "/".join(filter(None, [
                    meta.get("chunk_type", ""), meta.get("peripheral_name", ""),
                    meta.get("register_name", ""),
                ])) or "JSON"
                lines.append(f"[JSON证据{evidence_index}] {label}\n{content}")
                source = {
                    "type": meta.get("chunk_type", ""),
                    "peripheral": meta.get("peripheral_name", ""),
                    "register": meta.get("register_name", ""),
                    "source_file": meta.get("source_file", ""),
                }
            # 精确/别名节点给 0.82，通称展开给 0.72；不再无条件固定高分。
            exact = any(
                str(node.get("id", "")).lower() == ent.lower()
                for node in entity_nodes for ent in expanded_entities
            )
            evidence_score = 0.82 if exact else 0.72
            source.update({
                "content": chunk.get("content", ""), "score": evidence_score,
                "match_type": "graph", "source_type": source_type,
            })
            result.sources.append(source)
            if len(result.sources) >= 5:
                break

        result.evidence_count = len(result.sources)
        result.success = result.evidence_count > 0
        result.top_score = max((s.get("score", 0.0) for s in result.sources), default=0.0)
        result.retrieval_mode = "graph"
        if not result.success:
            result.failure_reason = "graph_chunks_not_resolvable"
            result.output = "【图谱专家】图谱命中了实体，但未能从 PDF/JSON 索引回查原文。"
            return result
        result.output = "\n".join(lines)
        return result


# ───────────────────────── V4: 答案验证器 ─────────────────────────

class AnswerVerifier:
    """V4 答案验证器 - 关键断言提取 + 多源交叉验证 + 置信度评分"""

    EXTRACT_PROMPT = """从以下回答中提取可验证的关键断言。

回答:
{answer}

提取规则：
1. 提取具体的事实声明（地址、页码、寄存器名、位宽等）
2. 忽略主观描述和推理
3. 每个断言要简洁

输出格式（严格JSON）：
{{
  "assertions": [
    {{"claim": "GPIOA基地址是0x40000000", "type": "address"}},
    {{"claim": "CRL寄存器在第35页", "type": "page"}}
  ]
}}

只输出JSON。"""

    def __init__(self, llm: ChatOpenAI):
        self.llm = llm

    def verify(self, answer: str, sources: List[Dict]) -> VerificationResult:
        """验证答案，返回验证结果"""
        result = VerificationResult()

        if not answer or not sources:
            result.confidence = 0.3
            result.level = "low"
            result.issues.append("缺少答案或来源数据")
            return result

        # 1. 提取关键断言
        assertions = self._extract_assertions(answer)
        result.assertions = assertions

        if not assertions:
            # 无法提取断言，基于检索质量评分
            avg_score = self._avg_source_score(sources)
            result.confidence = avg_score * 0.8
            result.level = self._score_to_level(result.confidence)
            result.issues.append("未提取到可验证断言，置信度基于检索质量")
            return result

        # 2. 逐条验证断言
        sources_text = self._sources_to_text(sources)
        for assertion in assertions:
            # V6.4.3: 防御 LLM 返回 null 或非 dict（字符串列表等）
            if not isinstance(assertion, dict):
                continue
            claim = assertion.get("claim") or ""
            if not claim:
                continue
            try:
                if self._verify_claim(claim, sources_text):
                    result.verified_count += 1
                else:
                    result.unverified_count += 1
            except Exception as e:
                _get_log().warning("断言验证异常（跳过）: %s, claim=%s", e, claim[:80])
                result.unverified_count += 1

        # 3. 多源交叉验证
        pdf_sources = [s for s in sources if s.get("page_start") or s.get("title")]
        json_sources = [s for s in sources if s.get("type") or s.get("peripheral")]
        if pdf_sources and json_sources:
            result.cross_verified = True
            # 交叉验证加分
        elif len(sources) >= 2:
            result.cross_verified = True

        # 4. 计算置信度
        total = result.verified_count + result.unverified_count
        if total > 0:
            verify_ratio = result.verified_count / total
        else:
            verify_ratio = 0.5

        avg_score = self._avg_source_score(sources)
        # 置信度 = 断言验证率(60%) + 检索质量(30%) + 交叉验证(10%)
        result.confidence = verify_ratio * 0.6 + avg_score * 0.3 + (0.1 if result.cross_verified else 0.0)
        result.confidence = min(result.confidence, 1.0)
        result.level = self._score_to_level(result.confidence)

        # 5. 记录问题
        if result.unverified_count > 0:
            result.issues.append(f"{result.unverified_count}条断言未在来源中找到验证")
        if avg_score < 0.4:
            result.issues.append(f"检索质量偏低(平均{avg_score:.2f})")

        return result

    def _extract_assertions(self, answer: str) -> List[Dict]:
        """用LLM提取关键断言（纯 LLM，无正则 fallback）"""
        try:
            messages = [
                SystemMessage(content=self.EXTRACT_PROMPT.format(answer=answer[:2000])),
            ]
            response = self.llm.invoke(messages)
            output = response.content if hasattr(response, 'content') else str(response)
            output = output.strip()

            data = parse_json_robust(output)
            if data and "assertions" in data:
                return data["assertions"]
        except Exception as e:
            _get_log().warning("[Verifier] 断言提取异常: %s", e, exc_info=True)
        return []

    def _verify_claim(self, claim: str, sources_text: str) -> bool:
        """验证单个断言是否被来源支持（纯 LLM 语义判断，无正则）

        对于明确的事实性断言（地址、页码、寄存器名），用字符串包含检查做快速通道；
        其余断言交给 LLM 做语义判断。
        """
        claim_lower = claim.lower().strip()
        sources_lower = sources_text.lower()

        # 快速通道 1：地址（0x 开头的十六进制串）- 纯字符串包含
        for token in claim_lower.split():
            if token.startswith('0x') and len(token) >= 6:
                if token in sources_lower:
                    return True

        # 快速通道 2：页码 "第N页" - 纯字符串包含
        if '第' in claim and '页' in claim:
            # 提取 "第" 和 "页" 之间的数字
            idx_di = claim.find('第')
            idx_ye = claim.find('页', idx_di)
            if idx_di >= 0 and idx_ye > idx_di:
                page_str = claim[idx_di + 1:idx_ye].strip()
                if page_str.isdigit() and page_str in sources_text:
                    return True

        # 快速通道 3：全大写标识符（寄存器名/外设名）- 纯字符串包含
        for token in claim.split():
            cleaned = token.strip('.,;:()[]')
            if len(cleaned) >= 3 and cleaned.isupper() and any(c.isalpha() for c in cleaned):
                if cleaned.lower() in sources_lower:
                    return True

        # 语义判断：交给 LLM 判断断言是否被来源支持
        try:
            verify_prompt = (
                f"判断以下断言是否被来源文本支持。只需回答 true 或 false。\n\n"
                f"断言: {claim}\n\n"
                f"来源文本（截取）:\n{sources_text[:1500]}\n\n"
                f"回答格式（JSON）: {{\"supported\": true}} 或 {{\"supported\": false}}"
            )
            messages = [
                SystemMessage(content="你是事实核查助手。判断断言是否被来源文本支持。"),
                HumanMessage(content=verify_prompt),
            ]
            response = self.llm.invoke(messages)
            output = response.content if hasattr(response, 'content') else str(response)
            data = parse_json_robust(output)
            if data and "supported" in data:
                return bool(data["supported"])
        except Exception:
            pass

        # 最终 fallback：纯字符串包含
        return claim_lower[:30] in sources_lower if len(claim_lower) > 10 else claim_lower in sources_lower

    def _sources_to_text(self, sources: List[Dict]) -> str:
        """将来源转为文本用于验证（包含真实检索内容，便于断言校验）"""
        parts = []
        for s in sources:
            if s.get("title"):
                parts.append(s["title"])
            if s.get("page_start"):
                parts.append(f"第{s['page_start']}页")
            if s.get("peripheral"):
                parts.append(s["peripheral"])
            if s.get("register"):
                parts.append(s["register"])
            if s.get("type"):
                parts.append(s["type"])
            # 关键：纳入真实检索内容（截断到 800 字以控制长度）
            content = s.get("content", "")
            if content:
                parts.append(content[:800])
        return " ".join(parts)

    def _avg_source_score(self, sources: List[Dict]) -> float:
        """计算来源平均分

        V6.4.3: 用 is not None 过滤，避免把 score=0 的来源误排除导致平均分虚高；
        无来源时返回 0.0 而非 0.5，避免检索质量极差时获得中等置信度
        """
        scores = [s.get("score", 0) for s in sources if s.get("score") is not None]
        return sum(scores) / len(scores) if scores else 0.0

    def _score_to_level(self, score: float) -> str:
        if score >= 0.75:
            return "high"
        elif score >= 0.45:
            return "medium"
        else:
            return "low"


# ───────────────────────── V3+V4: 多Agent RAG 引擎 ─────────────────────────

class MultiAgentRAGEngine:
    """多Agent RAG 引擎

    V3: 协调Agent + PDF专家 + JSON专家
    V4: 答案验证闭环

    SSE 事件流兼容 V2 AgenticRAGEngine 接口（thinking/tool_call/tool_result/answer/source/done）。
    """

    def __init__(
        self,
        pdf_index: PdfKnowledgeIndex,
        json_index: JsonKnowledgeIndex,
        llm_model: str = "",
        api_key: str = "",
        base_url: str = "",
        temperature: float = 0.3,
    ):
        self.pdf_index = pdf_index
        self.json_index = json_index
        self.llm_model = llm_model
        self.api_key = api_key
        self.base_url = base_url
        self.temperature = temperature
        self._llm = None
        # V6.1: 标记索引是从磁盘加载还是新建（用于区分"加载"和"重新嵌入"）
        self.loaded_from_disk: bool = False
        # 索引来源信息（pdf/json 各自的来源：loaded / built / empty）
        self.index_source: Dict[str, str] = {"pdf": "empty", "json": "empty"}

    def _get_llm(self) -> ChatOpenAI:
        """延迟初始化 ChatOpenAI"""
        if self._llm is None:
            self._llm = create_chat_openai(
                model=self.llm_model,
                api_key=self.api_key,
                base_url=self.base_url,
                temperature=self.temperature,
            )
        return self._llm

    def run(
        self,
        query: str,
        chip_name: str = "",
        pdf_name: str = "",
        history: List[Dict] = None,
    ) -> Generator[AgentEvent, None, None]:
        """运行多Agent RAG，以 generator 形式 yield SSE 事件"""
        # Exact single-entity facts come from JSON without model calls.
        # A narrow full match deliberately leaves explanations and multi-part questions
        # on the existing retrieval/reasoning path.
        fact = re.fullmatch(
            r"\s*([A-Za-z][A-Za-z0-9_]*)(?:[.\s]+([A-Za-z][A-Za-z0-9_]*))?\s*(?:的)?\s*(基地址|复位值|位宽|访问权限)\s*(?:是多少|是什么)?[？?。]?\s*",
            query,
        )
        if fact and self.json_index is not None:
            peripheral, register, attribute = fact.groups()
            if (attribute == "基地址" and not register) or (attribute != "基地址" and register):
                matches = self.json_index.structured_search(query, chip_filter=chip_name)
                exact = [item for item in matches if
                         str(item.get("metadata", {}).get("peripheral_name", "")).upper() == peripheral.upper()
                         and (not register or str(item.get("metadata", {}).get("register_name", "")).upper() == register.upper())]
                if len(exact) == 1:
                    item = exact[0]
                    content = item.get("content", "")
                    lines = [line for line in content.splitlines() if line.startswith(attribute + "：")]
                    if len(lines) == 1:
                        entity = peripheral + ("." + register if register else "")
                        answer = f"{entity} {lines[0]}\n\n依据：芯片结构化数据；未调用语言模型。"
                        yield AgentEvent("answer_chunk", answer)
                        yield AgentEvent("answer", answer)
                        meta = item.get("metadata", {})
                        yield AgentEvent("source", {
                            "source_type": "json", "type": meta.get("chunk_type", ""),
                            "source_file": meta.get("source_file", ""),
                            "peripheral": peripheral, "register": register or "",
                            "match_type": "structured", "content": content,
                        })
                        yield AgentEvent("done", {"iterations": 0, "reason": "structured_fact"})
                        return

        llm = self._get_llm()

        # 初始化各Agent
        coordinator = CoordinatorAgent(llm)
        pdf_agent = PdfSpecialistAgent(self.pdf_index)
        pdf_keyword_agent = PdfKeywordSpecialist(self.pdf_index)
        json_agent = JsonSpecialistAgent(self.json_index)
        # V6.3: 图谱专家（chip_name 用于按芯片加载图谱）
        graph_agent = GraphSpecialist(
            self.pdf_index, json_index=self.json_index, chip_name=chip_name
        )
        verifier = AnswerVerifier(llm)

        all_sources: List[Dict] = []

        try:
            # ─── 阶段1: 协调Agent分析问题 ───
            yield AgentEvent("thinking", "协调Agent正在分析问题...")

            sub_tasks = coordinator.analyze(query, chip_name, pdf_name)

            yield AgentEvent("decompose", {
                "tasks": [
                    {"agent": t.agent, "query": t.query, "reason": t.reason}
                    for t in sub_tasks
                ]
            })

            # ─── 阶段2: 专家Agent并行检索 ───
            specialist_results: List[SpecialistResult] = []

            for task in sub_tasks:
                yield AgentEvent("thinking", f"分配给{task.agent.upper()}专家: {task.query}")

                yield AgentEvent("specialist_call", {
                    "agent": task.agent,
                    "query": task.query,
                })

                if task.agent == "pdf":
                    result = pdf_agent.search(task.query, pdf_name=pdf_name)
                elif task.agent == "pdf_keyword":
                    result = pdf_keyword_agent.search(task.query, pdf_name=pdf_name)
                elif task.agent == "graph":
                    # V6.3: 图谱专家做跨语言实体关联检索
                    result = graph_agent.search(task.query, pdf_name=pdf_name)
                else:
                    result = json_agent.search(task.query, chip_name=chip_name)

                specialist_results.append(result)

                yield AgentEvent("specialist_result", {
                    "agent": task.agent,
                    "query": task.query,
                    "top_score": result.top_score,
                    "success": result.success,
                    "evidence_count": result.evidence_count,
                    "retrieval_mode": result.retrieval_mode,
                    "failure_reason": result.failure_reason,
                    "output_preview": result.output[:300],
                })

                # 收集来源
                for src in result.sources:
                    if src.get("source_type") == "json" or src.get("type"):
                        source_key = (
                            "json", src.get("source_file", ""), src.get("type", ""),
                            src.get("peripheral", ""), src.get("register", ""),
                        )
                    else:
                        source_key = (
                            "pdf", src.get("pdf_name", ""), src.get("chapter_id", ""),
                            src.get("page_start", 0), src.get("page_end", 0),
                        )
                    existing = next((item for item in all_sources if item.get("_source_key") == source_key), None)
                    if existing:
                        existing["score"] = max(existing.get("score", 0), src.get("score", 0))
                        modes = set(existing.get("match_types", []))
                        modes.add(src.get("match_type", ""))
                        existing["match_types"] = sorted(mode for mode in modes if mode)
                    else:
                        stored = dict(src)
                        stored["_source_key"] = source_key
                        stored["match_types"] = [src.get("match_type", "")] if src.get("match_type") else []
                        all_sources.append(stored)

            # ─── 阶段3: 协调Agent汇总 ───
            yield AgentEvent("thinking", "协调Agent正在汇总结果...")

            # 检查是否有足够的信息（关键词命中也算有效来源）
            has_pdf_result = any(r.agent == "pdf" and r.success for r in specialist_results)
            has_keyword_result = any(r.agent == "pdf_keyword" and r.success for r in specialist_results)
            has_json_result = any(r.agent == "json" and r.success for r in specialist_results)
            has_graph_result = any(r.agent == "graph" and r.success for r in specialist_results)

            if not specialist_results or not (has_pdf_result or has_keyword_result
                                              or has_json_result or has_graph_result):
                yield AgentEvent("answer_chunk", "抱歉，经过多轮检索仍未找到相关信息。请尝试更具体的问题。")
                yield AgentEvent("answer", "抱歉，经过多轮检索仍未找到相关信息。请尝试更具体的问题。")
                yield AgentEvent("done", {"iterations": 0, "reason": "no_results"})
                return

            # V6.4: 流式汇总生成答案——逐 token 推送 answer_chunk
            answer_parts: List[str] = []
            for token in coordinator.aggregate_stream(query, specialist_results):
                answer_parts.append(token)
                yield AgentEvent("answer_chunk", token)

            # 完整答案（供验证使用 + 前端做最终 Markdown 重渲染）
            answer = "".join(answer_parts)
            yield AgentEvent("answer", answer)

            # ─── 阶段4: V4 答案验证 ───
            yield AgentEvent("thinking", "正在验证答案可信度...")

            verification = verifier.verify(answer, all_sources)

            yield AgentEvent("verify", {
                "confidence": round(verification.confidence, 2),
                "level": verification.level,
                "verified_count": verification.verified_count,
                "unverified_count": verification.unverified_count,
                "cross_verified": verification.cross_verified,
                "issues": verification.issues,
            })

            # 推送来源
            for src in all_sources:
                public_src = {k: v for k, v in src.items() if not k.startswith("_")}
                yield AgentEvent("source", public_src)

            yield AgentEvent("done", {
                "iterations": len(sub_tasks),
                "confidence": round(verification.confidence, 2),
                "confidence_level": verification.level,
            })

        except Exception as e:
            yield AgentEvent("error", f"多Agent执行错误: {str(e)}\n{traceback.format_exc()[-300:]}")
            return


# ───────────────────────── 工厂函数 ─────────────────────────

def create_multi_agent_engine(
    pdf_paths: List[str] = None,
    json_dir: str = "",
    llm_model: str = "",
    api_key: str = "",
    base_url: str = "",
    cache_root: str = "",
    chip_name: str = "",
    rebuild: bool = False,
) -> MultiAgentRAGEngine:
    """创建多Agent RAG 引擎实例

    V6: 按芯片分库，优先从已有 ChromaDB 加载，避免重复构建。

    Args:
        chip_name: 芯片名（用于按芯片分库，为空则用全局共享库）
        rebuild: True=强制重建索引，False=优先加载已有索引
    """
    log = _get_log()
    pdf_index = PdfKnowledgeIndex(chip_name=chip_name)
    json_index = JsonKnowledgeIndex(chip_name=chip_name)

    # 跟踪索引来源（loaded / built / empty）
    pdf_source = "empty"
    json_source = "empty"

    # V6: 优先尝试从已有 ChromaDB 加载（除非强制重建）
    # 只有 PDF 和 JSON 都加载成功才直接返回；若任一缺失，继续构建缺失的部分
    if not rebuild:
        try:
            pdf_loaded = pdf_index.retriever.load("")
            json_loaded = json_index.retriever.load("")
            if pdf_loaded:
                pdf_source = "loaded"
                log.info("[MultiAgent] 从 ChromaDB 恢复 PDF 索引: %d 块 (chip=%s)",
                         len(pdf_index.retriever.documents), chip_name or "global")
            if json_loaded:
                json_source = "loaded"
                log.info("[MultiAgent] 从 ChromaDB 恢复 JSON 索引: %d 块 (chip=%s)",
                         len(json_index.retriever.documents), chip_name or "global")
            # 两者都加载成功才直接返回；否则继续构建缺失部分
            if pdf_loaded and json_loaded:
                # V6.3: 即使全部从磁盘加载，仍需检查图谱是否存在（缺失则补建）
                _try_build_graph(
                    pdf_index=pdf_index,
                    json_index=json_index,
                    chip_name=chip_name,
                    pdf_source=pdf_source,
                    json_source=json_source,
                    rebuild=False,
                    llm_model=llm_model,
                    api_key=api_key,
                    base_url=base_url,
                    log=log,
                )
                engine = MultiAgentRAGEngine(
                    pdf_index=pdf_index,
                    json_index=json_index,
                    llm_model=llm_model,
                    api_key=api_key,
                    base_url=base_url,
                )
                engine.loaded_from_disk = True
                engine.index_source = {"pdf": pdf_source, "json": json_source}
                log.info("[MultiAgent] ✅ 索引全部从磁盘加载，无需重新嵌入 (chip=%s)",
                         chip_name or "global")
                return engine
            # 若都加载失败且没有传入构建源，无法继续，返回空引擎
            if not pdf_loaded and not json_loaded and not pdf_paths and not json_dir:
                log.warning("[MultiAgent] 无已有索引且未提供构建源，返回空引擎 (chip=%s)", chip_name or "global")
                engine = MultiAgentRAGEngine(
                    pdf_index=pdf_index,
                    json_index=json_index,
                    llm_model=llm_model,
                    api_key=api_key,
                    base_url=base_url,
                )
                engine.index_source = {"pdf": "empty", "json": "empty"}
                return engine
            log.info("[MultiAgent] 部分索引缺失 (pdf=%s json=%s)，继续构建缺失部分 (chip=%s)",
                     pdf_loaded, json_loaded, chip_name or "global")
        except Exception as e:
            log.warning("[MultiAgent] 加载已有索引失败，将重新构建: %s", e)

    # 构建新索引（增量补充缺失部分，已加载的不会被清空）
    if pdf_paths and not pdf_index.retriever.is_built():
        for pdf_path in pdf_paths:
            try:
                n = pdf_index.build_from_pdf(pdf_path, cache_root=cache_root)
                pdf_source = "built" if n > 0 and pdf_index.retriever.is_built() else "empty"
                log.info("[MultiAgent] PDF索引: %s → %d块 (chip=%s)", pdf_path, n, chip_name or "global")
            except Exception as e:
                log.error("[MultiAgent] PDF索引失败 %s: %s", pdf_path, e, exc_info=True)

    if json_dir and not json_index.retriever.is_built():
        try:
            n = json_index.build_from_dir(json_dir)
            json_source = "built" if n > 0 and json_index.retriever.is_built() else "empty"
            log.info("[MultiAgent] JSON索引: %d块 (chip=%s)", n, chip_name or "global")
        except Exception as e:
            log.error("[MultiAgent] JSON索引失败: %s", e, exc_info=True)

    # V6.3: 构建知识图谱（GraphRAG）——中英跨语言实体关联
    # 仅在 PDF/JSON 任一为新建（built）或强制 rebuild 时触发；
    # 已从磁盘加载且图谱已持久化时，get_graph() 会自动 load，无需重建。
    _try_build_graph(
        pdf_index=pdf_index,
        json_index=json_index,
        chip_name=chip_name,
        pdf_source=pdf_source,
        json_source=json_source,
        rebuild=rebuild,
        llm_model=llm_model,
        api_key=api_key,
        base_url=base_url,
        log=log,
    )

    engine = MultiAgentRAGEngine(
        pdf_index=pdf_index,
        json_index=json_index,
        llm_model=llm_model,
        api_key=api_key,
        base_url=base_url,
    )
    engine.loaded_from_disk = (pdf_source == "loaded" and json_source == "loaded")
    engine.index_source = {"pdf": pdf_source, "json": json_source}
    if engine.loaded_from_disk:
        log.info("[MultiAgent] ✅ 索引全部从磁盘加载，无需重新嵌入 (chip=%s)", chip_name or "global")
    else:
        log.info("[MultiAgent] 索引来源 (chip=%s): pdf=%s json=%s",
                 chip_name or "global", pdf_source, json_source)
    return engine


def _try_build_graph(
    pdf_index: PdfKnowledgeIndex,
    json_index: JsonKnowledgeIndex,
    chip_name: str,
    pdf_source: str,
    json_source: str,
    rebuild: bool,
    llm_model: str,
    api_key: str,
    base_url: str,
    log,
):
    """V6.3: 构建知识图谱（GraphRAG）

    触发条件：
    - rebuild=True：强制重建（先清空缓存和持久化文件）
    - 任一索引为 built：新建场景，构建图谱
    - 全部 loaded：图谱已在 data/chips/{chip}/graph.json，get_graph() 会自动加载，跳过

    无 LLM 配置时退化为纯正则抽取（use_llm=False）。
    """
    try:
        from .graph_rag import (
            get_graph,
            clear_graph_cache,
            augment_term_align_with_llm,
            _resolve_chip_graph_path,
        )
    except ImportError as e:
        log.warning("[MultiAgent] GraphRAG 模块不可用，跳过图谱构建: %s", e)
        return

    # 无 chip_name 时图谱无法按芯片持久化，跳过（避免污染全局）
    if not chip_name:
        return

    graph_path = _resolve_chip_graph_path(chip_name)

    # 判断是否需要重建
    need_rebuild = rebuild or pdf_source == "built" or json_source == "built"
    if not need_rebuild:
        # 全部从磁盘加载：如果图谱已存在，get_graph() 会自动加载
        if graph_path.exists():
            log.info("[GraphRAG] 索引从磁盘加载，图谱已存在，自动复用 (chip=%s)", chip_name)
            # 预加载到缓存（首次调用 get_graph 时会 load）
            get_graph(chip_name)
        else:
            log.info("[GraphRAG] 索引从磁盘加载但图谱缺失，触发后台构建 (chip=%s)", chip_name)
            need_rebuild = True

    if not need_rebuild:
        return

    # 收集所有 chunks（PDF 优先，JSON 补充）
    chunks: List[Dict[str, Any]] = []
    for doc in pdf_index.retriever.documents:
        chunks.append({
            "id": doc.get("id", ""),
            "content": doc.get("content", ""),
            "source_type": "pdf",
            "metadata": doc.get("metadata", {}),
        })
    for doc in json_index.retriever.documents:
        chunks.append({
            "id": doc.get("id", ""),
            "content": doc.get("content", ""),
            "source_type": "json",
            "metadata": doc.get("metadata", {}),
        })

    if not chunks:
        log.warning("[GraphRAG] 无 chunks 可构建图谱 (chip=%s)", chip_name)
        return

    # 强制重建时清空缓存和旧文件
    if rebuild:
        clear_graph_cache(chip_name)
        try:
            if graph_path.exists():
                graph_path.unlink()
        except Exception as e:
            log.warning("[GraphRAG] 删除旧图谱失败: %s", e)

    # 建库阶段默认不逐 chunk 调用 LLM，避免上千次串行 API 请求。
    # 如需增强抽取，可用 GRAPH_RAG_LLM_MAX_CHUNKS 设置严格上限。
    try:
        max_llm_chunks = max(0, int(os.getenv("GRAPH_RAG_LLM_MAX_CHUNKS", "0")))
    except ValueError:
        max_llm_chunks = 0

    # 创建 LLM 实例（无 API Key 的 Ollama 也可通过 base_url 使用）
    llm = None
    if max_llm_chunks > 0 and llm_model and (api_key or base_url):
        try:
            llm = create_chat_openai(
                model=llm_model,
                api_key=api_key,
                base_url=base_url,
                temperature=0.1,
                max_retries=2,
            )
        except Exception as e:
            log.warning("[GraphRAG] LLM 初始化失败，退化为纯正则模式: %s", e)
            llm = None
    else:
        log.info("[GraphRAG] LLM 建图未启用，使用纯规则模式 (chip=%s)", chip_name)

    # 构建图谱（get_graph 会自动 load 已有的，build_from_chunks 内部也会 load）
    graph = get_graph(chip_name)
    if rebuild:
        # 强制清空内存中的图谱（clear_graph_cache 已清缓存，但 graph 变量是刚 get 的）
        graph.nodes = {}
        graph.edges = []
        graph._edge_index = {}
        graph._loaded = True  # 防止 build_from_chunks 内部再次 load 旧文件

    use_llm = llm is not None and max_llm_chunks > 0
    log.info("[GraphRAG] 开始构建图谱: %d chunks, use_llm=%s, llm_limit=%d (chip=%s)",
             len(chunks), use_llm, max_llm_chunks, chip_name)

    stats = graph.build_from_chunks(
        chunks, llm=llm, use_llm=use_llm, max_llm_chunks=max_llm_chunks
    )
    log.info("[GraphRAG] 构建完成: %d 节点, %d 边, 处理 %d chunks (chip=%s)",
             stats.get("nodes", 0), stats.get("edges", 0),
             stats.get("chunks_processed", 0), chip_name)

    # LLM 补充未知术语对（持久化到 term_align.json）
    if llm is not None and max_llm_chunks > 0:
        try:
            augment_term_align_with_llm(
                chip_name, chunks, llm, max_chunks=min(12, max_llm_chunks)
            )
        except Exception as e:
            log.warning("[GraphRAG] 术语表 LLM 补充失败: %s", e)
