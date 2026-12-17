"""Challenges: preset lab exercises that the web app sets up and checks by itself.

Each challenge is one JSON file in ``pocketrag/challenges/``. The file says what to set up
(knowledge base, search type, switches, context budget, a starter question), the goal, hints,
and one check per step. The browser runs the checks against the live event stream, so this
router only validates the files and serves them.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .state import AppState

CHALLENGES_DIR = Path(__file__).resolve().parent.parent / "challenges"

# What the browser knows how to check. Adding a type means adding it to views/challenges.js.
CheckType = Literal[
    "abstain", "keyword_only", "searches_disagree", "starved", "fed", "ungrounded", "tools"
]
View = Literal["pipeline", "kb", "rag", "mcp", "context", "load"]


class Check(BaseModel):
    type: CheckType
    names: list[str] = Field(
        default_factory=list, description="For 'tools': the tools that must all be called"
    )


class Step(BaseModel):
    text: str
    check: Check


class ContextPreset(BaseModel):
    budget: int = Field(8192, ge=256, le=32768)
    reserve: int = Field(512, ge=0, le=4096)
    strategy: Literal["oldest", "passages", "none"] = "oldest"
    memory: bool = True


class Preset(BaseModel):
    view: View = "pipeline"
    collection: str
    search: Literal["keyword", "dense", "hybrid"] = "hybrid"
    switches: dict[Literal["context", "instructions", "generate", "stream", "tools"], bool] = Field(
        default_factory=dict
    )
    ctx: ContextPreset | None = None
    question: str = ""


class Scenario(BaseModel):
    """Where this matters at work: who hits the problem, what happens, what the technique buys."""

    who: str
    story: str
    lesson: str


class Challenge(BaseModel):
    id: int = Field(ge=1)
    title: str
    level: Literal["starter", "intermediate", "advanced"]
    teaches: str
    goal: str
    scenario: Scenario
    why: str
    preset: Preset
    hints: list[str] = Field(min_length=1)
    steps: list[Step] = Field(min_length=1)


def load_challenges(folder: Path = CHALLENGES_DIR) -> list[Challenge]:
    """Read and validate every challenge file, in id order. A bad file fails loudly."""
    files = sorted(folder.glob("*.json"))
    out = [Challenge.model_validate(json.loads(p.read_text())) for p in files]
    ids = [c.id for c in out]
    if len(ids) != len(set(ids)):
        raise ValueError(f"Duplicate challenge ids in {folder}: {sorted(ids)}")
    return sorted(out, key=lambda c: c.id)


def router(st: AppState) -> APIRouter:  # same signature as the other areas; st is unused
    r = APIRouter(tags=["challenges"])
    challenges = load_challenges()

    @r.get("/challenges")
    def list_challenges() -> dict:
        return {"challenges": [c.model_dump() for c in challenges]}

    @r.get("/challenges/{cid}")
    def get_challenge(cid: int) -> dict:
        for c in challenges:
            if c.id == cid:
                return c.model_dump()
        raise HTTPException(404, f"No challenge {cid}")

    return r
