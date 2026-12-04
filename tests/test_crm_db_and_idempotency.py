"""Tests for SQLAlchemy 2.0 CRM database, policy versioning, and strict idempotency under chaos."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from src.crm_db.database import DatabaseManager
from src.crm_db.models import AccountCredit, Customer, IdempotencyKey, Order, Refund, RefundPolicy
from src.crm_db.seed import seed_enterprise_data
from src.mcp_server.fault_injector import FaultInjector
from src.mcp_server.protocol import IdempotencyConflictError, MCPTimeoutError
from src.mcp_server.server import CRMToolServer, MCPClient


def test_enterprise_seed_and_versioned_policies(seeded_db: DatabaseManager) -> None:
    with seeded_db.session() as session:
        cust_count = session.scalar(select(func.count(Customer.customer_id)))
        order_count = session.scalar(select(func.count(Order.order_id)))
        policies = list(session.scalars(select(RefundPolicy)))

        assert cust_count == 14
        assert order_count >= 30
        # Verify both historical inactive v2.2 and active v2.3 policies exist
        active_tiers = {p.tier for p in policies if p.is_active}
        inactive_versions = {p.version for p in policies if not p.is_active}
        assert active_tiers == {"standard", "gold", "enterprise"}
        assert "2.2" in inactive_versions

        # Re-seeding without force is idempotent
        again = seed_enterprise_data(session, force=False)
        assert again["customers"] == 0


def test_idempotency_deduplicates_refund_and_detects_payload_conflict(
    seeded_db: DatabaseManager,
) -> None:
    server = CRMToolServer(db_manager=seeded_db, fault_injector=FaultInjector(timeout_rate=0.0))
    client = MCPClient(server)

    args = {
        "order_id": "ORD-5001",
        "customer_id": "CUST-1001",
        "amount_usd": 129.0,
        "reason": "Customer return",
        "idempotency_key": "idem:test-001:refund:ORD-5001",
    }
    first = client.call_tool("issue_refund", args)
    second = client.call_tool("issue_refund", args)

    assert first["idempotent_replay"] is False
    assert second["idempotent_replay"] is True
    assert first["refund_id"] == second["refund_id"]

    # Reusing the same idempotency_key with a different amount MUST fail with IdempotencyConflictError
    with pytest.raises(IdempotencyConflictError):
        client.call_tool("issue_refund", {**args, "amount_usd": 50.0})

    with seeded_db.session() as session:
        refund_rows = list(session.scalars(select(Refund).where(Refund.order_id == "ORD-5001")))
        key_rows = list(session.scalars(select(IdempotencyKey)))
        assert len(refund_rows) == 1
        assert len(key_rows) == 1


def test_post_commit_timeout_chaos_never_duplicates_credits(seeded_db: DatabaseManager) -> None:
    """Force 100% post-commit timeout on first attempt, then retry with same key -> 1 DB row!"""
    injector = FaultInjector(timeout_rate=1.0, seed=7, post_commit_ratio=1.0)
    server = CRMToolServer(db_manager=seeded_db, fault_injector=injector)
    client = MCPClient(server)

    credit_args = {
        "customer_id": "CUST-1004",
        "order_id": "ORD-5007",
        "amount_usd": 35.0,
        "reason": "Billing overcharge adjustment",
        "idempotency_key": "idem:chaos-credit-001",
    }

    # Attempt 1: commits to DB, then throws post-commit MCPTimeoutError
    with pytest.raises(MCPTimeoutError) as exc_info:
        client.call_tool("apply_account_credit", credit_args)
    assert exc_info.value.phase == "post_commit"

    # Disable fault for retry Attempt 2 with the EXACT SAME idempotency_key
    injector.timeout_rate = 0.0
    replay_resp = client.call_tool("apply_account_credit", credit_args)
    assert replay_resp["idempotent_replay"] is True
    assert replay_resp["amount_usd"] == 35.0

    with seeded_db.session() as session:
        credits = list(session.scalars(select(AccountCredit)))
        assert len(credits) == 1
        assert credits[0].credit_id == replay_resp["credit_id"]


def test_sustained_15_percent_chaos_across_30_credits_zero_duplicates(
    seeded_db: DatabaseManager,
) -> None:
    injector = FaultInjector(timeout_rate=0.15, seed=99)
    server = CRMToolServer(db_manager=seeded_db, fault_injector=injector)
    client = MCPClient(server)

    for idx in range(30):
        idem_key = f"idem:batch-credit-{idx:03d}"
        args = {
            "customer_id": "CUST-3001",
            "amount_usd": 25.0,
            "reason": f"Batch SLA credit #{idx}",
            "idempotency_key": idem_key,
        }
        for _attempt in range(8):
            try:
                client.call_tool("apply_account_credit", args)
                break
            except MCPTimeoutError:
                continue

    assert injector.stats.total_injected_timeouts > 0
    with seeded_db.session() as session:
        credits = list(session.scalars(select(AccountCredit)))
        assert len(credits) == 30
