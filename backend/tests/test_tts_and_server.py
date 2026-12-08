"""Tests for TTS sentence splitting and orchestrator confirmation flow."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import numpy as np
import pytest

from fastapi.testclient import TestClient

from jarvis.audio.tts import (
    SentenceStreamTTS,
    TTSEngine,
    apply_pcm_edge_fades,
    apply_studio_polish_pcm,
    clean_text_for_speech,
    split_complete_sentences,
)
from jarvis.config import Settings
from jarvis.llm.types import LLMResponse, ProviderStatus, ToolCall
from jarvis.orchestrator import JarvisOrchestrator
from jarvis.server import create_app


def test_sentence_splitter_and_markdown_cleanup() -> None:
    sentences, rem = split_complete_sentences("Right away, Sir. I've opened Xcode. Checking")
    assert sentences == ["Right away, Sir.", "I've opened Xcode."]
    assert rem == "Checking"

    cleaned = clean_text_for_speech(
        "### Status\n**Done**, Sir — check [the docs](https://example.com) and https://foo.bar/baz `ls -la`... J.A.R.V.I.S. ready."
    )
    assert "#" not in cleaned
    assert "*" not in cleaned
    assert "`" not in cleaned
    assert "https://" not in cleaned
    assert "the docs" in cleaned
    assert "Jarvis ready." in cleaned
    assert "—" in cleaned
    assert "..." in cleaned


def test_speech_cleanup_removes_fillers_and_smooths_short_breaks() -> None:
    assert clean_text_for_speech("**Um**, this works. uh! Ready") == "this works. Ready"
    sentences, tail = split_complete_sentences("It works. And it is ready.")
    assert sentences == ["It works, And it is ready."]
    assert tail == ""


def test_speech_cleanup_keeps_conversational_pacing() -> None:
    cleaned = clean_text_for_speech("I've checked the update — it's ready... whenever you are.")
    assert cleaned == "I've checked the update — it's ready ... whenever you are."
    sentences, tail = split_complete_sentences("The update is ready. Because the checks all passed.")
    assert sentences == ["The update is ready, Because the checks all passed."]
    assert tail == ""


def test_studio_polish_pcm_limits_and_shapes_signal() -> None:
    sr = 24000
    t = np.linspace(0, 0.25, int(sr * 0.25), endpoint=False, dtype=np.float32)
    sine = 0.8 * np.sin(2 * np.pi * 220.0 * t).astype(np.float32)
    polished = apply_studio_polish_pcm(sine, sr)
    assert polished.dtype == np.float32
    assert polished.shape == sine.shape
    assert np.all(np.isfinite(polished))
    assert float(np.max(np.abs(polished))) <= 0.95


def test_pcm_edge_fades_smooth_chunk_boundaries() -> None:
    sr = 24000
    samples = np.ones(sr // 5, dtype=np.float32) * 0.5
    faded = apply_pcm_edge_fades(samples, sr)
    assert faded.shape == samples.shape
    assert faded.dtype == np.float32
    assert faded[0] == 0.0
    assert faded[-1] == 0.0
    assert 0.0 < faded[1] < faded[100] < samples[100]
    assert 0.0 < faded[-2] < faded[-100] < samples[-100]


def test_tts_edge_fallback_to_kokoro_70_30_blend(tmp_path) -> None:
    model = tmp_path / "kokoro.onnx"
    voices = tmp_path / "voices.bin"
    model.write_bytes(b"stub")
    voices.write_bytes(b"stub")

    v_george = np.ones(8, dtype=np.float32) * 1.0
    v_lewis = np.ones(8, dtype=np.float32) * 0.0
    captured_voices: list[np.ndarray] = []

    class FakeKokoro:
        def __init__(self, *_args):
            pass

        def get_voice_style(self, name: str):
            return {"bm_george": v_george, "bm_lewis": v_lewis}[name]

        def create(self, text: str, voice, speed: float = 1.0, lang: str = "en-gb"):
            captured_voices.append(voice)
            return np.zeros(400, dtype=np.float32), 24000

    settings = Settings(
        tts_engine="edge",
        tts_kokoro_model_path=str(model),
        tts_kokoro_voices_path=str(voices),
        tts_kokoro_blend_ratio=0.7,
    )

    import sys
    import types

    fake_mod = types.ModuleType("kokoro_onnx")
    fake_mod.Kokoro = FakeKokoro  # type: ignore[attr-defined]

    with patch.dict(sys.modules, {"kokoro_onnx": fake_mod}):
        engine = TTSEngine(settings)
        engine._edge_available = True
        with patch.object(engine, "_synthesize_edge_sync", side_effect=OSError("offline")):
            kind, _data = engine.synthesize_sentence_sync("Right away, Sir.")  # type: ignore[misc]

    assert kind == "pcm"
    assert engine.active_engine == "kokoro"
    assert len(captured_voices) == 1
    assert np.allclose(captured_voices[0], 0.7)


@pytest.mark.asyncio
async def test_stream_tts_cancel_interrupts_immediately() -> None:
    settings = Settings(tts_engine="macos_say")
    engine = TTSEngine(settings)
    states: list[bool] = []

    async def on_state(active: bool) -> None:
        states.append(active)

    stream = SentenceStreamTTS(engine, on_speaking_state=on_state)
    stream.start()
    await stream.cancel()
    assert engine._stop_requested is True


@pytest.mark.asyncio
async def test_orchestrator_confirmation_gate_for_destructive_shell() -> None:
    events: list[dict] = []

    async def broadcast(payload: dict) -> None:
        events.append(payload)

    settings = Settings(voice_activation_enabled=False, require_destructive_confirmation=True)
    orch = JarvisOrchestrator(settings=settings, broadcast=broadcast)

    call_count = 0

    async def fake_generate(messages, tools=None, on_text_delta=None):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return LLMResponse(
                text="",
                tool_calls=[
                    ToolCall(
                        id="tc_1",
                        name="run_shell_command",
                        arguments={"command": "rm -rf /tmp/nonexistent_jarvis_test"},
                    )
                ],
                status=ProviderStatus("ollama", "local", "llama3.1:8b"),
            )
        final = "Action cancelled as instructed, Sir."
        if on_text_delta:
            await on_text_delta(final)
        return LLMResponse(
            text=final,
            tool_calls=[],
            status=ProviderStatus("ollama", "local", "llama3.1:8b"),
        )

    orch.router.generate = fake_generate  # type: ignore[method-assign]

    task = asyncio.create_task(orch.handle_user_query("Delete that folder", output_mode="text"))
    # Wait until confirmation_request is emitted
    for _ in range(40):
        req_events = [e for e in events if e.get("type") == "confirmation_request"]
        if req_events:
            orch.resolve_confirmation(req_events[0]["request_id"], approved=False)
            break
        await asyncio.sleep(0.02)

    await task

    tool_results = [e for e in events if e.get("type") == "tool_result"]
    assert len(tool_results) == 1
    parsed = json.loads(tool_results[0]["result"])
    assert parsed["cancelled_by_user"] is True
    done_events = [e for e in events if e.get("type") == "response_done"]
    assert done_events[-1]["text"] == "Action cancelled as instructed, Sir."


def test_websocket_query_roundtrip() -> None:
    settings = Settings(voice_activation_enabled=False, tts_engine="macos_say")
    app = create_app(settings)

    async def fake_generate(messages, tools=None, on_text_delta=None):
        reply = "Good evening, Sir. All systems are operational."
        if on_text_delta:
            await on_text_delta(reply)
        return LLMResponse(
            text=reply,
            tool_calls=[],
            status=ProviderStatus("ollama", "local", "llama3.1:8b"),
        )

    app.state.orchestrator.router.generate = fake_generate

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["ok"] is True

        with client.websocket_connect("/ws") as ws:
            initial_status = ws.receive_json()
            assert initial_status["type"] == "status"

            ws.send_json({"type": "query", "text": "hello", "output_mode": "text"})

            seen_types: list[str] = []
            done_msg = None
            for _ in range(15):
                msg = ws.receive_json()
                seen_types.append(msg["type"])
                if msg["type"] == "response_done":
                    done_msg = msg
                    break

            assert "response_start" in seen_types
            assert "response_delta" in seen_types
            assert done_msg is not None
            assert done_msg["text"] == "Good evening, Sir. All systems are operational."
