"""dom-to-mcp: Auto-reverse-engineer any running web or desktop app into a typed local MCP server."""

from .models import (
    AccessibilityNode,
    AuthRequirement,
    CaptureTrace,
    CompiledServerSpec,
    InteractionEvent,
    McpToolSpec,
    NetworkCall,
)
from .synthesizer import synthesize_trace

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "AccessibilityNode",
    "AuthRequirement",
    "CaptureTrace",
    "CompiledServerSpec",
    "InteractionEvent",
    "McpToolSpec",
    "NetworkCall",
    "synthesize_trace",
]
