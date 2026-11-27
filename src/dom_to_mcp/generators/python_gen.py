"""Zero-config Python MCP server code generator.

Emits a ready-to-run FastMCP server (`mcp` + `httpx`) with typed tool signatures,
redacted environment-variable authentication, and MCP client config snippets.
"""

from __future__ import annotations

import json
import keyword
from pathlib import Path
from typing import Any

from ..models import CompiledServerSpec, McpToolSpec


def _py_type(schema: dict[str, Any]) -> str:
    t = schema.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        base = _py_type({"type": non_null[0]}) if non_null else "Any"
        return f"{base} | None" if "null" in t else base
    return {
        "string": "str",
        "integer": "int",
        "number": "float",
        "boolean": "bool",
        "array": "list[Any]",
        "object": "dict[str, Any]",
    }.get(t or "", "Any")


def _safe_ident(name: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in name)
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"arg_{cleaned}"
    if keyword.iskeyword(cleaned):
        cleaned += "_"
    return cleaned


def _render_python_tool(tool: McpToolSpec) -> str:
    props = tool.input_schema.get("properties", {})
    required = set(tool.input_schema.get("required", []))

    req_params: list[str] = []
    opt_params: list[str] = []
    arg_map: dict[str, str] = {}

    for raw_key, prop in props.items():
        ident = _safe_ident(raw_key)
        arg_map[raw_key] = ident
        ann = _py_type(prop)
        if raw_key in required:
            req_params.append(f"{ident}: {ann}")
        else:
            opt_params.append(f"{ident}: {ann} | None = None")

    sig = ", ".join(req_params + opt_params)
    path_expr = repr(tool.path_template)

    lines: list[str] = [
        "@mcp.tool()",
        f"async def {tool.name}({sig}) -> dict[str, Any]:",
        f"    {json.dumps(tool.description)}",
        f"    url_path = {path_expr}",
    ]

    for p in tool.path_params:
        ident = arg_map[p]
        lines.append(
            f"    url_path = url_path.replace({repr('{' + p + '}')}, urllib.parse.quote(str({ident}), safe=''))"
        )

    query_keys = list((tool.query_schema.get("properties") or {}).keys())
    if query_keys:
        lines.append("    params: dict[str, Any] = {}")
        for qk in query_keys:
            ident = arg_map[qk]
            lines.append(f"    if {ident} is not None: params[{repr(qk)}] = {ident}")
    else:
        lines.append("    params = None")

    body_keys = list((tool.body_schema.get("properties") or {}).keys())
    if tool.graphql_operation and tool.graphql_query:
        lines.append("    variables: dict[str, Any] = {}")
        for bk in body_keys:
            ident = arg_map[bk]
            lines.append(f"    if {ident} is not None: variables[{repr(bk)}] = {ident}")
        lines.append(
            f"    json_body: Any = {{'operationName': {repr(tool.graphql_operation)}, 'query': {repr(tool.graphql_query)}, 'variables': variables}}"
        )
    elif body_keys:
        lines.append("    json_body: dict[str, Any] = {}")
        for bk in body_keys:
            ident = arg_map[bk]
            lines.append(f"    if {ident} is not None: json_body[{repr(bk)}] = {ident}")
    elif "payload" in arg_map:
        lines.append(f"    json_body = {arg_map['payload']}")
    else:
        lines.append("    json_body = None")

    lines.append(f"    headers = {{**_build_auth_headers(), **{repr(tool.static_headers)}}}")
    lines.append(
        f"    return await _request({repr(tool.method)}, url_path, params=params, json_body=json_body, headers=headers)"
    )
    return "\n".join(lines) + "\n"


def generate_python_server(spec: CompiledServerSpec, output_dir: str | Path) -> list[Path]:
    """Write a complete Python FastMCP server project to `output_dir`."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []

    # 1. pyproject.toml
    pyproject = f"""[build-system]
