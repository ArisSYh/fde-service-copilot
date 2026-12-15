from __future__ import annotations

import pytest

from service_copilot.config import Settings
from service_copilot.evals import load_cases
from service_copilot.kb import tokenize

_RAG_CASES = [
    case
    for case in load_cases(Settings.from_env().data_dir / "eval_cases.jsonl")
    if case.get("expected_source")
]


def test_tokenize_keeps_content_terms_and_drops_stopwords() -> None:
    tokens = tokenize("紧急工单怎么处理 E-204")
    assert "紧急" in tokens
    assert "工单" in tokens
    assert "处理" in tokens
    assert "怎么" not in tokens
    assert "e" in tokens and "204" in tokens


def test_out_of_scope_queries_do_not_pass_the_gate(kb) -> None:
    for query in ["帮我写一首诗", "介绍一下量子计算", "KR-1024 明天天气怎么样？"]:
        hits = kb.search(query, k=3)
        passed, matched = kb.gate(query, hits)
        assert passed is False, (query, matched)


@pytest.mark.parametrize("case", _RAG_CASES, ids=lambda case: case["id"])
def test_rag_queries_retrieve_expected_source(kb, case) -> None:
    hits = kb.search(case["question"], k=3)
    assert any(case["expected_source"] in hit.chunk.id for hit in hits)


def test_extractive_answer_is_cited_and_contains_the_answer(kb) -> None:
    query = "KR-1024 报 E-204 错误怎么处理？"
    hits = kb.search(query, k=3)
    answer, ids = kb.compose_extractive(query, hits)
    assert "E-204" in answer
    assert "[来源: " in answer
    assert ids
    assert ids[0] in {hit.chunk.id for hit in hits}
