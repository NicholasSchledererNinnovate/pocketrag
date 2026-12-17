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


def test_gate_passes_and_fails():
    from pocketrag.evaluate import RetrievalScores, check_gate

    hybrid = RetrievalScores("hybrid", 5, 10, hit=1.0, recall=1.0, mrr=0.8, ndcg=0.82, p50_ms=1)
    assert check_gate([hybrid], {"min": {"hybrid": {"mrr": 0.75}}}) == []
    failures = check_gate([hybrid], {"min": {"hybrid": {"mrr": 0.9}, "dense": {"hit": 0.5}}})
    assert len(failures) == 2
    assert "below the floor" in failures[0]
    assert "no results" in failures[1]


def test_committed_gate_file_is_valid():
    import json
    from pathlib import Path

    gate = json.loads(Path("eval/gate.json").read_text())
    assert gate["min"]["hybrid"]["mrr"] > 0
