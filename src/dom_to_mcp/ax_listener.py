"""Cross-platform OS Accessibility API listener.

Inspects native desktop application UI trees without brittle pixel screenshots:
- macOS: JavaScript for Automation (JXA) via `osascript` + System Events Accessibility API
- Windows: PowerShell `System.Windows.Automation` (UI Automation / UIA)
- Linux: AT-SPI2 (`pyatspi`) when available
"""

from __future__ import annotations

import json
import platform
import subprocess
import time
from datetime import datetime, timezone
from typing import Any

from .models import AccessibilityNode, CaptureTrace, InteractionEvent

MACOS_JXA_SNAPSHOT = r"""
function run(argv) {
  const targetApp = argv[0] || "";
  const se = Application("System Events");
  const procs = targetApp
    ? se.applicationProcesses.whose({ name: targetApp })()
    : se.applicationProcesses.whose({ frontmost: true })();
  if (!procs.length) return JSON.stringify({ error: "No matching process", nodes: [] });
  const proc = procs[0];
  const appName = proc.name();
  const nodes = [];
  const wins = proc.windows();
  for (let w = 0; w < Math.min(wins.length, 3); w++) {
    const win = wins[w];
    let winTitle = "";
    try { winTitle = win.name(); } catch (_) {}
    let elems = [];
    try { elems = win.entireContents(); } catch (_) {}
    for (let i = 0; i < Math.min(elems.length, 200); i++) {
      try {
        const el = elems[i];
        const role = el.role();
        const name = el.title() || el.description() || el.name() || "";
        if (name) {
          nodes.push({ role: String(role), name: String(name), app_name: appName, window_title: winTitle });
        }
      } catch (_) {}
    }
  }
  return JSON.stringify({ app_name: appName, nodes });
}
"""

WINDOWS_UIA_PS = r"""
Add-Type -AssemblyName UIAutomationClient
$root = [System.Windows.Automation.AutomationElement]::FocusedElement
if (-not $root) { Write-Output '{"error":"No focused element","nodes":[]}'; exit 0 }
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$win = $root
while ($win -and $win.Current.ControlType.ProgrammaticName -ne 'ControlType.Window') {
  $parent = $walker.GetParent($win)
  if (-not $parent -or $parent -eq [System.Windows.Automation.AutomationElement]::RootElement) { break }
  $win = $parent
}
$cond = [System.Windows.Automation.Condition]::TrueCondition
$all = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$nodes = @()
for ($i = 0; $i -lt [Math]::Min($all.Count, 200); $i++) {
  $el = $all.Item($i)
  if ($el.Current.Name) {
    $nodes += @{
      role = $el.Current.ControlType.ProgrammaticName
      name = $el.Current.Name
      window_title = $win.Current.Name
    }
  }
}
@{ app_name = $win.Current.Name; nodes = $nodes } | ConvertTo-Json -Depth 4 -Compress
"""


def detect_os_accessibility_backend() -> str:
    """Return the active OS Accessibility backend identifier."""
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        return "macos_ax"
    if sys_name == "windows":
        return "windows_uia"
    return "linux_atspi"


def snapshot_desktop_accessibility(
    app_name: str | None = None,
    timeout: float = 10.0,
) -> tuple[str, list[AccessibilityNode]]:
    """Capture a live Accessibility tree snapshot from the active desktop application."""
    backend = detect_os_accessibility_backend()

    if backend == "macos_ax":
        cmd = ["osascript", "-l", "JavaScript", "-e", MACOS_JXA_SNAPSHOT]
        if app_name:
            cmd.append(app_name)
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(
                f"macOS Accessibility query failed (check System Settings > Privacy > Accessibility): {proc.stderr.strip()}"
            )
        payload = json.loads(proc.stdout.strip() or "{}")
        nodes = [AccessibilityNode(**n) for n in payload.get("nodes", [])]
        return payload.get("app_name") or app_name or "macos-app", nodes

    if backend == "windows_uia":
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", WINDOWS_UIA_PS],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Windows UIA query failed: {proc.stderr.strip()}")
        payload = json.loads(proc.stdout.strip() or "{}")
        nodes = [AccessibilityNode(**n) for n in payload.get("nodes", [])]
        return payload.get("app_name") or app_name or "windows-app", nodes

    # Linux AT-SPI2 best-effort inspection
    try:
        import pyatspi  # type: ignore

        desktop = pyatspi.Registry.getDesktop(0)
        nodes: list[AccessibilityNode] = []
        resolved_app = app_name or "linux-desktop-app"
        for app in desktop:
            if app_name and app_name.lower() not in (app.name or "").lower():
                continue
            resolved_app = app.name or resolved_app
            for i in range(min(app.childCount, 3)):
                win = app.getChildAtIndex(i)
                _walk_atspi(win, resolved_app, win.name or "", nodes, limit=200)
            if nodes:
                break
        return resolved_app, nodes
    except ImportError as exc:
        raise RuntimeError(
            "Linux AT-SPI2 requires python3-pyatspi (`sudo apt install python3-pyatspi`)."
        ) from exc


def _walk_atspi(
    node: Any,
    app_name: str,
    window_title: str,
    out: list[AccessibilityNode],
    limit: int = 200,
) -> None:
    if len(out) >= limit or node is None:
        return
    name = getattr(node, "name", "") or ""
    role = node.getRoleName() if hasattr(node, "getRoleName") else "unknown"
    if name:
        out.append(
            AccessibilityNode(
                role=str(role),
                name=str(name),
                app_name=app_name,
                window_title=window_title,
            )
        )
    count = getattr(node, "childCount", 0)
    for idx in range(min(count, 40)):
        if len(out) >= limit:
            break
        _walk_atspi(node.getChildAtIndex(idx), app_name, window_title, out, limit)


def capture_desktop_trace(app_name: str | None = None) -> CaptureTrace:
    """Capture a desktop Accessibility tree snapshot and convert interactive controls into a trace."""
    backend = detect_os_accessibility_backend()
    resolved_app, nodes = snapshot_desktop_accessibility(app_name=app_name)
    now_ms = int(time.time() * 1000)
    interactive_roles = {
        "AXButton", "AXMenuItem", "AXTextField", "AXCheckBox", "AXPopUpButton",
        "ControlType.Button", "ControlType.MenuItem", "ControlType.Edit",
        "push button", "menu item", "text", "button",
    }
    interactions = [
        InteractionEvent(
            timestamp_ms=now_ms + i,
            event_type="ax_action",
            source=backend,
            target=node,
        )
        for i, node in enumerate(nodes)
        if node.role in interactive_roles or "button" in node.role.lower()
    ]
    return CaptureTrace(
        app_name=resolved_app,
        target_url=f"desktop://{resolved_app}",
        platform="desktop",
        captured_at=datetime.now(timezone.utc).isoformat(),
        interactions=interactions,
        network_calls=[],
        accessibility_snapshot=nodes,
    )
