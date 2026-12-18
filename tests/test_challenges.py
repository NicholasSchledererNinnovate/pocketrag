"""Challenges: every file loads, the API serves them, and the browser can check each step."""

import json
import re
import typing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_pipeline import FakeLLM

from pocketrag.api.challenges import CHALLENGES_DIR, CheckType, load_challenges
from pocketrag.config import Settings
from pocketrag.kb import DEFAULT, GUIDE
from pocketrag.server import create_app

JS = Path("src/pocketrag/static/js/views/challenges.js").read_text()


def test_every_challenge_file_is_valid_and_numbered_in_order():
    challenges = load_challenges()
    assert [c.id for c in challenges] == list(range(1, len(challenges) + 1))
    assert len(challenges) >= 6
    for c in challenges:
        assert c.preset.collection in {DEFAULT, GUIDE}
        assert c.scenario.who and c.scenario.story and c.scenario.lesson
        for step in c.steps:
            if step.check.type == "tools":
                assert step.check.names


def test_every_check_type_has_a_check_in_the_browser():
    js_checks = set(re.findall(r"^\s{4}(\w+): \(", JS, flags=re.M))
    assert set(typing.get_args(CheckType)) == js_checks


def test_a_bad_file_fails_loudly(tmp_path):
    (tmp_path / "01.json").write_text(json.dumps({"id": 1, "title": "x"}))
    with pytest.raises(ValueError):
        load_challenges(tmp_path)
    good = json.loads(next(CHALLENGES_DIR.glob("*.json")).read_text())
    (tmp_path / "01.json").write_text(json.dumps(good))
    (tmp_path / "02.json").write_text(json.dumps(good))
    with pytest.raises(ValueError, match="Duplicate"):
        load_challenges(tmp_path)


def test_api_serves_the_challenges(retriever, tmp_path):
    s = Settings(ollama_url="http://127.0.0.1:9", db_path=tmp_path / "main.db", seed_guide=False)
    c = TestClient(create_app(s, retriever=retriever, llm=FakeLLM()))
    listed = c.get("/challenges").json()["challenges"]
    assert listed[0]["id"] == 1 and listed[0]["steps"]
    assert c.get("/challenges/2").json()["title"] == listed[1]["title"]
    assert c.get("/challenges/999").status_code == 404
    assert "challenges.js" in c.get("/").text
