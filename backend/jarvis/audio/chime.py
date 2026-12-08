"""Synthesized futuristic Arc-Reactor activation chime."""

from __future__ import annotations

import asyncio
import logging

import numpy as np

from jarvis.audio.devices import refreshed_device
from jarvis.audio.playback import playback_lock
from jarvis.config import Settings

logger = logging.getLogger(__name__)


def generate_chime_pcm(sample_rate: int = 24000) -> np.ndarray:
    """Generate a subtle, warm two-tone harmonic chime (float32 mono)."""
    duration = 0.28
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)

    # First harmonic pulse (A5 -> E6 gentle interval)
    env1 = np.exp(-t * 14.0) * np.minimum(1.0, t / 0.012)
    tone1 = 0.16 * np.sin(2 * np.pi * 880.0 * t) * env1

    t2 = np.maximum(0.0, t - 0.065)
    mask2 = (t >= 0.065).astype(np.float32)
    env2 = np.exp(-t2 * 11.0) * np.minimum(1.0, t2 / 0.012) * mask2
    tone2 = 0.14 * np.sin(2 * np.pi * 1318.5 * t2) * env2

    audio = (tone1 + tone2).astype(np.float32)
    return audio


async def play_activation_chime(settings: Settings | None = None) -> None:
    """Play the subtle activation chime without blocking the event loop."""
    def _play() -> None:
        try:
            import sounddevice as sd

            pcm = generate_chime_pcm(24000)
            output_device = refreshed_device(
                sd, settings.jarvis_audio_output_device if settings else "", "output"
            )
            with playback_lock:
                sd.play(pcm.copy(), samplerate=24000, blocking=True, device=output_device)
        except Exception as exc:
            logger.debug("Chime playback skipped: %s", exc)

    await asyncio.to_thread(_play)
