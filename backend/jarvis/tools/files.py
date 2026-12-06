"""macOS Spotlight search, file operations, folder organization, and document reading."""

from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
from typing import Any

from jarvis.tools.registry import ToolDefinition, ToolRegistry
from jarvis.tools.system import _run_subprocess

EXTENSION_CATEGORIES: dict[str, str] = {
    ".pdf": "Documents",
    ".doc": "Documents",
    ".docx": "Documents",
    ".txt": "Documents",
    ".md": "Documents",
    ".rtf": "Documents",
    ".pages": "Documents",
    ".xls": "Spreadsheets",
    ".xlsx": "Spreadsheets",
    ".csv": "Spreadsheets",
    ".numbers": "Spreadsheets",
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".gif": "Images",
    ".webp": "Images",
    ".heic": "Images",
    ".svg": "Images",
    ".mp4": "Media",
    ".mov": "Media",
    ".mkv": "Media",
    ".mp3": "Media",
    ".wav": "Media",
    ".m4a": "Media",
    ".zip": "Archives",
    ".tar": "Archives",
    ".gz": "Archives",
    ".7z": "Archives",
    ".rar": "Archives",
    ".dmg": "Installers",
    ".pkg": "Installers",
    ".iso": "Installers",
    ".py": "Code",
    ".swift": "Code",
    ".js": "Code",
    ".ts": "Code",
    ".json": "Code",
    ".yaml": "Code",
    ".yml": "Code",
    ".sh": "Code",
}


def _resolve_path(raw: str) -> Path:
    return Path(raw).expanduser().resolve()


