"""
Rerank 重排序（阶段 C1）

统一重排器：按 settings.rerank.mode 选择实现
- off:   直通（不重排，返回原顺序）
- api:   SiliconFlow /v1/rerank 兼容 API（OpenAI 风格，POST {api_base}/rerank）
- local: 本地 CrossEncoder（sentence-transformers，如 BAAI/bge-reranker-base）

接入点：PdfIndex.hybrid_search / JsonKnowledgeIndex.search 的 top 结果重排。
任一层失败自动降级为原顺序，不中断主链路。
"""
import threading
from typing import List, Dict, Any, Optional

from config import settings
from logger import get_logger

log = get_logger("rerank", "rag")

# 本地 CrossEncoder 惰性导入（sentence_transformers 依赖较重，缺依赖时不影响 API 模式）
try:
    from sentence_transformers import CrossEncoder as _CrossEncoder
except Exception:
    _CrossEncoder = None

# 默认只重排前 N 条候选（控制 API 成本 / 本地推理耗时）
DEFAULT_CANDIDATE_N = 12


class Reranker:
    """统一重排器（懒加载，全局单例由 rag/__init__ 导出）"""

    def __init__(self):
        self._lock = threading.Lock()
        self._local_model = None      # CrossEncoder 实例
        self._local_failed = False    # 本地模型加载失败后不再重试
        self._session = None          # httpx.Client（api 模式）

    # ─────────────── 配置 ───────────────

    @property
    def mode(self) -> str:
        m = getattr(settings.rerank, "mode", "off") or "off"
        return m if m in ("off", "api", "local") else "off"

    @property
    def available(self) -> bool:
        if self.mode == "off":
            return False
        if self.mode == "api":
            return bool(getattr(settings.rerank, "api_key", ""))
        if self.mode == "local":
            return _CrossEncoder is not None and not self._local_failed
        return False

    def config_str(self) -> str:
        r = settings.rerank
        if self.mode == "api":
            return f"api:{r.api_model}@top{getattr(r, 'top_n', 5)}"
        if self.mode == "local":
            return f"local:{getattr(r, 'local_model', '')}"
        return "off"

    # ─────────────── 主入口 ───────────────

    def rerank(
        self,
        query: str,
        docs: List[Dict[str, Any]],
        top_n: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """对 docs 重排，返回重新排序后的列表（保持元素结构，更新 score 字段）。

        Args:
            query: 查询文本
            docs: 候选文档列表（含 content 字段）
            top_n: 返回数量，默认 settings.rerank.top_n
        """
        if not docs:
            return docs
        if self.mode == "off":
            return docs

        r = settings.rerank
        top_n = top_n or max(1, min(int(getattr(r, "top_n", 5) or 5), len(docs)))

        # 控制候选规模，减少推理/API 开销
        candidates = docs[:DEFAULT_CANDIDATE_N]
        if len(docs) <= 2:
            return docs

        try:
            if self.mode == "api":
                return self._rerank_api(query, candidates, top_n)
            if self.mode == "local":
                return self._rerank_local(query, candidates, top_n)
        except Exception as e:
            log.warning("[Rerank] %s 重排失败，降级为原顺序: %s", self.mode, e)
        return docs

    # ─────────────── API 模式（SiliconFlow /v1/rerank 兼容） ───────────────

    def _rerank_api(self, query: str, docs: List[Dict[str, Any]], top_n: int) -> List[Dict[str, Any]]:
        import httpx

        r = settings.rerank
        base_url = (getattr(r, "api_base", "") or "https://api.siliconflow.cn/v1").rstrip("/")
        api_key = getattr(r, "api_key", "") or ""
        model = getattr(r, "api_model", "") or "BAAI/bge-reranker-v2-m3"
        if not api_key:
            log.warning("[Rerank] api 模式未配置 api_key，跳过")
            return docs

        texts = [str(d.get("content", "")) for d in docs]
        payload = {
            "model": model,
            "query": query,
            "documents": texts,
            "top_n": top_n,
        }
        with self._lock:
            if self._session is None:
                self._session = httpx.Client(timeout=30.0)
            resp = self._session.post(
                f"{base_url}/rerank",
                json=payload,
                headers={"Authorization": f"Bearer {api_key}"},
            )
        if resp.status_code != 200:
            log.warning("[Rerank] API 返回 %s: %s", resp.status_code, resp.text[:300])
            return docs

        data = resp.json()
        results = data.get("results", [])
        if not isinstance(results, list) or not results:
            return docs

        scored = []
        for item in results:
            idx = item.get("index")
            if not isinstance(idx, int) or not (0 <= idx < len(docs)):
                continue
            d = dict(docs[idx])
            d["score"] = round(float(item.get("relevance_score", 0.0)), 4)
            d["rerank_score"] = d["score"]
            scored.append(d)
        scored.sort(key=lambda x: -x.get("rerank_score", 0.0))
        log.info("[Rerank] api 重排完成: %d → %d", len(docs), len(scored))
        return scored[:top_n]

    # ─────────────── 本地模式（CrossEncoder） ───────────────

    def _load_local_model(self):
        if self._local_model is not None or self._local_failed:
            return self._local_model
        with self._lock:
            if self._local_model is not None or self._local_failed:
                return self._local_model
            try:
                if _CrossEncoder is None:
                    raise RuntimeError("sentence_transformers 未安装或缺少依赖（sklearn 等）")

                model_name = getattr(settings.rerank, "local_model", "") or "BAAI/bge-reranker-base"
                device = getattr(settings.rerank, "local_device", "") or "auto"
                kwargs = {}
                if device and device != "auto":
                    kwargs["device"] = device
                self._local_model = _CrossEncoder(model_name, **kwargs)
                log.info("[Rerank] 本地模型加载完成: %s (%s)", model_name, device or "auto")
            except Exception as e:
                self._local_failed = True
                log.warning("[Rerank] 本地模型加载失败（后续跳过 local 重排）: %s", e)
        return self._local_model

    def _rerank_local(self, query: str, docs: List[Dict[str, Any]], top_n: int) -> List[Dict[str, Any]]:
        model = self._load_local_model()
        if model is None:
            return docs

        pairs = [(query, str(d.get("content", ""))) for d in docs]
        with self._lock:
            scores = model.predict(pairs, show_progress_bar=False)
        if scores is None:
            return docs

        ranked = list(zip(docs, scores))
        ranked.sort(key=lambda x: -float(x[1]))
        scored = []
        for d, s in ranked:
            nd = dict(d)
            nd["score"] = round(float(s), 4)
            nd["rerank_score"] = nd["score"]
            scored.append(nd)
        log.info("[Rerank] local 重排完成: %d → %d", len(docs), len(scored))
        return scored[:top_n]


# 全局单例（各索引共用，避免重复加载模型）
reranker = Reranker()


def rerank_results(query: str, docs: List[Dict[str, Any]], top_n: Optional[int] = None) -> List[Dict[str, Any]]:
    """便捷函数：对检索结果重排。"""
    return reranker.rerank(query, docs, top_n)
