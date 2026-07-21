"""
语义向量检索器

使用 sentence-transformers + numpy 实现语义检索。
- 自动检测 GPU：有 CUDA → 用 GPU 加速嵌入
- 持久化：向量和文档保存为 .npy + .pkl，加载快
- V6.4: 默认模型改为 BGE-M3（多语言，支持中英文跨语言检索）
"""
from __future__ import annotations

import os
import pickle
from pathlib import Path
from typing import List, Dict, Any, Optional

import numpy as np

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('rag', 'semantic')
        except Exception:
            import logging
            _log = logging.getLogger('embview.rag.semantic')
    return _log

# 延迟导入 sentence-transformers
_ST_AVAILABLE = False
_SentenceTransformer = None


def _check_st() -> bool:
    """检测 sentence-transformers 是否可用"""
    global _ST_AVAILABLE, _SentenceTransformer
    if _ST_AVAILABLE:
        return True
    try:
        from sentence_transformers import SentenceTransformer
        _SentenceTransformer = SentenceTransformer
        _ST_AVAILABLE = True
        return True
    except ImportError:
        return False


# 默认模型（V6.4: 改为 BGE-M3，支持中英文跨语言检索）
DEFAULT_MODEL = "BAAI/bge-m3"

# 本地模型目录基址
_HF_MODELS_DIR = Path(__file__).resolve().parent.parent / "hf_models"

# 各模型的本地目录名映射（与 chroma_retriever.py 保持一致）
_LOCAL_MODEL_DIRS = {
    "BAAI/bge-m3": "bge-m3",
    "BAAI/bge-small-zh-v1.5": "bge-small-zh-v1.5",
    "BAAI/bge-large-zh-v1.5": "bge-large-zh-v1.5",
    "BAAI/bge-base-en-v1.5": "bge-base-en-v1.5",
}


def _resolve_model_path(model_name: str) -> str:
    """解析模型路径：本地存在则用本地路径，否则用模型名（让 ST 自己下载）

    V6.4: 支持多模型本地目录查找
    """
    local_dirname = _LOCAL_MODEL_DIRS.get(model_name)
    if local_dirname:
        local_dir = _HF_MODELS_DIR / local_dirname
        if local_dir.exists():
            if (local_dir / "pytorch_model.bin").exists() or \
               (local_dir / "model.safetensors").exists():
                return str(local_dir)
    return model_name


