"""Command-line interface for dom-to-mcp."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .ax_listener import capture_desktop_trace
from .cdp_listener import list_cdp_targets, load_har_file, record_cdp_session
from .demo_trace import build_demo_trace
from .generators import generate_python_server, generate_typescript_server
from .models import CaptureTrace
from .synthesizer import synthesize_trace


def _load_trace(path: Path, app_name: str | None = None) -> CaptureTrace:
    if path.suffix.lower() == ".har":
        return load_har_file(path, app_name=app_name)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if "log" in raw and "entries" in raw.get("log", {}):
        return load_har_file(path, app_name=app_name)
    trace = CaptureTrace.from_dict(raw)
    if app_name:
        trace.app_name = app_name
    return trace


def _emit_server(trace: CaptureTrace, out_dir: Path, lang: str) -> int:
    spec = synthesize_trace(trace)
    created: list[Path] = []
    if lang in ("ts", "typescript", "both"):
        target = out_dir / "typescript" if lang == "both" else out_dir
        created.extend(generate_typescript_server(spec, target))
    if lang in ("py", "python", "both"):
        target = out_dir / "python" if lang == "both" else out_dir
        created.extend(generate_python_server(spec, target))

    print(f"Compiled MCP server: {spec.server_name}")
    print(f"  Base URL : {spec.base_url or '(none)'}")
    print(f"  Tools    : {len(spec.tools)}")
    print(f"  Auth vars: {', '.join(a.env_var for a in spec.auth_requirements) or '(none)'}")
    for tool in spec.tools:
        flag = " [mutating]" if tool.is_mutating else ""
        print(f"    - {tool.name}: {tool.method} {tool.path_template}{flag}")
    print(f"  Output   : {out_dir.resolve()} ({len(created)} files written)")
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    if args.desktop:
        trace = capture_desktop_trace(app_name=args.app_name)
    else:
        trace = record_cdp_session(
            cdp_url=args.cdp_url,
            target_match=args.match,
            duration_seconds=args.duration,
            app_name=args.app_name,
        )
    out_trace = Path(args.trace_out)
    out_trace.parent.mkdir(parents=True, exist_ok=True)
    out_trace.write_text(json.dumps(trace.to_dict(), indent=2) + "\n", encoding="utf-8")
    print(
        f"Saved trace to {out_trace} "
        f"({len(trace.interactions)} interactions, {len(trace.network_calls)} network calls)."
    )
    if args.compile_out:
        return _emit_server(trace, Path(args.compile_out), args.lang)
    return 0


def cmd_compile(args: argparse.Namespace) -> int:
    trace = _load_trace(Path(args.input), app_name=args.app_name)
    return _emit_server(trace, Path(args.out), args.lang)


def cmd_inspect(args: argparse.Namespace) -> int:
    if args.cdp_targets:
        targets = list_cdp_targets(args.cdp_url)
        print(json.dumps(targets, indent=2))
        return 0
    if not args.input:
        print("Error: provide a trace/HAR file path or pass --cdp-targets.", file=sys.stderr)
        return 2
    trace = _load_trace(Path(args.input), app_name=args.app_name)
    spec = synthesize_trace(trace)
    if args.json:
        print(json.dumps(spec.to_dict(), indent=2))
        return 0
    print(f"Server: {spec.server_name} ({spec.base_url})")
    print(f"Auth  : {[a.env_var for a in spec.auth_requirements]}")
    print(f"Tools : {len(spec.tools)}")
    for t in spec.tools:
        params = list(t.input_schema.get("properties", {}).keys())
        print(f"  - {t.name} ({t.method} {t.path_template}) params={params}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    trace = build_demo_trace()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    trace_path = out_dir / "demo_trace.json"
    trace_path.write_text(json.dumps(trace.to_dict(), indent=2) + "\n", encoding="utf-8")
    return _emit_server(trace, out_dir, args.lang)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dom-to-mcp",
        description="Auto-reverse-engineer any running web or desktop app into a typed local MCP server.",
    )
    parser.add_argument("--version", action="version", version=f"dom-to-mcp {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rec = sub.add_parser("record", help="Attach to a live Chrome/Electron tab (CDP) or desktop app (OS AX) and record a trace.")
    p_rec.add_argument("--cdp-url", default="http://127.0.0.1:9222", help="Chrome DevTools Protocol HTTP endpoint.")
    p_rec.add_argument("--match", default=None, help="Substring to match target tab URL or title.")
    p_rec.add_argument("--duration", type=float, default=30.0, help="Recording duration in seconds (default: 30).")
    p_rec.add_argument("--desktop", action="store_true", help="Capture native OS Accessibility tree instead of CDP.")
    p_rec.add_argument("--app-name", default=None, help="Override detected application name.")
    p_rec.add_argument("--trace-out", default="trace.json", help="Output path for the captured trace JSON.")
    p_rec.add_argument("--compile-out", default=None, help="Optional directory to immediately compile an MCP server into.")
    p_rec.add_argument("--lang", choices=["ts", "py", "both"], default="ts", help="Target MCP server language.")
    p_rec.set_defaults(func=cmd_record)

    p_comp = sub.add_parser("compile", help="Compile a recorded trace JSON or browser HAR file into a typed MCP server.")
    p_comp.add_argument("input", help="Path to a dom-to-mcp trace `.json` or DevTools `.har` file.")
    p_comp.add_argument("-o", "--out", default="./generated-mcp", help="Output directory for generated MCP server.")
    p_comp.add_argument("--lang", choices=["ts", "py", "both"], default="ts", help="Target MCP server language (ts, py, or both).")
    p_comp.add_argument("--app-name", default=None, help="Override detected application name.")
    p_comp.set_defaults(func=cmd_compile)

    p_insp = sub.add_parser("inspect", help="Inspect a trace/HAR file or list live CDP debuggable tabs.")
    p_insp.add_argument("input", nargs="?", default=None, help="Path to a trace `.json` or `.har` file.")
    p_insp.add_argument("--cdp-targets", action="store_true", help="List live CDP page targets on --cdp-url.")
    p_insp.add_argument("--cdp-url", default="http://127.0.0.1:9222", help="CDP endpoint for --cdp-targets.")
    p_insp.add_argument("--app-name", default=None, help="Override detected application name.")
    p_insp.add_argument("--json", action="store_true", help="Emit full synthesized CompiledServerSpec as JSON.")
    p_insp.set_defaults(func=cmd_inspect)

    p_demo = sub.add_parser("demo", help="Compile the built-in legacy SaaS demo trace into working TS + Python MCP servers.")
    p_demo.add_argument("-o", "--out", default="./demo-mcp", help="Output directory for demo MCP servers.")
    p_demo.add_argument("--lang", choices=["ts", "py", "both"], default="both", help="Target language(s) for demo output.")
    p_demo.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
