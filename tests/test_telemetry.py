"""Tests for LangFuse/OpenTelemetry-compatible cost, latency, and retry telemetry."""

from __future__ import annotations

from src.agents.orchestrator import MultiAgentCRMOrchestrator
from src.agents.schemas import TicketInput
from src.crm_db.database import DatabaseManager
from src.mcp_server.fault_injector import FaultInjector
from src.mcp_server.server import CRMToolServer, MCPClient
from src.telemetry.tracer import TelemetryStore, estimate_tokens


def test_telemetry_records_spans_costs_and_percentiles(seeded_db: DatabaseManager) -> None:
    store = TelemetryStore()
    injector = FaultInjector(timeout_rate=0.35, seed=3)
    server = CRMToolServer(db_manager=seeded_db, fault_injector=injector)
    orch = MultiAgentCRMOrchestrator(
        mcp_client=MCPClient(server),
        telemetry_store=store,
        max_retries=6,
        retry_backoff_base_ms=0.0,
    )

    orch.resolve_ticket(
        TicketInput(
            ticket_id="TKT-TEL-001",
            customer_id="CUST-1001",
            order_ids=["ORD-5001"],
            subject="Refund ORD-5001",
            message="Please refund ORD-5001.",
        )
    )
    orch.resolve_ticket(
        TicketInput(
            ticket_id="TKT-TEL-002",
            customer_id="CUST-1004",
            order_ids=["ORD-5007"],
            subject="Billing overcharge",
            message="I was overcharged $35 on ORD-5007. Please apply credit.",
        )
    )

    traces = store.list_traces(limit=10)
    assert len(traces) == 2
    assert all(t.total_tokens > 0 for t in traces)
    assert all(t.total_cost_usd > 0 for t in traces)
    assert all(t.mcp_calls >= 3 for t in traces)

    summary = store.cost_summary()
    assert summary["total_traces"] == 2
    assert summary["mean_cost_per_ticket_usd"] > 0
    assert summary["p95_latency_ms"] >= summary["p50_latency_ms"]
    assert estimate_tokens("hello world test") >= 3
