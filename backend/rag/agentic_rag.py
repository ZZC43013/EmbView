"""
知识库索引与 Agent 事件结构（V2-V6）

提供：
- AgentEvent: SSE 事件数据结构（兼容 V2 多 Agent 流式接口）
- ToolResult: 工具调用结果数据结构（保留 V2 接口兼容）
- PdfKnowledgeIndex: PDF 章节知识库（基于 ChromaRetriever）
- JsonKnowledgeIndex: 芯片 JSON 结构化知识库（基于 ChromaRetriever）

V6 起按芯片分库（chip_name 参数），底层使用 ChromaRetriever 持久化到
data/chips/{chip}/vectors/，进程重启后自动加载，无需重新嵌入。

V6.1（本次）新增：
- PdfKnowledgeIndex.keyword_search(): 关键词精确匹配检索（非语义），
  用于补充语义检索在专有名词/型号/地址等精确词上的不足
- PdfKnowledgeIndex.get_chunk_by_id(): 按 chunk_id 精确取原文
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
import os
import re

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('rag', 'agentic')
        except Exception:
            import logging
            _log = logging.getLogger('embview.rag.agentic')
    return _log

from .chroma_retriever import ChromaRetriever
from .chip_json_splitter import ChipJsonSplitter, DocumentChunk
from .pdf_chunk_splitter import split_pdf_to_chunks


def _env_score(name: str, default: float) -> float:
    try:
        return max(0.0, min(1.0, float(os.getenv(name, str(default)))))
    except (TypeError, ValueError):
        return default


PDF_SEMANTIC_SCORE_THRESHOLD = _env_score("RAG_PDF_SCORE_THRESHOLD", 0.25)
JSON_SEMANTIC_SCORE_THRESHOLD = _env_score("RAG_JSON_SCORE_THRESHOLD", 0.30)

# C2: 语义/关键词融合权重（保持 PDF 与 JSON 一致，便于统一调参）
FUSION_SEMANTIC_WEIGHT = _env_score("RAG_FUSION_SEMANTIC_WEIGHT", 0.6)
FUSION_KEYWORD_WEIGHT = _env_score("RAG_FUSION_KEYWORD_WEIGHT", 0.3)
FUSION_KEYWORD_ONLY_FACTOR = _env_score("RAG_FUSION_KEYWORD_ONLY_FACTOR", 0.85)
FUSION_HYBRID_BONUS = _env_score("RAG_FUSION_HYBRID_BONUS", 0.1)


def _fuse_and_rank(
    semantic: List[Dict[str, Any]],
    lexical: List[Dict[str, Any]],
    top_k: int,
) -> List[Dict[str, Any]]:
    """融合语义与关键词结果并统一排序（PDF / JSON 共用）。"""
    merged: Dict[str, Dict[str, Any]] = {}
    for item in semantic:
        cid = item.get("id", "")
        if not cid:
            continue
        merged[cid] = dict(item)
        merged[cid]["semantic_score"] = max(0.0, min(1.0, item.get("score", 0.0)))
        merged[cid]["keyword_score"] = 0.0
        merged[cid]["match_type"] = "semantic"

    for item in lexical:
        cid = item.get("id", "")
        if not cid:
            continue
        keyword_score = max(0.0, min(1.0, item.get("score", 0.0)))
        if cid not in merged:
            merged[cid] = dict(item)
            merged[cid]["semantic_score"] = 0.0
            merged[cid]["match_type"] = "keyword"
        else:
            merged[cid]["hit_keywords"] = item.get("hit_keywords", [])
            merged[cid]["hit_count"] = item.get("hit_count", 0)
            merged[cid]["match_type"] = "hybrid"
        merged[cid]["keyword_score"] = keyword_score

    for item in merged.values():
        semantic_score = item.get("semantic_score", 0.0)
        keyword_score = item.get("keyword_score", 0.0)
        if semantic_score and keyword_score:
            fused = (
                semantic_score * FUSION_SEMANTIC_WEIGHT
                + keyword_score * FUSION_KEYWORD_WEIGHT
                + FUSION_HYBRID_BONUS
            )
        elif semantic_score:
            fused = semantic_score
        else:
            fused = keyword_score * FUSION_KEYWORD_ONLY_FACTOR
        item["score"] = round(min(1.0, fused), 4)
        item["fusion_score"] = item["score"]

    return sorted(
        merged.values(),
        key=lambda item: (
            -item.get("fusion_score", 0.0),
            -item.get("keyword_score", 0.0),
            -item.get("semantic_score", 0.0),
        ),
    )[:top_k]


_RE_HEX_KEYWORD = re.compile(r"0x[0-9A-Fa-f_]+")
_RE_MODEL_KEYWORD = re.compile(
    r"(?<![A-Za-z0-9_])(?:STM32|GD32|CH32|ESP32|nRF|ATmega|ATSAM)[A-Za-z0-9]*(?![A-Za-z0-9_])"
)
_RE_IDENTIFIER_KEYWORD = re.compile(
    r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9]*[xX]?(?:_[A-Z0-9_]+)?(?![A-Za-z0-9_])"
)


def normalize_hex_text(text: str) -> str:
    """将文本中的十六进制地址统一为小写且移除分隔下划线。"""
    return _RE_HEX_KEYWORD.sub(lambda m: m.group(0).replace("_", "").lower(), text)


def extract_exact_keywords(query: str) -> List[str]:
    """抽取地址、芯片型号和可精确匹配的英文标识符。"""
    if not query:
        return []
    values: List[str] = []
    seen = set()
    for pattern in (_RE_HEX_KEYWORD, _RE_MODEL_KEYWORD, _RE_IDENTIFIER_KEYWORD):
        for value in pattern.findall(query):
            value = value.strip()
            key = normalize_hex_text(value).lower()
            if len(value) < 2 or key in seen:
                continue
            seen.add(key)
            values.append(value)
    return sorted(values, key=len, reverse=True)


def _compile_controlled_keyword(keyword: str) -> re.Pattern:
    """将 GPIOx_CRL/TIMx_CR1 等受控占位符编译为安全正则。"""
    normalized = normalize_hex_text(keyword.strip())
    wildcard = re.fullmatch(r"([A-Za-z]+)[xX](_[A-Za-z0-9_]+)", normalized)
    if wildcard:
        prefix = re.escape(wildcard.group(1))
        suffix = re.escape(wildcard.group(2)).replace("_", r"[\s_.-]*")
        expression = rf"(?<![A-Za-z0-9_]){prefix}[A-Za-z0-9]+{suffix}(?![A-Za-z0-9_])"
    elif re.fullmatch(r"[A-Za-z][A-Za-z0-9_]+", normalized):
        expression = (
            r"(?<![A-Za-z0-9_])"
            + re.escape(normalized).replace("_", r"[\s_.-]*")
            + r"(?![A-Za-z0-9_])"
        )
    else:
        expression = re.escape(normalized)
    return re.compile(expression, re.IGNORECASE)


# ───────────────────────── 数据结构 ─────────────────────────

@dataclass
class AgentEvent:
    """SSE 事件（兼容 V2 AgenticRAGEngine 接口）

    type: thinking / tool_call / tool_result / answer / source / done / error /
          decompose / specialist_call / specialist_result / verify / final_answer
    content: 文本或 JSON 可序列化对象
    """
    type: str
    content: Any = ""


@dataclass
class ToolResult:
    """工具调用结果（V2 接口保留，当前多 Agent 架构未直接使用）"""
    tool: str
    output: str = ""
    success: bool = True
    data: Dict[str, Any] = field(default_factory=dict)


# ───────────────────────── PDF 知识库 ─────────────────────────

class PdfKnowledgeIndex:
    """PDF 章节知识库（基于 ChromaRetriever）

    使用：
        idx = PdfKnowledgeIndex(chip_name="STM32F103xx")
        idx.build_from_pdf("/path/to/rm.pdf", cache_root="/cache")
        results = idx.search("GPIOA基地址", top_k=5)
        kw_results = idx.keyword_search(["GPIOA", "CRL"], top_k=5)
    """

    def __init__(
        self,
        chip_name: str = "",
        collection_name: str = "pdf_chunks",
        model_name: str = "",
        device: str = "",
    ):
        self.chip_name = chip_name
        # 委托给 ChromaRetriever（按芯片分库）
        retriever_kwargs: Dict[str, Any] = {"collection_name": collection_name}
        if chip_name:
            retriever_kwargs["chip_name"] = chip_name
        if model_name:
            retriever_kwargs["model_name"] = model_name
        if device:
            retriever_kwargs["device"] = device
        self.retriever = ChromaRetriever(**retriever_kwargs)

    # ---------- 索引构建 ----------

    def build_from_pdf(
        self,
        pdf_path: str,
        cache_root: str = "",
        force_reparse: bool = False,
    ) -> int:
        """从 PDF 文件构建索引

        Args:
            pdf_path: PDF 文件路径
            cache_root: 结构化 PDF 缓存根目录
            force_reparse: 强制重新解析 PDF（忽略结构化缓存）

        Returns:
            写入的文档块数量
        """
        from extractors.structured_pdf import parse_to_structured

        log = _get_log()
        log.info("[PdfIndex] 解析 PDF: %s (cache_root=%s)", pdf_path, cache_root or "(默认)")

        struct_doc = parse_to_structured(
            pdf_path,
            cache_root=cache_root or None,
            force_reparse=force_reparse,
        )
        chunks = split_pdf_to_chunks(struct_doc, pdf_name=Path(pdf_path).name)

        # 转为 ChromaRetriever 所需的 dict 格式
        docs = [c.to_dict() for c in chunks]
        # 同来源替换、其他 PDF 保留；chunk ID 变化时不会残留旧窗口。
        if self.retriever.is_built():
            success = self.retriever.replace_source_chunks(Path(pdf_path).name, docs)
        else:
            success = self.retriever.build_index(docs)
        if not success:
            raise RuntimeError(f"PDF 向量索引写入失败: {pdf_path}")

        log.info("[PdfIndex] 索引构建完成: %d 块 (chip=%s)", len(docs), self.chip_name or "global")
        return len(docs)

    # ---------- 语义检索 ----------

    def search(
        self,
        query: str,
        top_k: int = 5,
        pdf_filter: str = "",
        score_threshold: float = PDF_SEMANTIC_SCORE_THRESHOLD,
    ) -> List[Dict[str, Any]]:
        """语义检索

        Args:
            query: 查询文本
            top_k: 返回前 K 个结果
            pdf_filter: PDF 名过滤（仅全局共享库生效，按芯片分库时物理隔离已保证）

        Returns:
            [{id, content, metadata, score, title, page_start, page_end,
              pdf_name, chapter_id, chapter_level}, ...] 按相似度降序
        """
        if not self.retriever.is_built():
            return []

        results = self.retriever.search(
            query=query,
            top_k=top_k,
            chip_filter=pdf_filter if pdf_filter else None,
            score_threshold=score_threshold,
        )

        # 展平 metadata 到顶层字段，方便上层使用
        flat: List[Dict[str, Any]] = []
        for r in results:
            meta = r.get("metadata", {}) or {}
            flat.append({
                "id": r.get("id", ""),
                "content": r.get("content", ""),
                "metadata": meta,
                "score": r.get("score", 0.0),
                "title": meta.get("title", ""),
                "page_start": meta.get("page_start", 0),
                "page_end": meta.get("page_end", 0),
                "pdf_name": meta.get("pdf_name", ""),
                "chapter_id": meta.get("chapter_id", ""),
                "chapter_level": meta.get("chapter_level", ""),
                "chunk_type": meta.get("chunk_type", "pdf_chapter"),
            })
        return flat

    # ---------- 关键词检索（V6.1 新增） ----------

    def keyword_search(
        self,
        keywords: List[str],
        top_k: int = 5,
        pdf_filter: str = "",
        mode: str = "all",
    ) -> List[Dict[str, Any]]:
        """关键词精确匹配检索（非语义，基于字符串包含）

        用于补充语义检索在以下场景的不足：
        - 专有名词（如 "USART1"、"EXTI0"）
        - 型号/标识符（如 "STM32F103C8"）
        - 地址（如 "0x40010800"）
        - 寄存器名（如 "GPIOx_CRL"）

        Args:
            keywords: 关键词列表（已清洗，无需去停用词）
            top_k: 返回前 K 个结果
            pdf_filter: PDF 名过滤
            mode: 匹配模式
                - "all": 必须包含所有关键词（AND）
                - "any": 包含任一关键词即可（OR）
                - "best": 按命中关键词数排序（推荐）

        Returns:
            [{id, content, metadata, score, hit_count, hit_keywords,
              title, page_start, page_end, pdf_name, chapter_id}, ...]
            score 为归一化到 0-1 的命中分（hit_count / total_keywords）
        """
        if not self.retriever.is_built():
            return []

        if not keywords:
            return []

        # 清洗关键词：去空白、去空串、按标准化值去重
        kws = [k.strip() for k in keywords if k and k.strip()]
        if not kws:
            return []
        # 按长度降序（长词优先匹配，避免短词污染）
        deduped: Dict[str, str] = {}
        for keyword in kws:
            deduped.setdefault(normalize_hex_text(keyword).lower(), keyword)
        kws_sorted = sorted(deduped.values(), key=len, reverse=True)
        keyword_patterns = {kw: _compile_controlled_keyword(kw) for kw in kws_sorted}
        total_kws = len(kws_sorted)

        log = _get_log()
        log.info("[PdfIndex] keyword_search: %s (mode=%s, top_k=%d)",
                 kws_sorted, mode, top_k)

        # 遍历内存中的所有文档（已通过 retriever.documents 加载）
        candidates: List[Dict[str, Any]] = []
        for doc in self.retriever.documents:
            cid = doc.get("id", "")
            content = doc.get("content", "") or ""
            meta = doc.get("metadata", {}) or {}

            # PDF 名过滤（仅全局库需要，按芯片分库时物理隔离已保证）
            if pdf_filter:
                doc_pdf = meta.get("pdf_name", "")
                if pdf_filter not in doc_pdf:
                    continue

            searchable = normalize_hex_text(
                f"{meta.get('title', '')}\n{content}"
            )
            hit_kws: List[str] = []
            for kw in kws_sorted:
                if keyword_patterns[kw].search(searchable):
                    hit_kws.append(kw)

            if not hit_kws:
                continue

            hit_count = len(hit_kws)
            # 命中分：命中数 / 总关键词数
            hit_score = hit_count / total_kws if total_kws > 0 else 0.0

            if mode == "all" and hit_count < total_kws:
                continue  # AND 模式：必须全部命中
            # mode == "any" / "best": 命中任一即保留

            candidates.append({
                "id": cid,
                "content": content,
                "metadata": meta,
                "score": round(hit_score, 3),
                "hit_count": hit_count,
                "hit_keywords": hit_kws,
                "title": meta.get("title", ""),
                "page_start": meta.get("page_start", 0),
                "page_end": meta.get("page_end", 0),
                "pdf_name": meta.get("pdf_name", ""),
                "chapter_id": meta.get("chapter_id", ""),
                "chapter_level": meta.get("chapter_level", ""),
                "chunk_type": meta.get("chunk_type", "pdf_chapter"),
            })

        # 排序：
        # - "best": 按 hit_count 降序，再按命中分降序
        # - "all" / "any": 按 hit_count 降序，再按内容长度升序（短内容更聚焦）
        if mode == "best":
            candidates.sort(key=lambda x: (-x["hit_count"], -x["score"]))
        else:
            candidates.sort(key=lambda x: (-x["hit_count"], len(x["content"])))

        results = candidates[:top_k]
        log.info("[PdfIndex] keyword_search 命中 %d 块，返回 %d 块",
                 len(candidates), len(results))
        return results

    def hybrid_search(
        self,
        query: str,
        top_k: int = 5,
        pdf_filter: str = "",
        score_threshold: float = PDF_SEMANTIC_SCORE_THRESHOLD,
    ) -> List[Dict[str, Any]]:
        """融合语义相似度和精确标识符命中，对 PDF 证据统一排序。"""
        semantic = self.search(
            query, top_k=max(top_k * 2, 8), pdf_filter=pdf_filter,
            score_threshold=score_threshold,
        )
        keywords = extract_exact_keywords(query)
        lexical = self.keyword_search(
            keywords, top_k=max(top_k * 2, 8), pdf_filter=pdf_filter, mode="best"
        ) if keywords else []

        ranked = _fuse_and_rank(semantic, lexical, top_k)

        # C1: 配置了 Rerank 时对候选重排（失败自动降级为原顺序）
        try:
            from rag.reranker import rerank_results
            reranked = rerank_results(query, ranked)
            return reranked or ranked
        except Exception:
            return ranked

    def get_chunk_by_id(self, chunk_id: str) -> Optional[Dict[str, Any]]:
        """按 chunk_id 精确取原文

        Args:
            chunk_id: 文档块 ID

        Returns:
            {id, content, metadata, title, page_start, page_end, ...} 或 None
        """
        if not self.retriever.is_built():
            return None
        for doc in self.retriever.documents:
            if doc.get("id") == chunk_id:
                meta = doc.get("metadata", {}) or {}
                return {
                    "id": doc.get("id", ""),
                    "content": doc.get("content", ""),
                    "metadata": meta,
                    "title": meta.get("title", ""),
                    "page_start": meta.get("page_start", 0),
                    "page_end": meta.get("page_end", 0),
                    "pdf_name": meta.get("pdf_name", ""),
                    "chapter_id": meta.get("chapter_id", ""),
                }
        return None

    # ---------- 统计 ----------

    def get_stats(self) -> Dict[str, Any]:
        """返回索引统计信息"""
        return self.retriever.get_stats()


# ───────────────────────── JSON 知识库 ─────────────────────────

class JsonKnowledgeIndex:
    """芯片 JSON 结构化知识库（基于 ChromaRetriever）

    使用：
        idx = JsonKnowledgeIndex(chip_name="STM32F103xx")
        idx.build_from_dir("/data/chips/STM32F103xx/")
        results = idx.search("GPIOA基地址", top_k=5)
    """

    def __init__(
        self,
        chip_name: str = "",
        collection_name: str = "json_chunks",
        model_name: str = "",
        device: str = "",
    ):
        self.chip_name = chip_name
        retriever_kwargs: Dict[str, Any] = {"collection_name": collection_name}
        if chip_name:
            retriever_kwargs["chip_name"] = chip_name
        if model_name:
            retriever_kwargs["model_name"] = model_name
        if device:
            retriever_kwargs["device"] = device
        self.retriever = ChromaRetriever(**retriever_kwargs)

    # ---------- 索引构建 ----------

    _AUXILIARY_JSON_FILES = {
        "manifest.json", "graph.json", "term_align.json",
        "pins.json", "electrical.json",
    }

    @classmethod
    def _select_json_files(cls, json_path: Path) -> List[Path]:
        """选出切分器真正支持的芯片结构化文件。

        registers.json 作为主文件优先入库，PDF/SVD 中间产物仅补充
        主文件不含的资源类型。样例目录的 `*.svd.json` 仍保持兼容。
        """
        files = [
            path for path in json_path.glob("*.json")
            if path.name.lower() not in cls._AUXILIARY_JSON_FILES
        ]
        priority = {
            "registers.json": 0,
            "registers_svd.json": 1,
            "registers_pdf.json": 2,
        }
        return sorted(files, key=lambda p: (priority.get(p.name.lower(), 10), p.name.lower()))

    @staticmethod
    def _chunk_identity(doc: Dict[str, Any]) -> tuple:
        """生成与源文件路径无关的语义身份，用于去除 PDF/SVD 重复实体。"""
        meta = doc.get("metadata") or {}
        return (
            meta.get("chip_name", ""),
            meta.get("chunk_type", ""),
            meta.get("peripheral_name", ""),
            meta.get("register_name", ""),
            meta.get("resource_name", ""),
            meta.get("base_address", ""),
        )

    def build_from_dir(self, json_dir: str) -> int:
        """从目录下的 JSON 文件构建索引

        扫描目录下所有 *.json（递归一层），用 ChipJsonSplitter 切分后写入索引。

        Args:
            json_dir: JSON 文件目录

        Returns:
            写入的文档块数量
        """
        log = _get_log()
        json_path = Path(json_dir)
        if not json_path.is_dir():
            log.warning("[JsonIndex] 目录不存在: %s", json_dir)
            return 0

        # 排除 manifest/图谱/术语表和当前切分器尚不支持的独立 schema。
        json_files = self._select_json_files(json_path)
        if not json_files:
            log.warning("[JsonIndex] 目录下无 JSON 文件: %s", json_dir)
            return 0

        splitter = ChipJsonSplitter()
        all_chunks: List[DocumentChunk] = []
        for jf in json_files:
            try:
                chunks = splitter.split_json_file(str(jf))
                all_chunks.extend(chunks)
                log.info("[JsonIndex] %s → %d 块", jf.name, len(chunks))
            except Exception as e:
                log.warning("[JsonIndex] 解析 %s 失败: %s", jf.name, e)

        if not all_chunks:
            return 0

        # 多源文件常描述同一外设/寄存器。按语义身份去重，
        # 保留优先级更高的版本，同时允许 PDF 补充 SVD 缺失的全局资源。
        docs: List[Dict[str, Any]] = []
        seen_identities = set()
        for chunk in all_chunks:
            doc = chunk.to_dict()
            identity = self._chunk_identity(doc)
            if identity in seen_identities:
                continue
            seen_identities.add(identity)
            docs.append(doc)

        if self.retriever.is_built():
            success = self.retriever.add_chunks(docs)
        else:
            success = self.retriever.build_index(docs)
        if not success:
            raise RuntimeError(f"JSON 向量索引写入失败: {json_dir}")

        log.info("[JsonIndex] 索引构建完成: %d 块 (chip=%s)",
                 len(docs), self.chip_name or "global")
        return len(docs)

    # ---------- 语义检索 ----------

    def search(
        self,
        query: str,
        top_k: int = 5,
        chip_filter: str = "",
        score_threshold: float = JSON_SEMANTIC_SCORE_THRESHOLD,
    ) -> List[Dict[str, Any]]:
        """语义检索

        Args:
            query: 查询文本
            top_k: 返回前 K 个结果
            chip_filter: 芯片名过滤（仅全局共享库生效）

        Returns:
            [{id, content, metadata, score}, ...] 按相似度降序
        """
        if not self.retriever.is_built():
            return []

        results = self.retriever.search(
            query=query,
            top_k=top_k,
            chip_filter=chip_filter if chip_filter else None,
            score_threshold=score_threshold,
        )

        flat: List[Dict[str, Any]] = []
        for r in results:
            meta = r.get("metadata", {}) or {}
            flat.append({
                "id": r.get("id", ""),
                "content": r.get("content", ""),
                "metadata": meta,
                "score": r.get("score", 0.0),
            })

        # C1: 配置了 Rerank 时对候选重排（失败自动降级为原顺序）
        try:
            from rag.reranker import rerank_results
            reranked = rerank_results(query, flat)
            return reranked or flat
        except Exception:
            return flat

    # ---------- 关键词检索（C2 新增） ----------

    def keyword_search(
        self,
        keywords: List[str],
        top_k: int = 5,
        chip_filter: str = "",
        mode: str = "best",
    ) -> List[Dict[str, Any]]:
        """对 JSON 结构化块执行标识符/地址精确匹配。

        JSON 块以寄存器名、外设名、资源名为特征，语义向量匹配不稳，
        关键词检索在内容与元数据上同时匹配，补充语义检索。

        Args:
            keywords: 已清洗关键词（地址/型号/标识符）
            top_k: 返回前 K 个结果
            chip_filter: 芯片名过滤（仅全局共享库生效）
            mode: 匹配模式（"all"/"any"/"best"，默认 best）

        Returns:
            [{id, content, metadata, score, hit_count, hit_keywords}, ...]
        """
        if not self.retriever.is_built():
            return []

        kws = [k.strip() for k in keywords if k and k.strip()]
        if not kws:
            return []
        deduped: Dict[str, str] = {}
        for keyword in kws:
            deduped.setdefault(normalize_hex_text(keyword).lower(), keyword)
        kws_sorted = sorted(deduped.values(), key=len, reverse=True)
        keyword_patterns = {kw: _compile_controlled_keyword(kw) for kw in kws_sorted}
        total_kws = len(kws_sorted)

        log = _get_log()
        log.info("[JsonIndex] keyword_search: %s (mode=%s, top_k=%d)",
                 kws_sorted, mode, top_k)

        candidates: List[Dict[str, Any]] = []
        for doc in self.retriever.documents:
            cid = doc.get("id", "")
            meta = doc.get("metadata", {}) or {}
            if chip_filter and not self.chip_name and meta.get("chip_name") != chip_filter:
                continue
            content = doc.get("content", "") or ""
            searchable = normalize_hex_text("\n".join(filter(None, [
                content,
                meta.get("title", ""),
                meta.get("peripheral_name", ""),
                meta.get("register_name", ""),
                meta.get("resource_name", ""),
                meta.get("base_address", ""),
            ])))
            hit_kws = [kw for kw in kws_sorted if keyword_patterns[kw].search(searchable)]
            if not hit_kws:
                continue
            hit_count = len(hit_kws)
            if mode == "all" and hit_count < total_kws:
                continue
            hit_score = hit_count / total_kws if total_kws > 0 else 0.0
            candidates.append({
                "id": cid,
                "content": content,
                "metadata": meta,
                "score": round(hit_score, 3),
                "hit_count": hit_count,
                "hit_keywords": hit_kws,
            })

        if mode == "best":
            candidates.sort(key=lambda x: (-x["hit_count"], -x["score"]))
        else:
            candidates.sort(key=lambda x: (-x["hit_count"], len(x["content"])))
        return candidates[:top_k]

    def hybrid_search(
        self,
        query: str,
        top_k: int = 5,
        chip_filter: str = "",
        score_threshold: float = JSON_SEMANTIC_SCORE_THRESHOLD,
    ) -> List[Dict[str, Any]]:
        """融合语义检索与关键词精确匹配（C2）。

        寄存器/外设名等标识符问题走关键词通道，描述性问题走语义通道，
        两路结果统一融合排序，最后经 Rerank（可选）重排。
        """
        semantic = self.search(
            query, top_k=max(top_k * 2, 8), chip_filter=chip_filter,
            score_threshold=score_threshold,
        )
        keywords = extract_exact_keywords(query)
        lexical = self.keyword_search(
            keywords, top_k=max(top_k * 2, 8), chip_filter=chip_filter, mode="best"
        ) if keywords else []

        ranked = _fuse_and_rank(semantic, lexical, top_k)

        # C1: 配置了 Rerank 时对候选重排（失败自动降级为原顺序）
        try:
            from rag.reranker import rerank_results
            reranked = rerank_results(query, ranked)
            return reranked or ranked
        except Exception:
            return ranked

    def get_chunk_by_id(self, chunk_id: str) -> Optional[Dict[str, Any]]:
        """从内存镜像中按 ID 回查 JSON 原文块。"""
        if not self.retriever.is_built():
            return None
        for doc in self.retriever.documents:
            if doc.get("id") == chunk_id:
                return {
                    "id": doc.get("id", ""),
                    "content": doc.get("content", ""),
                    "metadata": doc.get("metadata", {}) or {},
                }
        return None

    def structured_search(
        self,
        query: str,
        chip_filter: str = "",
        max_results: int = 100,
    ) -> List[Dict[str, Any]]:
        """对外设、寄存器、地址、复位值和位域执行确定性查询。

        只在问题含明确结构化意图时返回结果；否则返回空列表，
        由上层回退到向量检索。
        """
        if not query or not self.retriever.is_built():
            return []

        query_upper = query.upper()
        query_addresses = [normalize_hex_text(value).lower() for value in _RE_HEX_KEYWORD.findall(query)]
        list_registers = bool(re.search(r"(哪些|所有|全部|列出|列表).{0,6}寄存器|寄存器.{0,4}(哪些|列表)", query))
        asks_base = "基地址" in query or "BASE ADDRESS" in query_upper
        asks_reset = "复位值" in query or "RESET VALUE" in query_upper
        asks_fields = any(term in query for term in ("位域", "字段", "位定义")) or "BIT FIELD" in query_upper
        asks_register_detail = any(term in query for term in (
            "寄存器定义", "寄存器信息", "偏移地址", "访问权限", "位宽",
        ))
        asks_address = bool(_RE_HEX_KEYWORD.search(query))
        structural_intent = (
            list_registers or asks_base or asks_reset or asks_fields
            or asks_register_detail or asks_address
        )
        if not structural_intent:
            return []

        documents = self.retriever.documents
        peripheral_names = sorted({
            str((doc.get("metadata") or {}).get("peripheral_name", ""))
            for doc in documents if (doc.get("metadata") or {}).get("peripheral_name")
        }, key=len, reverse=True)
        register_names = sorted({
            str((doc.get("metadata") or {}).get("register_name", ""))
            for doc in documents if (doc.get("metadata") or {}).get("register_name")
        }, key=len, reverse=True)

        matched_peripherals = [name for name in peripheral_names if re.search(
            rf"(?<![A-Z0-9_]){re.escape(name.upper())}(?![A-Z0-9_])", query_upper
        )]
        matched_registers = [name for name in register_names if re.search(
            rf"(?<![A-Z0-9_]){re.escape(name.upper())}(?![A-Z0-9_])", query_upper
        )]
        generic_tokens = extract_exact_keywords(query)
        for token in generic_tokens:
            token_upper = token.upper()
            # 纯字母通称（USART/GPIO/TIM）展开为所有具体实例。
            if token_upper.isalpha():
                matched_peripherals.extend(
                    name for name in peripheral_names
                    if name.upper().startswith(token_upper)
                )
        matched_peripherals = list(dict.fromkeys(matched_peripherals))

        results: List[Dict[str, Any]] = []
        seen_entities = set()
        for doc in documents:
            meta = doc.get("metadata", {}) or {}
            if chip_filter and not self.chip_name and meta.get("chip_name") != chip_filter:
                continue
            chunk_type = meta.get("chunk_type", "")
            peripheral = str(meta.get("peripheral_name", ""))
            register = str(meta.get("register_name", ""))
            content = doc.get("content", "") or ""

            matches = False
            score = 0.0
            if list_registers and chunk_type == "register" and matched_peripherals:
                matches = peripheral in matched_peripherals
                score = 1.0
            elif asks_base and chunk_type == "peripheral" and matched_peripherals:
                matches = peripheral in matched_peripherals
                score = 1.0
            elif (asks_reset or asks_fields or asks_register_detail) and chunk_type == "register":
                peripheral_ok = not matched_peripherals or peripheral in matched_peripherals
                register_ok = not matched_registers or register in matched_registers
                matches = peripheral_ok and register_ok and bool(matched_peripherals or matched_registers)
                score = 0.98
            elif asks_address:
                normalized_content = normalize_hex_text(content).lower()
                matches = any(address in normalized_content for address in query_addresses)
                score = 1.0

            if not matches:
                continue
            identity = (chunk_type, peripheral, register, meta.get("base_address", ""))
            if identity in seen_entities:
                continue
            seen_entities.add(identity)
            results.append({
                "id": doc.get("id", ""),
                "content": content,
                "metadata": meta,
                "score": score,
                "match_type": "structured",
            })
            if len(results) >= max_results:
                break
        return results

    # ---------- 统计 ----------

    def get_stats(self) -> Dict[str, Any]:
        """返回索引统计信息"""
        return self.retriever.get_stats()
