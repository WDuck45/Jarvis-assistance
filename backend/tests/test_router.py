"""Tests for HybridLLMRouter cloud-to-local failover logic."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from jarvis.config import Settings
from jarvis.llm.router import (
    HybridLLMRouter,
    _cloud_failure_detail,
    _is_connection_or_offline_error,
    _is_quota_or_rate_limit_error,
)
from jarvis.llm.types import LLMResponse, ProviderStatus


def test_groq_defaults_use_gpt_oss_models() -> None:
    settings = Settings(_env_file=None)
    assert settings.groq_model == "openai/gpt-oss-20b"
    assert settings.groq_tool_model == "openai/gpt-oss-120b"


def test_error_classifiers() -> None:
    class Fake429(Exception):
        status_code = 429

    assert _is_quota_or_rate_limit_error(Fake429("rate limit"))
    assert _is_quota_or_rate_limit_error(RuntimeError("insufficient_quota exceeded"))
    assert _is_connection_or_offline_error(OSError("Network is unreachable"))


def test_cloud_failure_detail_keeps_http_status_and_message() -> None:
    class FakeBadRequest(Exception):
        status_code = 400

    assert _cloud_failure_detail(FakeBadRequest("model is not available")) == (
        "HTTP 400: model is not available"
    )


@pytest.mark.asyncio
async def test_router_falls_back_to_ollama_when_keys_missing() -> None:
    settings = Settings(openai_api_key="", gemini_api_key="", ollama_model="llama3.1:8b")
    router = HybridLLMRouter(settings)

    fake_ollama = LLMResponse(
        text="At your service, Sir.",
        tool_calls=[],
        status=ProviderStatus("ollama", "local", "llama3.1:8b", fallback_reason="gemini API key missing"),
    )
    with patch.object(router, "_call_ollama", new=AsyncMock(return_value=fake_ollama)) as mock_ollama:
        resp = await router.generate([{"role": "user", "content": "Hello"}])

    assert resp.status.provider == "ollama"
    assert resp.status.tier == "local"
    assert resp.text == "At your service, Sir."
    mock_ollama.assert_awaited_once()


@pytest.mark.asyncio
async def test_router_fails_over_on_429_to_ollama() -> None:
    settings = Settings(
        llm_primary_cloud="openai",
        openai_api_key="sk-test",
        groq_api_key="",
        openrouter_api_key="",
        gemini_api_key="",
        ollama_model="llama3.1:8b",
    )
    router = HybridLLMRouter(settings)

    class RateLimitErr(Exception):
        status_code = 429

    fake_ollama = LLMResponse(
        text="Running locally, Sir.",
        tool_calls=[],
        status=ProviderStatus("ollama", "local", "llama3.1:8b", fallback_reason="openai quota/rate limit (HTTP 429: 429 insufficient_quota)"),
    )
    with (
        patch("jarvis.llm.router.check_internet_connectivity", new=AsyncMock(return_value=True)),
        patch.object(router, "_call_openai", new=AsyncMock(side_effect=RateLimitErr("429 insufficient_quota"))),
        patch.object(router, "_call_ollama", new=AsyncMock(return_value=fake_ollama)) as mock_ollama,
    ):
        resp = await router.generate([{"role": "user", "content": "Status?"}])

    assert resp.status.provider == "ollama"
    assert mock_ollama.await_args.kwargs["fallback_reason"] == (
        "openai quota/rate limit (HTTP 429: 429 insufficient_quota)"
    )


@pytest.mark.asyncio
async def test_router_skips_cloud_when_offline() -> None:
    settings = Settings(
        llm_primary_cloud="openai",
        openai_api_key="sk-test",
        groq_api_key="",
        openrouter_api_key="",
        gemini_api_key="gem-test",
    )
    router = HybridLLMRouter(settings)

    fake_ollama = LLMResponse(
        text="Offline mode active, Sir.",
        tool_calls=[],
        status=ProviderStatus("ollama", "local", "llama3.1:8b", fallback_reason="Offline mode detected"),
    )
    with (
        patch("jarvis.llm.router.check_internet_connectivity", new=AsyncMock(return_value=False)),
        patch.object(router, "_call_openai", new=AsyncMock()) as mock_openai,
        patch.object(router, "_call_gemini", new=AsyncMock()) as mock_gemini,
        patch.object(router, "_call_ollama", new=AsyncMock(return_value=fake_ollama)),
    ):
        resp = await router.generate([{"role": "user", "content": "Hello"}])

    mock_openai.assert_not_called()
    mock_gemini.assert_not_called()
    assert resp.status.tier == "local"


@pytest.mark.asyncio
async def test_resolve_ollama_model_prefers_text_instruct_over_vl() -> None:
    settings = Settings(ollama_model="llama3.1:8b", ollama_fallback_model="qwen2.5:7b")
    router = HybridLLMRouter(settings)

    class FakeResp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {
                "models": [
                    {"name": "qwen-vl-clean:latest"},
                    {"name": "qwen3-vl:4b-instruct"},
                    {"name": "qwen3:4b-instruct"},
                ]
            }

    class FakeClient:
        async def get(self, *_args, **_kwargs):
            return FakeResp()

    chosen = await router._resolve_ollama_model(FakeClient())  # type: ignore[arg-type]
    assert chosen == "qwen3:4b-instruct"


@pytest.mark.asyncio
async def test_ensure_ollama_running_launches_when_unreachable() -> None:
    import httpx

    settings = Settings(ollama_base_url="http://127.0.0.1:11434")
    router = HybridLLMRouter(settings)

    calls = 0

    class OkResp:
        status_code = 200

    class FakeClient:
        async def get(self, *_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise httpx.ConnectError("down")
            return OkResp()

    with (
        patch("jarvis.llm.router.Path.exists", return_value=True),
        patch("jarvis.llm.router.subprocess.Popen") as mock_popen,
    ):
        await router._ensure_ollama_running(FakeClient())  # type: ignore[arg-type]

    mock_popen.assert_called_once()
    assert mock_popen.call_args.args[0] == ["open", "-g", "-a", "Ollama"]