async def spotlight_search(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query", "")).strip()
    if not query:
        return {"ok": False, "error": "query is required"}
    directory = args.get("directory")
    limit = max(1, min(50, int(args.get("limit", 15))))

    cmd = ["mdfind"]
    if directory:
        cmd.extend(["-onlyin", str(_resolve_path(str(directory)))])
    cmd.append(query)

    code, out, err = await _run_subprocess(*cmd, timeout=10.0)
    if code != 0:
        return {"ok": False, "error": err or "mdfind failed"}
    paths = [line for line in out.splitlines() if line.strip()][:limit]
    return {"ok": True, "count": len(paths), "results": paths}


async def list_directory(args: dict[str, Any]) -> dict[str, Any]:
    target = _resolve_path(str(args.get("path", "~")))
    if not target.exists() or not target.is_dir():
        return {"ok": False, "error": f"Directory not found: {target}"}

    include_hidden = bool(args.get("include_hidden", False))
    limit = max(1, min(200, int(args.get("limit", 60))))
    entries: list[dict[str, Any]] = []

    for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if not include_hidden and item.name.startswith("."):
            continue
        try:
            stat = item.stat()
            entries.append(
                {
                    "name": item.name,
                    "type": "dir" if item.is_dir() else "file",
                    "size_bytes": 0 if item.is_dir() else stat.st_size,
                }
            )
        except OSError:
            continue
        if len(entries) >= limit:
            break

    return {"ok": True, "path": str(target), "entries": entries}


async def create_file(args: dict[str, Any]) -> dict[str, Any]:
    path = _resolve_path(str(args.get("path", "")))
    is_dir = bool(args.get("is_directory", False))
    content = str(args.get("content", ""))

    if is_dir:
        path.mkdir(parents=True, exist_ok=True)
        return {"ok": True, "path": str(path), "type": "directory"}

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return {"ok": True, "path": str(path), "bytes_written": len(content.encode("utf-8"))}


async def move_or_rename_file(args: dict[str, Any]) -> dict[str, Any]:
    src = _resolve_path(str(args.get("source", "")))
    dst = _resolve_path(str(args.get("destination", "")))
    if not src.exists():
        return {"ok": False, "error": f"Source not found: {src}"}
    dst.parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(shutil.move, str(src), str(dst))
    return {"ok": True, "source": str(src), "destination": str(dst)}


async def organize_folder(args: dict[str, Any]) -> dict[str, Any]:
    target = _resolve_path(str(args.get("path", "~/Downloads")))
    if not target.exists() or not target.is_dir():
        return {"ok": False, "error": f"Directory not found: {target}"}

    moved: dict[str, int] = {}
    for item in list(target.iterdir()):
        if item.is_dir() or item.name.startswith("."):
            continue
        category = EXTENSION_CATEGORIES.get(item.suffix.lower(), "Other")
        dest_dir = target / category
        dest_dir.mkdir(exist_ok=True)
        dest_path = dest_dir / item.name
        if dest_path.exists():
            dest_path = dest_dir / f"{item.stem}_copy{item.suffix}"
        await asyncio.to_thread(shutil.move, str(item), str(dest_path))
        moved[category] = moved.get(category, 0) + 1

    return {"ok": True, "path": str(target), "moved_by_category": moved}


async def read_local_document(args: dict[str, Any]) -> dict[str, Any]:
    path = _resolve_path(str(args.get("path", "")))
    if not path.exists() or not path.is_file():
        return {"ok": False, "error": f"File not found: {path}"}

    max_chars = max(500, min(20000, int(args.get("max_chars", 10000))))
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        # Try pdftotext if installed, else Apple mdls kMDItemTextContent, else pypdf
        code, out, _ = await _run_subprocess("pdftotext", str(path), "-")
        if code == 0 and out:
            return {
                "ok": True,
                "path": str(path),
                "truncated": len(out) > max_chars,
                "content": out[:max_chars],
            }
        code, md_out, _ = await _run_subprocess("mdls", "-name", "kMDItemTextContent", "-raw", str(path))
        if code == 0 and md_out and md_out != "(null)":
            return {
                "ok": True,
                "path": str(path),
                "truncated": len(md_out) > max_chars,
                "content": md_out[:max_chars],
            }
        return {"ok": False, "error": "Unable to extract text from PDF (install poppler/pdftotext for PDF parsing)."}

    try:
        text = await asyncio.to_thread(path.read_text, "utf-8", "replace")
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    return {
        "ok": True,
        "path": str(path),
        "truncated": len(text) > max_chars,
        "content": text[:max_chars],
    }


def _check_overwrite_create(args: dict[str, Any]) -> str | None:
    if args.get("is_directory"):
        return None
    raw = str(args.get("path", ""))
    if raw and _resolve_path(raw).exists():
        return f"Overwrite existing file '{raw}'?"
    return None


def _check_move_overwrite(args: dict[str, Any]) -> str | None:
    dst = str(args.get("destination", ""))
    if dst and _resolve_path(dst).exists():
        return f"Move file and overwrite existing destination '{dst}'?"
    return None


def register_file_tools(registry: ToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            name="spotlight_search",
            description="Search for files on macOS using Spotlight (mdfind).",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Filename or Spotlight search query"},
                    "directory": {"type": "string", "description": "Optional folder to restrict search"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                "required": ["query"],
            },
            handler=spotlight_search,
        )
    )
    registry.register(
        ToolDefinition(
            name="list_directory",
            description="List files and subdirectories in a macOS directory.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory path (supports ~)"},
                    "include_hidden": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
                "required": ["path"],
            },
            handler=list_directory,
        )
    )
    registry.register(
        ToolDefinition(
            name="create_file",
            description="Create a new file with text content or create a directory.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                    "is_directory": {"type": "boolean"},
                },
                "required": ["path"],
            },
            handler=create_file,
            confirmation_check=_check_overwrite_create,
        )
    )
    registry.register(
        ToolDefinition(
            name="move_or_rename_file",
            description="Move or rename a file or folder.",
            parameters={
                "type": "object",
                "properties": {
                    "source": {"type": "string"},
                    "destination": {"type": "string"},
                },
                "required": ["source", "destination"],
            },
            handler=move_or_rename_file,
            confirmation_check=_check_move_overwrite,
        )
    )
    registry.register(
        ToolDefinition(
            name="organize_folder",
            description="Organize loose files in a folder (e.g. ~/Downloads) into category subfolders.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Folder path to organize (default ~/Downloads)"}
                },
                "required": ["path"],
            },
            handler=organize_folder,
            confirmation_check=lambda a: f"Organize files inside '{a.get('path', '~/Downloads')}' into subfolders?",
        )
    )
    registry.register(
        ToolDefinition(
            name="read_local_document",
            description="Read text from a local file (.txt, .md, .py, .json, .csv, .pdf) for summarization or inspection.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "max_chars": {"type": "integer", "minimum": 500, "maximum": 20000},
                },
                "required": ["path"],
            },
            handler=read_local_document,
        )
    )