class SemanticRetriever:
    """语义向量检索器

    使用 sentence-transformers 将文档和查询编码为向量，用余弦相似度检索。
    支持：
    - GPU 加速（自动检测 CUDA）
    - 持久化到磁盘（向量 .npy + 文档 .pkl）
    - 元数据过滤
    """

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        cache_dir: str = "",
        device: str = "",
    ):
        self.model_name = model_name
        self.cache_dir = cache_dir
        self.device = device or self._auto_device()

        self._model = None
        self._documents: List[Dict[str, Any]] = []
        self._vectors: Optional[np.ndarray] = None  # shape: (N, D)
        self._built = False

    def _auto_device(self) -> str:
        """自动检测设备：有 CUDA 用 CUDA，否则 CPU"""
        try:
            import torch
            if torch.cuda.is_available():
                return "cuda"
        except ImportError:
            pass
        return "cpu"

    def _get_model(self):
        """延迟加载模型"""
        if self._model is None:
            if not _check_st():
                raise RuntimeError(
                    "sentence-transformers 未安装，请运行: pip install sentence-transformers"
                )
            kwargs = {"device": self.device}
            if self.cache_dir:
                kwargs["cache_folder"] = self.cache_dir
            model_path = _resolve_model_path(self.model_name)
            _get_log().info("正在加载嵌入模型 %s (device=%s)...", model_path, self.device)
            self._model = _SentenceTransformer(model_path, **kwargs)
            _get_log().info("模型加载完成，向量维度: %d", self._model.get_sentence_embedding_dimension())
        return self._model

    def build_index(self, chunks: List[Dict[str, Any]], batch_size: int = 64) -> bool:
        """构建向量索引

        Args:
            chunks: 文档块列表 [{id, content, metadata}, ...]
            batch_size: 编码批次大小

        Returns:
            True 成功，False 失败
        """
        if not chunks:
            self._documents = []
            self._vectors = None
            self._built = True
            return True

        try:
            model = self._get_model()
            contents = [c["content"] for c in chunks]

            _get_log().info("编码 %d 个文档块 (batch=%d)...", len(contents), batch_size)
            embeddings = model.encode(
                contents,
                batch_size=batch_size,
                show_progress_bar=False,
                convert_to_numpy=True,
                normalize_embeddings=True,
            )
            if embeddings.dtype != np.float32:
                embeddings = embeddings.astype(np.float32)

            self._documents = chunks
            self._vectors = embeddings
            self._built = True
            _get_log().info("索引构建完成: %d 文档, 维度 %d", len(chunks), embeddings.shape[1])
            return True

        except Exception as e:
            _get_log().error("构建索引失败: %s", e, exc_info=True)
            return False

    def search(
        self,
        query: str,
        top_k: int = 5,
        chip_filter: Optional[str] = None,
        score_threshold: float = 0.0,
    ) -> List[Dict[str, Any]]:
        """语义检索

        Args:
            query: 查询文本
            top_k: 返回前 K 个结果
            chip_filter: 芯片/PDF 名过滤
            score_threshold: 最低相似度阈值

        Returns:
            [{id, content, metadata, distance, score}, ...] 按相似度降序
        """
        if not self._built or self._vectors is None or len(self._documents) == 0:
            return []

        try:
            model = self._get_model()
            query_vec = model.encode(
                [query],
                convert_to_numpy=True,
                normalize_embeddings=True,
            )[0].astype(np.float32)

            # 计算余弦相似度（向量已归一化，点积即余弦相似度）
            scores = self._vectors @ query_vec  # shape: (N,)

            # 应用过滤
            mask = np.ones(len(self._documents), dtype=bool)
            if chip_filter:
                for i, doc in enumerate(self._documents):
                    meta = doc.get("metadata", {})
                    # JSON chunks use chip_name, PDF chunks use pdf_name
                    doc_chip = meta.get("chip_name", "") or meta.get("pdf_name", "")
                    if chip_filter not in doc_chip and doc_chip not in chip_filter:
                        mask[i] = False

            mask &= scores >= score_threshold

            valid_indices = np.where(mask)[0]
            if len(valid_indices) == 0:
                return []

            valid_scores = scores[valid_indices]
            top_indices_in_valid = np.argsort(-valid_scores)[:top_k]
            top_indices = valid_indices[top_indices_in_valid]

            results = []
            for idx in top_indices:
                doc = self._documents[idx]
                score = float(scores[idx])
                results.append({
                    "id": doc.get("id", ""),
                    "content": doc.get("content", ""),
                    "metadata": doc.get("metadata", {}),
                    "distance": 1.0 - score,
                    "score": score,
                })
            return results

        except Exception as e:
            _get_log().error("检索失败: %s", e, exc_info=True)
            return []

    def get_stats(self) -> Dict[str, Any]:
        """返回统计信息"""
        chip_names = set()
        chunk_types = {}
        for doc in self._documents:
            meta = doc.get("metadata", {})
            if meta.get("chip_name"):
                chip_names.add(meta["chip_name"])
            ct = meta.get("chunk_type", "")
            if ct:
                chunk_types[ct] = chunk_types.get(ct, 0) + 1
        return {
            "total_chunks": len(self._documents),
            "chips": sorted(chip_names),
            "chunk_types": chunk_types,
            "embedding_model": self.model_name,
            "device": self.device,
            "vector_dim": int(self._vectors.shape[1]) if self._vectors is not None else 0,
        }

    def save(self, path_prefix: str) -> bool:
        """持久化索引到磁盘"""
        try:
            if self._vectors is not None:
                np.save(f"{path_prefix}.vecs.npy", self._vectors)
            with open(f"{path_prefix}.docs.pkl", "wb") as f:
                pickle.dump({
                    "documents": self._documents,
                    "model_name": self.model_name,
                    "built": self._built,
                }, f)
            return True
        except Exception as e:
            _get_log().error("保存失败: %s", e, exc_info=True)
            return False

    def load(self, path_prefix: str) -> bool:
        """从磁盘加载索引"""
        try:
            docs_path = f"{path_prefix}.docs.pkl"
            vecs_path = f"{path_prefix}.vecs.npy"
            if not Path(docs_path).exists():
                return False
            with open(docs_path, "rb") as f:
                data = pickle.load(f)
            self._documents = data["documents"]
            self._built = data.get("built", True)
            if Path(vecs_path).exists():
                self._vectors = np.load(vecs_path)
            return True
        except Exception as e:
            _get_log().error("加载失败: %s", e, exc_info=True)
            return False

    @property
    def documents(self) -> List[Dict[str, Any]]:
        """兼容旧接口"""
        return self._documents

    def is_built(self) -> bool:
        return self._built


def is_semantic_available() -> bool:
    """检查语义检索是否可用（sentence-transformers 已安装）"""
    return _check_st()
