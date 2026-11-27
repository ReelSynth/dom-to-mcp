"""Traffic-to-Schema Synthesizer.

Correlates UI click/accessibility events with captured network calls,
normalizes dynamic URL path segments, extracts authentication patterns
(never hardcoding secrets), and synthesizes typed JSON Schemas for MCP tools.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any
from urllib.parse import parse_qs, urlparse

from .models import (
    AuthRequirement,
    CaptureTrace,
    CompiledServerSpec,
    InteractionEvent,
    McpToolSpec,
    NetworkCall,
)

STATIC_EXTENSIONS = (
    ".js", ".mjs", ".cjs", ".css", ".map", ".png", ".jpg", ".jpeg", ".gif",
    ".webp", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".mp4", ".webm", ".mp3", ".wav", ".pdf",
)

NOISE_HOST_PATTERNS = (
    "google-analytics.com",
    "googletagmanager.com",
    "segment.io",
    "segment.com",
    "mixpanel.com",
    "sentry.io",
    "datadoghq.com",
    "hotjar.com",
    "intercom.io",
    "amplitude.com",
    "fullstory.com",
    "doubleclick.net",
    "fonts.googleapis.com",
    "fonts.gstatic.com",
)

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
INT_ID_RE = re.compile(r"^\d{1,20}$")
HEX_ID_RE = re.compile(r"^[0-9a-fA-F]{16,64}$")
PREFIXED_ID_RE = re.compile(r"^[a-z]{2,6}_[A-Za-z0-9]{4,}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

AUTH_HEADER_CANDIDATES = {
    "authorization",
    "x-api-key",
    "api-key",
    "x-auth-token",
    "x-access-token",
    "x-csrf-token",
    "x-xsrf-token",
    "csrf-token",
    "cookie",
}

PRESERVED_STATIC_HEADERS = {
    "content-type",
    "accept",
    "x-requested-with",
    "x-client-version",
    "apollo-require-preflight",
}


def slugify(text: str) -> str:
    """Convert arbitrary text into a clean snake_case MCP tool identifier."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        return "unnamed_action"
    if cleaned[0].isdigit():
        cleaned = f"op_{cleaned}"
    return cleaned[:64]


def singularize(segment: str) -> str:
    """Lightweight English singularizer for REST path parameter naming."""
    seg = segment.lower().strip("-_")
    if seg.endswith("ies") and len(seg) > 3:
        return seg[:-3] + "y"
    if seg.endswith("ses") and len(seg) > 3:
        return seg[:-2]
    if seg.endswith("s") and not seg.endswith("ss") and len(seg) > 2:
        return seg[:-1]
    return seg or "item"


def is_dynamic_segment(segment: str) -> bool:
    """Return True if a URL path segment looks like a dynamic entity identifier."""
    if not segment:
        return False
    if UUID_RE.match(segment):
        return True
    if INT_ID_RE.match(segment):
        return True
    if HEX_ID_RE.match(segment):
        return True
    if PREFIXED_ID_RE.match(segment):
        return True
    return False


def parameterize_path(path: str) -> tuple[str, list[str]]:
    """Convert concrete URL paths into parameterized templates.

    Example:
        /api/v1/invoices/inv_8921/refund -> ("/api/v1/invoices/{invoice_id}/refund", ["invoice_id"])
    """
    parts = [p for p in path.split("/") if p]
    out_parts: list[str] = []
    params: list[str] = []
    seen_counts: dict[str, int] = defaultdict(int)

    for idx, seg in enumerate(parts):
        if is_dynamic_segment(seg):
            prev = parts[idx - 1] if idx > 0 else "resource"
            if prev.lower() in {"v1", "v2", "v3", "api", "rest", "internal"}:
                base_name = "id"
            else:
                base_name = f"{singularize(prev)}_id"
            base_name = slugify(base_name)
            seen_counts[base_name] += 1
            param_name = (
                base_name
                if seen_counts[base_name] == 1
                else f"{base_name}_{seen_counts[base_name]}"
            )
            params.append(param_name)
            out_parts.append("{" + param_name + "}")
        else:
            out_parts.append(seg)

    return "/" + "/".join(out_parts), params


