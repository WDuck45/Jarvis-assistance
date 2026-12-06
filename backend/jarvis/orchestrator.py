"""Core J.A.R.V.I.S. orchestrator connecting WebSocket clients, audio, LLM router, and tools."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Literal
import uuid

from jarvis.audio import SentenceStreamTTS, TTSEngine, VoiceActivationPipeline, WhisperSTT
from jarvis.config import Settings
from jarvis.llm import HybridLLMRouter
from jarvis.persona import build_system_prompt
from jarvis.tools import ToolRegistry, build_default_registry

logger = logging.getLogger(__name__)

BroadcastFn = Callable[[dict[str, Any]], Awaitable[None]]


class JarvisOrchestrator:
    """Coordinates user queries, tool execution, safety confirmations, and voice I/O."""

    def __init__(
        self,
        settings: Settings,
        broadcast: BroadcastFn,
        registry: ToolRegistry | None = None,
        router: HybridLLMRouter | None = None,
    ) -> None:
        self.settings = settings
        self.broadcast = broadcast
        self.registry = registry or build_default_registry()
        self.router = router or HybridLLMRouter(settings)

        self.tts_engine = TTSEngine(settings)
        self.stt = WhisperSTT(settings)
        self.stream_tts = SentenceStreamTTS(
            self.tts_engine,
            on_speaking_state=self._on_speaking_state,
        )
        self.voice_pipeline = VoiceActivationPipeline(
            settings=settings,
            stt=self.stt,
            on_wake=self._on_wake,
            on_transcript=self._on_voice_transcript,
            on_listening_state=self._on_listening_state,
            on_audio_level=self._on_audio_level,
        )

        self.output_mode: Literal["text", "auditory"] = "text"
        self.state: Literal["idle", "listening", "thinking", "speaking", "confirming"] = "idle"
        self.history: list[dict[str, Any]] = []
        self._pending_confirmations: dict[str, asyncio.Future[bool]] = {}
        self._active_turn_task: asyncio.Task[None] | None = None
        self._turn_lock = asyncio.Lock()

    async def start(self) -> None:
        await self.voice_pipeline.start()
        await self.emit_status()

    async def stop(self) -> None:
        await self.stop_speaking()
        await self.voice_pipeline.stop()

    def status_payload(self) -> dict[str, Any]:
        return {
            "type": "status",
            "state": self.state,
            "output_mode": self.output_mode,
            "provider": self.router.last_status.to_dict(),
            "tts_engine": self.tts_engine.active_engine,
            "voice_activation_enabled": self.settings.voice_activation_enabled,
        }

    async def emit_status(self) -> None:
        await self.broadcast(self.status_payload())

    async def set_output_mode(self, mode: Literal["text", "auditory"]) -> None:
        self.output_mode = mode
        if mode == "text":
            await self.stream_tts.cancel()
        await self.emit_status()

    async def clear_history(self) -> None:
        self.history.clear()
        await self.emit_status()

    async def stop_speaking(self) -> None:
        """Interrupt both audible output and any still-streaming response reveal."""
        active = self._active_turn_task
        if active and active is not asyncio.current_task() and not active.done():
            active.cancel()
        await self.stream_tts.cancel()
        self.voice_pipeline.set_tts_active(False)
        if self.state == "speaking":
            self.state = "idle"
            await self.emit_status()

    async def trigger_listen(self) -> None:
        await self.stop_speaking()
        self.voice_pipeline.trigger_manual_listen()

    def resolve_confirmation(self, request_id: str, approved: bool) -> None:
        fut = self._pending_confirmations.pop(request_id, None)
        if fut and not fut.done():
            fut.set_result(approved)

    async def _on_wake(self) -> None:
        await self.stop_speaking()
        # Voice activation defaults to Auditory + Text mode
        self.output_mode = "auditory"
        await self.broadcast({"type": "wake_triggered"})
        await self.emit_status()

    async def _on_listening_state(self, listening: bool) -> None:
        self.state = "listening" if listening else "idle"
        await self.emit_status()

    async def _on_audio_level(self, level: float) -> None:
        await self.broadcast({"type": "audio_level", "level": round(level, 3)})

    async def _on_speaking_state(self, speaking: bool) -> None:
        self.voice_pipeline.set_tts_active(speaking)
        if speaking:
            self.state = "speaking"
        elif self.state == "speaking":
            self.state = "idle"
        await self.emit_status()

    async def _on_voice_transcript(self, transcript: str) -> None:
        await self.broadcast({"type": "transcript", "text": transcript})
        await self.handle_user_query(transcript, output_mode="auditory")

    async def handle_user_query(
        self,
        text: str,
        output_mode: Literal["text", "auditory"] | None = None,
    ) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        if output_mode is not None:
            self.output_mode = output_mode

        # A typed follow-up is an interruption just like Escape or a new wake word.
        await self.stop_speaking()

        async with self._turn_lock:
            self._active_turn_task = asyncio.create_task(self._execute_turn(cleaned))
            try:
                await self._active_turn_task
            except asyncio.CancelledError:
                pass
            finally:
                self._active_turn_task = None

    async def _execute_turn(self, user_text: str) -> None:
        response_id = uuid.uuid4().hex[:10]
        auditory = self.output_mode == "auditory"

        self.state = "thinking"
        await self.emit_status()
        await self.broadcast({"type": "response_start", "id": response_id})

        self.history.append({"role": "user", "content": user_text})
        # Keep conversation window bounded
        if len(self.history) > 6:
            self.history = self.history[-6:]

        system_prompt = build_system_prompt(
            honorific=self.settings.jarvis_honorific,
            user_name=self.settings.jarvis_user_name,
            auditory_mode=auditory,
        )

        if auditory:
            async def reveal_sentence(sentence: str) -> None:
                await self.broadcast(
                    {"type": "response_delta", "id": response_id, "delta": sentence + " "}
                )

            self.stream_tts.on_sentence_start = reveal_sentence
            self.stream_tts.start()

        final_text_parts: list[str] = []
        max_tool_rounds = 6

        try:
            for _round in range(max_tool_rounds):
                messages = [{"role": "system", "content": system_prompt}, *self.history]

                async def on_delta(delta: str) -> None:
                    if auditory:
                        await self.stream_tts.feed_delta(delta)
                    else:
                        await self.broadcast(
                            {"type": "response_delta", "id": response_id, "delta": delta}
                        )

                llm_resp = await self.router.generate(
                    messages=messages,
                    tools=self.registry.schemas(),
                    on_text_delta=on_delta,
                )

                await self.emit_status()

                if not llm_resp.tool_calls:
                    if llm_resp.text:
                        final_text_parts.append(llm_resp.text)
                        self.history.append({"role": "assistant", "content": llm_resp.text})
                        self.history = self.history[-6:]
                    break

                # Record assistant tool-call message
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": llm_resp.text or None,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments),
                            },
                        }
                        for tc in llm_resp.tool_calls
                    ],
                }
                self.history.append(assistant_msg)
                self.history = self.history[-6:]

                # Execute each requested tool with safety confirmation gate
                for tc in llm_resp.tool_calls:
                    await self.broadcast(
                        {
                            "type": "tool_call",
                            "name": tc.name,
                            "arguments": tc.arguments,
                        }
                    )

                    reason = None
                    if self.settings.require_destructive_confirmation:
                        reason = self.registry.check_confirmation(tc.name, tc.arguments)

                    if reason:
                        approved = await self._request_confirmation(
                            tool_name=tc.name,
                            reason=reason,
                            arguments=tc.arguments,
                        )
                        if not approved:
                            tool_output = json.dumps(
                                {
                                    "ok": False,
                                    "cancelled_by_user": True,
                                    "reason": f"User declined confirmation: {reason}",
                                }
                            )
                        else:
                            tool_output = await self.registry.execute(tc.name, tc.arguments)
                    else:
                        tool_output = await self.registry.execute(tc.name, tc.arguments)

                    await self.broadcast(
                        {"type": "tool_result", "name": tc.name, "result": tool_output}
                    )
                    self.history.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "name": tc.name,
                            "content": tool_output,
                        }
                    )
                    self.history = self.history[-6:]

            if auditory:
                await self.stream_tts.finish()

            full_response = "".join(final_text_parts).strip()
            done_payload: dict[str, Any] = {
                "type": "response_done",
                "id": response_id,
                "provider": self.router.last_status.to_dict(),
            }
            # In auditory mode the HUD has already received exactly the spoken sentences.
            # Do not replace it with unsaid text while audio is still playing.
            if not auditory:
                done_payload["text"] = full_response
            await self.broadcast(done_payload)
        except Exception as exc:
            logger.exception("Turn execution error")
            if auditory:
                await self.stream_tts.cancel()
            await self.broadcast({"type": "error", "message": str(exc)})
        finally:
            if self.state != "speaking":
                self.state = "idle"
            await self.emit_status()

    async def _request_confirmation(
        self,
        tool_name: str,
        reason: str,
        arguments: dict[str, Any],
    ) -> bool:
        request_id = uuid.uuid4().hex[:10]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        self._pending_confirmations[request_id] = fut

        prev_state = self.state
        self.state = "confirming"
        await self.emit_status()
        await self.broadcast(
            {
                "type": "confirmation_request",
                "request_id": request_id,
                "tool": tool_name,
                "reason": reason,
                "arguments": arguments,
            }
        )

        try:
            return await asyncio.wait_for(fut, timeout=45.0)
        except asyncio.TimeoutError:
            self._pending_confirmations.pop(request_id, None)
            return False
        finally:
            self.state = prev_state
            await self.emit_status()
