"""macOS system automation, file, shell, and productivity tools."""

from .files import register_file_tools
from .animations import register_animation_tools
from .productivity import register_productivity_tools
from .registry import ToolDefinition, ToolRegistry
from .shell import is_destructive_shell_command, register_shell_tools
from .system import register_system_tools


def build_default_registry() -> ToolRegistry:
    """Create and populate the default J.A.R.V.I.S. tool registry."""
    registry = ToolRegistry()
    register_system_tools(registry)
    register_file_tools(registry)
    register_shell_tools(registry)
    register_productivity_tools(registry)
    register_animation_tools(registry)
    return registry


__all__ = [
    "ToolDefinition",
    "ToolRegistry",
    "build_default_registry",
    "is_destructive_shell_command",
]
