"""Tests for the 3 strictly scoped agents (Triage -> Lookup -> Action/Escalation)."""

from __future__ import annotations

from sqlalchemy import select

from src.agents.orchestrator import MultiAgentCRMOrchestrator
from src.agents.schemas import TicketInput
from src.crm_db.database import DatabaseManager
from src.crm_db.models import Refund
from src.mcp_server.fault_injector import FaultInjector
from src.mcp_server.server import CRMToolServer, MCPClient
from src.telemetry.tracer import TelemetryStore


def test_scoped_handoffs_drop_raw_transcript_and_resolve_standard_refund(
    orchestrator: MultiAgentCRMOrchestrator,
) -> None:
    ticket = TicketInput(
        ticket_id="TKT-UNIT-001",
        customer_id="CUST-1001",
        order_ids=["ORD-5001"],
        subject="Return dock",
        message="Please refund order ORD-5001. Raw noise should not propagate downstream.",
    )
    res = orchestrator.resolve_ticket(ticket)

    assert res.decision == "auto_refund"
    assert res.refund_issued_usd == 129.0
    assert len(res.refund_ids) == 1
    assert res.triage_handoff is not None
    assert res.lookup_handoff is not None
    # Verify typed handoffs contain no raw unbounded message field
    assert "message" not in res.triage_handoff.model_dump()
    assert "message" not in res.lookup_handoff.model_dump()


def test_gold_damaged_bonus_window_and_enterprise_threshold(
    orchestrator: MultiAgentCRMOrchestrator,
) -> None:
    # Gold damaged at 70 days (passes 60 + 15 = 75d window)
    res_gold = orchestrator.resolve_ticket(
        TicketInput(
            ticket_id="TKT-UNIT-002",
            customer_id="CUST-2003",
            order_ids=["ORD-6007"],
            subject="Broken thermal printer",
            message="The thermal printer in ORD-6007 arrived damaged and defective. Please refund.",
        )
    )
    assert res_gold.decision == "auto_refund"
    assert res_gold.refund_issued_usd == 510.0

    # Enterprise $4200 exceeds $2500 cap -> must escalate to enterprise_tam
    res_ent = orchestrator.resolve_ticket(
        TicketInput(
            ticket_id="TKT-UNIT-003",
            customer_id="CUST-3001",
            order_ids=["ORD-7002"],
            subject="Return GPU blade",
            message="Please refund ORD-7002.",
        )
    )
    assert res_ent.decision == "escalate_tier2"
    assert res_ent.escalated is True
    assert res_ent.assigned_queue == "enterprise_tam"
    assert res_ent.refund_issued_usd == 0.0


def test_multi_order_dispute_and_chaos_retry_zero_duplicates(seeded_db: DatabaseManager) -> None:
    # Heavy 45% timeout rate on multi-order refund across 2 orders + ticket update
    injector = FaultInjector(timeout_rate=0.45, seed=11)
    server = CRMToolServer(db_manager=seeded_db, fault_injector=injector)
    orch = MultiAgentCRMOrchestrator(
        mcp_client=MCPClient(server),
        telemetry_store=TelemetryStore(),
        max_retries=8,
        retry_backoff_base_ms=0.0,
    )
    res = orch.resolve_ticket(
        TicketInput(
            ticket_id="TKT-UNIT-004",
            customer_id="CUST-2002",
            order_ids=["ORD-6003", "ORD-6004"],
            subject="Wrong items across two shipments",
            message="Both ORD-6003 and ORD-6004 arrived with the wrong items. Please refund both.",
        )
    )

    assert res.decision == "auto_refund"
    assert res.refund_issued_usd == 540.0
    assert len(res.refund_ids) == 2

    with seeded_db.session() as session:
        refunds = list(session.scalars(select(Refund)))
        assert len(refunds) == 2
        assert round(sum(r.amount_usd for r in refunds), 2) == 540.0


def test_missing_order_id_never_hallucinates_and_angry_vip_escalates(
    orchestrator: MultiAgentCRMOrchestrator,
) -> None:
    missing_res = orchestrator.resolve_ticket(
        TicketInput(
            ticket_id="TKT-UNIT-005",
            customer_id="CUST-1001",
            subject="Refund please",
            message="Please refund my recent order.",
        )
    )
    assert missing_res.decision == "request_info"
    assert missing_res.order_ids_verified == []
    assert missing_res.refund_issued_usd == 0.0

    angry_res = orchestrator.resolve_ticket(
        TicketInput(
            ticket_id="TKT-UNIT-006",
            customer_id="CUST-2001",
            order_ids=["ORD-6009"],
            subject="Unacceptable!",
            message="This is unacceptable and ridiculous! I am filing a chargeback with my bank!",
        )
    )
    assert angry_res.decision == "escalate_tier2"
    assert angry_res.assigned_queue == "vip_concierge"
    assert angry_res.escalated is True
