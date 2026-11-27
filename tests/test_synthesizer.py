"""Unit tests for the Traffic-to-Schema Synthesizer (unittest + pytest compatible)."""

import unittest

from dom_to_mcp.demo_trace import build_demo_trace
from dom_to_mcp.synthesizer import (
    infer_json_schema,
    merge_schemas,
    parameterize_path,
    synthesize_trace,
)


class TestSynthesizer(unittest.TestCase):
    def test_parameterize_path_handles_prefixed_uuid_and_int_ids(self) -> None:
        tpl, params = parameterize_path("/api/v1/invoices/inv_8921/refund")
        self.assertEqual(tpl, "/api/v1/invoices/{invoice_id}/refund")
        self.assertEqual(params, ["invoice_id"])

        tpl2, params2 = parameterize_path(
            "/api/v2/orgs/550e8400-e29b-41d4-a716-446655440000/members/42"
        )
        self.assertEqual(tpl2, "/api/v2/orgs/{org_id}/members/{member_id}")
        self.assertEqual(params2, ["org_id", "member_id"])

    def test_merge_schemas_marks_partial_fields_optional(self) -> None:
        s1 = infer_json_schema({"amount_cents": 4900, "reason": "dup", "notify": True})
        s2 = infer_json_schema({"amount_cents": 1200, "reason": "user"})
        merged = merge_schemas(s1, s2)
        self.assertEqual(merged["type"], "object")
        self.assertEqual(set(merged["properties"].keys()), {"amount_cents", "reason", "notify"})
        self.assertEqual(merged["required"], ["amount_cents", "reason"])

    def test_synthesize_demo_trace_filters_noise_and_redacts_auth(self) -> None:
        trace = build_demo_trace()
        spec = synthesize_trace(trace)

        self.assertEqual(spec.server_name, "acme_billing-mcp")
        self.assertEqual(len(spec.tools), 4)
        tool_map = {t.name: t for t in spec.tools}
        self.assertEqual(
            set(tool_map.keys()),
            {
                "search_customers",
                "refund_invoice",
                "create_support_ticket",
                "gql_getaccountusage",
            },
        )

        env_vars = {a.env_var for a in spec.auth_requirements}
        self.assertIn("ACME_BILLING_AUTH_TOKEN", env_vars)
        self.assertIn("ACME_BILLING_CSRF_TOKEN", env_vars)
        spec_str = str(spec.to_dict())
        self.assertNotIn("eyJhbGciOiJIUzI1Ni", spec_str)
        self.assertNotIn("csrf_918273645", spec_str)

        refund = tool_map["refund_invoice"]
        self.assertEqual(refund.sample_count, 2)
        self.assertEqual(refund.path_template, "/api/v1/invoices/{invoice_id}/refund")
        self.assertEqual(
            set(refund.input_schema["required"]),
            {"invoice_id", "amount_cents", "reason"},
        )
        self.assertIn("notify_customer", refund.input_schema["properties"])
        self.assertTrue(refund.is_mutating)

        gql = tool_map["gql_getaccountusage"]
        self.assertEqual(gql.graphql_operation, "GetAccountUsage")
        self.assertFalse(gql.is_mutating)


if __name__ == "__main__":
    unittest.main()
