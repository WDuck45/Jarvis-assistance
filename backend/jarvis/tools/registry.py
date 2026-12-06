"""Tool registry and destructive-action safety confirmation helpers."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Awaitable, Callable

ToolHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
ConfirmationCheck = Callable[[dict[str, Any]], str | None]


@dataclass
class ToolDefinition:
    """Registered tool metadata and async execution handler."""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler
    confirmation_check: ConfirmationCheck | None = None

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """Central registry for macOS system tools."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.to_openai_schema() for tool in self._tools.values()]

    def check_confirmation(self, name: str, arguments: dict[str, Any]) -> str | None:
        tool = self._tools.get(name)
        if not tool or not tool.confirmation_check:
            return None
        return tool.confirmation_check(arguments)

    async def execute(self, name: str, arguments: dict[str, Any]) -> str:
        tool = self._tools.get(name)
        if not tool:
            return json.dumps({"ok": False, "error": f"Unknown tool: {name}"})
        try:
            result = await tool.handler(arguments)
            return json.dumps(result, default=str)
        except Exception as exc:
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
