"""Shell command execution with destructive-command detection and safety confirmation."""

from __future__ import annotations

import asyncio
from pathlib import Path
import re
from typing import Any

from jarvis.tools.registry import ToolDefinition, ToolRegistry

_DESTRUCTIVE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\brm\b"), "Removes files or directories (`rm`)"),
    (re.compile(r"\brmdir\b"), "Removes directories (`rmdir`)"),
    (re.compile(r"\bsudo\b"), "Runs with elevated privileges (`sudo`)"),
    (re.compile(r"\b(mkfs|newfs|dd|diskutil\s+erase)\b"), "Modifies or erases disk/filesystem"),
    (re.compile(r"\b(kill|killall|pkill)\b"), "Terminates running processes"),
    (re.compile(r"\b(shutdown|reboot|halt)\b"), "Shuts down or restarts the system"),
    (re.compile(r"\b(chmod|chown|chflags)\b"), "Changes file permissions or ownership"),
    (re.compile(r"\blaunchctl\b"), "Modifies system/user launch daemons"),
    (re.compile(r"\bdefaults\s+delete\b"), "Deletes macOS preference defaults"),
    (re.compile(r"\bgit\s+(reset\s+--hard|clean\s+-f|push\s+(-f|--force))\b"), "Performs destructive Git operation"),
    (re.compile(r"\|\s*(sh|bash|zsh)\b"), "Pipes output directly into a shell"),
    (re.compile(r">\s*/dev/"), "Writes directly to a device node"),
    (re.compile(r"\btruncate\b"), "Truncates file contents"),
]


def is_destructive_shell_command(command: str) -> str | None:
    """Return a human-readable warning if the shell command is potentially destructive."""
    normalized = command.strip()
    if not normalized:
        return None
    for pattern, reason in _DESTRUCTIVE_PATTERNS:
        if pattern.search(normalized):
            return f"{reason}: `{normalized}`"
    return None


async def run_shell_command(args: dict[str, Any]) -> dict[str, Any]:
    command = str(args.get("command", "")).strip()
    if not command:
        return {"ok": False, "error": "command is required"}

    cwd_raw = args.get("cwd")
    cwd = str(Path(str(cwd_raw)).expanduser()) if cwd_raw else str(Path.home())
    timeout = max(1.0, min(60.0, float(args.get("timeout_seconds", 20.0))))

    proc = await asyncio.create_subprocess_shell(
        command,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return {"ok": False, "error": f"Command timed out after {timeout}s"}

    out_text = stdout.decode("utf-8", errors="replace").strip()
    err_text = stderr.decode("utf-8", errors="replace").strip()

    max_len = 6000
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "stdout": out_text[:max_len],
        "stderr": err_text[:max_len],
        "truncated": len(out_text) > max_len or len(err_text) > max_len,
    }


def register_shell_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            name="run_shell_command",
            description=(
                "Execute a zsh/bash shell command on macOS and return stdout, stderr, and exit_code. "
                "Destructive commands automatically prompt the user for confirmation."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to execute"},
                    "cwd": {"type": "string", "description": "Optional working directory"},
                    "timeout_seconds": {"type": "number", "minimum": 1, "maximum": 60},
                },
                "required": ["command"],
            },
            handler=run_shell_command,
            confirmation_check=lambda a: is_destructive_shell_command(str(a.get("command", ""))),
        )
    )
