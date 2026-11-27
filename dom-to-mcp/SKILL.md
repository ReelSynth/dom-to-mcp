---
name: dom-to-mcp
description: Reverse-engineer any running web app, Electron app, HAR capture, or native desktop app into a typed local MCP server (TypeScript or Python) via Chrome DevTools Protocol (CDP), OS Accessibility APIs, and traffic-to-schema synthesis.
---

# dom-to-mcp: fast path

Turn any closed SaaS dashboard, internal web tool, Electron app, or desktop UI into a typed local Model Context Protocol (MCP) server — without brittle screenshot-clicking.

## Rules
- Never hardcode captured tokens, cookies, or CSRF secrets into generated code. Always emit `process.env` / `os.environ` lookups plus `.env.example`.
- Prefer network-level API synthesis (REST/GraphQL via CDP or HAR) over UI-click replay whenever the app talks to a backend. Fall back to OS Accessibility actions only for offline/native desktop workflows.
- Filter static assets (`.js`, `.css`, images, fonts) and analytics hosts (`segment`, `sentry`, `google-analytics`, `mixpanel`) before inferring tools.
- Parameterize dynamic URL segments (UUIDs, numeric IDs, prefixed IDs like `inv_8921`) into `{resource_id}` path templates rather than minting one tool per record.
- Mark mutating endpoints (`POST`, `PUT`, `PATCH`, `DELETE`, GraphQL `mutation`) clearly in tool descriptions so host agents can ask confirmation before executing side effects.
- Aim for 2–4 tool calls: capture or inspect trace → synthesize spec → generate TS/Python MCP server → verify syntax.

## First move: paste and run

### 1. Live Chrome / Electron app (CDP)
Launch target browser/Electron app with remote debugging enabled:
```sh
# macOS Chrome
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --remote-debugging-port=9222 --user-data-dir=/tmp/cdp-profile
# Electron app
/Applications/Target.app/Contents/MacOS/Target --remote-debugging-port=9222
```
Inspect open tabs and record a 30-second click + network session straight into a typed MCP server:
```sh
dom-to-mcp inspect --cdp-targets
dom-to-mcp record --duration 30 --trace-out trace.json --compile-out ./generated-mcp --lang ts
```

### 2. Existing Browser HAR export (zero browser launch needed)
In Chrome DevTools → Network → right-click → **Save all as HAR with content**, then:
```sh
dom-to-mcp inspect capture.har
dom-to-mcp compile capture.har -o ./generated-mcp --lang both
```

### 3. Native Desktop App (OS Accessibility Tree)
```sh
dom-to-mcp record --desktop --app-name "TargetApp" --trace-out desktop_trace.json --compile-out ./desktop-mcp --lang py
```

### 4. Instant offline demo
```sh
dom-to-mcp demo -o ./demo-mcp --lang both
```

## Router
| Target | Fastest path |
|---|---|
| Closed SaaS web app (Chrome/Edge/Arc) | Start with `--remote-debugging-port=9222` → `dom-to-mcp record --compile-out ./mcp --lang ts` |
| Already logged-in browser tab | Export `.har` from DevTools Network tab → `dom-to-mcp compile app.har -o ./mcp --lang both` |
| Electron desktop app | Pass `--remote-debugging-port=9222` (or inspect `app.asar` IPC channels if fuses block debugging) |
| Native macOS app | `dom-to-mcp record --desktop --app-name "App"` (uses JXA `System Events` Accessibility API; requires macOS Accessibility permission) |
| Native Windows app | `dom-to-mcp record --desktop` (uses PowerShell `System.Windows.Automation` UIA tree) |
| Native Linux desktop app | `dom-to-mcp record --desktop` (uses AT-SPI2 via `python3-pyatspi`) |

## Verification checklist
1. Inspect `mcp-spec.json` in the generated folder to verify every synthesized tool has clean `{param}` templates and accurate required vs optional fields.
2. Confirm `.env.example` contains only empty variable names (zero leaked tokens or cookies in `src/index.ts` or `server.py`).
3. Build/check the generated server:
   - TypeScript: `cd generated-mcp && npm install && npm run build`
   - Python: `python3 -m py_compile generated-mcp/server.py`
4. Add the printed `mcpServers` JSON snippet to Claude Desktop, Cursor, or your MCP host config.
