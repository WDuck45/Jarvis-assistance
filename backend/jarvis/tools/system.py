"""macOS system control and hardware telemetry tools."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from jarvis.tools.registry import ToolDefinition, ToolRegistry


async def _run_subprocess(*args: str, timeout: float = 10.0) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return -1, "", "Command timed out"
    return (
        proc.returncode or 0,
        stdout.decode("utf-8", errors="replace").strip(),
        stderr.decode("utf-8", errors="replace").strip(),
    )


async def _osascript(script: str) -> tuple[int, str, str]:
    return await _run_subprocess("osascript", "-e", script)


async def open_app(args: dict[str, Any]) -> dict[str, Any]:
    app_name = str(args.get("app_name", "")).strip()
    if not app_name:
        return {"ok": False, "error": "app_name is required"}
    code, _, err = await _run_subprocess("open", "-a", app_name)
    if code != 0:
        return {"ok": False, "error": err or f"Could not open {app_name}"}
    return {"ok": True, "app": app_name, "action": "opened"}


async def quit_app(args: dict[str, Any]) -> dict[str, Any]:
    app_name = str(args.get("app_name", "")).strip()
    if not app_name:
        return {"ok": False, "error": "app_name is required"}
    safe_name = app_name.replace('"', '\\"')
    code, _, err = await _osascript(f'tell application "{safe_name}" to quit')
    if code != 0:
        return {"ok": False, "error": err or f"Could not quit {app_name}"}
    return {"ok": True, "app": app_name, "action": "quit"}


async def set_dark_mode(args: dict[str, Any]) -> dict[str, Any]:
    mode = str(args.get("mode", "toggle")).lower()
    if mode == "on":
        script = 'tell application "System Events" to tell appearance preferences to set dark mode to true'
    elif mode == "off":
        script = 'tell application "System Events" to tell appearance preferences to set dark mode to false'
    else:
        script = 'tell application "System Events" to tell appearance preferences to set dark mode to not dark mode'
    code, _, err = await _osascript(script)
    if code != 0:
        return {"ok": False, "error": err}
    _, current, _ = await _osascript(
        'tell application "System Events" to tell appearance preferences to get dark mode'
    )
    return {"ok": True, "dark_mode": current.lower() == "true"}


async def set_volume(args: dict[str, Any]) -> dict[str, Any]:
    if args.get("mute") is True:
        code, _, err = await _osascript("set volume with output muted")
        return {"ok": code == 0, "muted": True, "error": err or None}
    if args.get("mute") is False:
        await _osascript("set volume without output muted")

    level = args.get("level")
    if level is not None:
        clamped = max(0, min(100, int(level)))
        code, _, err = await _osascript(f"set volume output volume {clamped}")
        return {"ok": code == 0, "volume": clamped, "error": err or None}

    _, vol_out, _ = await _osascript("output volume of (get volume settings)")
    return {"ok": True, "volume": vol_out}


async def set_brightness(args: dict[str, Any]) -> dict[str, Any]:
    direction = str(args.get("direction", "")).lower()
    level = args.get("level")
    if level is not None:
        val = max(0.0, min(1.0, float(level) / 100.0 if float(level) > 1 else float(level)))
        # Try `brightness` CLI if installed via Homebrew, else step via System Events
        code, _, _ = await _run_subprocess("brightness", f"{val:.2f}")
        if code == 0:
            return {"ok": True, "brightness": round(val * 100)}
        # AppleScript key code 144 (brightness up) / 145 (brightness down)
        steps = int(round(val * 16))
        await _osascript('tell application "System Events" to repeat 16 times\nkey code 145\nend repeat')
        if steps > 0:
            await _osascript(
                f'tell application "System Events" to repeat {steps} times\nkey code 144\nend repeat'
            )
        return {"ok": True, "brightness_approx": round(val * 100)}

    if direction in ("up", "increase"):
        code, _, err = await _osascript(
            'tell application "System Events" to repeat 2 times\nkey code 144\nend repeat'
        )
        return {"ok": code == 0, "action": "brightness_up", "error": err or None}
    if direction in ("down", "decrease"):
        code, _, err = await _osascript(
            'tell application "System Events" to repeat 2 times\nkey code 145\nend repeat'
        )
        return {"ok": code == 0, "action": "brightness_down", "error": err or None}
    return {"ok": False, "error": "Provide 'level' (0-100) or 'direction' ('up'|'down')"}


async def lock_screen(_args: dict[str, Any]) -> dict[str, Any]:
    code, _, err = await _run_subprocess("pmset", "displaysleepnow")
    if code != 0:
        return {"ok": False, "error": err}
    return {"ok": True, "action": "screen_locked"}


async def get_system_stats(_args: dict[str, Any]) -> dict[str, Any]:
    import psutil

    cpu_percent = await asyncio.to_thread(psutil.cpu_percent, 0.3)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")

    battery_info: dict[str, Any] = {}
    batt = psutil.sensors_battery()
    if batt is not None:
        battery_info = {
            "percent": round(batt.percent, 1),
            "power_plugged": batt.power_plugged,
            "secs_left": batt.secsleft if batt.secsleft > 0 else None,
        }
    else:
        _, pm_out, _ = await _run_subprocess("pmset", "-g", "batt")
        match = re.search(r"(\d+)%", pm_out)
        if match:
            battery_info = {
                "percent": int(match.group(1)),
                "power_plugged": "AC Power" in pm_out,
                "raw": pm_out,
            }

    return {
        "ok": True,
        "cpu_percent": cpu_percent,
        "cpu_cores": psutil.cpu_count(logical=True),
        "memory": {
            "used_gb": round(mem.used / (1024**3), 2),
            "total_gb": round(mem.total / (1024**3), 2),
            "percent": mem.percent,
        },
        "disk": {
            "free_gb": round(disk.free / (1024**3), 1),
            "total_gb": round(disk.total / (1024**3), 1),
            "percent": disk.percent,
        },
        "battery": battery_info,
    }


def register_system_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            name="open_app",
            description="Open a macOS application by name (e.g., Xcode, Safari, Notes, Spotify, Terminal).",
            parameters={
                "type": "object",
                "properties": {
                    "app_name": {"type": "string", "description": "Name of the macOS application"}
                },
                "required": ["app_name"],
            },
            handler=open_app,
        )
    )
    registry.register(
        ToolDefinition(
            name="quit_app",
            description="Quit a running macOS application gracefully.",
            parameters={
                "type": "object",
                "properties": {
                    "app_name": {"type": "string", "description": "Name of the macOS application to quit"}
                },
                "required": ["app_name"],
            },
            handler=quit_app,
            confirmation_check=lambda a: f"Quit application '{a.get('app_name', '')}'?",
        )
    )
    registry.register(
        ToolDefinition(
            name="set_dark_mode",
            description="Toggle or explicitly set macOS Dark Mode.",
            parameters={
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["toggle", "on", "off"],
                        "description": "Desired Dark Mode state",
                    }
                },
                "required": [],
            },
            handler=set_dark_mode,
        )
    )
    registry.register(
        ToolDefinition(
            name="set_volume",
            description="Set macOS speaker output volume (0-100) or mute/unmute audio.",
            parameters={
                "type": "object",
                "properties": {
                    "level": {"type": "integer", "minimum": 0, "maximum": 100},
                    "mute": {"type": "boolean"},
                },
                "required": [],
            },
            handler=set_volume,
        )
    )
    registry.register(
        ToolDefinition(
            name="set_brightness",
            description="Adjust display brightness by percentage level (0-100) or direction ('up'/'down').",
            parameters={
                "type": "object",
                "properties": {
                    "level": {"type": "number", "minimum": 0, "maximum": 100},
                    "direction": {"type": "string", "enum": ["up", "down"]},
                },
                "required": [],
            },
            handler=set_brightness,
        )
    )
    registry.register(
        ToolDefinition(
            name="lock_screen",
            description="Sleep the display and lock the Mac screen.",
            parameters={"type": "object", "properties": {}, "required": []},
            handler=lock_screen,
            confirmation_check=lambda _: "Put the display to sleep and lock the screen?",
        )
    )
    registry.register(
        ToolDefinition(
            name="get_system_stats",
            description="Get current macOS CPU usage, RAM usage, disk space, and battery status.",
            parameters={"type": "object", "properties": {}, "required": []},
            handler=get_system_stats,
        )
    )
