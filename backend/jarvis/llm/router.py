"""Fast free-cloud router: Groq -> Gemini -> OpenRouter -> local Ollama."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import shutil
import socket
import subprocess
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse
import uuid

import httpx

from jarvis.config import Settings
from jarvis.llm.types import LLMResponse, ProviderStatus, ToolCall

logger = logging.getLogger(__name__)

StreamCallback = Callable[[str], Awaitable[None]]


def _cloud_failure_detail(exc: Exception) -> str:
    """Return the provider's HTTP status and error text without hiding it."""
    response = getattr(exc, "response", None)
    status_code = getattr(exc, "status_code", None)
    if status_code is None and response is not None:
        status_code = getattr(response, "status_code", None)

    message = str(exc).strip() or repr(exc)
    if status_code is not None:
        return f"HTTP {status_code}: {message}"
    return message


def _is_quota_or_rate_limit_error(exc: Exception) -> bool:
    """Return True if the exception indicates HTTP 429 or exhausted quota."""
    status_code = getattr(exc, "status_code", None)
    if status_code == 429:
        return True
    msg = str(exc).lower()
    markers = (
        "429",
        "rate limit",
        "rate_limit",
        "insufficient_quota",
        "quota",
        "resource_exhausted",
        "too many requests",
    )
    return any(m in msg for m in markers)


def _is_connection_or_offline_error(exc: Exception) -> bool:
    """Return True if the error indicates network unavailability."""
    if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException, socket.gaierror, OSError)):
        return True
    msg = str(exc).lower()
    markers = (
        "connection error",
        "nodename nor servname",
        "name resolution",
        "network is unreachable",
        "timed out",
        "connecterror",
        "failed to establish",
    )
    return any(m in msg for m in markers)


async def check_internet_connectivity(timeout: float = 1.2) -> bool:
    """Quick non-blocking check to see if the Mac has outbound DNS/TCP."""
    def _probe() -> bool:
        try:
            with socket.create_connection(("1.1.1.1", 443), timeout=timeout):
                return True
        except OSError:
            return False

    return await asyncio.to_thread(_probe)


