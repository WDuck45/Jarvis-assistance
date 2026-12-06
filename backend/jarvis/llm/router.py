"""Hybrid Cloud-to-Local LLM Router with automatic failover.

Routing priority:
1. Preferred Cloud provider (OpenAI `gpt-4o-mini` / `gpt-4.1-mini` by default,
   or Google Gemini `gemini-2.5-flash` when toggled).
2. Optional secondary cloud provider if configured and online.
3. Local Ollama (`llama3.1:8b` / `qwen2.5:7b`) whenever API keys are missing,
   rate limits / quotas (HTTP 429 / insufficient_quota) are hit, or offline.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import shutil
import socket
import subprocess
from typing import Any, Awaitable, Callable, Literal
from urllib.parse import urlparse
import uuid

import httpx

from jarvis.config import Settings
from jarvis.llm.types import LLMResponse, ProviderStatus, ToolCall

logger = logging.getLogger(__name__)

StreamCallback = Callable[[str], Awaitable[None]]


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
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, socket.gaierror, OSError)):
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
    """Routes chat completions across OpenAI, Gemini, and Ollama with tool calling."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.preferred_cloud: Literal["openai", "gemini"] = settings.llm_primary_cloud
        self.last_status = self._initial_status()

    def _initial_status(self) -> ProviderStatus:
        if self.preferred_cloud == "openai" and self.settings.openai_api_key.strip():
            return ProviderStatus("openai", "cloud", self.settings.openai_model)
        if self.preferred_cloud == "gemini" and self.settings.gemini_api_key.strip():
            return ProviderStatus("gemini", "cloud", self.settings.gemini_model)
        if self.settings.allow_secondary_cloud_failover:
            if self.settings.openai_api_key.strip():
                return ProviderStatus("openai", "cloud", self.settings.openai_model)
            if self.settings.gemini_api_key.strip():
                return ProviderStatus("gemini", "cloud", self.settings.gemini_model)
        return ProviderStatus(
            "ollama",
            "local",
            self.settings.ollama_model,
            fallback_reason="No cloud API key configured",
        )

    def set_preferred_cloud(self, provider: Literal["openai", "gemini"]) -> ProviderStatus:
        """Toggle preferred cloud provider between OpenAI and Gemini."""
        self.preferred_cloud = provider
        self.last_status = self._initial_status()
        return self.last_status

    def _provider_chain(self) -> list[Literal["openai", "gemini", "ollama"]]:
        chain: list[Literal["openai", "gemini", "ollama"]] = [self.preferred_cloud]
        if self.settings.allow_secondary_cloud_failover:
            other: Literal["openai", "gemini"] = (
                "gemini" if self.preferred_cloud == "openai" else "openai"
            )
            chain.append(other)
        chain.append("ollama")
        return chain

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
            if provider in ("openai", "gemini"):
                api_key = (
                    self.settings.openai_api_key.strip()
                    if provider == "openai"
                    else self.settings.gemini_api_key.strip()
                )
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
                    else:
                        resp = await self._call_gemini(messages, tools, on_text_delta)
                    if fallback_reason:
                        resp.status.fallback_reason = fallback_reason
                    self.last_status = resp.status
                    return resp
                except Exception as exc:
                    if _is_quota_or_rate_limit_error(exc):
                        fallback_reason = f"{provider} quota/rate limit (429)"
                        logger.warning("LLM failover (%s): %s", fallback_reason, exc)
                    elif _is_connection_or_offline_error(exc):
                        fallback_reason = "Mac is offline or cloud unreachable"
                        online = False
                        logger.warning("LLM failover (%s): %s", fallback_reason, exc)
                    else:
                        fallback_reason = f"{provider} error: {type(exc).__name__}"
                        logger.warning("LLM failover (%s): %s", fallback_reason, exc)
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

    async def _call_openai(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        on_text_delta: StreamCallback | None,
    ) -> LLMResponse:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=self.settings.openai_api_key.strip())
        kwargs: dict[str, Any] = {
            "model": self.settings.openai_model,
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
            status=ProviderStatus("openai", "cloud", self.settings.openai_model),
        )

    async def _call_gemini(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        on_text_delta: StreamCallback | None,
    ) -> LLMResponse:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self.settings.gemini_api_key.strip())

        system_instruction: str | None = None
        contents: list[types.Content] = []
        tool_name_by_id: dict[str, str] = {}

        for msg in messages:
            role = msg.get("role", "user")
            if role == "system":
                system_instruction = msg.get("content", "")
            elif role == "user":
                contents.append(
                    types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=msg.get("content") or "")],
                    )
                )
            elif role == "assistant":
                parts: list[types.Part] = []
                if msg.get("content"):
                    parts.append(types.Part.from_text(text=msg["content"]))
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function", {})
                    name = fn.get("name", "")
                    if tc.get("id"):
                        tool_name_by_id[tc["id"]] = name
                    raw_args = fn.get("arguments", "{}")
                    args_dict = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    parts.append(types.Part.from_function_call(name=name, args=args_dict or {}))
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
            elif role == "tool":
                tc_id = msg.get("tool_call_id", "")
                fn_name = msg.get("name") or tool_name_by_id.get(tc_id, "tool")
                try:
                    payload = json.loads(msg.get("content") or "{}")
                    if not isinstance(payload, dict):
                        payload = {"result": payload}
                except json.JSONDecodeError:
                    payload = {"result": msg.get("content", "")}
                contents.append(
                    types.Content(
                        role="user",
                        parts=[types.Part.from_function_response(name=fn_name, response=payload)],
                    )
                )

        gemini_tools: list[types.Tool] | None = None
        if tools:
            decls = []
            for t in tools:
                fn = t.get("function", {})
                decls.append(
                    types.FunctionDeclaration(
                        name=fn["name"],
                        description=fn.get("description", ""),
                        parameters_json_schema=fn.get("parameters", {"type": "object", "properties": {}}),
                    )
                )
            gemini_tools = [types.Tool(function_declarations=decls)]

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=gemini_tools,
            temperature=0.4,
        )

        def _sync_generate() -> Any:
            return client.models.generate_content(
                model=self.settings.gemini_model,
                contents=contents,
                config=config,
            )

        response = await asyncio.to_thread(_sync_generate)

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []

        if response.candidates:
            candidate = response.candidates[0]
            if candidate.content and candidate.content.parts:
                for part in candidate.content.parts:
                    if getattr(part, "text", None):
                        text_parts.append(part.text)
                    fc = getattr(part, "function_call", None)
                    if fc:
                        tool_calls.append(
                            ToolCall(
                                id=f"gemini_{uuid.uuid4().hex[:8]}",
                                name=fc.name,
                                arguments=dict(fc.args or {}),
                            )
                        )

        full_text = "".join(text_parts).strip()
        if full_text and on_text_delta:
            await on_text_delta(full_text)

        return LLMResponse(
            text=full_text,
            tool_calls=tool_calls,
            status=ProviderStatus("gemini", "cloud", self.settings.gemini_model),
        )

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
