"""Tests for FastAPI REST endpoints and HTTP JSON-RPC 2.0 MCP transport."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_and_customers_endpoints(api_client: TestClient) -> None:
    health = api_client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["database_healthy"] is True
    assert body["mcp_tools_registered"] == 9

    custs = api_client.get("/api/v1/customers")
    assert custs.status_code == 200
    assert custs.json()["count"] == 14


def test_resolve_ticket_get_ticket_traces_and_metrics(api_client: TestClient) -> None:
    resp = api_client.post(
        "/api/v1/tickets/resolve",
        json={
            "ticket_id": "TKT-API-101",
            "customer_id": "CUST-1001",
            "order_ids": ["ORD-5001"],
            "subject": "Return dock",
            "message": "Please refund order ORD-5001.",
            "timeout_rate": 0.25,
        },
    )
    assert resp.status_code == 200
    res = resp.json()
    assert res["ticket_id"] == "TKT-API-101"
    assert res["decision"] == "auto_refund"
    assert res["refund_issued_usd"] == 129.0

    ticket_get = api_client.get("/api/v1/tickets/TKT-API-101")
    assert ticket_get.status_code == 200
    t_body = ticket_get.json()
    assert t_body["ticket"]["status"] == "resolved"
    assert len(t_body["refunds"]) == 1
    assert t_body["trace"] is not None

    metrics = api_client.get("/api/v1/metrics/cost-summary")
    assert metrics.status_code == 200
    assert metrics.json()["total_traces"] == 1

    traces = api_client.get("/api/v1/traces")
    assert traces.status_code == 200
    assert traces.json()["count"] == 1


def test_mcp_http_jsonrpc_and_latest_benchmark(api_client: TestClient) -> None:
    rpc = api_client.post(
        "/api/v1/mcp/rpc",
        json={"jsonrpc": "2.0", "id": "rpc-1", "method": "tools/list", "params": {}},
    )
    assert rpc.status_code == 200
    assert len(rpc.json()["result"]["tools"]) == 9

    bench = api_client.get("/api/v1/benchmarks/latest")
    assert bench.status_code == 200
    b_body = bench.json()
    assert b_body["scenario_count"] == 40
    assert b_body["ci_passed"] is True
