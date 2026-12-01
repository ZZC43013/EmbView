"""确保发行版只通过 API 执行模型推理。"""
from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from config import EmbeddingConfig, RerankConfig, TranslationConfig  # noqa: E402


def test_embedding_is_always_api_only(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODE", "local")
    config = EmbeddingConfig()
    assert config.mode == "api"
    assert config.is_local is False


def test_removed_local_modes_are_migrated(monkeypatch):
    monkeypatch.setenv("TRANSLATION_MODE", "local")
    monkeypatch.setenv("RERANK_MODE", "local")
    assert TranslationConfig().mode == "llm"
    assert RerankConfig().mode == "off"


def test_runtime_has_no_local_model_dependencies():
    production_files = list(BACKEND.rglob("*.py"))
    source = "\n".join(path.read_text(encoding="utf-8") for path in production_files)
    for forbidden in ("import torch", "import transformers", "sentence_transformers"):
        assert forbidden not in source
