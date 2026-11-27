"""End-to-end CLI tests for dom-to-mcp (unittest + pytest compatible)."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from dom_to_mcp.cli import main


class TestCliE2E(unittest.TestCase):
    def test_cli_demo_and_inspect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "demo_out"
            rc = main(["demo", "-o", str(out_dir), "--lang", "both"])
            self.assertEqual(rc, 0)
            self.assertTrue((out_dir / "typescript" / "src" / "index.ts").exists())
            self.assertTrue((out_dir / "python" / "server.py").exists())
            self.assertTrue((out_dir / "demo_trace.json").exists())

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc2 = main(["inspect", str(out_dir / "demo_trace.json"), "--json"])
            self.assertEqual(rc2, 0)
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["server_name"], "acme_billing-mcp")
            self.assertEqual(len(parsed["tools"]), 4)

    def test_cli_compile_har_file(self) -> None:
        har_payload = {
            "log": {
                "version": "1.2",
                "entries": [
                    {
                        "startedDateTime": "2026-11-27T17:00:00Z",
                        "request": {
                            "method": "GET",
                            "url": "https://erp.internal.example/api/orders/9912",
                            "headers": [{"name": "X-API-Key", "value": "secret_123"}],
                        },
                        "response": {
                            "status": 200,
                            "headers": [],
                            "content": {
                                "mimeType": "application/json",
                                "text": '{"id": 9912, "status": "shipped"}',
                            },
                        },
                    }
                ],
            }
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            har_file = tmp_path / "erp.har"
            har_file.write_text(json.dumps(har_payload), encoding="utf-8")
            out_dir = tmp_path / "erp_mcp"

            rc = main(["compile", str(har_file), "-o", str(out_dir), "--lang", "ts"])
            self.assertEqual(rc, 0)
            spec = json.loads((out_dir / "mcp-spec.json").read_text(encoding="utf-8"))
            self.assertEqual(len(spec["tools"]), 1)
            self.assertEqual(spec["tools"][0]["path_template"], "/api/orders/{order_id}")
            self.assertNotIn("secret_123", (out_dir / "src" / "index.ts").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
