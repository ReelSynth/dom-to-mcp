# Benchmark

`bench/run_bench.py` measures local end-to-end compilation performance and safety invariants of `dom-to-mcp`:

1. **Noise filtering & deduplication**: Collapsing repeated parameterized REST calls (`inv_8921`, `inv_8922`, ...) and stripping static assets (`.js`, `.css`) and telemetry (`segment.io`) into clean MCP tools.
2. **Synthesis latency**: Wall-clock time (`time.perf_counter`) to run `synthesize_trace()` over 7, 70, and 350 raw network calls.
3. **Dual-language code generation**: Wall-clock time to emit both a complete TypeScript (`@modelcontextprotocol/sdk` + `zod`) project and a complete Python (`FastMCP` + `httpx`) project (11 files total).
4. **Syntax & secret-redaction checks**: Parses generated `server.py` via Python's `ast.parse` and verifies zero captured Bearer/CSRF secrets appear in emitted code.

## Results (Python 3.11)

| Scale | Raw Network Calls | Synthesized Tools | Synthesis (ms) | TS + Py Codegen (ms) | Files Written | Secrets Leaked |
|---|---:|---:|---:|---:|---:|---|
| 1x | 7 | 4 | 0.55 | 2.32 | 11 | `false` |
| 10x | 70 | 4 | 1.62 | 1.93 | 11 | `false` |
| 50x | 350 | 4 | 6.81 | 2.08 | 11 | `false` |

## Reproduce

```sh
python3 bench/run_bench.py
```

## Caveats

- These numbers measure local synthesis and code-generation speed on structured trace fixtures, not live browser round-trip times or LLM token consumption against a live SaaS app.
- Real-world websites with heavy obfuscated RPC payloads or rotating anti-bot tokens may require manual review of the generated `mcp-spec.json`.
