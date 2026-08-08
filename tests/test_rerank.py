"""Rerank 重排器单元测试（阶段 C1）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from config import settings as _settings
from rag.reranker import Reranker, rerank_results

DOCS = [
    {"id": "a", "content": "GPIOA 基地址 0x40010800", "score": 0.9},
    {"id": "b", "content": "USART1 波特率寄存器 BRR", "score": 0.8},
    {"id": "c", "content": "EXTI 外部中断配置", "score": 0.7},
    {"id": "d", "content": "DMA 通道 1 配置", "score": 0.6},
]


class RerankOffTests(unittest.TestCase):
    def setUp(self):
        self.old_mode = _settings.rerank.mode

    def tearDown(self):
        _settings.rerank.mode = self.old_mode

    def test_off_mode_passthrough(self):
        _settings.rerank.mode = "off"
        r = Reranker()
        self.assertFalse(r.available)
        out = r.rerank("query", DOCS)
        self.assertEqual(out, DOCS)


class RerankApiTests(unittest.TestCase):
    def setUp(self):
        self.old_mode = _settings.rerank.mode
        self.old_key = _settings.rerank.api_key
        self.old_base = _settings.rerank.api_base
        self.old_model = _settings.rerank.api_model
        _settings.rerank.mode = "api"
        _settings.rerank.api_key = "test-key"
        _settings.rerank.api_base = "https://mock.example/v1"
        _settings.rerank.api_model = "BAAI/bge-reranker-v2-m3"

    def tearDown(self):
        _settings.rerank.mode = self.old_mode
        _settings.rerank.api_key = self.old_key
        _settings.rerank.api_base = self.old_base
        _settings.rerank.api_model = self.old_model

    def test_api_rerank_reorders_and_updates_score(self):
        r = Reranker()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "results": [
                {"index": 2, "relevance_score": 0.95},
                {"index": 0, "relevance_score": 0.90},
                {"index": 1, "relevance_score": 0.30},
            ]
        }
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.post.return_value = mock_resp
            out = r.rerank("查询", DOCS, top_n=3)

        self.assertEqual(len(out), 3)
        self.assertEqual([d["id"] for d in out], ["c", "a", "b"])
        self.assertAlmostEqual(out[0]["rerank_score"], 0.95)
        # 原始列表未被修改
        self.assertEqual(DOCS[0]["score"], 0.9)

    def test_api_failure_falls_back_to_original_order(self):
        r = Reranker()
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.post.return_value = mock_resp
            out = r.rerank("查询", DOCS, top_n=3)

        self.assertEqual(out, DOCS)

    def test_api_missing_key_skips(self):
        _settings.rerank.api_key = ""
        r = Reranker()
        self.assertFalse(r.available)
        self.assertEqual(r.rerank("查询", DOCS), DOCS)


class RerankLocalTests(unittest.TestCase):
    def setUp(self):
        self.old_mode = _settings.rerank.mode
        _settings.rerank.mode = "local"

    def tearDown(self):
        _settings.rerank.mode = self.old_mode

    def test_local_rerank_uses_cross_encoder(self):
        r = Reranker()
        mock_model = MagicMock()
        mock_model.predict.return_value = [0.5, 0.99, 0.1, 0.2]
        with patch(
            "rag.reranker._CrossEncoder",
            return_value=mock_model,
        ):
            out = r.rerank("查询", DOCS, top_n=2)

        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["id"], "b")
        self.assertAlmostEqual(out[0]["rerank_score"], 0.99)

    def test_local_model_load_failure_degrades(self):
        r = Reranker()
        with patch(
            "rag.reranker._CrossEncoder",
            side_effect=RuntimeError("no model"),
        ):
            out = r.rerank("查询", DOCS, top_n=3)
        self.assertEqual(out, DOCS)


if __name__ == "__main__":
    unittest.main()
