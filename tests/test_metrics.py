import pytest

from pocketrag.evaluate import dedupe, hit_at_k, mrr, ndcg_at_k, recall_at_k


def test_dedupe_keeps_first_occurrence_order():
    assert dedupe(["a", "b", "a", "c", "b"]) == ["a", "b", "c"]


def test_metrics_on_known_ranking():
    ranked, gold = ["x", "a", "y", "b"], {"a", "b"}
    assert hit_at_k(ranked, gold, 1) == 0.0
    assert hit_at_k(ranked, gold, 2) == 1.0
    assert recall_at_k(ranked, gold, 2) == 0.5
    assert recall_at_k(ranked, gold, 4) == 1.0
    assert mrr(ranked, gold) == 0.5
    assert mrr(["x"], gold) == 0.0


def test_ndcg_perfect_and_partial():
    assert ndcg_at_k(["a", "b", "x"], {"a", "b"}, 3) == pytest.approx(1.0)
    partial = ndcg_at_k(["x", "a"], {"a"}, 2)
    assert 0 < partial < 1
