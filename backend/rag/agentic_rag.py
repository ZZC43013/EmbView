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
        # 增量写入（保留已加载的其他 PDF）
        if self.retriever.is_built():
            self.retriever.add_chunks(docs)
        else:
            self.retriever.build_index(docs)

        log.info("[PdfIndex] 索引构建完成: %d 块 (chip=%s)", len(docs), self.chip_name or "global")
        return len(docs)

    # ---------- 语义检索 ----------

    def search(
        self,
        query: str,
        top_k: int = 5,
        pdf_filter: str = "",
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

        # 清洗关键词：去空白、去空串、去重
        kws = [k.strip() for k in keywords if k and k.strip()]
        if not kws:
            return []
        # 按长度降序（长词优先匹配，避免短词污染）
        kws_sorted = sorted(set(kws), key=len, reverse=True)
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

            content_lower = content.lower()
            hit_kws: List[str] = []
            for kw in kws_sorted:
                if kw.lower() in content_lower:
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

        # 收集 JSON 文件（registers.json / pins.json / electrical.json 等）
        json_files = sorted(list(json_path.glob("*.json")))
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

        docs = [c.to_dict() for c in all_chunks]
        if self.retriever.is_built():
            self.retriever.add_chunks(docs)
        else:
            self.retriever.build_index(docs)

        log.info("[JsonIndex] 索引构建完成: %d 块 (chip=%s)",
                 len(docs), self.chip_name or "global")
        return len(docs)

    # ---------- 语义检索 ----------

    def search(
        self,
        query: str,
        top_k: int = 5,
        chip_filter: str = "",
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
        return flat

    # ---------- 统计 ----------

    def get_stats(self) -> Dict[str, Any]:
        """返回索引统计信息"""
        return self.retriever.get_stats()
