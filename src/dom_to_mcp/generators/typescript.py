"""Zero-config TypeScript MCP server code generator.

Emits a ready-to-build Node/TypeScript project using `@modelcontextprotocol/sdk`
and `zod`, complete with typed input validation, redacted environment-based auth,
and Claude Desktop / Cursor MCP configuration snippets.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..models import CompiledServerSpec, McpToolSpec


def _json_schema_to_zod(schema: dict[str, Any]) -> str:
    """Translate a JSON Schema node into a Zod expression."""
    t = schema.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        base = _json_schema_to_zod({"type": non_null[0]}) if non_null else "z.unknown()"
        return f"{base}.nullable()" if "null" in t else base
    if t == "string":
        fmt = schema.get("format")
        if fmt == "email":
            return "z.string().email()"
        if fmt == "uuid":
            return "z.string().uuid()"
        if fmt == "uri":
            return "z.string().url()"
        return "z.string()"
    if t == "integer":
        return "z.number().int()"
    if t == "number":
        return "z.number()"
    if t == "boolean":
        return "z.boolean()"
    if t == "array":
        inner = _json_schema_to_zod(schema.get("items", {}))
        return f"z.array({inner})"
    if t == "object":
        props = schema.get("properties", {})
        if not props:
            return "z.record(z.unknown())"
        req = set(schema.get("required", []))
        entries = []
        for k, v in props.items():
            expr = _json_schema_to_zod(v)
            if k not in req:
                expr += ".optional()"
            entries.append(f"{json.dumps(k)}: {expr}")
        return "z.object({ " + ", ".join(entries) + " })"
    return "z.unknown()"


def _render_tool_block(tool: McpToolSpec) -> str:
    props = tool.input_schema.get("properties", {})
    required = set(tool.input_schema.get("required", []))

    zod_lines: list[str] = []
    for key, prop in props.items():
        expr = _json_schema_to_zod(prop)
        desc = prop.get("description")
        if desc:
            expr += f".describe({json.dumps(desc)})"
        if key not in required:
            expr += ".optional()"
        zod_lines.append(f"    {json.dumps(key)}: {expr},")

    schema_obj = "{\n" + "\n".join(zod_lines) + "\n  }" if zod_lines else "{}"

    path_expr = json.dumps(tool.path_template)
    path_replacements = "\n".join(
        f"    urlPath = urlPath.replace({json.dumps('{' + p + '}')}, encodeURIComponent(String(args[{json.dumps(p)}])));"
        for p in tool.path_params
    )

    query_keys = list((tool.query_schema.get("properties") or {}).keys())
    query_block = ""
    if query_keys:
        query_block = (
            f"    const queryKeys = {json.dumps(query_keys)} as const;\n"
            "    for (const key of queryKeys) {\n"
            "      const val = (args as Record<string, unknown>)[key];\n"
            "      if (val !== undefined) url.searchParams.set(key, String(val));\n"
            "    }\n"
        )

    body_keys = list((tool.body_schema.get("properties") or {}).keys())
    if tool.graphql_operation and tool.graphql_query:
        body_block = (
            f"    const bodyKeys = {json.dumps(body_keys)} as const;\n"
            "    const variables: Record<string, unknown> = {};\n"
            "    for (const key of bodyKeys) {\n"
            "      const val = (args as Record<string, unknown>)[key];\n"
            "      if (val !== undefined) variables[key] = val;\n"
            "    }\n"
            f"    const requestBody = JSON.stringify({{ operationName: {json.dumps(tool.graphql_operation)}, query: {json.dumps(tool.graphql_query)}, variables }});\n"
        )
    elif body_keys:
        body_block = (
            f"    const bodyKeys = {json.dumps(body_keys)} as const;\n"
            "    const payload: Record<string, unknown> = {};\n"
            "    for (const key of bodyKeys) {\n"
            "      const val = (args as Record<string, unknown>)[key];\n"
            "      if (val !== undefined) payload[key] = val;\n"
            "    }\n"
            "    const requestBody = JSON.stringify(payload);\n"
        )
    elif "payload" in props:
        body_block = "    const requestBody = JSON.stringify((args as Record<string, unknown>).payload);\n"
    else:
        body_block = "    const requestBody = undefined;\n"

    static_headers_json = json.dumps(tool.static_headers)

    return f"""server.tool(
  {json.dumps(tool.name)},
  {json.dumps(tool.description)},
  {schema_obj},
  async (args) => {{
    let urlPath = {path_expr};
{path_replacements}
    const url = new URL(urlPath, BASE_URL);
{query_block}{body_block}    const headers: Record<string, string> = {{
      ...buildAuthHeaders(),
      ...{static_headers_json},
    }};
    if (requestBody && !headers["Content-Type"] && !headers["content-type"]) {{
      headers["Content-Type"] = "application/json";
    }}
    const res = await fetch(url.toString(), {{
      method: {json.dumps(tool.method)},
      headers,
      body: requestBody,
    }});
    const text = await res.text();
    return {{
      content: [{{ type: "text", text: JSON.stringify({{ status: res.status, ok: res.ok, body: safeParseJson(text) }}, null, 2) }}],
      isError: !res.ok,
    }};
  }}
);
"""


def generate_typescript_server(spec: CompiledServerSpec, output_dir: str | Path) -> list[Path]:
    """Write a complete TypeScript MCP server project to `output_dir`."""
    out = Path(output_dir)
    src_dir = out / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []

    # 1. package.json
    package_json = {
        "name": spec.server_name,
        "version": "0.1.0",
        "description": f"Auto-generated MCP server for {spec.app_name} (compiled by dom-to-mcp).",
        "type": "module",
        "main": "dist/index.js",
        "scripts": {
            "build": "tsc",
            "start": "node dist/index.js",
            "dev": "tsx src/index.ts",
        },
        "dependencies": {
            "@modelcontextprotocol/sdk": "^1.12.0",
            "zod": "^3.24.0",
        },
        "devDependencies": {
            "@types/node": "^22.0.0",
            "tsx": "^4.19.0",
            "typescript": "^5.7.0",
        },
    }
    p_pkg = out / "package.json"
    p_pkg.write_text(json.dumps(package_json, indent=2) + "\n", encoding="utf-8")
    created.append(p_pkg)

    # 2. tsconfig.json
    tsconfig = {
        "compilerOptions": {
            "target": "ES2022",
            "module": "NodeNext",
            "moduleResolution": "NodeNext",
            "outDir": "dist",
            "rootDir": "src",
            "strict": True,
            "esModuleInterop": True,
            "skipLibCheck": True,
        },
        "include": ["src/**/*"],
    }
    p_ts = out / "tsconfig.json"
    p_ts.write_text(json.dumps(tsconfig, indent=2) + "\n", encoding="utf-8")
    created.append(p_ts)

    # 3. .env.example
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

    # 4. src/index.ts
    auth_lines = []
    for auth in spec.auth_requirements:
        auth_lines.append(
            f"  if (process.env[{json.dumps(auth.env_var)}]) {{\n"
            f"    headers[{json.dumps(auth.header_name)}] = {json.dumps(auth.prefix)} + process.env[{json.dumps(auth.env_var)}]!.trim();\n"
            "  }"
        )
    auth_body = "\n".join(auth_lines) if auth_lines else "  // No authentication headers detected during capture."

    tools_code = "\n".join(_render_tool_block(tool) for tool in spec.tools)

    index_ts = f"""import {{ McpServer }} from "@modelcontextprotocol/sdk/server/mcp.js";