def is_api_call(call: NetworkCall) -> bool:
    """Filter out static assets, telemetry beacons, and preflight OPTIONS calls."""
    if call.method.upper() == "OPTIONS":
        return False
    parsed = urlparse(call.url)
    host = (parsed.hostname or "").lower()
    if any(noise in host for noise in NOISE_HOST_PATTERNS):
        return False
    path_lower = parsed.path.lower()
    if any(path_lower.endswith(ext) for ext in STATIC_EXTENSIONS):
        return False
    if call.resource_type.lower() in {"image", "stylesheet", "font", "media", "script"}:
        return False
    return True


def infer_json_schema(value: Any) -> dict[str, Any]:
    """Infer a draft-07 JSON Schema from a single observed JSON value."""
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        schema: dict[str, Any] = {"type": "string"}
        if UUID_RE.match(value):
            schema["format"] = "uuid"
        elif EMAIL_RE.match(value):
            schema["format"] = "email"
        elif ISO_DATETIME_RE.match(value):
            schema["format"] = "date-time"
        elif ISO_DATE_RE.match(value):
            schema["format"] = "date"
        elif value.startswith(("http://", "https://")):
            schema["format"] = "uri"
        return schema
    if isinstance(value, list):
        if not value:
            return {"type": "array", "items": {}}
        merged_items = infer_json_schema(value[0])
        for elem in value[1:]:
            merged_items = merge_schemas(merged_items, infer_json_schema(elem))
        return {"type": "array", "items": merged_items}
    if isinstance(value, dict):
        props: dict[str, Any] = {}
        required: list[str] = []
        for key, val in value.items():
            props[key] = infer_json_schema(val)
            if val is not None:
                required.append(key)
        result: dict[str, Any] = {
            "type": "object",
            "properties": props,
        }
        if required:
            result["required"] = sorted(required)
        return result
    return {"type": "string"}