class HybridLLMRouter:
    """Routes OpenAI-compatible cloud chat APIs before the offline-only fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.last_status = self._initial_status()

    def _initial_status(self) -> ProviderStatus:
        if self.settings.groq_api_key.strip():
            return ProviderStatus("groq", "cloud", self.settings.groq_model)
        if self.settings.gemini_api_key.strip():
            return ProviderStatus("gemini", "cloud", self.settings.gemini_model)
        if self.settings.openrouter_api_key.strip():
            return ProviderStatus("openrouter", "cloud", self.settings.openrouter_model)
        return ProviderStatus(
            "ollama",
            "local",
            self.settings.ollama_model,
            fallback_reason="No cloud API key configured",
        )

    def _provider_chain(self) -> list[str]:
        # Preserve existing installations that have not migrated their .env yet.
        # New configuration always uses the fixed free-cloud sequence below.
        if (
            self.settings.openai_api_key.strip()
            and not any((self.settings.groq_api_key.strip(), self.settings.openrouter_api_key.strip()))
        ):
            return ["openai", "gemini", "ollama"]
        return ["groq", "gemini", "openrouter", "ollama"]

    async def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        on_text_delta: StreamCallback | None = None,
    ) -> LLMResponse:
        """Attempt providers in priority order until one succeeds."""
        fallback_reason: str | None = None
        online: bool | None = None

        for provider in self._provider_chain():
            if provider != "ollama":
                api_key = getattr(self.settings, f"{provider}_api_key").strip()
                if not api_key:
                    fallback_reason = fallback_reason or f"{provider} API key missing"
                    continue

                if online is None:
                    online = await check_internet_connectivity()
                if not online:
                    fallback_reason = "Offline mode detected"
                    continue

                try:
                    if provider == "openai":
                        resp = await self._call_openai(messages, tools, on_text_delta)
                    elif provider == "gemini" and self.settings.openai_api_key.strip() and not self.settings.groq_api_key.strip():
                        resp = await self._call_gemini(messages, tools, on_text_delta)
                    else:
                        resp = await self._call_cloud(provider, messages, tools, on_text_delta)
                    if fallback_reason:
                        resp.status.fallback_reason = fallback_reason
                    self.last_status = resp.status
                    return resp
                except Exception as exc:
                    failure_detail = _cloud_failure_detail(exc)
                    if _is_quota_or_rate_limit_error(exc):
                        fallback_reason = f"{provider} quota/rate limit ({failure_detail})"
                    elif _is_connection_or_offline_error(exc):
                        fallback_reason = f"{provider} cloud unreachable ({failure_detail})"
                        online = False
                    else:
                        fallback_reason = f"{provider} error ({failure_detail})"
                    logger.warning(
                        "Cloud provider %s failed; falling back. Exact error: %s",
                        provider,
                        failure_detail,
                    )
                    continue

            # Local Ollama fallback
            resp = await self._call_ollama(
                messages=messages,
                tools=tools,
                on_text_delta=on_text_delta,
                fallback_reason=fallback_reason,
            )
            self.last_status = resp.status
            return resp

        raise RuntimeError("No LLM providers succeeded.")

    async def _call_cloud(
        self, provider: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        on_text_delta: StreamCallback | None,
    ) -> LLMResponse:
        """Call Groq, Gemini, or OpenRouter through the OpenAI SDK contract."""
        from openai import AsyncOpenAI

        specs = {
            "groq": ("https://api.groq.com/openai/v1", self.settings.groq_api_key.strip(),
                     self.settings.groq_tool_model if tools else self.settings.groq_model),
            "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", self.settings.gemini_api_key.strip(), self.settings.gemini_model),
            "openrouter": ("https://openrouter.ai/api/v1", self.settings.openrouter_api_key.strip(), self.settings.openrouter_model),
        }
        base_url, api_key, model = specs[provider]
        client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=6.0, max_retries=0)
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
            "temperature": 0.4,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        stream = await client.chat.completions.create(**kwargs)
        text_parts: list[str] = []
        tc_acc: dict[int, dict[str, str]] = {}

        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                text_parts.append(delta.content)
                if on_text_delta:
                    await on_text_delta(delta.content)
            if delta.tool_calls:
                for tc in delta.tool_calls:
                    idx = tc.index
                    entry = tc_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if tc.id:
                        entry["id"] = tc.id
                    if tc.function:
                        if tc.function.name:
                            entry["name"] += tc.function.name
                        if tc.function.arguments:
                            entry["arguments"] += tc.function.arguments

        tool_calls: list[ToolCall] = []
        for idx in sorted(tc_acc):
            raw = tc_acc[idx]
            try:
                args = json.loads(raw["arguments"]) if raw["arguments"].strip() else {}
            except json.JSONDecodeError:
                args = {"raw_arguments": raw["arguments"]}
            tool_calls.append(
                ToolCall(
                    id=raw["id"] or f"call_{uuid.uuid4().hex[:8]}",
                    name=raw["name"],
                    arguments=args,
                )
            )

        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=tool_calls,
            status=ProviderStatus(provider, "cloud", model),
        )

    async def _call_openai(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        on_text_delta: StreamCallback | None,
    ) -> LLMResponse:
        """Deprecated OpenAI compatibility path for pre-router .env files."""
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=self.settings.openai_api_key.strip(), timeout=4.0, max_retries=0)
        kwargs: dict[str, Any] = {"model": self.settings.openai_model, "messages": messages, "stream": True, "temperature": 0.4}
        if tools:
            kwargs.update(tools=tools, tool_choice="auto")
        stream = await client.chat.completions.create(**kwargs)
        parts: list[str] = []
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                delta = chunk.choices[0].delta.content
                parts.append(delta)
                if on_text_delta:
                    await on_text_delta(delta)
        return LLMResponse("".join(parts).strip(), [], ProviderStatus("openai", "cloud", self.settings.openai_model))

    async def _call_gemini(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
        on_text_delta: StreamCallback | None,
    ) -> LLMResponse:
        return await self._call_cloud("gemini", messages, tools, on_text_delta)

    async def _ensure_ollama_running(self, client: httpx.AsyncClient) -> None:
        """Automatically launch Ollama.app or `ollama serve` if local Ollama is down."""
        base_url = self.settings.ollama_base_url.rstrip("/")
        try:
            probe = await client.get(f"{base_url}/api/tags", timeout=1.5)
            if probe.status_code < 500:
                return
        except httpx.HTTPError:
            pass

        host = (urlparse(base_url).hostname or "").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            return

        started = False
        if Path("/Applications/Ollama.app").exists():
            logger.info("Ollama not running; launching Ollama.app in background...")
            await asyncio.to_thread(
                subprocess.Popen,
                ["open", "-g", "-a", "Ollama"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            started = True
        elif shutil.which("ollama"):
            logger.info("Ollama not running; starting `ollama serve` in background...")
            await asyncio.to_thread(
                subprocess.Popen,
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            started = True

        if not started:
            return

        for _ in range(20):
            await asyncio.sleep(0.4)
            try:
                probe = await client.get(f"{base_url}/api/tags", timeout=1.0)
                if probe.status_code < 500:
                    logger.info("Ollama server is now ready.")
                    return
            except httpx.HTTPError:
                continue

    async def _resolve_ollama_model(self, client: httpx.AsyncClient) -> str:
        """Pick preferred Ollama model if pulled, else fallback model or best text model."""
        preferred = self.settings.ollama_model
        fallback = self.settings.ollama_fallback_model
        try:
            resp = await client.get(f"{self.settings.ollama_base_url}/api/tags", timeout=2.5)
            resp.raise_for_status()
            models = [m.get("name", "") for m in resp.json().get("models", []) if m.get("name")]
            if not models:
                return preferred
            for candidate in (preferred, fallback):
                if candidate in models:
                    return candidate
                prefix = candidate.split(":")[0]
                for m in models:
                    if m.startswith(prefix + ":"):
                        return m
            # Prefer non-vision instruct/chat text models over -vl / vision models
            text_models = [
                m for m in models if not any(tag in m.lower() for tag in ("-vl", "llava", "vision"))
            ]
            pool = text_models or models
            for m in pool:
                if "instruct" in m.lower():
                    return m
            return pool[0]
        except Exception:
            return preferred

    async def _call_ollama(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        on_text_delta: StreamCallback | None,
        fallback_reason: str | None = None,
    ) -> LLMResponse:
        base_url = self.settings.ollama_base_url.rstrip("/")
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=4.0)) as client:
            await self._ensure_ollama_running(client)
            model_name = await self._resolve_ollama_model(client)
            ollama_messages = []
            for m in messages:
                msg_copy = dict(m)
                # Ollama expects tool call arguments as dicts, not JSON strings
                if msg_copy.get("role") == "assistant" and msg_copy.get("tool_calls"):
                    norm_tcs = []
                    for tc in msg_copy["tool_calls"]:
                        fn = dict(tc.get("function", {}))
                        args = fn.get("arguments", {})
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                args = {}
                        fn["arguments"] = args
                        norm_tcs.append({"function": fn})
                    msg_copy["tool_calls"] = norm_tcs
                ollama_messages.append(msg_copy)

            payload: dict[str, Any] = {
                "model": model_name,
                "messages": ollama_messages,
                "stream": True,
                "options": {"temperature": 0.4},
            }
            if tools:
                payload["tools"] = tools

            text_parts: list[str] = []
            tool_calls: list[ToolCall] = []

            try:
                async with client.stream("POST", f"{base_url}/api/chat", json=payload) as resp:
                    if resp.status_code == 400 and tools:
                        # Some local models do not support native tool calling; retry without tools
                        payload.pop("tools", None)
                        return await self._call_ollama_no_tools(
                            client, base_url, model_name, payload, on_text_delta, fallback_reason
                        )
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        data = json.loads(line)
                        msg = data.get("message", {})
                        content = msg.get("content", "")
                        if content:
                            text_parts.append(content)
                            if on_text_delta:
                                await on_text_delta(content)
                        for tc in msg.get("tool_calls") or []:
                            fn = tc.get("function", {})
                            args = fn.get("arguments", {})
                            if isinstance(args, str):
                                try:
                                    args = json.loads(args)
                                except json.JSONDecodeError:
                                    args = {}
                            tool_calls.append(
                                ToolCall(
                                    id=f"ollama_{uuid.uuid4().hex[:8]}",
                                    name=fn.get("name", ""),
                                    arguments=args if isinstance(args, dict) else {},
                                )
                            )
            except httpx.ConnectError as exc:
                raise RuntimeError(
                    f"Ollama is not reachable at {base_url}. Run `ollama serve` to enable local fallback."
                ) from exc

        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=tool_calls,
            status=ProviderStatus("ollama", "local", model_name, fallback_reason=fallback_reason),
        )

    async def _call_ollama_no_tools(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        model_name: str,
        payload: dict[str, Any],
        on_text_delta: StreamCallback | None,
        fallback_reason: str | None,
    ) -> LLMResponse:
        text_parts: list[str] = []
        async with client.stream("POST", f"{base_url}/api/chat", json=payload) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.strip():
                    continue
                data = json.loads(line)
                content = data.get("message", {}).get("content", "")
                if content:
                    text_parts.append(content)
                    if on_text_delta:
                        await on_text_delta(content)
        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=[],
            status=ProviderStatus("ollama", "local", model_name, fallback_reason=fallback_reason),
        )
