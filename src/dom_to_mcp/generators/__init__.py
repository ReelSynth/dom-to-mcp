"""Zero-config MCP server code generators (TypeScript and Python)."""

from .typescript import generate_typescript_server
from .python_gen import generate_python_server

__all__ = ["generate_typescript_server", "generate_python_server"]
