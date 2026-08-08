"""
GraphRAG 测试

验证 graph_rag.py 的实体抽取和跨语言检索：
- 实体抽取正则准确性
- find_node 前缀/包含匹配
- 跨语言实体关联
- 虚假外设不产实体节点
"""
from __future__ import annotations

import pytest

pytestmark = [pytest.mark.knowledge_base]


class TestEntityExtraction:
    """实体抽取测试"""

    def test_extracts_peripheral_with_number_suffix(self, test_logger):
        """应提取带数字后缀的外设"""
        test_logger.start().set_input(text="USART1 和 USART2 的波特率配置")

        from rag.graph_rag import extract_entities_from_text
        entities = extract_entities_from_text("USART1 和 USART2 的波特率配置")

        periphs = entities.get("peripherals", [])
        assert "USART1" in periphs, "未提取到 USART1"
        assert "USART2" in periphs, "未提取到 USART2"

        test_logger.set_actual(entities=entities)
        test_logger.passed(f"提取到外设: {periphs}")

    def test_extracts_peripheral_with_letter_suffix(self, test_logger):
        """应提取带字母后缀的外设"""
        test_logger.start().set_input(text="GPIOA 和 GPIOB 的配置")

        from rag.graph_rag import extract_entities_from_text
        entities = extract_entities_from_text("GPIOA 和 GPIOB 的配置")

        periphs = entities.get("peripherals", [])
        assert "GPIOA" in periphs, "未提取到 GPIOA"
        assert "GPIOB" in periphs, "未提取到 GPIOB"

        test_logger.set_actual(entities=entities)
        test_logger.passed(f"提取到外设: {periphs}")

    def test_no_false_peripheral_extraction(self, test_logger):
        """不应从无关文本中提取虚假外设"""
        test_logger.start().set_input(text="这个文档介绍了时钟系统的工作原理")

        from rag.graph_rag import extract_entities_from_text
        entities = extract_entities_from_text("这个文档介绍了时钟系统的工作原理")

        periphs = entities.get("peripherals", [])
        # "时钟" 不应被误识别为外设
        assert "时钟" not in periphs, "误提取了'时钟'为外设"

        test_logger.set_actual(entities=entities)
        test_logger.passed("未产生虚假外设提取")


class TestNodeLookup:
    """节点查找测试"""

    def test_find_node_exact_match(self, test_logger):
        """精确匹配应返回节点"""
        test_logger.start().set_input(query="USART1")

        # TODO: 需要加载实际的知识图谱
        test_logger.skipped("需要 GraphRAG 图谱数据")

    def test_find_nodes_by_prefix_expansion(self, test_logger):
        """前缀匹配应展开为所有实例"""
        test_logger.start().set_input(query="USART")

        # TODO: 需要加载实际的知识图谱
        test_logger.skipped("需要 GraphRAG 图谱数据")

    def test_find_nodes_by_inclusion(self, test_logger):
        """包含匹配应匹配部分名称"""
        test_logger.start().set_input(query="WDG")

        # TODO: 需要加载实际的知识图谱
        test_logger.skipped("需要 GraphRAG 图谱数据")


class TestCrossLanguage:
    """跨语言测试"""

    def test_chinese_query_expands_to_english(self, test_logger):
        """中文查询应能匹配英文外设名"""
        test_logger.start().set_input(query="串口1")

        # TODO: 需要加载术语对齐表和图谱
        test_logger.skipped("需要 GraphRAG 术语表数据")
