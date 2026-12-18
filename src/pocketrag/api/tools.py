"""The Tools (MCP) tab: list the MCP server's tools, define custom ones, run the tool loop."""

from __future__ import annotations

import json
from collections.abc import Iterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ..kb import DEFAULT
from ..mcp_host import list_tools, run_agent
from ..mcp_server import BUILTIN_NAMES
from ..planner import Planner, path_beside, zone
from .schemas import CustomTool, McpRun
from .state import AppState


def router(st: AppState) -> APIRouter:
    r = APIRouter(prefix="/mcp", tags=["tools"])
    path = st.custom_tools_path

    def env(collection: str = DEFAULT) -> dict[str, str]:
        """Environment for the MCP server process: which tools file and index it serves."""
        try:
            db = st.kb.get(collection).db_path
        except KeyError:
            raise HTTPException(404, f"No collection called '{collection}'") from None
        return {"POCKETRAG_MCP_TOOLS": str(path), "POCKETRAG_MCP_DB": str(db)}

    def read_custom() -> list[dict]:
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return []

    @r.get("/tools")
    def tools() -> dict:
        try:
            found = list_tools(env())
        except (OSError, RuntimeError, KeyError, ValueError) as exc:
            raise HTTPException(503, f"The MCP server didn't start: {exc}") from None
        custom = read_custom()
        names = {t["name"] for t in custom}
        return {"tools": [{**t, "custom": t["name"] in names} for t in found], "custom": custom}

    @r.get("/planner")
    def planner_items() -> dict:
        """Reminders and calendar events the chat's planner tools have saved."""
        data = Planner(path_beside(path)).all()
        return {"tz": zone().key, "reminders": data["reminders"], "events": data["events"]}

    @r.put("/custom")
    def save_custom(tools: list[CustomTool]) -> dict:
        names = [t.name for t in tools]
        clash = sorted(set(names) & BUILTIN_NAMES)
        if clash:
            raise HTTPException(400, f"{', '.join(clash)} is a built-in tool name")
        if len(set(names)) != len(names):
            raise HTTPException(400, "Two custom tools have the same name")
        for t in tools:
            if t.inputSchema.get("type") != "object":
                raise HTTPException(
                    400,
                    f"{t.name}: the input schema must be a JSON object "
                    'schema ({"type": "object", ...})',
                )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([t.model_dump() for t in tools], indent=2))
        return {"custom": read_custom()}

    @r.post("/run")
    def run(req: McpRun) -> StreamingResponse:
        process_env = env(req.collection)
        s = st.settings

        def lines() -> Iterator[str]:
            for ev in run_agent(
                req.question,
                ollama_url=s.ollama_url,
                model=s.chat_model,
                enabled=req.tools,
                env=process_env,
            ):
                yield json.dumps(ev) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    return r
