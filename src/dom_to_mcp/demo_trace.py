"""Built-in realistic sample trace for `dom-to-mcp demo` and automated testing.

Simulates a closed legacy SaaS billing & support dashboard (REST + GraphQL + Bearer/CSRF auth)
with real click events correlated to network calls, plus static asset noise to verify filtering.
"""

from __future__ import annotations

from .models import AccessibilityNode, CaptureTrace, InteractionEvent, NetworkCall


def build_demo_trace() -> CaptureTrace:
    """Return a realistic multi-endpoint capture trace for instant zero-setup demos."""
    t0 = 1_764_260_000_000
    return CaptureTrace(
        app_name="acme-billing",
        target_url="https://app.acmebilling.example/dashboard",
        platform="web",
        captured_at="2026-11-27T17:30:00Z",
        interactions=[
            InteractionEvent(
                timestamp_ms=t0 + 100,
                event_type="click",
                source="cdp",
                target=AccessibilityNode(role="button", name="Search Customers", selector="#btn-search"),
                page_url="https://app.acmebilling.example/customers",
            ),
            InteractionEvent(
                timestamp_ms=t0 + 2100,
                event_type="click",
                source="cdp",
                target=AccessibilityNode(role="button", name="Refund Invoice", selector="#btn-refund"),
                page_url="https://app.acmebilling.example/invoices/inv_8921",
            ),
            InteractionEvent(
                timestamp_ms=t0 + 5200,
                event_type="click",
                source="cdp",
                target=AccessibilityNode(role="button", name="Refund Invoice", selector="#btn-refund"),
                page_url="https://app.acmebilling.example/invoices/inv_9044",
            ),
            InteractionEvent(
                timestamp_ms=t0 + 8100,
                event_type="submit",
                source="cdp",
                target=AccessibilityNode(role="button", name="Create Support Ticket", selector="#ticket-form"),
                page_url="https://app.acmebilling.example/tickets/new",
            ),
            InteractionEvent(
                timestamp_ms=t0 + 12000,
                event_type="click",
                source="cdp",
                target=AccessibilityNode(role="button", name="Load Account Usage", selector="#btn-usage"),
                page_url="https://app.acmebilling.example/usage",
            ),
        ],
        network_calls=[
            # Static asset noise (should be filtered out)
            NetworkCall(
                timestamp_ms=t0 + 50,
                method="GET",
                url="https://app.acmebilling.example/static/bundle.8f2a.js",
                status_code=200,
                resource_type="script",
            ),
            NetworkCall(
                timestamp_ms=t0 + 80,
                method="POST",
                url="https://api.segment.io/v1/t",
                status_code=200,
                resource_type="fetch",
            ),
            # 1. GET with query params
            NetworkCall(
                timestamp_ms=t0 + 340,
                method="GET",
                url="https://app.acmebilling.example/api/v1/customers?q=acme&active=true&limit=25",
                request_headers={
                    "Authorization": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.redacted.sig",
                    "Accept": "application/json",
                },
                status_code=200,
                response_body={"items": [{"id": "cus_101", "email": "ops@acme.example"}], "total": 1},
            ),
            # 2a. POST with dynamic path param + JSON body + CSRF
            NetworkCall(
                timestamp_ms=t0 + 2450,
                method="POST",
                url="https://app.acmebilling.example/api/v1/invoices/inv_8921/refund",
                request_headers={
                    "Authorization": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.redacted.sig",
                    "X-CSRF-Token": "csrf_918273645",
                    "Content-Type": "application/json",
                },
                request_body={
                    "amount_cents": 4900,
                    "reason": "duplicate_charge",
                    "notify_customer": True,
                },
                status_code=200,
                response_body={"refund_id": "re_551", "status": "succeeded"},
            ),
            # 2b. Second observation of same endpoint (optional field omitted -> schema merge)
            NetworkCall(
                timestamp_ms=t0 + 5510,
                method="POST",
                url="https://app.acmebilling.example/api/v1/invoices/inv_9044/refund",
                request_headers={
                    "Authorization": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.redacted.sig",
                    "X-CSRF-Token": "csrf_918273645",
                    "Content-Type": "application/json",
                },
                request_body={
                    "amount_cents": 1200,
                    "reason": "requested_by_customer",
                },
                status_code=200,
                response_body={"refund_id": "re_552", "status": "succeeded"},
            ),
            # 3. POST nested payload
            NetworkCall(
                timestamp_ms=t0 + 8420,
                method="POST",
                url="https://app.acmebilling.example/api/v1/tickets",
                request_headers={
                    "Authorization": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.redacted.sig",
                    "X-CSRF-Token": "csrf_918273645",
                    "Content-Type": "application/json",
                },
                request_body={
                    "subject": "Invoice discrepancy",
                    "customer_email": "billing@client.example",
                    "priority": "high",
                    "tags": ["billing", "urgent"],
                },
                status_code=201,
                response_body={"ticket_id": "tkt_401", "status": "open"},
            ),
            # 4. GraphQL query
            NetworkCall(
                timestamp_ms=t0 + 12300,
                method="POST",
                url="https://app.acmebilling.example/graphql",
                request_headers={
                    "Authorization": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.redacted.sig",
                    "Content-Type": "application/json",
                    "Apollo-Require-Preflight": "true",
                },
                request_body={
                    "operationName": "GetAccountUsage",
                    "query": "query GetAccountUsage($accountId: ID!, $month: String!) { usage(accountId: $accountId, month: $month) { seats apiCalls } }",
                    "variables": {"accountId": "acct_77", "month": "2026-11"},
                },
                status_code=200,
                response_body={"data": {"usage": {"seats": 18, "apiCalls": 42190}}},
            ),
        ],
    )
