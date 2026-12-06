"""Shared data structures for LLM routing and tool calling."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class ToolCall:
    """Normalized function/tool call returned by any LLM provider."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProviderStatus:
    """Current active provider telemetry displayed on the HUD status dot."""

    provider: Literal["openai", "gemini", "ollama"]
    tier: Literal["cloud", "local"]
    model: str
    fallback_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "tier": self.tier,
            "model": self.model,
            "fallback_reason": self.fallback_reason,
        }


@dataclass
class LLMResponse:
    """Normalized response from a single LLM turn."""

    text: str
    tool_calls: list[ToolCall]
    status: ProviderStatus