import {{ StdioServerTransport }} from "@modelcontextprotocol/sdk/server/stdio.js";
import {{ z }} from "zod";

const BASE_URL = process.env.TARGET_BASE_URL || {json.dumps(spec.base_url)};

function buildAuthHeaders(): Record<string, string> {{
  const headers: Record<string, string> = {{}};
{auth_body}
  return headers;
}}

function safeParseJson(raw: string): unknown {{
  try {{
    return JSON.parse(raw);
  }} catch {{
    return raw;
  }}
}}

const server = new McpServer({{
  name: {json.dumps(spec.server_name)},
  version: "0.1.0",
}});

{tools_code}
async function main() {{
  const transport = new StdioServerTransport();
  await server.connect(transport);
  console.error({json.dumps(f"[{spec.server_name}] MCP server running on stdio ({len(spec.tools)} tools)")});
}}

main().catch((err) => {{
  console.error("Fatal MCP server error:", err);
  process.exit(1);
}});
"""
    p_index = src_dir / "index.ts"
    p_index.write_text(index_ts, encoding="utf-8")
    created.append(p_index)

    # 5. spec.json (machine-readable IR for inspection/debugging)
    p_spec = out / "mcp-spec.json"
    p_spec.write_text(json.dumps(spec.to_dict(), indent=2) + "\n", encoding="utf-8")
    created.append(p_spec)

    # 6. README.md with MCP client config
    env_map = {a.env_var: f"<your-{a.kind}>" for a in spec.auth_requirements}
    client_cfg = {
        "mcpServers": {
            spec.server_name: {
                "command": "node",
                "args": [str((out / "dist" / "index.js").resolve())],
                "env": env_map,
            }
        }
    }
    tool_rows = "\n".join(
        f"| `{t.name}` | `{t.method}` | `{t.path_template}` | {'Yes' if t.is_mutating else 'No'} |"
        for t in spec.tools
    )
    readme = f"""# {spec.server_name}

Auto-generated TypeScript MCP server for **{spec.app_name}**, compiled by `dom-to-mcp`.

## Quickstart

```sh
npm install
npm run build
cp .env.example .env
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
