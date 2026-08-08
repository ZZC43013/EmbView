"""
嵌入向量质量测试

验证嵌入模型的语义表达能力：
- 相似文本的向量距离应较近
- 不相关文本的向量距离应较远
- 中英文跨语言对齐能力
"""
from __future__ import annotations

import pytest
import numpy as np

pytestmark = [pytest.mark.embedding]


class TestEmbeddingSimilarity:
    """嵌入相似度测试"""

    def test_similar_texts_high_similarity(self, test_logger):
        """语义相似的文本应有高相似度"""
        test_logger.start().set_input(
            text_a="GPIOA 配置寄存器低字节",
            text_b="GPIOA 端口配置低寄存器",
        )

        try:
            from sentence_transformers import SentenceTransformer
        except ImportError:
            test_logger.skipped("sentence-transformers 未安装")
            return

        model = SentenceTransformer("BAAI/bge-small-zh-v1.5")
        emb_a = model.encode("GPIOA 配置寄存器低字节")
        emb_b = model.encode("GPIOA 端口配置低寄存器")

        sim = float(np.dot(emb_a, emb_b) / (np.linalg.norm(emb_a) * np.linalg.norm(emb_b)))

        test_logger.set_actual(similarity=sim)

        if sim < 0.7:
            test_logger.failed(f"相似度过低: {sim:.3f}")
        else:
            test_logger.passed(f"相似文本相似度: {sim:.3f}")

    def test_dissimilar_texts_low_similarity(self, test_logger):
        """语义无关的文本应有低相似度"""
        test_logger.start().set_input(
            text_a="USART 波特率配置",
            text_b="ADC 模拟输入通道",
        )

        try:
            from sentence_transformers import SentenceTransformer
        except ImportError:
            test_logger.skipped("sentence-transformers 未安装")
            return

        model = SentenceTransformer("BAAI/bge-small-zh-v1.5")
        emb_a = model.encode("USART 波特率配置")
        emb_b = model.encode("ADC 模拟输入通道")

        sim = float(np.dot(emb_a, emb_b) / (np.linalg.norm(emb_a) * np.linalg.norm(emb_b)))

        test_logger.set_actual(similarity=sim)

        if sim > 0.5:
            test_logger.failed(f"不相关文本相似度过高: {sim:.3f}")
        else:
            test_logger.passed(f"不相关文本相似度: {sim:.3f}")

    def test_cross_language_alignment(self, test_logger):
        """中英文跨语言对齐测试"""
        test_logger.start().set_input(
            zh="通用输入输出端口配置",
            en="General-purpose I/O port configuration",
        )

        try:
            from sentence_transformers import SentenceTransformer
        except ImportError:
            test_logger.skipped("sentence-transformers 未安装")
            return

        # bge-m3 支持跨语言，bge-small-zh 不支持
        model = SentenceTransformer("BAAI/bge-m3")
        emb_zh = model.encode("通用输入输出端口配置")
        emb_en = model.encode("General-purpose I/O port configuration")

        sim = float(np.dot(emb_zh, emb_en) / (np.linalg.norm(emb_zh) * np.linalg.norm(emb_en)))

        test_logger.set_actual(cross_lang_similarity=sim)

        if sim < 0.6:
            test_logger.failed(f"跨语言对齐度低: {sim:.3f}")
        else:
            test_logger.passed(f"跨语言对齐度: {sim:.3f}")
