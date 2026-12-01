"""Exact facts skip LLM calls; explanatory questions retain the full pipeline."""
import sys
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from rag.multi_agent_rag import MultiAgentRAGEngine


def engine_with(matches):
    engine = MultiAgentRAGEngine.__new__(MultiAgentRAGEngine)
    engine.json_index = Mock()
    engine.json_index.structured_search.return_value = matches
    engine._get_llm = Mock(side_effect=RuntimeError('LLM path'))
    return engine


def test_exact_fact_uses_source_and_zero_model_calls():
    engine = engine_with([{'content': '外设：USART1\n基地址：0x40011000', 'metadata': {
        'peripheral_name': 'USART1', 'chunk_type': 'peripheral', 'source_file': 'registers.json'}}])
    events = list(engine.run('USART1 的基地址是多少？', chip_name='TEST'))
    engine._get_llm.assert_not_called()
    assert any(e.type == 'answer' and '0x40011000' in e.content for e in events)
    assert events[-1].content['reason'] == 'structured_fact'
    assert any(e.type == 'source' and e.content['source_file'] == 'registers.json' for e in events)


def test_explanations_and_ambiguous_sources_do_not_short_circuit():
    import pytest
    item = {'content': '基地址：0x1', 'metadata': {'peripheral_name': 'USART1'}}
    for query, matches in [('USART1 的基地址是多少，为什么这样分配？', [item]),
                           ('USART1 基地址', [item, item]), ('USART1 基地址', [])]:
        engine = engine_with(matches)
        with pytest.raises(RuntimeError, match='LLM path'):
            list(engine.run(query))
