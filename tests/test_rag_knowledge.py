import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from config import LLMConfig
from rag.agentic_rag import JsonKnowledgeIndex, PdfKnowledgeIndex, extract_exact_keywords
from rag.chroma_retriever import ChromaRetriever
from rag.graph_rag import ChipKnowledgeGraph, _graph_cache
from rag.multi_agent_rag import GraphSpecialist, JsonSpecialistAgent, PdfSpecialistAgent


class _FakeCollection:
    def __init__(self):
        self.upserts = []
        self.query_kwargs = None
        self.old_ids = []
        self.deleted_ids = []

    def upsert(self, **kwargs):
        self.upserts.append(kwargs)

    def query(self, **kwargs):
        self.query_kwargs = kwargs
        return {
            "ids": [["doc-1"]],
            "documents": [["content"]],
            "metadatas": [[{"chip_name": "STM32"}]],
            "distances": [[0.1]],
        }

    def get(self, **kwargs):
        return {"ids": list(self.old_ids), "metadatas": []}

    def delete(self, ids):
        self.deleted_ids.extend(ids)


class _FailingRetriever:
    documents = []

    def is_built(self):
        return False

    def build_index(self, _docs):
        return False


class _CountingLlm:
    def __init__(self):
        self.calls = 0

    def invoke(self, _messages):
        self.calls += 1
        return type("Response", (), {"content": '{"entities": [], "relations": []}'})()

    def chat_json(self, **_kwargs):
        self.calls += 1
        return {"entities": [], "relations": []}


class _MemoryRetriever:
    def __init__(self, documents):
        self.documents = documents

    def is_built(self):
        return True


def _json_doc(cid, peripheral, register="", content="", chunk_type="register"):
    return {
        "id": cid,
        "content": content or f"寄存器：{peripheral}.{register}",
        "metadata": {
            "chip_name": "TEST",
            "chunk_type": chunk_type,
            "peripheral_name": peripheral,
            "register_name": register,
            "base_address": "0x40000000",
            "source_file": "registers.json",
        },
    }


