"""Single Monolithic Prompt Baseline for head-to-head 40-case benchmark comparison.

Represents the common anti-pattern of stuffing full policy manuals, raw customer transcripts,
all order dumps, and ticket histories into a single large prompt with naive non-idempotent
tool retries and flat heuristic decision rules.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from src.agents.llm_provider import BaseLLMProvider, DeterministicEngineProvider
from src.agents.schemas import (
    DecisionType,
    IntentType,
    ResolutionResult,
    SentimentType,
    TicketInput,
)
from src.config import REFERENCE_NOW
from src.mcp_server.protocol import MCPTimeoutError, ToolExecutionError
from src.mcp_server.server import MCPClient
from src.telemetry.tracer import TelemetryStore, TraceContext

ORDER_RE = re.compile(r"\bORD-\d{4,6}\b", re.IGNORECASE)
CUST_RE = re.compile(r"\bCUST-\d{4,6}\b", re.IGNORECASE)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# Verbose monolithic system prompt stuffing every policy, rubric, and tone rule into one context
MONOLITHIC_SYSTEM_PROMPT = """You are an all-in-one enterprise CRM and contact-center support agent.
Handle triage, order verification, policy checks, refunds, account credits, escalations, and customer writing in a single pass.

COMPLETE ENTERPRISE POLICY HANDBOOK (ALL TIERS & VERSIONS):
- Standard Tier Policy v2.3: 30-day return window (+10 days damaged), max auto-refund $250, max credit $50, max 2 refunds per 90 days, final sale non-refundable.
- Gold VIP Tier Policy v2.3: 60-day return window (+15 days damaged), max auto-refund $750, max credit $150, max 4 refunds per 90 days, final sale non-refundable, auto-escalate angry VIPs to VIP Concierge.
- Enterprise Tier Policy v2.3: 90-day return window (+30 days damaged), max auto-refund $2500, max credit $500, max 8 refunds per 90 days, final sale non-refundable, auto-escalate angry Enterprise accounts to TAM.
- Multi-order disputes: verify each order separately and ensure combined refund stays within tier cap.
- Missing order IDs: ask customer for verification before issuing refunds.
- Tone guidelines: remain polite, empathetic, accurate, cite tracking numbers, never promise unauthorized overrides, summarize audit trail clearly.
- Available tools: get_customer_profile, list_customer_orders, get_order_details, lookup_tier_policy, get_ticket_history, issue_refund, apply_account_credit, update_ticket_status, escalate_to_human_tier2.
Return your final tool actions and full customer response in a single reasoning turn.
""" * 3  # Mirrors real monolithic enterprise mega-prompts (~1,200+ static system tokens)


class MonolithicBaselineAgent:
    """Single-prompt monolithic baseline with unpruned context and naive retry keys."""

    name = "monolithic_baseline"

    def __init__(
        self,
        mcp_client: MCPClient,
        telemetry_store: TelemetryStore | None = None,
        llm_provider: BaseLLMProvider | None = None,
        reference_now: datetime | None = None,
    ) -> None:
        self.mcp = mcp_client
        self.telemetry = telemetry_store or TelemetryStore()
        self.llm = llm_provider or DeterministicEngineProvider()
        self.reference_now = reference_now or REFERENCE_NOW

    def resolve_ticket(self, ticket: TicketInput) -> ResolutionResult:
        trace = TraceContext(
            ticket_id=ticket.ticket_id,
            pipeline="monolithic_baseline",
            store=self.telemetry,
        )
        full_text = f"{ticket.subject}\n{ticket.message}"
        lower = full_text.lower()

        with trace.span("agent.monolithic_all_in_one", kind="agent", agent_name=self.name):
            # Pull full unpruned context dump into a single mega-prompt
            extracted_orders = list(
                dict.fromkeys([o.upper() for o in ticket.order_ids] + [m.upper() for m in ORDER_RE.findall(full_text)])
            )
            cust_id = ticket.customer_id
            if not cust_id:
                m = CUST_RE.search(full_text)
                if m:
                    cust_id = m.group(0).upper()
            email = ticket.customer_email
            if not email:
                m_e = EMAIL_RE.search(full_text)
                if m_e:
                    email = m_e.group(0).lower()

            context_dump: dict[str, Any] = {
                "raw_ticket": ticket.model_dump(),
                "customer": None,
                "all_orders": [],
                "ticket_history": [],
                "all_policies": [],
            }

            # Load customer + ALL orders + ALL tickets + ALL 3 tier policies (context bloat!)
            for tier in ("standard", "gold", "enterprise"):
                with trace.span("mcp.lookup_tier_policy", kind="mcp_tool", agent_name=self.name):
                    context_dump["all_policies"].append(
                        self.mcp.call_tool("lookup_tier_policy", {"tier": tier})
                    )

            if not cust_id and extracted_orders:
                with trace.span("mcp.get_order_details", kind="mcp_tool", agent_name=self.name):
                    od = self.mcp.call_tool("get_order_details", {"order_id": extracted_orders[0]})
                    if od.get("found") and od.get("order"):
                        cust_id = od["order"]["customer_id"]

            customer: dict[str, Any] | None = None
            if cust_id or email:
                with trace.span("mcp.get_customer_profile", kind="mcp_tool", agent_name=self.name):
                    prof = self.mcp.call_tool(
                        "get_customer_profile",
                        {k: v for k, v in {"customer_id": cust_id, "email": email}.items() if v},
                    )
                if prof.get("found"):
                    customer = prof["customer"]
                    cust_id = customer["customer_id"]
                    context_dump["customer"] = customer

            all_orders: list[dict[str, Any]] = []
            if cust_id:
                with trace.span("mcp.list_customer_orders", kind="mcp_tool", agent_name=self.name):
                    olist = self.mcp.call_tool("list_customer_orders", {"customer_id": cust_id, "limit": 20})
                    all_orders = olist.get("orders", [])
                    context_dump["all_orders"] = all_orders
                with trace.span("mcp.get_ticket_history", kind="mcp_tool", agent_name=self.name):
                    thist = self.mcp.call_tool("get_ticket_history", {"customer_id": cust_id, "limit": 20})
                    context_dump["ticket_history"] = thist

            # Monolithic single-pass reasoning (typical failure modes of an unscoped prompt):
            # 1) Uses Sonnet-class large context window (expensive!)
            # 2) If order_id is missing, naively guesses the most recent order (hallucination / mis-selection)
            # 3) Applies flat standard 30-day / $250 rules instead of dynamic Gold/Enterprise rules & damaged bonuses
            # 4) Only acts on the first order in multi-order disputes
            # 5) Retries timeouts with a NEW random idempotency key -> causes duplicate credits or failed duplicate refunds!
            sentiment: SentimentType = (
                "urgent_angry"
                if any(w in lower for w in ("lawyer", "legal", "chargeback", "cancel my contract"))
                else "angry"
                if any(w in lower for w in ("unacceptable", "furious", "ridiculous"))
                else "calm"
            )
            intent: IntentType = (
                "billing_error"
                if any(w in lower for w in ("overcharge", "double charged", "billing", "credit"))
                else "account_inquiry"
                if any(w in lower for w in ("tracking", "where is my order", "return window", "status"))
                else "refund_request"
            )

            target_order: dict[str, Any] | None = None
            hallucinated_order = False
            if extracted_orders:
                for o in all_orders:
                    if o["order_id"] == extracted_orders[0]:
                        target_order = o
                        break
            elif all_orders and intent != "account_inquiry":
                # Anti-pattern: guesses most recent order when customer didn't specify one!
                target_order = all_orders[0]
                hallucinated_order = True

            idempotency_keys_used: list[str] = []
            retries = 0
            timeouts = 0
            refund_ids: list[str] = []
            credit_ids: list[str] = []
            refund_issued = 0.0
            credit_issued = 0.0
            escalated = False
            escalation_reason: str | None = None
            decision: DecisionType = "info_resolved"
            ticket_status = "resolved"
            response_text = ""

            def naive_mutating_call(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
                """Anti-pattern: generates a fresh UUID idempotency key on every retry!"""
                nonlocal retries, timeouts
                for attempt in range(1, 5):
                    fresh_key = f"mono-{uuid.uuid4().hex[:12]}"
                    idempotency_keys_used.append(fresh_key)
                    try:
                        with trace.span(
                            f"mcp.{tool_name}",
                            kind="mcp_tool",
                            agent_name=self.name,
                            attributes={"idempotency_key": fresh_key, "attempt": attempt},
                        ):
                            return self.mcp.call_tool(tool_name, {**args, "idempotency_key": fresh_key})
                    except MCPTimeoutError as exc:
                        timeouts += 1
                        retries += 1
                        trace.record_event(
                            name=f"retry.{tool_name}",
                            kind="retry",
                            agent_name=self.name,
                            status="timeout",
                            attributes={
                                "attempt": attempt,
                                "phase": exc.phase,
                                "reusing_same_key": False,
                            },
                        )
                        continue
                raise ToolExecutionError(f"Monolithic baseline exhausted retries on {tool_name}")

            if customer is None and target_order is None:
                decision = "request_info"
                ticket_status = "waiting_customer"
                response_text = "Please provide your account email and order ID so we can help."
                naive_mutating_call(
                    "update_ticket_status",
                    {
                        "ticket_id": ticket.ticket_id,
                        "status": "waiting_customer",
                        "resolution_summary": "Requested info.",
                    },
                )
            elif intent == "account_inquiry":
                decision = "info_resolved"
                response_text = "We checked your account and latest order status."
                naive_mutating_call(
                    "update_ticket_status",
                    {
                        "ticket_id": ticket.ticket_id,
                        "status": "resolved",
                        "resolution_summary": "Answered inquiry.",
                        "customer_id": cust_id,
                    },
                )
            elif intent == "billing_error" and target_order is not None and cust_id is not None:
                overcharge = float(target_order.get("billing_overcharge_usd", 0.0))
                credit_amt = overcharge if overcharge > 0 else 30.0
                if credit_amt <= 150.0:
                    decision = "partial_credit"
                    c_resp = naive_mutating_call(
                        "apply_account_credit",
                        {
                            "customer_id": cust_id,
                            "order_id": target_order["order_id"],
                            "amount_usd": credit_amt,
                            "reason": "Billing credit",
                        },
                    )
                    credit_ids.append(c_resp["credit_id"])
                    credit_issued = float(c_resp["amount_usd"])
                    response_text = f"Applied ${credit_issued:.2f} credit to your account."
                else:
                    decision = "escalate_tier2"
                    escalated = True
                    ticket_status = "escalated_tier2"
                    escalation_reason = "Large billing credit"
                    response_text = "Escalating your billing adjustment request."
                    naive_mutating_call(
                        "escalate_to_human_tier2",
                        {
                            "ticket_id": ticket.ticket_id,
                            "customer_id": cust_id,
                            "order_id": target_order["order_id"],
                            "escalation_reason": escalation_reason,
                            "priority": "high",
                            "summary": "Large billing credit",
                        },
                    )
            elif target_order is not None and cust_id is not None:
                # Flat 30-day / $250 rule misses Gold/Enterprise windows, final-sale, 90d caps, angry VIPs
                amt = float(target_order["total_amount_usd"])
                days_old = 0
                if target_order.get("delivered_at"):
                    dt = datetime.fromisoformat(target_order["delivered_at"])
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=UTC)
                    days_old = max(0, (self.reference_now - dt).days)

                if days_old <= 30 and amt <= 250.0 and target_order["status"] == "delivered":
                    decision = "auto_refund"
                    try:
                        r_resp = naive_mutating_call(
                            "issue_refund",
                            {
                                "order_id": target_order["order_id"],
                                "customer_id": cust_id,
                                "amount_usd": amt,
                                "reason": "Monolithic auto-refund",
                            },
                        )
                        refund_ids.append(r_resp["refund_id"])
                        refund_issued = float(r_resp["amount_usd"])
                        response_text = f"Refunded ${refund_issued:.2f} for {target_order['order_id']}."
                    except ToolExecutionError:
                        # Happens when post-commit timeout committed refund #1 and fresh key #2 failed balance check!
                        # Naive agent falls back to issuing an account credit -> double payout!
                        c_resp = naive_mutating_call(
                            "apply_account_credit",
                            {
                                "customer_id": cust_id,
                                "order_id": target_order["order_id"],
                                "amount_usd": amt,
                                "reason": "Fallback credit after refund retry error",
                            },
                        )
                        credit_ids.append(c_resp["credit_id"])
                        credit_issued = float(c_resp["amount_usd"])
                        response_text = f"Issued fallback credit ${credit_issued:.2f}."
                else:
                    decision = "escalate_tier2"
                    escalated = True
                    ticket_status = "escalated_tier2"
                    escalation_reason = "Outside standard 30d/$250 threshold"
                    response_text = "Escalating to specialist team."
                    naive_mutating_call(
                        "escalate_to_human_tier2",
                        {
                            "ticket_id": ticket.ticket_id,
                            "customer_id": cust_id,
                            "order_id": target_order["order_id"],
                            "escalation_reason": escalation_reason,
                            "priority": "high",
                            "summary": escalation_reason,
                        },
                    )
            else:
                decision = "request_info"
                ticket_status = "waiting_customer"
                response_text = "Could not find your order. Please reply with order ID."

            # Heavy Sonnet-tier monolithic LLM call carrying full unpruned context dump
            llm_resp = self.llm.complete(
                system_prompt=MONOLITHIC_SYSTEM_PROMPT,
                user_prompt=json.dumps(context_dump),
                model_tier="heavy",
                deterministic_output=response_text + "\nAudit: " + json.dumps({"decision": decision}),
            )
            trace.record_llm_usage(
                agent_name=self.name,
                step_name="llm.monolithic_single_pass",
                model=llm_resp.model,
                prompt_tokens=llm_resp.prompt_tokens,
                completion_tokens=llm_resp.completion_tokens,
                duration_ms=llm_resp.duration_ms,
                attributes={
                    "decision": decision,
                    "hallucinated_order": hallucinated_order,
                },
            )

            finished = trace.finish(
                decision=decision,
                metadata={
                    "hallucinated_order": hallucinated_order,
                    "refund_issued_usd": refund_issued,
                    "credit_issued_usd": credit_issued,
                },
            )

            return ResolutionResult(
                ticket_id=ticket.ticket_id,
                pipeline="monolithic_baseline",
                decision=decision,
                intent=intent,
                sentiment=sentiment,
                customer_id=cust_id,
                customer_tier=customer["tier"] if customer else None,
                order_ids_verified=[target_order["order_id"]] if target_order else [],
                refund_issued_usd=refund_issued,
                credit_issued_usd=credit_issued,
                refund_ids=refund_ids,
                credit_ids=credit_ids,
                escalated=escalated,
                escalation_reason=escalation_reason,
                assigned_queue="tier2_specialists" if escalated else "tier1_automated",
                ticket_status=ticket_status,
                customer_response=response_text,
                audit_summary=f"Monolithic single-pass decision={decision} (hallucinated_order={hallucinated_order})",
                trace_id=finished.trace_id,
                idempotency_keys_used=idempotency_keys_used,
                retries_performed=retries,
                timeouts_encountered=timeouts,
                idempotent_replays=0,
                total_tokens=finished.total_tokens,
                total_cost_usd=finished.total_cost_usd,
                latency_ms=finished.duration_ms,
            )
