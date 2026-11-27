"""Chrome DevTools Protocol (CDP) listener and HAR trace importer.

Uses pure Python stdlib (no external websocket packages required) to attach to a
running Chromium/Chrome/Electron instance launched with `--remote-debugging-port=9222`,
listen to `Network.*`, `Accessibility.*`, and injected click/submit hooks via
`Runtime.addBinding`, and emit a structured `CaptureTrace`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import socket
import struct
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .models import AccessibilityNode, CaptureTrace, InteractionEvent, NetworkCall

CLICK_HOOK_JS = r"""
(() => {
  if (window.__domToMcpHooked) return;
  window.__domToMcpHooked = true;
  const describe = (el) => {
    if (!el) return null;
    const role = el.getAttribute?.('role') || el.tagName?.toLowerCase() || 'element';
    const name = (
      el.getAttribute?.('aria-label') ||
      el.innerText?.trim()?.slice(0, 80) ||
      el.getAttribute?.('placeholder') ||
      el.getAttribute?.('name') ||
      el.id ||
      ''
    );
    const rect = el.getBoundingClientRect ? el.getBoundingClientRect() : null;
    return {
      role,
      name,
      value: typeof el.value === 'string' ? el.value.slice(0, 120) : null,
      selector: el.id ? '#' + el.id : el.tagName?.toLowerCase() || '',
      bounds: rect ? { x: rect.x, y: rect.y, width: rect.width, height: rect.height } : null
    };
  };
  const emit = (type, target) => {
    try {
      const info = describe(target?.closest?.('button,a,input,select,textarea,[role]') || target);
      if (!info) return;
      window.__domToMcpEmit(JSON.stringify({
        timestamp_ms: Date.now(),
        event_type: type,
        page_url: location.href,
        target: info
      }));
    } catch (_) {}
  };
  document.addEventListener('click', (e) => emit('click', e.target), true);
  document.addEventListener('submit', (e) => emit('submit', e.target), true);
})();
"""


class MinimalWebSocketClient:
    """Minimal RFC 6455 WebSocket client over stdlib TCP sockets for local CDP."""

    def __init__(self, ws_url: str, timeout: float = 5.0) -> None:
        parsed = urlparse(ws_url)
        if parsed.scheme != "ws":
            raise ValueError(f"Only local ws:// CDP URLs are supported, got: {ws_url}")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += f"?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(handshake.encode("ascii"))

        response = b""
        while b"\r\n\r\n" not in response:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("CDP WebSocket closed during handshake.")
            response += chunk

        header_block, self._buffer = response.split(b"\r\n\r\n", 1)
        if b"101 " not in header_block.split(b"\r\n", 1)[0]:
            raise ConnectionError(f"WebSocket upgrade rejected: {header_block.decode(errors='ignore')}")

        expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode("ascii")
        if expected.encode("ascii") not in header_block:
            raise ConnectionError("Invalid Sec-WebSocket-Accept from CDP endpoint.")

    def send_text(self, payload: str) -> None:
        data = payload.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(data)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self._sock.sendall(bytes(header) + masked)

    def _read_exact(self, n: int) -> bytes:
        while len(self._buffer) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError("CDP WebSocket disconnected.")
            self._buffer += chunk
        out = self._buffer[:n]
        self._buffer = self._buffer[n:]
        return out

    def recv_text(self, timeout: float = 0.25) -> str | None:
        if not self._buffer:
            readable, _, _ = select.select([self._sock], [], [], timeout)
            if not readable:
                return None
        first2 = self._read_exact(2)
        opcode = first2[0] & 0x0F
        masked = bool(first2[1] & 0x80)
        length = first2[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._read_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read_exact(8))[0]
        mask_key = self._read_exact(4) if masked else b""
        payload = self._read_exact(length)
        if masked:
            payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        if opcode == 0x8:
            raise ConnectionError("CDP WebSocket closed by remote.")
        if opcode == 0x9:
            # Respond to Ping with Pong
            self._sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
            return None
        if opcode == 0x1:
            return payload.decode("utf-8", errors="replace")
        return None

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


def list_cdp_targets(cdp_url: str = "http://127.0.0.1:9222") -> list[dict[str, Any]]:
    """Query Chrome/Electron `/json` debugging endpoint and return attachable page targets."""
    endpoint = cdp_url.rstrip("/") + "/json"
    with urllib.request.urlopen(endpoint, timeout=5) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [t for t in data if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]


def record_cdp_session(
    cdp_url: str = "http://127.0.0.1:9222",
    target_match: str | None = None,
    duration_seconds: float = 30.0,
    app_name: str | None = None,
) -> CaptureTrace:
    """Attach to a running Chrome/Electron tab via CDP and record clicks, AX tree, and network calls."""
    targets = list_cdp_targets(cdp_url)
    if not targets:
        raise RuntimeError(
            f"No debuggable page targets found at {cdp_url}. "
            "Launch Chrome with --remote-debugging-port=9222 first."
        )

    chosen = targets[0]
    if target_match:
        needle = target_match.lower()
        for t in targets:
            if needle in t.get("url", "").lower() or needle in t.get("title", "").lower():
                chosen = t
                break

    ws = MinimalWebSocketClient(chosen["webSocketDebuggerUrl"])
    msg_id = 0

    def send_cmd(method: str, params: dict[str, Any] | None = None) -> int:
        nonlocal msg_id
        msg_id += 1
        ws.send_text(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        return msg_id

    interactions: list[InteractionEvent] = []
    pending_requests: dict[str, NetworkCall] = {}
    completed_calls: list[NetworkCall] = []
    body_requests: dict[int, str] = {}
    ax_snapshot: list[AccessibilityNode] = []

    try:
        send_cmd("Network.enable")
        send_cmd("Runtime.enable")
        send_cmd("Page.enable")
        send_cmd("Accessibility.enable")
        send_cmd("Runtime.addBinding", {"name": "__domToMcpEmit"})
        send_cmd("Runtime.evaluate", {"expression": CLICK_HOOK_JS})
        send_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": CLICK_HOOK_JS})
        ax_cmd_id = send_cmd("Accessibility.getFullAXTree", {"depth": 4})

        deadline = time.monotonic() + duration_seconds
        while time.monotonic() < deadline:
            raw = ws.recv_text(timeout=0.25)
            if not raw:
                continue
            msg = json.loads(raw)

            if msg.get("id") == ax_cmd_id and "result" in msg:
                for node in msg["result"].get("nodes", [])[:150]:
                    role = (node.get("role") or {}).get("value", "")
                    name = (node.get("name") or {}).get("value", "")
                    if role and name and role not in {"none", "generic", "StaticText"}:
                        ax_snapshot.append(AccessibilityNode(role=role, name=name))
                continue

            if msg.get("id") in body_requests:
                req_id = body_requests.pop(msg["id"])
                call = pending_requests.get(req_id)
                if call and "result" in msg:
                    body_text = msg["result"].get("body", "")
                    if msg["result"].get("base64Encoded"):
                        body_text = base64.b64decode(body_text).decode("utf-8", errors="replace")
                    call.response_body = body_text
                continue

            method = msg.get("method")
            params = msg.get("params", {})

            if method == "Runtime.bindingCalled" and params.get("name") == "__domToMcpEmit":
                payload = json.loads(params.get("payload", "{}"))
                t_info = payload.get("target", {})
                interactions.append(
                    InteractionEvent(
                        timestamp_ms=int(payload.get("timestamp_ms", time.time() * 1000)),
                        event_type=payload.get("event_type", "click"),
                        source="cdp",
                        target=AccessibilityNode(
                            role=t_info.get("role", "element"),
                            name=t_info.get("name", ""),
                            value=t_info.get("value"),
                            selector=t_info.get("selector"),
                            bounds=t_info.get("bounds"),
                        ),
                        page_url=payload.get("page_url"),
                    )
                )
            elif method == "Network.requestWillBeSent":
                req = params.get("request", {})
                req_id = params["requestId"]
                pending_requests[req_id] = NetworkCall(
                    timestamp_ms=int(time.time() * 1000),
                    method=req.get("method", "GET").upper(),
                    url=req.get("url", ""),
                    request_headers=req.get("headers", {}),
                    request_body=req.get("postData"),
                    resource_type=(params.get("type") or "fetch").lower(),
                )
            elif method == "Network.responseReceived":
                req_id = params["requestId"]
                call = pending_requests.get(req_id)
                if call:
                    resp = params.get("response", {})
                    call.status_code = int(resp.get("status", 200))
                    call.response_headers = resp.get("headers", {})
            elif method == "Network.loadingFinished":
                req_id = params["requestId"]
                call = pending_requests.get(req_id)
                if call:
                    cmd_id = send_cmd("Network.getResponseBody", {"requestId": req_id})
                    body_requests[cmd_id] = req_id
                    completed_calls.append(call)
    finally:
        ws.close()

    target_url = chosen.get("url", "")
    inferred_name = app_name or urlparse(target_url).hostname or "web-app"
    return CaptureTrace(
        app_name=inferred_name,
        target_url=target_url,
        platform="web",
        captured_at=datetime.now(timezone.utc).isoformat(),
        interactions=interactions,
        network_calls=completed_calls,
        accessibility_snapshot=ax_snapshot,
    )


def load_har_file(har_path: str | Path, app_name: str | None = None) -> CaptureTrace:
    """Import a browser DevTools `.har` file into a `CaptureTrace`."""
    data = json.loads(Path(har_path).read_text(encoding="utf-8"))
    entries = data.get("log", {}).get("entries", [])
    calls: list[NetworkCall] = []
    first_url = ""

    for idx, entry in enumerate(entries):
        req = entry.get("request", {})
        resp = entry.get("response", {})
        url = req.get("url", "")
        if not first_url and url:
            first_url = url

        started = entry.get("startedDateTime", "")
        try:
            ts_ms = int(datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            ts_ms = idx * 1000

        req_headers = {h["name"]: h["value"] for h in req.get("headers", []) if "name" in h}
        resp_headers = {h["name"]: h["value"] for h in resp.get("headers", []) if "name" in h}
        post_data = req.get("postData", {}).get("text")
        resp_text = resp.get("content", {}).get("text")
        mime = (resp.get("content", {}).get("mimeType") or "").lower()
        res_type = "fetch" if "json" in mime or "graphql" in url.lower() else (entry.get("_resourceType") or "fetch")

        calls.append(
            NetworkCall(
                timestamp_ms=ts_ms,
                method=req.get("method", "GET").upper(),
                url=url,
                request_headers=req_headers,
                request_body=post_data,
                status_code=int(resp.get("status", 200)),
                response_headers=resp_headers,
                response_body=resp_text,
                resource_type=res_type,
            )
        )

    inferred_name = app_name or (urlparse(first_url).hostname if first_url else None) or Path(har_path).stem
    return CaptureTrace(
        app_name=inferred_name,
        target_url=first_url,
        platform="web",
        captured_at=datetime.now(timezone.utc).isoformat(),
        interactions=[],
        network_calls=calls,
    )
