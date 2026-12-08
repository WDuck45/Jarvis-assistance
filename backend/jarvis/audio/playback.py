"""Serialize sounddevice's module-level playback operations across audio features."""

from __future__ import annotations

import threading

# sounddevice.play/stop manage one shared module-level stream.
playback_lock = threading.Lock()
