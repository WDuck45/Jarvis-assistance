"""Local speech-to-text via faster-whisper."""

from __future__ import annotations

import asyncio
import logging

import numpy as np

from jarvis.config import Settings

logger = logging.getLogger(__name__)


class WhisperSTT:
    """Lazy-loaded local faster-whisper transcription engine."""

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
        return await asyncio.to_thread(self.transcribe_sync, audio_float32, sample_rate)
