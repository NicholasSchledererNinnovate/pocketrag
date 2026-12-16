"""Reminders and a calendar: tools the chat model can use to remember things for you.

Everything is kept in one small JSON file next to the index (on the same Docker volume, so it
survives restarts). Times are understood in POCKETRAG_TZ (an IANA zone such as
Australia/Sydney; UTC if unset), and the model can write them the way people do: "tomorrow
9am", "friday 3pm", "in 2 hours" or "2026-12-17 14:30".
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_UNITS = {"min": "minutes", "minute": "minutes", "hour": "hours", "hr": "hours",
          "day": "days", "week": "weeks"}  # fmt: skip
_lock = threading.Lock()

TOOLS = [
    {
        "name": "add_reminder",
        "description": "Remember something for the user at a time. 'when' can be natural: "
        "'tomorrow 9am', 'friday 3pm', 'in 2 hours', or '2026-12-17 14:30'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "What to remind them of"},
                "when": {"type": "string", "description": "When to remind them"},
            },
            "required": ["text", "when"],
        },
    },
    {
        "name": "list_reminders",
        "description": "The user's reminders that are not done yet, soonest first.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_done": {"type": "boolean", "description": "Also list done ones"}
            },
        },
    },
    {
        "name": "complete_reminder",
        "description": "Mark a reminder as done, by the id list_reminders shows (e.g. 'r3').",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
        },
    },
    {
        "name": "add_event",
        "description": "Put an event in the user's calendar. 'start' can be natural, like "
        "'thursday 2pm' or '2026-12-18 10:00'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "start": {"type": "string", "description": "When it starts"},
                "minutes": {
                    "type": "integer",
                    "description": "How long, in minutes",
                    "default": 60,
                },
                "notes": {"type": "string"},
            },
            "required": ["title", "start"],
        },
    },
    {
        "name": "list_events",
        "description": "The user's calendar for a stretch of days, e.g. what is on today or "
        "this week.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start": {"type": "string", "description": "First day, e.g. 'today'"},
                "days": {"type": "integer", "description": "How many days", "default": 7},
            },
        },
    },
    {
        "name": "cancel_event",
        "description": "Remove a calendar event, by the id list_events shows (e.g. 'e2').",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
        },
    },
]
NAMES = {t["name"] for t in TOOLS}


def zone() -> ZoneInfo:
    name = os.environ.get("POCKETRAG_TZ") or "UTC"
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def parse_when(text: str, now: datetime) -> datetime:
    """A time as people write it, relative to `now`. Raises ValueError with a hint."""
    s = " ".join(str(text).lower().replace(",", " ").split())
    if not s:
        raise ValueError("Say when, e.g. 'tomorrow 9am' or '2026-12-17 14:30'.")
    try:  # ISO first: 2026-12-17, 2026-12-17 14:30, 2026-12-17T14:30
        dt = datetime.fromisoformat(s.upper().replace(" ", "T") if "-" in s else s)
        if len(s) <= 10:
            dt = datetime.combine(dt.date(), time(9))
        return dt if dt.tzinfo else dt.replace(tzinfo=now.tzinfo)
    except ValueError:
        pass
    if m := re.fullmatch(r"in (\d+|an?|one) (min|minute|hour|hr|day|week)s?", s):
        n = 1 if m.group(1) in {"a", "an", "one"} else int(m.group(1))
        return now + timedelta(**{_UNITS[m.group(2)]: n})
    if s in {"now", "right now"}:
        return now
    day, at = _day(s, now), _clock(s)
    if day is None and at is None:
        raise ValueError(
            f"Couldn't read the time '{text}'. Use e.g. 'tomorrow 9am', 'friday 3pm', "
            "'in 2 hours' or '2026-12-17 14:30'."
        )
    if at is None:
        at = time(20) if "tonight" in s else time(9)
    if day is None:  # a time alone: the next time the clock shows it
        day = (
            now.date()
            if datetime.combine(now.date(), at, now.tzinfo) > now
            else now.date() + timedelta(days=1)
        )
    return datetime.combine(day, at, now.tzinfo)


def _day(s: str, now: datetime) -> date | None:
    today = now.date()
    if "today" in s or "tonight" in s:
        return today
    if "tomorrow" in s:
        return today + timedelta(days=1)
    for i, name in enumerate(DAYS):
        if re.search(rf"\b{name[:3]}(?:{name[3:]})?\b", s):
            ahead = (i - today.weekday()) % 7 or 7  # "friday" on a Friday means next week's
            return today + timedelta(days=ahead)
    return None


def _clock(s: str) -> time | None:
    if "noon" in s or "midday" in s:
        return time(12)
    if "midnight" in s:
        return time(0)
    if m := re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", s):
        h, mins = int(m.group(1)) % 12, int(m.group(2) or 0)
        return time(h + (12 if m.group(3) == "pm" else 0), mins)
    if m := re.search(r"\b(\d{1,2}):(\d{2})\b", s):
        return time(int(m.group(1)), int(m.group(2)))
    return None


class Planner:
    """Reminders and events in one JSON file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _load(self) -> dict:
        if self.path.is_file():
            try:
                return json.loads(self.path.read_text())
            except ValueError:
                pass
        return {"ids": {}, "reminders": [], "events": []}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(self.path)

    def all(self) -> dict:
        return self._load()

    def call(self, name: str, args: dict, now: datetime | None = None) -> str:
        now = now or datetime.now(zone())
        with _lock:
            data = self._load()
            out = getattr(self, "_" + name)(data, args, now)
            self._save(data)
        return out

    @staticmethod
    def _id(data: dict, prefix: str) -> str:
        """r1, r2... for reminders and e1, e2... for events; never reused."""
        counters = data.setdefault("ids", {})
        n = counters.get(prefix, 0) + 1
        counters[prefix] = n
        return f"{prefix}{n}"

    def _add_reminder(self, data: dict, args: dict, now: datetime) -> str:
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("The reminder needs some text.")
        at = parse_when(str(args.get("when") or ""), now)
        r = {"id": self._id(data, "r"), "text": text, "at": at.isoformat(), "done": False}
        data["reminders"].append(r)
        return f"Reminder {r['id']} set: {text}, {_fmt(at)}."

    def _list_reminders(self, data: dict, args: dict, now: datetime) -> str:
        rs = [r for r in data["reminders"] if args.get("include_done") or not r["done"]]
        if not rs:
            return "No reminders."
        rs.sort(key=lambda r: r["at"])
        return "\n".join(
            f"{r['id']}: {r['text']}, {_fmt(datetime.fromisoformat(r['at']))}"
            + (" (done)" if r["done"] else " (overdue)" if r["at"] < now.isoformat() else "")
            for r in rs
        )

    def _complete_reminder(self, data: dict, args: dict, now: datetime) -> str:
        r = _find(data["reminders"], args.get("id"))
        r["done"] = True
        return f"Done: {r['text']}."

    def _add_event(self, data: dict, args: dict, now: datetime) -> str:
        title = str(args.get("title") or "").strip()
        if not title:
            raise ValueError("The event needs a title.")
        start = parse_when(str(args.get("start") or ""), now)
        minutes = max(5, int(args.get("minutes") or 60))
        end = start + timedelta(minutes=minutes)
        clash = [
            e["title"]
            for e in data["events"]
            if e["start"] < end.isoformat() and start.isoformat() < e["end"]
        ]
        e = {
            "id": self._id(data, "e"),
            "title": title,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "notes": str(args.get("notes") or ""),
        }
        data["events"].append(e)
        note = f" It overlaps {', '.join(clash)}." if clash else ""
        return f"Event {e['id']} added: {title}, {_fmt(start)} for {minutes} min.{note}"

    def _list_events(self, data: dict, args: dict, now: datetime) -> str:
        first = parse_when(str(args.get("start") or "today"), now).date()
        days = max(1, min(int(args.get("days") or 7), 62))
        lo = datetime.combine(first, time(0), now.tzinfo)
        hi = lo + timedelta(days=days)
        es = sorted(
            (e for e in data["events"] if lo.isoformat() <= e["start"] < hi.isoformat()),
            key=lambda e: e["start"],
        )
        span = f"{_fmt_day(first)}" + (
            f" to {_fmt_day(first + timedelta(days - 1))}" if days > 1 else ""
        )
        if not es:
            return f"Nothing in the calendar from {span}."
        return f"Calendar, {span}:\n" + "\n".join(
            f"{e['id']}: {_fmt(datetime.fromisoformat(e['start']))}, {e['title']}"
            + (f" ({e['notes']})" if e["notes"] else "")
            for e in es
        )

    def _cancel_event(self, data: dict, args: dict, now: datetime) -> str:
        e = _find(data["events"], args.get("id"))
        data["events"].remove(e)
        return f"Cancelled: {e['title']}."


def _find(items: list[dict], ident) -> dict:
    for it in items:
        if it["id"] == str(ident).strip().lower():
            return it
    raise ValueError(f"No item with id '{ident}'. List them first to see the ids.")


def _fmt(dt: datetime) -> str:
    return dt.strftime("%a %d %b %Y, ") + dt.strftime("%I:%M %p").lstrip("0")


def _fmt_day(d: date) -> str:
    return d.strftime("%a %d %b")


def path_beside(custom_tools: str | Path | None = None) -> Path:
    """Where the planner lives: POCKETRAG_PLANNER, else next to the custom tools file (which
    sits next to the index), else next to the index."""
    if p := os.environ.get("POCKETRAG_PLANNER"):
        return Path(p)
    if tools := custom_tools or os.environ.get("POCKETRAG_MCP_TOOLS"):
        return Path(tools).parent / "planner.json"
    return Path(os.environ.get("POCKETRAG_DB", "pocketrag.db")).resolve().parent / "planner.json"