requires = ["setuptools>=68.0"]
build-backend = "setuptools.build_meta"

[project]
name = {json.dumps(spec.server_name)}
version = "0.1.0"
description = {json.dumps(f"Auto-generated Python MCP server for {spec.app_name} (compiled by dom-to-mcp).")}
requires-python = ">=3.10"
dependencies = [
    "mcp>=1.6.0",
    "httpx>=0.27.0",
]
"""
    p_py = out / "pyproject.toml"
    p_py.write_text(pyproject, encoding="utf-8")
    created.append(p_py)

    # 2. .env.example
    env_lines = [
        f"# Base URL for {spec.app_name}",
        f"TARGET_BASE_URL={spec.base_url}",
        "",
    ]
    for auth in spec.auth_requirements:
        env_lines.append(f"# {auth.description}")
        env_lines.append(f"{auth.env_var}=")
    p_env = out / ".env.example"
    p_env.write_text("\n".join(env_lines) + "\n", encoding="utf-8")
    created.append(p_env)

    # 3. server.py
    auth_lines = []
    for auth in spec.auth_requirements:
        auth_lines.append(
            f"    if val := os.environ.get({repr(auth.env_var)}):\n"
            f"        headers[{repr(auth.header_name)}] = {repr(auth.prefix)} + val.strip()"
        )
    auth_body = "\n".join(auth_lines) if auth_lines else "    pass"

    tools_code = "\n\n".join(_render_python_tool(tool) for tool in spec.tools)

    server_py = f'''"""Auto-generated FastMCP server for {spec.app_name} (compiled by dom-to-mcp)."""

from __future__ import annotations

import os
import urllib.parse
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

BASE_URL = os.environ.get("TARGET_BASE_URL", {repr(spec.base_url)}).rstrip("/")

mcp = FastMCP({repr(spec.server_name)})


def _build_auth_headers() -> dict[str, str]:
    headers: dict[str, str] = {{}}
{auth_body}
    return headers


async def _request(
    method: str,
    url_path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    url = f"{{BASE_URL}}{{url_path}}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.request(
            method=method,
            url=url,
            params=params,
            json=json_body,
            headers=headers,
        )
    try:
        body: Any = resp.json()
    except ValueError:
        body = resp.text
    return {{"status": resp.status_code, "ok": resp.is_success, "body": body}}


{tools_code}

if __name__ == "__main__":
    mcp.run()
'''
    p_server = out / "server.py"
    p_server.write_text(server_py, encoding="utf-8")
    created.append(p_server)

    # 4. mcp-spec.json
    p_spec = out / "mcp-spec.json"
    p_spec.write_text(json.dumps(spec.to_dict(), indent=2) + "\n", encoding="utf-8")
    created.append(p_spec)

    # 5. README.md
    env_map = {a.env_var: f"<your-{a.kind}>" for a in spec.auth_requirements}
    client_cfg = {
        "mcpServers": {
            spec.server_name: {
                "command": "python3",
                "args": [str((out / "server.py").resolve())],
                "env": env_map,
            }
        }
    }
    tool_rows = "\n".join(
        f"| `{t.name}` | `{t.method}` | `{t.path_template}` | {'Yes' if t.is_mutating else 'No'} |"
        for t in spec.tools
    )
    readme = f"""# {spec.server_name}

Auto-generated Python FastMCP server for **{spec.app_name}**, compiled by `dom-to-mcp`.

## Quickstart

```sh
pip install -e .
cp .env.example .env
python3 server.py
```

## Synthesized Tools ({len(spec.tools)})

| Tool | Method | Endpoint | Mutating |
|---|---|---|---|
{tool_rows}

## Claude Desktop / Cursor Config

```json
{json.dumps(client_cfg, indent=2)}
```
"""
    p_readme = out / "README.md"
    p_readme.write_text(readme, encoding="utf-8")
    created.append(p_readme)

    return created