def merge_schemas(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """Merge two JSON Schemas inferred from multiple samples of the same endpoint."""
    if not a:
        return b
    if not b:
        return a

    type_a = a.get("type")
    type_b = b.get("type")

    if type_a == "object" and type_b == "object":
        props_a = a.get("properties", {})
        props_b = b.get("properties", {})
        all_keys = sorted(set(props_a) | set(props_b))
        merged_props: dict[str, Any] = {}
        for k in all_keys:
            if k in props_a and k in props_b:
                merged_props[k] = merge_schemas(props_a[k], props_b[k])
            elif k in props_a:
                merged_props[k] = props_a[k]
            else:
                merged_props[k] = props_b[k]
        req_a = set(a.get("required", []))
        req_b = set(b.get("required", []))
        req = sorted(req_a & req_b)
        out: dict[str, Any] = {"type": "object", "properties": merged_props}
        if req:
            out["required"] = req
        return out

    if type_a == "array" and type_b == "array":
        return {
            "type": "array",
            "items": merge_schemas(a.get("items", {}), b.get("items", {})),
        }

    if type_a == type_b:
        merged = dict(a)
        if a.get("format") != b.get("format"):
            merged.pop("format", None)
        return merged

    if {type_a, type_b} == {"integer", "number"}:
        return {"type": "number"}

    types_set: list[str] = []
    for t in (type_a, type_b):
        if isinstance(t, list):
            for sub in t:
                if sub not in types_set:
                    types_set.append(sub)
        elif isinstance(t, str) and t not in types_set:
            types_set.append(t)
    return {"type": types_set} if types_set else {}


def _parse_body(body: Any) -> Any:
    if isinstance(body, str):
        stripped = body.strip()
        if stripped.startswith(("{", "[")):
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                return body
    return body


def _infer_query_value(raw: str) -> Any:
    lower = raw.lower()
    if lower in {"true", "false"}:
        return lower == "true"
    if INT_ID_RE.match(raw):
        return int(raw)
    try:
        return float(raw)
    except ValueError:
        return raw


def infer_auth_requirements(
    calls: list[NetworkCall], env_prefix: str
) -> list[AuthRequirement]:
    """Inspect captured headers and infer redacted environment variable requirements."""
    found: dict[str, AuthRequirement] = {}
    prefix_upper = slugify(env_prefix).upper()

    for call in calls:
        for raw_key, raw_val in call.request_headers.items():
            key_lower = raw_key.lower()
            if key_lower not in AUTH_HEADER_CANDIDATES:
                continue
            val = str(raw_val).strip()
            if not val:
                continue

            if key_lower == "authorization":
                if val.lower().startswith("bearer "):
                    found["authorization"] = AuthRequirement(
                        kind="bearer",
                        header_name="Authorization",
                        env_var=f"{prefix_upper}_AUTH_TOKEN",
                        prefix="Bearer ",
                        description="Bearer token observed in Authorization header.",
                    )
                elif val.lower().startswith("basic "):
                    found["authorization"] = AuthRequirement(
                        kind="basic",
                        header_name="Authorization",
                        env_var=f"{prefix_upper}_BASIC_AUTH",
                        prefix="Basic ",
                        description="Base64 Basic credential observed in Authorization header.",
                    )
                else:
                    found["authorization"] = AuthRequirement(
                        kind="custom_header",
                        header_name="Authorization",
                        env_var=f"{prefix_upper}_AUTH_HEADER",
                        description="Raw Authorization header value.",
                    )
            elif "csrf" in key_lower or "xsrf" in key_lower:
                found[key_lower] = AuthRequirement(
                    kind="csrf",
                    header_name=raw_key,
                    env_var=f"{prefix_upper}_CSRF_TOKEN",
                    description=f"CSRF protection token observed in {raw_key}.",
                )
            elif key_lower == "cookie":
                cookie_names = [
                    part.split("=", 1)[0].strip()
                    for part in val.split(";")
                    if "=" in part
                ]
                hint = ", ".join(cookie_names[:4])
                found["cookie"] = AuthRequirement(
                    kind="cookie",
                    header_name="Cookie",
                    env_var=f"{prefix_upper}_COOKIE",
                    description=f"Session cookie header (observed keys: {hint}).",
                )
            else:
                env_suffix = slugify(raw_key).upper()
                found[key_lower] = AuthRequirement(
                    kind="api_key",
                    header_name=raw_key,
                    env_var=f"{prefix_upper}_{env_suffix}",
                    description=f"API/session key observed in {raw_key} header.",
                )

    return list(found.values())


def _correlate_interaction(
    call: NetworkCall,
    interactions: list[InteractionEvent],
    window_ms: int = 2500,
) -> InteractionEvent | None:
    """Find the most recent UI interaction immediately preceding a network call."""
    best: InteractionEvent | None = None
    best_delta = window_ms + 1
    for ev in interactions:
        delta = call.timestamp_ms - ev.timestamp_ms
        if 0 <= delta <= window_ms and delta < best_delta:
            best = ev
            best_delta = delta
    return best


def _derive_tool_name(
    method: str,
    path_template: str,
    graphql_op: str | None,
    trigger_labels: list[str],
) -> str:
    if graphql_op:
        return slugify(f"gql_{graphql_op}")

    if trigger_labels:
        candidate = slugify(trigger_labels[0])
        if len(candidate) >= 4 and candidate not in {"button", "submit", "click", "save", "ok"}:
            return candidate

    verb_map = {
        "GET": "get",
        "POST": "create",
        "PUT": "update",
        "PATCH": "patch",
        "DELETE": "delete",
    }
    verb = verb_map.get(method.upper(), method.lower())
    segments = [
        s for s in path_template.split("/")
        if s and not s.startswith("{") and s.lower() not in {"api", "v1", "v2", "v3", "rest", "internal"}
    ]
    if not segments:
        return slugify(f"{verb}_root")
    if method.upper() == "GET" and not path_template.endswith("}"):
        verb = "list"
    return slugify(f"{verb}_{'_'.join(segments[-2:])}")


def synthesize_trace(trace: CaptureTrace, correlation_window_ms: int = 2500) -> CompiledServerSpec:
    """Compile a CaptureTrace into a typed CompiledServerSpec ready for code generation."""
    api_calls = [c for c in trace.network_calls if is_api_call(c)]
    warnings: list[str] = []

    if not api_calls and not trace.interactions:
        warnings.append("Trace contains neither API calls nor UI interactions.")

    parsed_target = urlparse(trace.target_url) if trace.target_url else None
    default_base = (
        f"{parsed_target.scheme}://{parsed_target.netloc}"
        if parsed_target and parsed_target.scheme and parsed_target.netloc
        else ""
    )

    if not default_base and api_calls:
        first_p = urlparse(api_calls[0].url)
        default_base = f"{first_p.scheme}://{first_p.netloc}"

    server_name = f"{slugify(trace.app_name)}-mcp"
    auth_reqs = infer_auth_requirements(api_calls, trace.app_name)

    # Group network calls into logical endpoints
    grouped: dict[tuple[str, str, str, str | None], list[tuple[NetworkCall, InteractionEvent | None]]] = defaultdict(list)

    for call in api_calls:
        parsed = urlparse(call.url)
        base_url = f"{parsed.scheme}://{parsed.netloc}"
        path_template, _ = parameterize_path(parsed.path or "/")
        body_obj = _parse_body(call.request_body)
        gql_op: str | None = None
        if isinstance(body_obj, dict) and "query" in body_obj and isinstance(body_obj["query"], str):
            gql_op = body_obj.get("operationName")
            if not gql_op:
                m = re.search(r"\b(?:query|mutation)\s+([A-Za-z0-9_]+)", body_obj["query"])
                gql_op = m.group(1) if m else "operation"

        corr = _correlate_interaction(call, trace.interactions, window_ms=correlation_window_ms)
        grouped[(call.method.upper(), base_url, path_template, gql_op)].append((call, corr))

    tools: list[McpToolSpec] = []
    used_names: dict[str, int] = defaultdict(int)

    for (method, base_url, path_template, gql_op), items in grouped.items():
        _, path_params = parameterize_path(urlparse(items[0][0].url).path or "/")

        query_schema: dict[str, Any] = {}
        body_schema: dict[str, Any] = {}
        response_summary: dict[str, Any] = {}
        static_headers: dict[str, str] = {}
        trigger_labels: list[str] = []
        gql_query: str | None = None

        for call, corr in items:
            if corr and corr.target.name:
                label = corr.target.name.strip()
                if label and label not in trigger_labels:
                    trigger_labels.append(label)

            # Query params
            parsed = urlparse(call.url)
            qs = parse_qs(parsed.query, keep_blank_values=False)
            if qs:
                q_obj = {k: _infer_query_value(v[0]) for k, v in qs.items()}
                query_schema = merge_schemas(query_schema, infer_json_schema(q_obj))

            # Request body (or GraphQL variables)
            body_obj = _parse_body(call.request_body)
            if gql_op and isinstance(body_obj, dict):
                gql_query = body_obj.get("query")
                variables = body_obj.get("variables")
                if isinstance(variables, dict) and variables:
                    body_schema = merge_schemas(body_schema, infer_json_schema(variables))
            elif body_obj is not None and body_obj != "":
                body_schema = merge_schemas(body_schema, infer_json_schema(body_obj))

            # Response summary
            resp_obj = _parse_body(call.response_body)
            if resp_obj is not None and resp_obj != "":
                response_summary = merge_schemas(response_summary, infer_json_schema(resp_obj))

            # Safe static headers
            for hk, hv in call.request_headers.items():
                if hk.lower() in PRESERVED_STATIC_HEADERS:
                    static_headers[hk] = hv

        # Build unified MCP tool input_schema
        input_props: dict[str, Any] = {}
        input_required: list[str] = []

        for p in path_params:
            input_props[p] = {
                "type": "string",
                "description": f"Path parameter `{p}` in `{path_template}`.",
            }
            input_required.append(p)

        if query_schema.get("type") == "object":
            for qk, qv in query_schema.get("properties", {}).items():
                prop = dict(qv)
                prop.setdefault("description", f"Query parameter `{qk}`.")
                input_props[qk] = prop
            for req in query_schema.get("required", []):
                if req not in input_required:
                    input_required.append(req)

        if body_schema.get("type") == "object":
            for bk, bv in body_schema.get("properties", {}).items():
                prop = dict(bv)
                prop.setdefault("description", f"Request payload field `{bk}`.")
                input_props[bk] = prop
            for req in body_schema.get("required", []):
                if req not in input_required:
                    input_required.append(req)
        elif body_schema:
            input_props["payload"] = body_schema
            input_required.append("payload")

        input_schema: dict[str, Any] = {
            "type": "object",
            "properties": input_props,
        }
        if input_required:
            input_schema["required"] = input_required

        raw_name = _derive_tool_name(method, path_template, gql_op, trigger_labels)
        used_names[raw_name] += 1
        tool_name = (
            raw_name if used_names[raw_name] == 1 else f"{raw_name}_{used_names[raw_name]}"
        )

        trigger_note = (
            f" Triggered via UI element(s): {', '.join(repr(t) for t in trigger_labels)}."
            if trigger_labels
            else ""
        )
        if gql_op:
            desc = f"Execute GraphQL operation `{gql_op}` against `{path_template}`.{trigger_note}"
        else:
            desc = f"{method} `{path_template}` on {trace.app_name}.{trigger_note}"

        tools.append(
            McpToolSpec(
                name=tool_name,
                description=desc,
                method=method,
                base_url=base_url,
                path_template=path_template,
                path_params=path_params,
                query_schema=query_schema,
                body_schema=body_schema,
                input_schema=input_schema,
                response_summary=response_summary,
                static_headers=static_headers,
                graphql_operation=gql_op,
                graphql_query=gql_query,
                trigger_labels=trigger_labels,
                sample_count=len(items),
                is_mutating=method in {"POST", "PUT", "PATCH", "DELETE"} and not (
                    gql_op and gql_query and gql_query.strip().startswith("query")
                ),
            )
        )

    # Also capture pure-desktop Accessibility actions (interactions with no network call)
    desktop_actions: list[dict[str, Any]] = []
    seen_ax: set[tuple[str, str]] = set()
    for ev in trace.interactions:
        if ev.source != "cdp":
            key = (ev.target.role, ev.target.name)
            if key not in seen_ax and ev.target.name:
                seen_ax.add(key)
                desktop_actions.append(
                    {
                        "tool_name": slugify(f"ui_{ev.event_type}_{ev.target.name}"),
                        "source": ev.source,
                        "app_name": ev.target.app_name or trace.app_name,
                        "window_title": ev.target.window_title or "",
                        "role": ev.target.role,
                        "name": ev.target.name,
                        "event_type": ev.event_type,
                    }
                )

    tools.sort(key=lambda t: t.name)
    return CompiledServerSpec(
        server_name=server_name,
        app_name=trace.app_name,
        base_url=default_base,
        platform=trace.platform,
        auth_requirements=auth_reqs,
        tools=tools,
        desktop_actions=desktop_actions,
        warnings=warnings,
    )
