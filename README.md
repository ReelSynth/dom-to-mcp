# dom-to-mcp

**Auto-reverse-engineer any running web app or desktop application into a typed local MCP server.**

Point `dom-to-mcp` at a closed SaaS dashboard, internal web portal, Electron app, or legacy desktop tool that lacks an official API. It watches your clicks, inspects the accessibility tree and network traffic in real time, infers auth headers and typed JSON Schemas, and compiles a ready-to-run **TypeScript** or **Python** Model Context Protocol (MCP) server—so any AI agent can operate the app natively without brittle screenshot-clicking.

|  | Screenshot / Vision Agent | `dom-to-mcp` |
|---|---|---|
| Execution layer | Pixel coordinates & fragile DOM selectors | Typed local MCP tools (`@modelcontextprotocol/sdk` / `FastMCP`) |
| Auth handling | Re-authenticates in headless browser | Redacts secrets into `.env.example` + `process.env` / `os.environ` |
| Core dependencies | Heavy browser automation stack | Zero external deps for CLI/synthesizer (pure Python 3.10+ stdlib) |
| Agent skill support | N/A | Includes [`dom-to-mcp/SKILL.md`](dom-to-mcp/SKILL.md) for fast-path agent use |

## Architecture

```text
  Running Web / Electron App (CDP :9222)     Native Desktop App (macOS AX / Win UIA / Linux AT-SPI2)
                 │                                                    │
                 ▼                                                    ▼
     [ cdp_listener.py ]  (or .har export)                  [ ax_listener.py ]
                 └──────────────────────────┬─────────────────────────┘
                                            ▼
                                     CaptureTrace JSON
                                            │
                                            ▼
                              [ synthesizer.py ]
                    • Filters static assets & telemetry noise
                    • Correlates UI clicks & AX labels -> tool names
                    • Parameterizes dynamic URL IDs (/invoices/{invoice_id})
                    • Merges multi-sample JSON payloads -> JSON Schema
                    • Redacts Bearer / Cookie / API-Key / CSRF -> env vars
                                            │
                       ┌────────────────────┴────────────────────┐
                       ▼                                         ▼
           [ generators/typescript.py ]               [ generators/python_gen.py ]
           @modelcontextprotocol/sdk + zod               FastMCP + httpx
```

## Quickstart

### 1. Run the instant offline demo (zero setup)

```sh
git clone https://github.com/your-org/dom-to-mcp
cd dom-to-mcp
pip install -e .

dom-to-mcp demo -o ./demo-mcp --lang both
```

This compiles the included legacy SaaS billing trace (`examples/sample_saas_trace.json`) into both a **TypeScript** MCP server (`./demo-mcp/typescript`) and a **Python** FastMCP server (`./demo-mcp/python`), complete with `.env.example`, `mcp-spec.json`, and Claude Desktop / Cursor config snippets.

### 2. Record a live web or Electron app (CDP)

Launch Chrome (or an Electron app) with remote debugging enabled:

```sh
# macOS Chrome
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --remote-debugging-port=9222 --user-data-dir=/tmp/cdp-profile
```

Inspect open tabs, then click through the workflows you want your AI agent to automate:

```sh
dom-to-mcp inspect --cdp-targets
dom-to-mcp record --duration 30 --trace-out trace.json --compile-out ./my-app-mcp --lang ts
```

### 3. Compile from an existing browser HAR export

No need to relaunch Chrome: open DevTools → **Network** → right-click → **Save all as HAR with content**, then:

```sh
dom-to-mcp compile capture.har -o ./my-app-mcp --lang both
```

### 4. Capture a native desktop app (OS Accessibility API)

```sh
dom-to-mcp record --desktop --app-name "TargetApp" --trace-out desktop.json --compile-out ./desktop-mcp --lang py
```

- **macOS**: Uses JXA (`osascript -l JavaScript`) against `System Events` Accessibility tree.
- **Windows**: Uses PowerShell against `System.Windows.Automation` (UI Automation).
- **Linux**: Uses AT-SPI2 (`python3-pyatspi`).

## Install as an Agent Skill

Like `leanrea`, `dom-to-mcp` ships with a compact [`dom-to-mcp/SKILL.md`](dom-to-mcp/SKILL.md) so coding agents (Claude Code, Codex, Cursor, Gemini CLI) can run the capture-to-MCP workflow directly in 2–4 tool calls:

```sh
mkdir -p ~/.claude/skills && cp -R dom-to-mcp ~/.claude/skills/
```

## Local Benchmark

Measured on Python 3.11 (`python3 bench/run_bench.py`) across scaled traces of the built-in multi-endpoint SaaS fixture (REST + GraphQL + static asset & analytics noise):

| Scale | Raw Network Calls | Synthesized Tools | Synthesis Time | TS + Python Codegen | Secrets Leaked |
|---|---:|---:|---:|---:|---|
| 1x | 7 | 4 | 0.55 ms | 2.32 ms | No |
| 10x | 70 | 4 | 1.62 ms | 1.93 ms | No |
| 50x | 350 | 4 | 6.81 ms | 2.08 ms | No |

See [`bench/BENCHMARK.md`](bench/BENCHMARK.md) for reproduction steps and caveats.

## Testing

Works with both Python's built-in `unittest` and `pytest`:

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Security & Caveats

- **No hardcoded credentials**: Observed `Authorization`, `Cookie`, `X-API-Key`, and `X-CSRF-Token` values are stripped during synthesis and emitted as empty variables in `.env.example`.
- **Mutating tools flagged**: `POST`, `PUT`, `PATCH`, `DELETE`, and GraphQL mutations are marked `is_mutating: true` in `mcp-spec.json` and highlighted in the generated `README.md`.
- **Session expiry**: Short-lived JWTs or rotating CSRF tokens must be refreshed in `.env` (or via a token-refresh hook) when the target app expires sessions.
- **Authorization**: Only reverse-engineer and automate applications you own or have permission to access under their Terms of Service.

MIT licensed.
