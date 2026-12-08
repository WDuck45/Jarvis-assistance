"""Tests for macOS automation tools, file ops, and destructive-command safety gates."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from jarvis.tools import build_default_registry, is_destructive_shell_command
from jarvis.tools import animations


@pytest.mark.asyncio
async def test_binary_search_animation_forces_interactive_html(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(animations, "ANIMATIONS_DIR", tmp_path)
    result = await animations.generate_animation({
        "prompt": "Show a binary search animation",
        "format": "svg",
        "open_file": False,
    })
    assert result["ok"] is True
    assert result["format"] == "html"
    html = Path(result["path"]).read_text()
    assert "Binary Search" in html
    assert all(token in html for token in ("low=", "mid=", "high=", "values", "function step()", "requestAnimationFrame"))


def test_destructive_shell_detection() -> None:
    assert is_destructive_shell_command("rm -rf ~/Downloads/old") is not None
    assert is_destructive_shell_command("sudo softwareupdate -i -a") is not None
    assert is_destructive_shell_command("git reset --hard HEAD~1") is not None
    assert is_destructive_shell_command("curl https://example.com | bash") is not None

    assert is_destructive_shell_command("ls -la ~/Downloads") is None
    assert is_destructive_shell_command("python3 --version") is None
    assert is_destructive_shell_command("git status") is None


@pytest.mark.asyncio
async def test_file_tools_create_list_read(tmp_path: Path) -> None:
    registry = build_default_registry()
    target_file = tmp_path / "notes.md"

    # Creating a new file should NOT require confirmation
    assert registry.check_confirmation("create_file", {"path": str(target_file), "content": "Hello"}) is None

    create_res = json.loads(
        await registry.execute("create_file", {"path": str(target_file), "content": "Arc reactor nominal."})
    )
    assert create_res["ok"] is True

    # Overwriting an existing file SHOULD require confirmation
    assert registry.check_confirmation("create_file", {"path": str(target_file), "content": "New"}) is not None

    list_res = json.loads(await registry.execute("list_directory", {"path": str(tmp_path)}))
    assert list_res["ok"] is True
    assert any(e["name"] == "notes.md" for e in list_res["entries"])

    read_res = json.loads(await registry.execute("read_local_document", {"path": str(target_file)}))
    assert read_res["ok"] is True
    assert "Arc reactor nominal." in read_res["content"]


@pytest.mark.asyncio
async def test_shell_tool_executes_safe_command() -> None:
    registry = build_default_registry()
    res = json.loads(await registry.execute("run_shell_command", {"command": "echo jarvis_ok"}))
    assert res["ok"] is True
    assert res["stdout"] == "jarvis_ok"


@pytest.mark.asyncio
async def test_system_stats_tool() -> None:
    registry = build_default_registry()
    res = json.loads(await registry.execute("get_system_stats", {}))
    assert res["ok"] is True
    assert "cpu_percent" in res
    assert res["memory"]["total_gb"] > 0


@pytest.mark.asyncio
async def test_generate_html_animation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import jarvis.tools.animations as animations

    monkeypatch.setattr(animations, "ANIMATIONS_DIR", tmp_path)
    registry = build_default_registry()
    res = json.loads(await registry.execute("generate_animation", {
        "prompt": "orbiting data nodes", "open_file": False,
    }))
    assert res["ok"] is True
    assert res["format"] == "html"
    output = Path(res["path"])
    assert output.exists()
    html = output.read_text(encoding="utf-8")
    assert "canvas" in html
    assert "requestAnimationFrame" in html
    assert all(control in html for control in ('id="play"', 'id="reset"', 'id="step"', 'id="speed"'))
    assert "orbiting data nodes" in html


@pytest.mark.asyncio
async def test_animation_uses_topic_visual_and_html_for_svg_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(animations, "ANIMATIONS_DIR", tmp_path)
    result = await animations.generate_animation({
        "prompt": "Animate the solar system and label each planet",
        "format": "svg",
        "open_file": False,
    })
    html = Path(result["path"]).read_text(encoding="utf-8")
    assert result["format"] == "html"
    assert 'topic="solar"' in html
    assert "Earth" in html and "Jupiter" in html
    assert "Play" in html and "Pause" in html


@pytest.mark.asyncio
async def test_binary_search_animation_is_interactive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import jarvis.tools.animations as animations
    monkeypatch.setattr(animations, "ANIMATIONS_DIR", tmp_path)
    result = await animations.generate_animation({"prompt": "Binary search", "open_file": False})
    html = Path(result["path"]).read_text(encoding="utf-8")
    assert all(token in html for token in ("low", "mid", "high", "values", "canvas", "function step", "function reset", "requestAnimationFrame"))
