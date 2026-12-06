"""Web search, URL opening, and Apple Calendar / Reminders integration."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from jarvis.tools.registry import ToolDefinition, ToolRegistry
from jarvis.tools.system import _osascript, _run_subprocess


def _escape_applescript(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


async def web_search(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query", "")).strip()
    if not query:
        return {"ok": False, "error": "query is required"}
    max_results = max(1, min(10, int(args.get("max_results", 5))))

    def _search() -> list[dict[str, str]]:
        try:
            from duckduckgo_search import DDGS
        except ImportError as exc:
            raise RuntimeError("duckduckgo-search package is not installed") from exc

        results: list[dict[str, str]] = []
        with DDGS() as ddgs:
            for item in ddgs.text(query, max_results=max_results):
                results.append(
                    {
                        "title": str(item.get("title", "")),
                        "url": str(item.get("href", "")),
                        "snippet": str(item.get("body", "")),
                    }
                )
        return results

    try:
        items = await asyncio.to_thread(_search)
        return {"ok": True, "query": query, "results": items}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


async def open_url(args: dict[str, Any]) -> dict[str, Any]:
    url = str(args.get("url", "")).strip()
    if not url:
        return {"ok": False, "error": "url is required"}
    if not (url.startswith("http://") or url.startswith("https://")):
        url = "https://" + url
    code, _, err = await _run_subprocess("open", url)
    return {"ok": code == 0, "url": url, "error": err or None}


async def list_calendar_events(args: dict[str, Any]) -> dict[str, Any]:
    days_ahead = max(1, min(14, int(args.get("days_ahead", 2))))
    script = f"""
    set startDate to (current date)
    set time of startDate to 0
    set endDate to startDate + ({days_ahead} * days)
    set outputList to {{}}
    tell application "Calendar"
        repeat with cal in calendars
            try
                set evts to (every event of cal whose start date >= startDate and start date <= endDate)
                repeat with e in evts
                    set end of outputList to (summary of e) & " | " & ((start date of e) as string) & " | " & (name of cal)
                end repeat
            end try
        end repeat
    end tell
    set AppleScript's text item delimiters to linefeed
    return outputList as text
    """
    code, out, err = await _osascript(script)
    if code != 0:
        return {"ok": False, "error": err or "Could not read Apple Calendar"}
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    return {"ok": True, "days_ahead": days_ahead, "events": lines}


async def create_calendar_event(args: dict[str, Any]) -> dict[str, Any]:
    title = _escape_applescript(str(args.get("title", "")).strip())
    start_iso = str(args.get("start_iso", "")).strip()
    duration_minutes = max(5, min(720, int(args.get("duration_minutes", 60))))
    calendar_name = _escape_applescript(str(args.get("calendar_name", "")).strip())

    if not title or not start_iso:
        return {"ok": False, "error": "title and start_iso (YYYY-MM-DD HH:MM) are required"}

    try:
        dt = datetime.fromisoformat(start_iso)
    except ValueError:
        return {"ok": False, "error": "Invalid start_iso format; use YYYY-MM-DDTHH:MM:SS or YYYY-MM-DD HH:MM"}

    # Construct AppleScript date portably across locales using date components
    date_setup = f"""
    set startD to current date
    set year of startD to {dt.year}
    set month of startD to {dt.month}
    set day of startD to {dt.day}
    set hours of startD to {dt.hour}
    set minutes of startD to {dt.minute}
    set seconds of startD to 0
    set endD to startD + ({duration_minutes} * minutes)
    """
    cal_target = f'calendar "{calendar_name}"' if calendar_name else "first calendar"
    script = f"""
    {date_setup}
    tell application "Calendar"
        tell {cal_target}
            make new event at end with properties {{summary:"{title}", start date:startD, end date:endD}}
        end tell
    end tell
    return "created"
    """
    code, _, err = await _osascript(script)
    if code != 0:
        return {"ok": False, "error": err or "Failed to create Calendar event"}
    return {"ok": True, "title": title, "start": dt.isoformat(), "duration_minutes": duration_minutes}


async def list_reminders(args: dict[str, Any]) -> dict[str, Any]:
    limit = max(1, min(30, int(args.get("limit", 15))))
    script = f"""
    set outList to {{}}
    tell application "Reminders"
        set incompleteItems to (every reminder whose completed is false)
        set maxCount to {limit}
        if (count of incompleteItems) < maxCount then set maxCount to (count of incompleteItems)
        repeat with i from 1 to maxCount
            set r to item i of incompleteItems
            set end of outList to (name of r)
        end repeat
    end tell
    set AppleScript's text item delimiters to linefeed
    return outList as text
    """
    code, out, err = await _osascript(script)
    if code != 0:
        return {"ok": False, "error": err or "Could not read Apple Reminders"}
    items = [line.strip() for line in out.splitlines() if line.strip()]
    return {"ok": True, "reminders": items}


async def create_reminder(args: dict[str, Any]) -> dict[str, Any]:
    title = _escape_applescript(str(args.get("title", "")).strip())
    notes = _escape_applescript(str(args.get("notes", "")).strip())
    list_name = _escape_applescript(str(args.get("list_name", "")).strip())
    if not title:
        return {"ok": False, "error": "title is required"}

    props = f'name:"{title}"'
    if notes:
        props += f', body:"{notes}"'

    if list_name:
        target = f'list "{list_name}"'
    else:
        target = "default list"

    script = f"""
    tell application "Reminders"
        tell {target}
            make new reminder with properties {{{props}}}
        end tell
    end tell
    return "created"
    """
    code, _, err = await _osascript(script)
    if code != 0:
        return {"ok": False, "error": err or "Failed to create reminder"}
    return {"ok": True, "title": title}


def register_productivity_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            name="web_search",
            description="Search the web using DuckDuckGo for real-time information.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                "required": ["query"],
            },
            handler=web_search,
        )
    )
    registry.register(
        ToolDefinition(
            name="open_url",
            description="Open a web URL in the default macOS browser.",
            parameters={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
            handler=open_url,
        )
    )
    registry.register(
        ToolDefinition(
            name="list_calendar_events",
            description="List upcoming Apple Calendar events for the next N days.",
            parameters={
                "type": "object",
                "properties": {
                    "days_ahead": {"type": "integer", "minimum": 1, "maximum": 14}
                },
                "required": [],
            },
            handler=list_calendar_events,
        )
    )
    registry.register(
        ToolDefinition(
            name="create_calendar_event",
            description="Create a new event in Apple Calendar.",
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "start_iso": {
                        "type": "string",
                        "description": "Start date/time in ISO format, e.g. 2026-12-07 14:30",
                    },
                    "duration_minutes": {"type": "integer", "minimum": 5, "maximum": 720},
                    "calendar_name": {"type": "string"},
                },
                "required": ["title", "start_iso"],
            },
            handler=create_calendar_event,
        )
    )
    registry.register(
        ToolDefinition(
            name="list_reminders",
            description="List open (incomplete) Apple Reminders.",
            parameters={
                "type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 30}},
                "required": [],
            },
            handler=list_reminders,
        )
    )
    registry.register(
        ToolDefinition(
            name="create_reminder",
            description="Create a new item in Apple Reminders.",
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "notes": {"type": "string"},
                    "list_name": {"type": "string"},
                },
                "required": ["title"],
            },
            handler=create_reminder,
        )
    )
