"""Cloud-first Groq STT with a small local faster-whisper fallback."""

from __future__ import annotations

import asyncio
import logging
import io

import numpy as np
import soundfile as sf

from jarvis.config import Settings

logger = logging.getLogger(__name__)


class WhisperSTT:
    """Use Groq Whisper Turbo first; load local Whisper only if it is needed."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model = None

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        from faster_whisper import WhisperModel

        logger.info(
            "Loading faster-whisper model '%s' (%s/%s)...",
            self.settings.whisper_model,
            self.settings.whisper_device,
            self.settings.whisper_compute_type,
        )
        self._model = WhisperModel(
            self.settings.whisper_model,
            device=self.settings.whisper_device,
            compute_type=self.settings.whisper_compute_type,
        )

    def transcribe_sync(self, audio_float32: np.ndarray, sample_rate: int = 16000) -> str:
        """Transcribe 16kHz float32 mono PCM synchronously."""
        if audio_float32.size == 0:
            return ""
        self._ensure_loaded()
        assert self._model is not None
        segments, _info = self._model.transcribe(
            audio_float32,
            language="en",
            beam_size=1,
            vad_filter=False,
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip())
        return text.strip()

    async def transcribe(self, audio_float32: np.ndarray, sample_rate: int = 16000) -> str:
        if audio_float32.size == 0:
            return ""
        if self.settings.groq_api_key.strip():
            try:
                return await self._transcribe_groq(audio_float32, sample_rate)
            except Exception as exc:
                # A cloud outage must never make voice input unavailable.
                logger.warning("Groq STT unavailable (%s); using local Whisper.", exc)
        return await asyncio.to_thread(self.transcribe_sync, audio_float32, sample_rate)

    async def _transcribe_groq(self, audio_float32: np.ndarray, sample_rate: int) -> str:
        """Send an in-memory WAV to Groq's OpenAI-compatible transcription API."""
        import httpx

        wav = io.BytesIO()
        sf.write(wav, audio_float32, sample_rate, format="WAV", subtype="PCM_16")
        wav.seek(0)
        files = {"file": ("jarvis-command.wav", wav.getvalue(), "audio/wav")}
        data = {"model": "whisper-large-v3-turbo", "language": "en", "response_format": "json"}
        async with httpx.AsyncClient(timeout=httpx.Timeout(4.0, connect=2.0)) as client:
            response = await client.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.settings.groq_api_key.strip()}"},
                data=data,
                files=files,
            )
            response.raise_for_status()
        payload = response.json()
        return str(payload.get("text", "")).strip()
