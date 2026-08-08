"""
RAG 完整链路测试

验证 multi_agent_rag.py 的端到端问答质量：
- 简单问题的直接回答
- 复杂问题的多专家协作
- 答案验证器的置信度评估
- 流式输出完整性
"""
from __future__ import annotations

import pytest

pytestmark = [pytest.mark.knowledge_base]


class TestRagSimpleQueries:
    """简单查询测试"""

    def test_query_gpio_base_address(self, test_logger, skip_without_llm):
        """查询 GPIOA 基地址"""
        test_logger.start().set_input(
            query="GPIOA 的基地址是多少",
            expected_answer="0x40010800",
        )

        # TODO: 需要配置 LLM 和知识库
        test_logger.skipped("需要 --with-llm 和知识库配置")

    def test_query_usart_baudrate(self, test_logger, skip_without_llm):
        """查询 USART 波特率配置"""
        test_logger.start().set_input(
            query="如何配置 USART1 的波特率",
            expected_keywords=["BRR", "波特率", "USART"],
        )

        test_logger.skipped("需要 --with-llm 和知识库配置")


class TestRagAnswerVerification:
    """答案验证测试"""

    def test_verifier_high_confidence_on_factual(self, test_logger, skip_without_llm):
        """事实性问题应有高置信度"""
        test_logger.start().set_input(
            query="GPIOA_CRL 的复位值",
            expected_assertions=["0x44444444"],
        )

        test_logger.skipped("需要 --with-llm 和知识库配置")

    def test_verifier_catches_hallucination(self, test_logger, skip_without_llm):
        """验证器应能发现幻觉页码"""
        test_logger.start().set_input(
            query="ETH 外设的寄存器列表",
            expected_issue="JSON 来源不应附带页码",
        )

        test_logger.skipped("需要 --with-llm 和知识库配置")


class TestRagStreamingOutput:
    """流式输出测试"""

    def test_stream_yields_chunks(self, test_logger, skip_without_llm):
        """流式输出应产生多个 chunk"""
        test_logger.start().set_input(query="STM32F103 有多少个定时器")

        test_logger.skipped("需要 --with-llm 和知识库配置")

    def test_stream_final_answer_complete(self, test_logger, skip_without_llm):
        """最终答案应与 chunk 拼接一致"""
        test_logger.start().set_input(query="RCC 寄存器有哪些")

        test_logger.skipped("需要 --with-llm 和知识库配置")
