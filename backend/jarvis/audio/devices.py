"""sounddevice device selection and last-moment default-device refresh."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def refreshed_device(sd: Any, configured_device: str, direction: str) -> int | str | None:
    """Refresh PortAudio's device view and resolve an optional device override.

    ``sounddevice`` consults PortAudio when querying devices, so doing this directly
    before opening every stream picks up a headset or microphone changed while
    J.A.R.V.I.S. is running.  An empty setting deliberately leaves selection to the
    current system default.
    """
    devices = sd.query_devices()
    requested = configured_device.strip()
    if not requested:
        default_devices = sd.default.device
        default_index = default_devices[0 if direction == "input" else 1]
        logger.debug("Refreshed sounddevice %s default: %s", direction, default_index)
        return None

    try:
        device: int | str = int(requested)
    except ValueError:
        device = requested

    # Validate the override now, before stream construction produces a less useful
    # PortAudio error. ``query_devices`` accepts both indices and identifying names.
    info = sd.query_devices(device)
    channels_key = f"max_{direction}_channels"
    if not info.get(channels_key, 0):
        raise ValueError(f"Configured {direction} device {requested!r} has no {direction} channels")
    logger.info("Using configured sounddevice %s: %s", direction, info["name"])
    return device
