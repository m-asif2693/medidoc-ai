from __future__ import annotations

import pytest

from app.retrieval import reciprocal_rank_fusion


def test_scores_follow_the_rrf_formula():
    fused = dict(reciprocal_rank_fusion([["a", "b", "c"], ["b", "d"]], k=60))
    assert fused["a"] == pytest.approx(1 / 61)
    assert fused["b"] == pytest.approx(1 / 62 + 1 / 61)  # rank 2 in list 1, rank 1 in list 2
    assert fused["c"] == pytest.approx(1 / 63)
    assert fused["d"] == pytest.approx(1 / 62)


def test_agreement_between_retrievers_wins():
    # vector search ranks b second, keyword search ranks it first -> b wins overall,
    # beating a, which only one retriever found (even at rank 1).
    ranked = [key for key, _ in reciprocal_rank_fusion([["a", "b", "c"], ["b", "d", "e"]])]
    assert ranked == ["b", "a", "d", "c", "e"]  # c/e tie: first appearance breaks it


def test_duplicates_within_one_list_vote_once():
    fused = dict(reciprocal_rank_fusion([["a", "a", "b"]], k=60))
    assert fused["a"] == pytest.approx(1 / 61)
    assert fused["b"] == pytest.approx(1 / 63)


def test_k_dampens_the_head_of_each_list():
    # With k=0, rank 1 (1.0) dwarfs rank 2 (0.5); with k=60 they are nearly equal,
    # so consensus across lists matters more than a single first place.
    sharp = dict(reciprocal_rank_fusion([["a", "b"]], k=0))
    smooth = dict(reciprocal_rank_fusion([["a", "b"]], k=60))
    assert sharp["a"] / sharp["b"] == pytest.approx(2.0)
    assert smooth["a"] / smooth["b"] == pytest.approx(62 / 61)


def test_empty_inputs():
    assert reciprocal_rank_fusion([]) == []
    assert reciprocal_rank_fusion([[], []]) == []


def test_negative_k_rejected():
    with pytest.raises(ValueError):
        reciprocal_rank_fusion([["a"]], k=-1)
