"""Tests for the analyst-desk agent nodes, routing, history compaction, and models."""
import sys
from unittest.mock import MagicMock

import pytest

from agents import models
from agents.state import SYNTHESIZER, compact_history
from agents.supervisor import RouteDecision, route_after_supervisor, supervisor_node
from agents.synthesizer import build_synthesis_input, synthesizer_node

_lc_messages = sys.modules['langchain_core.messages']
AIMessage = _lc_messages.AIMessage
HumanMessage = _lc_messages.HumanMessage


class TestModels:
    def test_desk_models_refuse_silent_fallback_when_key_missing(self, monkeypatch):
        monkeypatch.delenv('DESK_OPENAI_API_KEY', raising=False)
        monkeypatch.setenv('OPENAI_API_KEY', 'sk-th-thesys-key')
        with pytest.raises(RuntimeError, match='DESK_OPENAI_API_KEY'):
            models.make_specialist_model()
        with pytest.raises(RuntimeError, match='DESK_OPENAI_API_KEY'):
            models.make_supervisor_model()

    def test_desk_models_pass_explicit_key_and_timeout(self, monkeypatch):
        monkeypatch.setenv('DESK_OPENAI_API_KEY', 'sk-proj-real-key')
        chat_cls = MagicMock()
        monkeypatch.setattr(models, 'ChatOpenAI', chat_cls)
        models.make_specialist_model()
        kwargs = chat_cls.call_args.kwargs
        assert kwargs['api_key'] == 'sk-proj-real-key'
        assert kwargs['timeout'] == 60
        assert kwargs['max_retries'] == 2


class TestCompactHistory:
    def test_bounds_length_and_truncates_long_ai_messages(self):
        long_ai = AIMessage('<content thesys="true">' + ('x' * 2000) + '</content>')
        msgs = [HumanMessage(f'q{i}') if i % 2 == 0 else long_ai for i in range(12)]
        out = compact_history(msgs, max_messages=4, max_chars=100)
        assert len(out) == 4
        assert out[0].content == 'q8'
        assert len(out[1].content) < 130
        assert out[1].content.endswith('… [truncated]')
        # Original message must remain untouched.
        assert len(long_ai.content) > 2000


class TestSupervisor:
    def test_canonical_order_dedup_and_scratch_reset(self):
        router = MagicMock()
        router.invoke.return_value = RouteDecision(specialists=['market', 'fundamentals', 'market'])
        update = supervisor_node({'query': 'Buy AAPL?'}, router=router)
        assert update == {
            'route': ['fundamentals', 'market'],
            'fundamentals': None,
            'news': None,
            'market': None,
        }

    def test_route_after_supervisor_fanout_and_fastpath(self):
        assert route_after_supervisor({'route': ['news', 'market']}) == ['news', 'market']
        assert route_after_supervisor({'route': []}) == [SYNTHESIZER]
        assert route_after_supervisor({}) == [SYNTHESIZER]


class TestSynthesizer:
    def test_build_synthesis_input_with_findings_and_history(self):
        state = {
            'query': 'How is AAPL?',
            'messages': [HumanMessage('How is AAPL?')],
            'market': 'Price is $200.',
            'news': None,
            'fundamentals': 'Strong cash.',
        }
        msgs = build_synthesis_input(state)
        assert '[FUNDAMENTALS ANALYST]' in msgs[-1].content
        assert '[MARKET ANALYST]' in msgs[-1].content
        assert '[NEWS ANALYST]' not in msgs[-1].content

    def test_build_synthesis_input_without_findings(self):
        msgs = build_synthesis_input({'query': 'What is P/E?'})
        assert 'No analyst notes were gathered' in msgs[-1].content
        assert 'What is P/E?' in msgs[-1].content

    def test_synthesizer_node_appends_ai_message(self):
        model = MagicMock()
        model.invoke.return_value = AIMessage('<content thesys="true">Answer</content>')
        out = synthesizer_node({'query': 'Hi'}, model=model)
        assert out['answer'] == '<content thesys="true">Answer</content>'
        assert len(out['messages']) == 1
        assert isinstance(out['messages'][0], AIMessage)


def test_synthesizer_model_upgrades_retired_configuration(monkeypatch):
    monkeypatch.setenv('SYNTHESIZER_MODEL', 'c1/openai/gpt-5/v-20250930')
    assert models.synthesizer_model_id() == 'c1/openai/gpt-5.2/v-20251230'
    monkeypatch.setenv('SYNTHESIZER_MODEL', 'custom-model')
    assert models.synthesizer_model_id() == 'custom-model'


def test_retired_model_uses_plain_text_fallback_only_for_model_errors(monkeypatch):
    primary = MagicMock()
    primary.invoke.side_effect = RuntimeError('404 The model gpt-5-2025-08-07 has been deprecated')
    backup = MagicMock()
    backup.invoke.return_value = AIMessage('The answer')
    monkeypatch.setattr('agents.synthesizer.make_specialist_model', lambda: backup)
    result = synthesizer_node({'query': 'Hi', 'market': 'Notes'}, model=primary)
    assert result['answer'] == 'The answer'
    assert 'plain text' in backup.invoke.call_args.args[0][0].content
    assert 'Notes' in backup.invoke.call_args.args[0][-1].content
    primary.invoke.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        synthesizer_node({'query': 'Hi'}, model=primary)
    backup.invoke.assert_called_once()


def test_market_specialist_can_use_overview_and_degrades_at_step_limit():
    from langgraph.errors import GraphRecursionError
    from agents.specialists import MARKET_TOOLS, market_node
    from agents.tools import get_company_overview
    assert get_company_overview in MARKET_TOOLS
    agent = MagicMock()
    agent.invoke.side_effect = GraphRecursionError('tool limit')
    result = market_node({'query': 'NVDA valuation'}, agent=agent)
    assert 'other verified findings' in result['market']
    agent.invoke.assert_called_once()
    agent.invoke.side_effect = RuntimeError('unrelated failure')
    with pytest.raises(RuntimeError, match='unrelated failure'):
        market_node({'query': 'NVDA valuation'}, agent=agent)
