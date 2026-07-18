"""
ChromaDB 向量检索器

使用 chromadb 作为向量数据库后端，替换原 numpy 方案。

特性：
- 持久化存储到 backend/chroma_db/，进程退出后索引保留
- 复用本地 bge-small-zh-v1.5 模型（自定义 EmbeddingFunction，绕开 HuggingFace 在线检查）
- 支持 metadata where 过滤（chip_name / pdf_name）
- 接口与 SemanticRetriever 兼容，可无缝替换

两个 collection：
- pdf_chunks：PDF 章节块
- json_chunks：芯片 JSON 结构化数据块
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Dict, Any, Optional

# 日志（懒导入）
_log = None
def _get_log():
    global _log
    if _log is None:
        try:
            from logger import get_logger
            _log = get_logger('rag', 'chroma')
        except Exception:
            import logging
            _log = logging.getLogger('embview.rag.chroma')
    return _log


# 默认模型（与原 SemanticRetriever 一致，中文友好）
DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"
# 本地模型路径（优先使用，避免在线下载）
_LOCAL_MODEL_DIR = Path(__file__).resolve().parent.parent / "hf_models" / "bge-small-zh-v1.5"

# 默认持久化路径
_DEFAULT_DB_DIR = Path(__file__).resolve().parent.parent / "chroma_db"


def _resolve_chip_vectors_dir(chip_name: str) -> Path:
    """解析芯片向量库目录：data/chips/{chip}/vectors/

    优先使用 ChipFileManager 的统一路径，确保与芯片文件同目录管理。
    """
    try:
        from config import settings
        return settings.chips.chip_dir(chip_name) / "vectors"
    except Exception:
        # 兜底：直接拼接
        return Path(__file__).resolve().parent.parent.parent / "data" / "chips" / chip_name / "vectors"


def _resolve_model_path(model_name: str) -> str:
    """解析模型路径：本地存在则用本地路径，否则用模型名"""
    if model_name == DEFAULT_MODEL and _LOCAL_MODEL_DIR.exists():
        if (_LOCAL_MODEL_DIR / "pytorch_model.bin").exists() or \
           (_LOCAL_MODEL_DIR / "model.safetensors").exists():
            return str(_LOCAL_MODEL_DIR)
    return model_name


def _auto_device() -> str:
    """自动检测设备：有 CUDA 用 CUDA，否则 CPU"""
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
    except ImportError:
        pass
    return "cpu"


# 延迟导入 chromadb
_CHROMA_AVAILABLE = False
_chromadb = None

def _check_chroma() -> bool:
    global _CHROMA_AVAILABLE, _chromadb
    if _CHROMA_AVAILABLE:
        return True
    try:
        import chromadb
        _chromadb = chromadb
        _CHROMA_AVAILABLE = True
        return True
    except ImportError:
        return False


class LocalBgeEmbeddingFunction:
    """自定义嵌入函数，复用本地 bge-small-zh-v1.5 模型

    继承 chromadb EmbeddingFunction 协议以满足 1.x 版本的校验要求
    （name() / build_from_config / get_config）。
    """

    def __init__(self, model_path: str, device: str = ""):
        self.model_path = model_path
        self.device = device or _auto_device()
        self._model = None

    def _get_model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            _get_log().info("正在加载嵌入模型 %s (device=%s)...", self.model_path, self.device)
            self._model = SentenceTransformer(self.model_path, device=self.device)
            # 兼容新旧 API（5.x 改名为 get_embedding_dimension）
            get_dim = getattr(self._model, 'get_embedding_dimension',
                              getattr(self._model, 'get_sentence_embedding_dimension', None))
            dim = get_dim() if get_dim else 0
            _get_log().info("模型加载完成，向量维度: %d", dim)
        return self._model

    def __call__(self, input: List[str]) -> List[List[float]]:
        """chromadb 调用入口：输入文档列表，返回向量列表"""
        model = self._get_model()
        embeddings = model.encode(
            input,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        if hasattr(embeddings, 'tolist'):
            return embeddings.tolist()
        return [list(e) for e in embeddings]

    # ---------- chromadb EmbeddingFunction 协议要求的方法 ----------

    @staticmethod
    def name() -> str:
        """返回嵌入函数名称（chromadb 校验要求，不能等于 'default'）"""
        return "local-bge-small-zh-v1.5"

    def default_space(self) -> str:
        return "cosine"

    def supported_spaces(self) -> List[str]:
        return ["cosine", "l2", "ip"]

    def max_tokens_per_input(self) -> int:
        # bge-small-zh-v1.5 基于 BERT，上限 512 token
        return 512

    def build_from_config(self, config: Dict[str, Any]) -> "LocalBgeEmbeddingFunction":
        """从配置重建嵌入函数（chromadb 持久化加载时调用）"""
        return LocalBgeEmbeddingFunction(
            model_path=config.get("model_path", _resolve_model_path(DEFAULT_MODEL)),
            device=config.get("device", _auto_device()),
        )

    def get_config(self) -> Dict[str, Any]:
        """返回嵌入函数配置（chromadb 持久化时调用）"""
        return {
            "model_path": self.model_path,
            "device": self.device,
        }

    def embed_query(self, input: List[str]) -> List[List[float]]:
        """查询文本嵌入（与文档嵌入用同一模型，bge 不区分 query/doc）"""
        return self.__call__(input)


class ChromaRetriever:
    """ChromaDB 向量检索器（按芯片分库）

    接口与 SemanticRetriever 兼容，可无缝替换。
    V6 起支持按芯片分库：每芯片一个独立的 PersistentClient 子目录，
    删除芯片时直接删目录，互不干扰。

    使用：
        # 按芯片分库（推荐）
        retriever = ChromaRetriever(collection_name="pdf_chunks", chip_name="STM32F103xx")
        retriever.build_index(chunks)
        results = retriever.search("GPIOA基地址", top_k=5)

        # 旧方式（全局共享库，兼容）
        retriever = ChromaRetriever(collection_name="pdf_chunks", db_dir="backend/chroma_db")
    """

    def __init__(
        self,
        collection_name: str = "pdf_chunks",
        model_name: str = DEFAULT_MODEL,
        db_dir: str = "",
        device: str = "",
        chip_name: str = "",
    ):
        self.collection_name = collection_name
        self.model_name = model_name
        self.chip_name = chip_name
        self.device = device or _auto_device()

        # db_dir 优先级：显式传入 > 按芯片分库 > 全局默认
        if db_dir:
            self.db_dir = db_dir
        elif chip_name:
            # 按芯片分库：data/chips/{chip}/vectors/
            self.db_dir = str(_resolve_chip_vectors_dir(chip_name))
        else:
            self.db_dir = str(_DEFAULT_DB_DIR)

        self._client = None
        self._collection = None
        self._ef = None
        self._built = False
        # 内存中保留一份文档列表，兼容旧接口（documents 属性、get_stats）
        self._documents: List[Dict[str, Any]] = []

    # ---------- 懒加载 ----------

    def _get_client(self):
        if self._client is None:
            if not _check_chroma():
                raise RuntimeError(
                    "chromadb 未安装，请运行: pip install chromadb"
                )
            Path(self.db_dir).mkdir(parents=True, exist_ok=True)
            _get_log().info("初始化 ChromaDB 持久化客户端: %s", self.db_dir)
            self._client = _chromadb.PersistentClient(path=self.db_dir)
        return self._client

    def _get_embedding_function(self) -> LocalBgeEmbeddingFunction:
        if self._ef is None:
            model_path = _resolve_model_path(self.model_name)
            self._ef = LocalBgeEmbeddingFunction(model_path=model_path, device=self.device)
        return self._ef

    def _get_collection(self):
        if self._collection is None:
            client = self._get_client()
            ef = self._get_embedding_function()
            self._collection = client.get_or_create_collection(
                name=self.collection_name,
                embedding_function=ef,
                metadata={"hnsw:space": "cosine"},
            )
        return self._collection

    def _reset_collection(self, reason: str = "") -> None:
        """重置 collection（删除损坏的 HNSW 索引，下次访问会自动重建空集合）

        用于 HNSW 索引损坏时的自动恢复。注意：会丢失该 collection 的所有数据，
        调用方应在上层触发重建（如重新解析 PDF/JSON）。

        V6.1: 同时清理磁盘上的 segment 目录（HNSW 损坏的根因是 segment 目录中
        缺少实际的 HNSW 二进制文件，只有 index_metadata.pickle 残留）。

        Args:
            reason: 重置原因（仅用于日志）
        """
        try:
            client = self._get_client()
            try:
                client.delete_collection(self.collection_name)
                _get_log().warning("已删除损坏的 collection=%s（原因: %s）",
                                   self.collection_name, reason or "未指定")
            except Exception:
                pass
            self._collection = None
            self._documents = []
            self._built = False

            # V6.1: 清理磁盘上残留的 segment 目录（损坏的 HNSW 文件）
            # chromadb 1.x 每个 collection 有一个 UUID 子目录，存放 HNSW 索引文件
            # 损坏时目录里只有 index_metadata.pickle，缺少实际的 .bin 文件
            # 不清理的话，重建 collection 可能复用这些损坏的文件
            try:
                import shutil
                db_path = Path(self.db_dir)
                if db_path.exists():
                    # 删除所有非 sqlite3 的子目录（segment 目录）
                    for item in db_path.iterdir():
                        if item.is_dir() and item.name != "chroma.sqlite3":
                            try:
                                shutil.rmtree(item)
                                _get_log().info("已清理 segment 目录: %s", item.name)
                            except Exception:
                                pass
            except Exception as e:
                _get_log().warning("清理 segment 目录失败（非致命）: %s", e)

        except Exception as e:
            _get_log().error("重置 collection 失败: %s", e, exc_info=True)

    @staticmethod
    def _is_hnsw_error(e: Exception) -> bool:
        """判断异常是否为 HNSW 索引损坏（需要重置 collection 才能恢复）"""
        if e is None:
            return False
        msg = str(e).lower()
        # ChromaDB HNSW 损坏的典型错误信息
        return any(kw in msg for kw in (
            "hnsw",
            "segment reader",
            "backfill request to compactor",
            "error constructing",
        ))

    def _clean_corrupted_segments(self, reason: str = "") -> bool:
        """软恢复：只清理损坏的 segment 目录，不删除 collection

        V6.1: ChromaDB 1.x 的 HNSW 索引存在 segment 目录中，而原始 embeddings
        存储在 chroma.sqlite3。当 HNSW 损坏（.bin 文件缺失）时，只需清理
        segment 目录，ChromaDB 会在下次访问时从 sqlite3 重建 HNSW 索引。

        与 _reset_collection 的区别：
        - _reset_collection: 删除 collection + segment（数据丢失，需重新嵌入）
        - _clean_corrupted_segments: 只删 segment（数据保留，HNSW 自动重建）

        Returns:
            True 如果清理成功
        """
        try:
            # 关闭当前 collection 连接（避免文件锁冲突）
            self._collection = None
            self._client = None  # 也关闭 client，确保文件句柄释放

            import shutil
            db_path = Path(self.db_dir)
            if not db_path.exists():
                return False

            cleaned = 0
            for item in db_path.iterdir():
                # 只删除 UUID 命名的 segment 子目录（不删 chroma.sqlite3）
                if item.is_dir() and item.name != "chroma.sqlite3":
                    try:
                        shutil.rmtree(item)
                        cleaned += 1
                        _get_log().info("已清理损坏 segment: %s", item.name)
                    except Exception as e:
                        _get_log().warning("清理 segment %s 失败: %s", item.name, e)

            _get_log().info("软恢复完成: 清理 %d 个 segment 目录 (collection=%s, 原因=%s)",
                            cleaned, self.collection_name, reason or "未指定")
            return True

        except Exception as e:
            _get_log().error("软恢复清理 segment 失败: %s", e, exc_info=True)
            return False

    # ---------- 索引构建 ----------

    def build_index(self, chunks: List[Dict[str, Any]], batch_size: int = 64) -> bool:
        """构建向量索引（会清空原有 collection 重新写入）

        Args:
            chunks: 文档块列表 [{id, content, metadata}, ...]
            batch_size: 批量写入大小

        Returns:
            True 成功，False 失败
        """
        if not chunks:
            self._documents = []
            self._built = True
            return True

        try:
            # 清空原 collection（删除后重建，避免重复 id 冲突）
            client = self._get_client()
            try:
                client.delete_collection(self.collection_name)
                _get_log().info("已清空旧 collection: %s", self.collection_name)
            except Exception:
                pass  # collection 不存在时忽略
            self._collection = None  # 重置缓存

            collection = self._get_collection()

            # 准备批量写入数据（V6.1: 按 ID 去重，保留最后一次出现，避免同批次 ID 冲突）
            seen: Dict[str, int] = {}
            uniq_chunks: List[Dict[str, Any]] = []
            for c in chunks:
                cid = c.get("id") or ""
                if not cid:
                    continue
                if cid in seen:
                    uniq_chunks[seen[cid]] = c  # 覆盖 earlier
                else:
                    seen[cid] = len(uniq_chunks)
                    uniq_chunks.append(c)

            ids = []
            documents = []
            metadatas = []
            for c in uniq_chunks:
                ids.append(c.get("id", ""))
                documents.append(c.get("content", ""))
                metadatas.append(self._sanitize_metadata(c.get("metadata", {})))

            dup_dropped = len(chunks) - len(uniq_chunks)
            if dup_dropped > 0:
                _get_log().warning("ChromaDB 写入前按 ID 去重: %d → %d (丢弃 %d 个重复)",
                                   len(chunks), len(uniq_chunks), dup_dropped)

            # 批量写入（V6.1: 用 upsert 代替 add，跨批次 ID 冲突时自动覆盖）
            total = len(ids)
            for i in range(0, total, batch_size):
                end = min(i + batch_size, total)
                collection.upsert(
                    ids=ids[i:end],
                    documents=documents[i:end],
                    metadatas=metadatas[i:end],
                )
            _get_log().info("ChromaDB 索引构建完成: %d 文档 → collection=%s",
                            total, self.collection_name)

            self._documents = uniq_chunks
            self._built = True
            return True

        except Exception as e:
            _get_log().error("ChromaDB 构建索引失败: %s", e, exc_info=True)
            return False

    def _sanitize_metadata(self, meta: Dict[str, Any]) -> Dict[str, Any]:
        """清理 metadata：chromadb 只支持 str/int/float/bool，不支持 None 和嵌套"""
        clean = {}
        for k, v in meta.items():
            if v is None:
                continue
            if isinstance(v, (str, int, float, bool)):
                clean[k] = v
            elif isinstance(v, list):
                # 列表转成逗号分隔字符串
                clean[k] = ",".join(str(x) for x in v)
            else:
                clean[k] = str(v)
        return clean

    # ---------- 检索 ----------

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
            chip_filter: 芯片/PDF 名过滤（模糊匹配 chip_name 或 pdf_name）
            score_threshold: 最低相似度阈值

        Returns:
            [{id, content, metadata, distance, score}, ...] 按相似度降序
        """
        if not self._built:
            return []

        try:
            collection = self._get_collection()

            # 构建 where 过滤条件
            # V6: 按芯片分库时（self.chip_name 非空），物理隔离已保证所有文档属于该芯片，
            # 无需再应用 chip_filter（避免因元数据字段缺失而误过滤掉所有结果）
            where = None
            if chip_filter and not self.chip_name:
                # 仅全局共享库才需要 chip_filter 做软隔离
                where = {
                    "$or": [
                        {"chip_name": {"$contains": chip_filter}},
                        {"pdf_name": {"$contains": chip_filter}},
                    ]
                }

            query_kwargs = {
                "query_texts": [query],
                "n_results": top_k,
            }
            if where:
                query_kwargs["where"] = where

            raw = collection.query(**query_kwargs)

            # 解析结果
            results = []
            ids_batch = raw.get("ids", [[]])
            docs_batch = raw.get("documents", [[]])
            metas_batch = raw.get("metadatas", [[]])
            dists_batch = raw.get("distances", [[]])

            if not ids_batch or not ids_batch[0]:
                return []

            for i, cid in enumerate(ids_batch[0]):
                doc = docs_batch[0][i] if i < len(docs_batch[0]) else ""
                meta = metas_batch[0][i] if i < len(metas_batch[0]) else {}
                dist = dists_batch[0][i] if i < len(dists_batch[0]) else 1.0
                # cosine 距离 → 相似度分数
                score = 1.0 - dist
                if score < score_threshold:
                    continue
                results.append({
                    "id": cid,
                    "content": doc,
                    "metadata": meta,
                    "distance": dist,
                    "score": score,
                })
            return results

        except Exception as e:
            if self._is_hnsw_error(e):
                _get_log().warning("ChromaDB HNSW 损坏 (search)，尝试软恢复: %s", e)
                if self._clean_corrupted_segments(reason="HNSW corrupted (search)"):
                    try:
                        # 软恢复后重试检索（HNSW 会从 sqlite3 重建）
                        collection = self._get_collection()
                        raw = collection.query(**query_kwargs)
                        results = []
                        ids_batch = raw.get("ids", [[]])
                        docs_batch = raw.get("documents", [[]])
                        metas_batch = raw.get("metadatas", [[]])
                        dists_batch = raw.get("distances", [[]])
                        if ids_batch and ids_batch[0]:
                            for i, cid in enumerate(ids_batch[0]):
                                doc = docs_batch[0][i] if i < len(docs_batch[0]) else ""
                                meta = metas_batch[0][i] if i < len(metas_batch[0]) else {}
                                dist = dists_batch[0][i] if i < len(dists_batch[0]) else 1.0
                                score = 1.0 - dist
                                if score < score_threshold:
                                    continue
                                results.append({
                                    "id": cid, "content": doc, "metadata": meta,
                                    "distance": dist, "score": score,
                                })
                        _get_log().info("软恢复后检索成功，返回 %d 结果", len(results))
                        return results
                    except Exception as e2:
                        _get_log().error("软恢复后检索仍失败: %s", e2)
                # 软恢复失败，执行硬重置
                _get_log().error("软恢复失败，执行硬重置 collection=%s（需重新嵌入）", self.collection_name)
                self._reset_collection(reason="HNSW corrupted, soft recovery failed (search)")
            else:
                _get_log().error("ChromaDB 检索失败: %s", e, exc_info=True)
            return []

    # ---------- 兼容旧接口 ----------

    def get_stats(self) -> Dict[str, Any]:
        """返回统计信息"""
        chip_names = set()
        chunk_types = {}
        for doc in self._documents:
            meta = doc.get("metadata", {})
            if meta.get("chip_name"):
                chip_names.add(meta["chip_name"])
            if meta.get("pdf_name"):
                chip_names.add(meta["pdf_name"])
            ct = meta.get("chunk_type", "")
            if ct:
                chunk_types[ct] = chunk_types.get(ct, 0) + 1
        return {
            "total_chunks": len(self._documents),
            "chips": sorted(chip_names),
            "chunk_types": chunk_types,
            "embedding_model": self.model_name,
            "device": self.device,
            "backend": "chromadb",
            "collection": self.collection_name,
            "db_dir": self.db_dir,
        }

    @property
    def documents(self) -> List[Dict[str, Any]]:
        """兼容旧接口"""
        return self._documents

    def is_built(self) -> bool:
        return self._built

    # ---------- 增量添加 ----------

    def add_chunks(self, chunks: List[Dict[str, Any]], batch_size: int = 64) -> bool:
        """增量添加文档块（upsert 语义，相同 id 会被覆盖，不会清空已有数据）

        用于多 PDF / 多 JSON 累加索引的场景。

        Args:
            chunks: 文档块列表 [{id, content, metadata}, ...]
            batch_size: 批量写入大小

        Returns:
            True 成功，False 失败

        Note:
            若写入时遇到 HNSW 索引损坏，会自动重置 collection 后重试一次
            （会丢失原有数据，但能恢复服务可用性）。
        """
        if not chunks:
            return True

        # 第一次尝试
        if self._add_chunks_once(chunks, batch_size):
            return True

        # 首次失败，先尝试软恢复（清理 segment，保留 sqlite3 数据）
        _get_log().warning("add_chunks 首次失败，尝试软恢复后重试 (collection=%s)",
                           self.collection_name)
        if self._clean_corrupted_segments(reason="add_chunks first attempt failed"):
            if self._add_chunks_once(chunks, batch_size):
                return True

        # 软恢复也失败，执行硬重置（数据丢失，需重新嵌入）
        _get_log().error("软恢复失败，执行硬重置 collection=%s", self.collection_name)
        self._reset_collection(reason="add_chunks failed, soft recovery exhausted")
        return self._add_chunks_once(chunks, batch_size)

    def _add_chunks_once(self, chunks: List[Dict[str, Any]], batch_size: int = 64) -> bool:
        """add_chunks 的单次实现（不含 HNSW 自动恢复）"""
        try:
            collection = self._get_collection()

            # 对同批次去重（保留最后一个），避免 upsert 报 DuplicateIDError
            seen = {}
            for c in chunks:
                cid = c.get("id") or ""
                if not cid:
                    continue
                seen[cid] = c

            ids = []
            documents = []
            metadatas = []
            for cid, c in seen.items():
                ids.append(cid)
                documents.append(c.get("content", ""))
                metadatas.append(self._sanitize_metadata(c.get("metadata", {})))

            total = len(ids)
            for i in range(0, total, batch_size):
                end = min(i + batch_size, total)
                collection.upsert(
                    ids=ids[i:end],
                    documents=documents[i:end],
                    metadatas=metadatas[i:end],
                )
            _get_log().info("ChromaDB 增量写入 %d 文档 → collection=%s（去重前 %d）",
                            total, self.collection_name, len(chunks))

            # 累加到内存文档列表
            existing_ids = {d.get("id") for d in self._documents}
            for c in chunks:
                if c.get("id") not in existing_ids:
                    self._documents.append(c)
            self._built = True
            return True

        except Exception as e:
            _get_log().error("ChromaDB 增量写入失败: %s", e, exc_info=True)
            return False

    # ---------- 持久化兼容（chromadb 自动持久化，无需显式 save/load）----------

    def save(self, path_prefix: str) -> bool:
        """ChromaDB 自动持久化，无需显式保存（保留接口兼容）"""
        return True

    def load(self, path_prefix: str) -> bool:
        """从已有 ChromaDB 加载索引（不重建）

        Args:
            path_prefix: 未使用，仅保留接口兼容

        Note:
            V6.1: 若检测到 HNSW 索引损坏，先尝试软恢复（只清理 segment 目录，
            保留 sqlite3 中的 embeddings），从 sqlite3 重建 HNSW。软恢复失败
            才执行硬重置（删除 collection，需重新嵌入）。
        """
        try:
            return self._do_load()
        except Exception as e:
            if self._is_hnsw_error(e):
                _get_log().warning("ChromaDB HNSW 损坏 (load)，尝试软恢复: %s", e)
                if self._clean_corrupted_segments(reason="HNSW corrupted (load)"):
                    try:
                        if self._do_load():
                            _get_log().info("软恢复成功，从 sqlite3 重建 HNSW 索引 (collection=%s)",
                                            self.collection_name)
                            return True
                    except Exception as e2:
                        _get_log().error("软恢复后加载仍失败: %s", e2)
                # 软恢复失败，执行硬重置
                _get_log().error("软恢复失败，执行硬重置 collection=%s（需重新嵌入）", self.collection_name)
                self._reset_collection(reason="HNSW corrupted, soft recovery failed (load)")
            else:
                _get_log().error("ChromaDB 加载失败: %s", e, exc_info=True)
            return False

    def _do_load(self) -> bool:
        """load 的内部实现（不含 HNSW 恢复逻辑）"""
        collection = self._get_collection()
        count = collection.count()
        if count > 0:
            # 拉取全部文档到内存（兼容 documents 属性）
            all_data = collection.get(include=["documents", "metadatas"])
            ids = all_data.get("ids", [])
            docs = all_data.get("documents", [])
            metas = all_data.get("metadatas", [])
            self._documents = [
                {"id": ids[i], "content": docs[i] if i < len(docs) else "",
                 "metadata": metas[i] if i < len(metas) else {}}
                for i in range(len(ids))
            ]
            self._built = True
            _get_log().info("从 ChromaDB 加载 collection=%s, %d 文档",
                            self.collection_name, count)
            return True
        return False


def is_chroma_available() -> bool:
    """检查 ChromaDB 是否可用"""
    return _check_chroma()
