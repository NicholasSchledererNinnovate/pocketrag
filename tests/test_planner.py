from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from pocketrag.planner import Planner, parse_when

SYD = ZoneInfo("Australia/Sydney")
NOW = datetime(2026, 12, 16, 16, 30, tzinfo=SYD)  # a Wednesday afternoon


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("tomorrow 9am", datetime(2026, 12, 17, 9, 0)),
        ("friday 3:30pm", datetime(2026, 12, 18, 15, 30)),
        ("wednesday", datetime(2026, 12, 23, 9, 0)),  # today's weekday means next week
        ("in 2 hours", datetime(2026, 12, 16, 18, 30)),
        ("9am", datetime(2026, 12, 17, 9, 0)),  # already past today
        ("tonight", datetime(2026, 12, 16, 20, 0)),
        ("2026-12-24 14:00", datetime(2026, 12, 24, 14, 0)),
        ("2026-12-24", datetime(2026, 12, 24, 9, 0)),
    ],
)
def test_parse_when(text, expected):
    assert parse_when(text, NOW) == expected.replace(tzinfo=SYD)


def test_parse_when_explains_what_it_accepts():
    with pytest.raises(ValueError, match="tomorrow 9am"):
        parse_when("sometime soon-ish", NOW)


def test_reminders_and_events_round_trip(tmp_path):
    p = Planner(tmp_path / "planner.json")
    assert "r1" in p.call("add_reminder", {"text": "Call Sam", "when": "tomorrow 9am"}, NOW)
    assert "Call Sam" in p.call("list_reminders", {}, NOW)
    p.call("complete_reminder", {"id": "r1"}, NOW)
    assert p.call("list_reminders", {}, NOW) == "No reminders."
    p.call("add_event", {"title": "Demo", "start": "friday 2pm", "minutes": 30}, NOW)
    clash = p.call("add_event", {"title": "Lunch", "start": "friday 2:15pm"}, NOW)
    assert "overlaps Demo" in clash
    week = p.call("list_events", {"start": "today", "days": 7}, NOW)
    assert week.index("Demo") < week.index("Lunch")
    assert "Cancelled" in p.call("cancel_event", {"id": "e2"}, NOW)
    with pytest.raises(ValueError, match="No item"):
        p.call("cancel_event", {"id": "e9"}, NOW)


def test_planner_tools_are_offered_and_saved_beside_the_index(retriever, tmp_path):
    from test_workbench import client

    c = client(retriever, tmp_path)
    names = {t["name"] for t in c.get("/mcp/tools").json()["tools"]}
    assert {"add_reminder", "list_events"} <= names
    from pocketrag.mcp_server import call_tool

    call_tool("add_reminder", {"text": "Ship it", "when": "in 1 hour"}, tmp_path / "mcp-tools.json")
    saved = c.get("/mcp/planner").json()
    assert [r["text"] for r in saved["reminders"]] == ["Ship it"]
    assert (tmp_path / "planner.json").is_file()


def test_the_guide_is_seeded_and_becomes_the_default(retriever, tmp_path):
    import time

    from fastapi.testclient import TestClient
    from test_pipeline import FakeLLM

    from pocketrag.config import Settings
    from pocketrag.kb import GUIDE
    from pocketrag.server import create_app

    s = Settings(ollama_url="http://127.0.0.1:9", db_path=tmp_path / "main.db", seed_guide=True)
    c = TestClient(create_app(s, retriever=retriever, llm=FakeLLM()))
    for _ in range(200):  # the guide is indexed in the background
        if c.get("/kb").json()["default"] == GUIDE:
            break
        time.sleep(0.05)
    kb = c.get("/kb").json()
    assert kb["default"] == GUIDE
    guide = next(col for col in kb["collections"] if col["slug"] == GUIDE)
    assert guide["chunks"] > 20
    res = c.get("/search", params={"q": "reciprocal rank fusion", "collection": GUIDE}).json()
    assert any("Fusion" in str(h) for h in res["results"])
