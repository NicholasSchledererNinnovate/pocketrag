"""Request bodies, validated by pydantic: the API's contract with the web UI and with curl."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from ..context import Strategy
from ..kb import DEFAULT
from ..retrieval import Mode


class Switches(BaseModel):
    """Parts of the pipeline the lab can switch off, to see what each one contributes."""

    vector: bool = Field(True, description="Vector (meaning) search")
    keyword: bool = Field(True, description="Keyword (BM25) search")
    context: bool = Field(True, description="Put the retrieved passages in the prompt")
    instructions: bool = Field(True, description="System prompt: answer from passages, cite")
    generate: bool = Field(True, description="Call the language model at all")


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=12000)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    k: int = Field(5, ge=1, le=20)
    mode: Mode = Mode.hybrid
    stream: bool = False
    switches: Switches = Field(default_factory=Switches)
    collection: str = DEFAULT
    history: list[Turn] = Field(
        default_factory=list,
        max_length=60,
        description="Earlier turns, oldest first, for follow-ups",
    )
    budget: int | None = Field(
        None, ge=256, le=32768, description="Context window to plan for (tokens). Default: num_ctx"
    )
    reserve: int = Field(512, ge=0, le=4096, description="Tokens kept free for the answer")
    strategy: Strategy = "oldest"
    tools: list[str] = Field(
        default_factory=list, max_length=40, description="Tools the model may call before answering"
    )

    def effective_mode(self) -> Mode | None:
        """None means no retrieval at all."""
        sw = self.switches
        if sw.vector and sw.keyword:
            return self.mode
        return Mode.dense if sw.vector else Mode.keyword if sw.keyword else None


class IngestRequest(BaseModel):
    force: bool = Field(False, description="Re-embed every file, even unchanged ones")
    collection: str = DEFAULT


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class QueueConfig(BaseModel):
    slots: int | None = Field(None, ge=1, le=16)
    max_waiting: int | None = Field(None, ge=0, le=500)


class SimRequest(BaseModel):
    users: int = Field(6, ge=1, le=20)
    per_user: int = Field(2, ge=1, le=5)
    arrival: Literal["burst", "steady"] = "burst"
    spacing_ms: int = Field(1500, ge=0, le=20000)
    think_ms: int = Field(1000, ge=0, le=20000)
    max_tokens: int = Field(120, ge=8, le=600)
    collection: str = DEFAULT
    questions: list[str] = Field(default_factory=list, max_length=50)


class CustomTool(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,47}$")
    description: str = Field(min_length=1, max_length=800)
    inputSchema: dict  # noqa: N815 - the field name MCP itself uses = Field(default_factory=lambda: {"type": "object", "properties": {}})
    response: str = Field(
        "", max_length=4000, description="What the tool returns; {arg} is replaced by that argument"
    )


class McpRun(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    tools: list[str] | None = Field(None, description="Tool names to offer; None offers all")
    collection: str = DEFAULT


class TraceRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    k: int = Field(5, ge=1, le=20)
    mode: Mode = Mode.hybrid