class RagKnowledgeTests(unittest.TestCase):
    def test_json_file_selection_excludes_runtime_artifacts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for name in (
                "manifest.json", "graph.json", "term_align.json", "pins.json",
                "electrical.json", "registers_pdf.json", "registers.json",
                "registers_svd.json", "custom.svd.json",
            ):
                (root / name).write_text("{}", encoding="utf-8")

            selected = [p.name for p in JsonKnowledgeIndex._select_json_files(root)]

            self.assertEqual(
                selected,
                ["registers.json", "registers_svd.json", "registers_pdf.json", "custom.svd.json"],
            )

    def test_semantic_identity_ignores_source_file(self):
        base = {
            "chip_name": "STM32F103xx",
            "chunk_type": "register",
            "peripheral_name": "GPIOA",
            "register_name": "CRL",
            "resource_name": "",
            "base_address": "0x40010800",
        }
        first = {"metadata": {**base, "source_file": "registers_svd.json"}}
        second = {"metadata": {**base, "source_file": "registers_pdf.json"}}
        self.assertEqual(
            JsonKnowledgeIndex._chunk_identity(first),
            JsonKnowledgeIndex._chunk_identity(second),
        )

    def test_json_index_write_failure_is_not_reported_as_success(self):
        data = {
            "device": {"name": "TEST"},
            "peripherals": [{"name": "GPIO", "registers": []}],
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            Path(temp_dir, "registers.json").write_text(
                json.dumps(data), encoding="utf-8"
            )
            index = JsonKnowledgeIndex.__new__(JsonKnowledgeIndex)
            index.chip_name = "TEST"
            index.retriever = _FailingRetriever()
            with self.assertRaisesRegex(RuntimeError, "JSON 向量索引写入失败"):
                index.build_from_dir(temp_dir)

    def test_incremental_upsert_replaces_memory_mirror(self):
        collection = _FakeCollection()
        retriever = ChromaRetriever.__new__(ChromaRetriever)
        retriever.collection_name = "test"
        retriever._documents = [
            {"id": "same", "content": "old", "metadata": {"version": 1}}
        ]
        retriever._built = True
        retriever._get_collection = lambda: collection

        success = retriever._add_chunks_once([
            {"id": "same", "content": "new", "metadata": {"version": 2}}
        ])

        self.assertTrue(success)
        self.assertEqual(len(retriever.documents), 1)
        self.assertEqual(retriever.documents[0]["content"], "new")
        self.assertEqual(retriever.documents[0]["metadata"]["version"], 2)

    def test_source_rebuild_removes_stale_chunk_ids(self):
        collection = _FakeCollection()
        collection.old_ids = ["old-pdf", "kept-pdf"]
        retriever = ChromaRetriever.__new__(ChromaRetriever)
        retriever.collection_name = "test"
        retriever._documents = [
            {"id": "old-pdf", "content": "old", "metadata": {"source_file": "rm.pdf"}},
            {"id": "other", "content": "other", "metadata": {"source_file": "other.pdf"}},
        ]
        retriever._built = True
        retriever._get_collection = lambda: collection

        success = retriever.replace_source_chunks("rm.pdf", [
            {"id": "kept-pdf", "content": "new", "metadata": {"source_file": "rm.pdf"}}
        ])

        self.assertTrue(success)
        self.assertEqual(collection.deleted_ids, ["old-pdf"])
        self.assertEqual({doc["id"] for doc in retriever.documents}, {"kept-pdf", "other"})

    def test_interrupted_full_build_marker_clears_partial_collection(self):
        class Client:
            deleted = []

            def delete_collection(self, name):
                self.deleted.append(name)

        with tempfile.TemporaryDirectory() as directory:
            retriever = ChromaRetriever.__new__(ChromaRetriever)
            retriever.db_dir = directory
            retriever.collection_name = "pdf_chunks"
            retriever._build_in_progress = False
            retriever._documents = [{"id": "partial"}]
            retriever._built = True
            retriever._build_marker.write_text("building", encoding="utf-8")
            client = Client()

            retriever._recover_incomplete_build(client)

            self.assertEqual(client.deleted, ["pdf_chunks"])
            self.assertFalse(retriever._build_marker.exists())
            self.assertFalse(retriever._built)
            self.assertEqual(retriever.documents, [])

    def test_global_filter_uses_supported_exact_operator(self):
        collection = _FakeCollection()
        retriever = ChromaRetriever.__new__(ChromaRetriever)
        retriever._built = True
        retriever.chip_name = ""
        retriever._get_collection = lambda: collection

        results = retriever.search("GPIO", chip_filter="STM32")

        self.assertEqual(len(results), 1)
        where = collection.query_kwargs["where"]
        self.assertEqual(where["$or"][0]["chip_name"], {"$eq": "STM32"})
        self.assertNotIn("$contains", str(where))

    def test_ollama_is_available_without_api_key(self):
        config = LLMConfig(
            provider="ollama",
            api_key="",
            base_url="http://localhost:11434/v1",
            model="qwen2.5:7b",
        )
        self.assertTrue(config.available)

    def test_graph_llm_calls_are_bounded(self):
        graph = ChipKnowledgeGraph(chip_name="TEST")
        graph.load = lambda: False
        graph.save = lambda: None
        llm = _CountingLlm()
        chunks = [
            {"id": f"c{i}", "content": "GPIOA register CRL " * 20}
            for i in range(3)
        ]

        graph.build_from_chunks(
            chunks, llm=llm, use_llm=True, max_llm_chunks=1
        )

        self.assertEqual(llm.calls, 1)

    def test_graph_generic_entity_expands_all_instances(self):
        graph = ChipKnowledgeGraph(chip_name="TEST")
        graph._loaded = True
        graph.add_node("USART1", "peripheral", chunk_ids=["one"])
        graph.add_node("USART2", "peripheral", chunk_ids=["two"])
        self.assertEqual(graph.find_chunks_by_entity("USART"), ["one", "two"])

    def test_graph_resolves_json_chunks_and_never_scores_empty_evidence(self):
        graph = ChipKnowledgeGraph(chip_name="MIXED_TEST")
        graph._loaded = True
        graph.add_node("USART1", "peripheral", chunk_ids=["json-1"])
        _graph_cache["MIXED_TEST"] = graph

        class PdfIndex:
            def get_chunk_by_id(self, _cid):
                return None

        json_index = JsonKnowledgeIndex.__new__(JsonKnowledgeIndex)
        json_index.retriever = _MemoryRetriever([
            _json_doc("json-1", "USART1", chunk_type="peripheral", content="外设：USART1\n基地址：0x40013800")
        ])
        result = GraphSpecialist(PdfIndex(), json_index, "MIXED_TEST").search("USART1")
        self.assertTrue(result.success)
        self.assertEqual(result.evidence_count, 1)
        self.assertEqual(result.sources[0]["source_type"], "json")
        self.assertGreater(result.top_score, 0)

        graph.nodes["USART1"]["chunk_ids"] = ["missing"]
        empty = GraphSpecialist(PdfIndex(), json_index, "MIXED_TEST").search("USART1")
        self.assertFalse(empty.success)
        self.assertEqual(empty.evidence_count, 0)
        self.assertEqual(empty.top_score, 0.0)

    def test_keyword_search_supports_controlled_wildcard_and_address_normalization(self):
        index = PdfKnowledgeIndex.__new__(PdfKnowledgeIndex)
        index.chip_name = ""
        index.retriever = _MemoryRetriever([
            {
                "id": "pdf-1",
                "content": "GPIOA_CRL is located at 0x40010800",
                "metadata": {"title": "GPIO registers", "pdf_name": "rm.pdf"},
            }
        ])
        wildcard = index.keyword_search(["GPIOx_CRL"], mode="best")
        address = index.keyword_search(["0x4001_0800"], mode="best")
        self.assertEqual([item["id"] for item in wildcard], ["pdf-1"])
        self.assertEqual([item["id"] for item in address], ["pdf-1"])
        self.assertIn("USART", extract_exact_keywords("USART 的寄存器"))

    def test_json_structured_query_returns_complete_register_list(self):
        index = JsonKnowledgeIndex.__new__(JsonKnowledgeIndex)
        index.chip_name = "TEST"
        index.retriever = _MemoryRetriever([
            _json_doc("r1", "USART1", "CR1"),
            _json_doc("r2", "USART1", "CR2"),
            _json_doc("r3", "USART2", "CR1"),
            _json_doc("p1", "USART1", chunk_type="peripheral", content="外设：USART1\n基地址：0x40013800"),
        ])
        results = index.structured_search("USART1 有哪些寄存器")
        self.assertEqual(
            {(item["metadata"]["peripheral_name"], item["metadata"]["register_name"]) for item in results},
            {("USART1", "CR1"), ("USART1", "CR2")},
        )
        specialist = JsonSpecialistAgent(index).search("USART1 有哪些寄存器", "TEST")
        self.assertTrue(specialist.success)
        self.assertEqual(specialist.retrieval_mode, "structured")
        self.assertIn("CR1, CR2", specialist.output)

    def test_pdf_context_uses_token_budget_instead_of_300_char_cutoff(self):
        full_content = "A" * 350 + "TAIL"

        class PdfIndex:
            def hybrid_search(self, *_args, **_kwargs):
                return [{
                    "id": "p1", "score": 0.9, "title": "T", "page_start": 1,
                    "page_end": 1, "content": full_content, "pdf_name": "rm.pdf",
                    "chapter_id": "c1", "match_type": "semantic",
                }]

        result = PdfSpecialistAgent(PdfIndex()).search("configuration")
        self.assertTrue(result.success)
        self.assertIn("TAIL", result.output)
        self.assertEqual(result.evidence_count, 1)

    def test_pdf_semantic_search_applies_score_threshold(self):
        class CaptureRetriever:
            def __init__(self):
                self.threshold = None

            def is_built(self):
                return True

            def search(self, **kwargs):
                self.threshold = kwargs.get("score_threshold")
                return []

        retriever = CaptureRetriever()
        index = PdfKnowledgeIndex.__new__(PdfKnowledgeIndex)
        index.retriever = retriever
        index.search("GPIO", score_threshold=0.42)
        self.assertEqual(retriever.threshold, 0.42)

    def test_pdf_hybrid_ranking_rewards_cross_route_evidence(self):
        index = PdfKnowledgeIndex.__new__(PdfKnowledgeIndex)
        index.search = lambda *_args, **_kwargs: [
            {"id": "both", "score": 0.60, "content": "USART1", "metadata": {}},
            {"id": "semantic", "score": 0.70, "content": "serial port", "metadata": {}},
        ]
        index.keyword_search = lambda *_args, **_kwargs: [
            {"id": "both", "score": 1.0, "content": "USART1", "metadata": {}},
        ]
        results = index.hybrid_search("USART1", top_k=2)
        self.assertEqual(results[0]["id"], "both")
        self.assertEqual(results[0]["match_type"], "hybrid")
        self.assertGreater(results[0]["fusion_score"], results[1]["fusion_score"])

    def test_json_keyword_search_matches_metadata_identifiers(self):
        index = JsonKnowledgeIndex.__new__(JsonKnowledgeIndex)
        index.chip_name = "TEST"
        index.retriever = _MemoryRetriever([
            _json_doc("r1", "USART1", "CR1", content="数据位 8，停止位 1"),
            _json_doc("r2", "GPIOA", "CRL", content="端口配置低寄存"),
        ])
        results = index.keyword_search(["USART1"], top_k=5)
        self.assertEqual([item["id"] for item in results], ["r1"])
        self.assertGreater(results[0]["score"], 0)
        self.assertIn("USART1", results[0]["hit_keywords"])

    def test_json_hybrid_ranking_rewards_cross_route_evidence(self):
        index = JsonKnowledgeIndex.__new__(JsonKnowledgeIndex)
        index.search = lambda *_args, **_kwargs: [
            {"id": "both", "score": 0.60, "content": "GPIOA_CRL", "metadata": {"chunk_type": "register"}},
            {"id": "semantic", "score": 0.70, "content": "端口配置", "metadata": {"chunk_type": "register"}},
        ]
        index.keyword_search = lambda *_args, **_kwargs: [
            {"id": "both", "score": 1.0, "content": "GPIOA_CRL", "metadata": {"chunk_type": "register"}},
        ]
        index.chip_name = "TEST"
        results = index.hybrid_search("GPIOA_CRL 寄存器", top_k=2)
        self.assertEqual(results[0]["id"], "both")
        self.assertEqual(results[0]["match_type"], "hybrid")
        self.assertGreater(results[0]["fusion_score"], results[1]["fusion_score"])


if __name__ == "__main__":
    unittest.main()
