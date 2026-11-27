"""Tests for TypeScript and Python MCP server code generators (unittest + pytest compatible)."""

import ast
import json
import tempfile
import unittest
from pathlib import Path

from dom_to_mcp.demo_trace import build_demo_trace
from dom_to_mcp.generators import generate_python_server, generate_typescript_server
from dom_to_mcp.synthesizer import synthesize_trace


class TestGenerators(unittest.TestCase):
    def test_generate_typescript_server_emits_valid_project(self) -> None:
        spec = synthesize_trace(build_demo_trace())
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            created = generate_typescript_server(spec, tmp_path)
            self.assertEqual(len(created), 6)

            pkg = json.loads((tmp_path / "package.json").read_text(encoding="utf-8"))
            self.assertIn("@modelcontextprotocol/sdk", pkg["dependencies"])
            self.assertIn("zod", pkg["dependencies"])

            index_ts = (tmp_path / "src" / "index.ts").read_text(encoding="utf-8")
            self.assertIn("new McpServer", index_ts)
            self.assertIn('"refund_invoice"', index_ts)
            self.assertIn('process.env["ACME_BILLING_AUTH_TOKEN"]', index_ts)
            self.assertNotIn("eyJhbGciOiJIUzI1Ni", index_ts)

            env_ex = (tmp_path / ".env.example").read_text(encoding="utf-8")
            self.assertIn("ACME_BILLING_AUTH_TOKEN=", env_ex)
            self.assertIn("ACME_BILLING_CSRF_TOKEN=", env_ex)

    def test_generate_python_server_parses_cleanly_with_ast(self) -> None:
        spec = synthesize_trace(build_demo_trace())
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            created = generate_python_server(spec, tmp_path)
            self.assertEqual(len(created), 5)

            server_py = (tmp_path / "server.py").read_text(encoding="utf-8")
            tree = ast.parse(server_py)
            fn_names = {
                node.name
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            self.assertTrue(
                {"search_customers", "refund_invoice", "create_support_ticket", "gql_getaccountusage"}
                <= fn_names
            )
            self.assertNotIn("eyJhbGciOiJIUzI1Ni", server_py)
            self.assertNotIn("csrf_918273645", server_py)


if __name__ == "__main__":
    unittest.main()
