"""Core typed data models for dom-to-mcp capture, synthesis, and code generation."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class AccessibilityNode:
    """Normalized UI element from Chrome Accessibility Tree or OS Accessibility API."""

    role: str
    name: str = ""
    value: str | None = None
    selector: str | None = None
    app_name: str | None = None
    window_title: str | None = None
    bounds: dict[str, float] | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class InteractionEvent:
    """User interaction captured from CDP DOM/Runtime hooks or OS Accessibility API."""

    timestamp_ms: int
    event_type: str  # "click" | "submit" | "input" | "shortcut" | "ax_action"
    source: str  # "cdp" | "macos_ax" | "windows_uia" | "linux_atspi"
    target: AccessibilityNode
    page_url: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class NetworkCall:
    """Captured HTTP/XHR/Fetch/GraphQL request and response pair."""

    timestamp_ms: int
    method: str
    url: str
    request_headers: dict[str, str] = field(default_factory=dict)
    request_body: Any = None
    status_code: int = 200
    response_headers: dict[str, str] = field(default_factory=dict)
    response_body: Any = None
    resource_type: str = "fetch"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CaptureTrace:
    """Complete recorded session containing UI interactions and network traffic."""

    app_name: str
    target_url: str
    platform: str = "web"  # "web" | "desktop" | "hybrid"
    captured_at: str = ""
    interactions: list[InteractionEvent] = field(default_factory=list)
    network_calls: list[NetworkCall] = field(default_factory=list)
    accessibility_snapshot: list[AccessibilityNode] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CaptureTrace":
        interactions = [
            InteractionEvent(
                timestamp_ms=int(item["timestamp_ms"]),
                event_type=item.get("event_type", "click"),
                source=item.get("source", "cdp"),
                target=AccessibilityNode(**item["target"]),
                page_url=item.get("page_url"),
                metadata=item.get("metadata", {}),
            )
            for item in data.get("interactions", [])
        ]
        network_calls = [
            NetworkCall(
                timestamp_ms=int(item["timestamp_ms"]),
                method=item.get("method", "GET").upper(),
                url=item["url"],
                request_headers=item.get("request_headers", {}),
                request_body=item.get("request_body"),
                status_code=int(item.get("status_code", 200)),
                response_headers=item.get("response_headers", {}),
                response_body=item.get("response_body"),
                resource_type=item.get("resource_type", "fetch"),
            )
            for item in data.get("network_calls", [])
        ]
        snapshot = [
            AccessibilityNode(**node)
            for node in data.get("accessibility_snapshot", [])
        ]
        return cls(
            app_name=data.get("app_name", "captured-app"),
            target_url=data.get("target_url", ""),
            platform=data.get("platform", "web"),
            captured_at=data.get("captured_at", ""),
            interactions=interactions,
            network_calls=network_calls,
            accessibility_snapshot=snapshot,
        )


@dataclass
class AuthRequirement:
    """Inferred authentication header or cookie requirement (values always redacted)."""

    kind: str  # "bearer" | "api_key" | "cookie" | "csrf" | "basic" | "custom_header"
    header_name: str
    env_var: str
    prefix: str = ""
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class McpToolSpec:
    """Synthesized, typed MCP tool specification compiled from captured traces."""

    name: str
    description: str
    method: str
    base_url: str
    path_template: str
    path_params: list[str] = field(default_factory=list)
    query_schema: dict[str, Any] = field(default_factory=dict)
    body_schema: dict[str, Any] = field(default_factory=dict)
    input_schema: dict[str, Any] = field(default_factory=dict)
    response_summary: dict[str, Any] = field(default_factory=dict)
    static_headers: dict[str, str] = field(default_factory=dict)
    graphql_operation: str | None = None
    graphql_query: str | None = None
    trigger_labels: list[str] = field(default_factory=list)
    sample_count: int = 1
    is_mutating: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CompiledServerSpec:
    """Intermediate representation (IR) consumed by TypeScript and Python MCP generators."""

    server_name: str
    app_name: str
    base_url: str
    platform: str
    auth_requirements: list[AuthRequirement] = field(default_factory=list)
    tools: list[McpToolSpec] = field(default_factory=list)
    desktop_actions: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
