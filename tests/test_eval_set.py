from pathlib import Path

from conftest import CORPUS

from pocketrag.evaluate import load_questions

QUESTIONS = Path(__file__).resolve().parents[1] / "eval" / "questions.jsonl"


def test_eval_set_is_well_formed():
    qs = load_questions(QUESTIONS)
    assert len({q.id for q in qs}) == len(qs)
    for q in qs:
        for src in q.gold_sources:
            assert (CORPUS / src).exists(), f"{q.id}: missing gold doc {src}"
        assert (q.reference_answer is None) == (not q.answerable)
    assert sum(not q.answerable for q in qs) >= 3
