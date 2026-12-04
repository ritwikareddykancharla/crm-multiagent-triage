"""Tests for Model Context Protocol (MCP) JSON-RPC 2.0 server and all 9 CRM tool contracts."""

from __future__ import annotations

import pytest

from src.crm_db.database import DatabaseManager
from src.mcp_server.protocol import JSONRPCRequest, ToolExecutionError
from src.mcp_server.server import CRMToolServer, MCPClient


def test_mcp_initialize_and_tools_list(seeded_db: DatabaseManager) -> None:
    server = CRMToolServer(db_manager=seeded_db)
    client = MCPClient(server)

    init_info = client.initialize()
    assert init_info["serverInfo"]["name"] == "crm-multiagent-mcp-server"

    tools = client.list_tools()
    tool_names = {t.name for t in tools}
    expected = {
        "get_customer_profile",
        "list_customer_orders",
        "get_order_details",
        "lookup_tier_policy",
        "get_ticket_history",
        "issue_refund",
        "apply_account_credit",
        "update_ticket_status",
        "escalate_to_human_tier2",
    }
    assert tool_names == expected

    mutating_tools = {t.name for t in tools if t.mutating}
    assert mutating_tools == {
        "issue_refund",
        "apply_account_credit",
        "update_ticket_status",
        "escalate_to_human_tier2",
    }
    assert all(t.requires_idempotency_key for t in tools if t.mutating)


def test_mcp_read_tools_return_accurate_records(mcp_client: MCPClient) -> None:
    prof = mcp_client.call_tool("get_customer_profile", {"email": "priya.nair@apexglobal.com"})
    assert prof["found"] is True
    assert prof["customer"]["customer_id"] == "CUST-3001"
    assert prof["customer"]["tier"] == "enterprise"

    orders = mcp_client.call_tool("list_customer_orders", {"customer_id": "CUST-3001"})
    assert orders["order_count"] >= 3

    order_detail = mcp_client.call_tool("get_order_details", {"order_id": "ORD-7005"})
    assert order_detail["found"] is True
    assert order_detail["order"]["billing_overcharge_usd"] == 320.0

    pol = mcp_client.call_tool("lookup_tier_policy", {"tier": "gold"})
    assert pol["found"] is True
    assert pol["policy"]["version"] == "2.3"
    assert pol["policy"]["return_window_days"] == 60
    assert pol["policy"]["auto_refund_max_usd"] == 750.0

    hist = mcp_client.call_tool("get_ticket_history", {"customer_id": "CUST-3001"})
    assert hist["ticket_count"] >= 1


def test_mcp_rejects_missing_idempotency_key_and_unknown_method(
    seeded_db: DatabaseManager,
) -> None:
    server = CRMToolServer(db_manager=seeded_db)
    client = MCPClient(server)

    with pytest.raises(ToolExecutionError):
        client.call_tool(
            "issue_refund",
            {
                "order_id": "ORD-5001",
                "customer_id": "CUST-1001",
                "amount_usd": 129.0,
                "reason": "Missing key",
            },
        )

    bad_resp = server.handle_request(JSONRPCRequest(id="99", method="unknown/method"))
    assert bad_resp.error is not None
    assert bad_resp.error.code == -32601
