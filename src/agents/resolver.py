"""Agent 3: Scoped Action & Escalation Agent with Strict Idempotent Retry Logic."""

from __future__ import annotations

import json
import time
from typing import Any

from src.agents.llm_provider import BaseLLMProvider
from src.agents.schemas import (
    DecisionType,
    LookupHandoff,
    ResolutionResult,
    TriageHandoff,
)
from src.mcp_server.protocol import MCPTimeoutError
from src.mcp_server.server import MCPClient
from src.telemetry.tracer import TraceContext

RESOLVER_SYSTEM_PROMPT = (
    "You are Agent 3 (Action & Escalation). Execute verified idempotent CRM mutations, "
    "enforce tier policy guardrails, escalate exceptions/angry VIPs to Tier-2, and craft "
    "a concise empathetic customer response."
)


class ActionEscalationAgent:
    """Scoped Agent 3: executes deterministic policy actions via idempotent MCP tools."""

    name = "resolver_agent"

    def __init__(
        self,
        mcp_client: MCPClient,
        llm: BaseLLMProvider,
        max_retries: int = 4,
        retry_backoff_base_ms: float = 5.0,
    ) -> None:
        self.mcp = mcp_client
        self.llm = llm
        self.max_retries = max_retries
        self.retry_backoff_base_ms = retry_backoff_base_ms

    def run(
        self,
        triage: TriageHandoff,
        lookup: LookupHandoff,
        trace: TraceContext,
    ) -> ResolutionResult:
        with trace.span("agent.resolver", kind="agent", agent_name=self.name):
            idempotency_keys_used: list[str] = []
            retries_performed = 0
            timeouts_encountered = 0
            idempotent_replays = 0

            def call_mutating(
                tool_name: str,
                arguments: dict[str, Any],
                target_id: str,
            ) -> dict[str, Any]:
                nonlocal retries_performed, timeouts_encountered, idempotent_replays
                idem_key = f"idem:{triage.ticket_id}:{tool_name}:{target_id}"
                if idem_key not in idempotency_keys_used:
                    idempotency_keys_used.append(idem_key)
                payload = {**arguments, "idempotency_key": idem_key}

                attempt = 0
                while True:
                    attempt += 1
                    try:
                        with trace.span(
                            f"mcp.{tool_name}",
                            kind="mcp_tool",
                            agent_name=self.name,
                            attributes={
                                "idempotency_key": idem_key,
                                "attempt": attempt,
                                "target_id": target_id,
                            },
                        ) as spn:
                            resp = self.mcp.call_tool(tool_name, payload)
                            if resp.get("idempotent_replay"):
                                spn.status = "replayed"
                                spn.attributes["idempotent_replay"] = True
                                idempotent_replays += 1
                            else:
                                spn.attributes["idempotent_replay"] = False
                            return resp
                    except MCPTimeoutError as exc:
                        timeouts_encountered += 1
                        if attempt > self.max_retries:
                            raise
                        retries_performed += 1
                        trace.record_event(
                            name=f"retry.{tool_name}",
                            kind="retry",
                            agent_name=self.name,
                            status="timeout",
                            attributes={
                                "attempt": attempt,
                                "phase": exc.phase,
                                "idempotency_key": idem_key,
                                "reusing_same_key": True,
                            },
                        )
                        if self.retry_backoff_base_ms > 0:
                            time.sleep((self.retry_backoff_base_ms * attempt) / 1000.0)

            decision, escalation_reason, queue, priority = self._decide_action(triage, lookup)
            customer = lookup.customer_profile
            customer_id = customer.customer_id if customer else triage.customer_id
            customer_name = customer.full_name if customer else "Valued Customer"
            verified_order_ids = [o.order_id for o in lookup.orders if o.found]
            primary_order_id = verified_order_ids[0] if verified_order_ids else None

            refund_ids: list[str] = []
            credit_ids: list[str] = []
            refund_issued = 0.0
            credit_issued = 0.0
            escalated = False
            ticket_status = "resolved"
            customer_response = ""
            audit_summary = ""

            if decision == "request_info":
                ticket_status = "waiting_customer"
                missing_str = ", ".join(lookup.missing_info_reasons or triage.missing_fields)
                customer_response = self._build_request_info_response(
                    customer_name, lookup.missing_info_reasons or triage.missing_fields
                )
                audit_summary = (
                    f"Requested missing customer/order verification ({missing_str}). "
                    f"Zero balance mutations executed; no order IDs inferred."
                )
                call_mutating(
                    "update_ticket_status",
                    {
                        "ticket_id": triage.ticket_id,
                        "status": "waiting_customer",
                        "resolution_summary": audit_summary,
                        "customer_id": customer_id,
                        "order_id": primary_order_id,
                        "priority": "medium",
                    },
                    target_id=triage.ticket_id,
                )

            elif decision == "info_resolved":
                ticket_status = "resolved"
                customer_response = self._build_info_response(customer_name, lookup)
                audit_summary = (
                    f"Resolved {triage.intent} via verified CRM/order lookup ({lookup.dispute_summary})."
                )
                call_mutating(
                    "update_ticket_status",
                    {
                        "ticket_id": triage.ticket_id,
                        "status": "resolved",
                        "resolution_summary": audit_summary,
                        "customer_id": customer_id,
                        "order_id": primary_order_id,
                        "priority": "low",
                    },
                    target_id=triage.ticket_id,
                )

            elif decision == "escalate_tier2":
                escalated = True
                ticket_status = "escalated_tier2"
                reason = escalation_reason or "Policy exception requiring Tier-2 approval"
                customer_response = self._build_escalation_response(
                    customer_name=customer_name,
                    tier=customer.tier if customer else None,
                    sentiment=triage.sentiment,
                    order_ids=verified_order_ids,
                    queue=queue,
                    reason=reason,
                )
                audit_summary = (
                    f"Escalated to {queue} (priority={priority}) due to: {reason}. "
                    f"{lookup.dispute_summary}"
                )
                call_mutating(
                    "escalate_to_human_tier2",
                    {
                        "ticket_id": triage.ticket_id,
                        "customer_id": customer_id,
                        "order_id": primary_order_id,
                        "escalation_reason": reason,
                        "priority": priority,
                        "summary": audit_summary,
                        "queue": queue,
                    },
                    target_id=triage.ticket_id,
                )

            elif decision == "partial_credit":
                ticket_status = "resolved"
                assert customer_id is not None
                credit_amount = lookup.eligible_credit_usd
                credit_reason = (
                    "Billing overcharge adjustment"
                    if any(o.billing_overcharge_usd > 0 for o in lookup.orders)
                    else "Goodwill account credit for service inconvenience"
                )
                credit_resp = call_mutating(
                    "apply_account_credit",
                    {
                        "customer_id": customer_id,
                        "order_id": primary_order_id,
                        "amount_usd": credit_amount,
                        "reason": credit_reason,
                    },
                    target_id=primary_order_id or customer_id,
                )
                credit_ids.append(credit_resp["credit_id"])
                credit_issued = round(float(credit_resp["amount_usd"]), 2)
                customer_response = (
                    f"Hi {customer_name}, we verified your account and applied a ${credit_issued:.2f} "
                    f"credit (Reference: {credit_ids[0]}) for {credit_reason.lower()}"
                    + (f" on order {primary_order_id}." if primary_order_id else ".")
                    + " It is available immediately on your account."
                )
                audit_summary = (
                    f"Applied verified credit ${credit_issued:.2f} ({credit_ids[0]}) within "
                    f"{customer.tier if customer else 'standard'} tier credit cap."
                )
                call_mutating(
                    "update_ticket_status",
                    {
                        "ticket_id": triage.ticket_id,
                        "status": "resolved",
                        "resolution_summary": audit_summary,
                        "customer_id": customer_id,
                        "order_id": primary_order_id,
                        "priority": "medium",
                    },
                    target_id=triage.ticket_id,
                )

            elif decision == "auto_refund":
                ticket_status = "resolved"
                assert customer_id is not None
                eligible_orders = [o for o in lookup.orders if o.eligible_for_auto_refund]
                for ord_ev in eligible_orders:
                    ref_resp = call_mutating(
                        "issue_refund",
                        {
                            "order_id": ord_ev.order_id,
                            "customer_id": customer_id,
                            "amount_usd": ord_ev.recommended_refund_usd,
                            "reason": f"Approved {triage.intent} under policy {lookup.policy.policy_id if lookup.policy else 'active'}",
                        },
                        target_id=ord_ev.order_id,
                    )
                    refund_ids.append(ref_resp["refund_id"])
                    refund_issued = round(refund_issued + float(ref_resp["amount_usd"]), 2)

                orders_list = ", ".join(o.order_id for o in eligible_orders)
                refs_list = ", ".join(refund_ids)
                customer_response = (
                    f"Hi {customer_name}, we have processed your full refund of ${refund_issued:.2f} "
                    f"for order(s) {orders_list} (Refund ID(s): {refs_list}). "
                    "Funds typically appear on your original payment method within 3-5 business days."
                )
                audit_summary = (
                    f"Auto-refunded ${refund_issued:.2f} across {len(eligible_orders)} order(s) "
                    f"({orders_list}; refs={refs_list}) under {lookup.policy.policy_id if lookup.policy else 'policy'}."
                )
                call_mutating(
                    "update_ticket_status",
                    {
                        "ticket_id": triage.ticket_id,
                        "status": "resolved",
                        "resolution_summary": audit_summary,
                        "customer_id": customer_id,
                        "order_id": primary_order_id,
                        "priority": "medium",
                    },
                    target_id=triage.ticket_id,
                )

            # Scoped LLM response polishing & audit recording (compact structured context only)
            resolver_prompt = json.dumps(
                {
                    "decision": decision,
                    "tier": customer.tier if customer else None,
                    "sentiment": triage.sentiment,
                    "refund_issued_usd": refund_issued,
                    "credit_issued_usd": credit_issued,
                    "escalated": escalated,
                    "escalation_reason": escalation_reason,
                }
            )
            llm_resp = self.llm.complete(
                system_prompt=RESOLVER_SYSTEM_PROMPT,
                user_prompt=resolver_prompt,
                model_tier="fast",
                deterministic_output=customer_response,
            )
            trace.record_llm_usage(
                agent_name=self.name,
                step_name="llm.resolver_compose",
                model=llm_resp.model,
                prompt_tokens=llm_resp.prompt_tokens,
                completion_tokens=llm_resp.completion_tokens,
                duration_ms=llm_resp.duration_ms,
                attributes={"decision": decision, "escalated": escalated},
            )

            return ResolutionResult(
                ticket_id=triage.ticket_id,
                pipeline="scoped_multi_agent",
                decision=decision,
                intent=triage.intent,
                sentiment=triage.sentiment,
                customer_id=customer_id,
                customer_tier=customer.tier if customer else None,
                order_ids_verified=verified_order_ids,
                refund_issued_usd=refund_issued,
                credit_issued_usd=credit_issued,
                refund_ids=refund_ids,
                credit_ids=credit_ids,
                escalated=escalated,
                escalation_reason=escalation_reason,
                assigned_queue=queue,
                ticket_status=ticket_status,
                customer_response=customer_response,
                audit_summary=audit_summary,
                trace_id=trace.trace_id,
                idempotency_keys_used=idempotency_keys_used,
                retries_performed=retries_performed,
                timeouts_encountered=timeouts_encountered,
                idempotent_replays=idempotent_replays,
                triage_handoff=triage,
                lookup_handoff=lookup,
            )

    @staticmethod
    def _decide_action(
        triage: TriageHandoff,
        lookup: LookupHandoff,
    ) -> tuple[DecisionType, str | None, str, str]:
        """Deterministic policy decision tree returning (decision, escalation_reason, queue, priority)."""
        customer = lookup.customer_profile
        policy = lookup.policy

        # 1. Angry VIP / urgent legal/churn threat -> immediate Tier-2 VIP/Enterprise escalation
        if customer is not None and policy is not None:
            if policy.vip_auto_escalate_on_angry and triage.sentiment in {"angry", "urgent_angry"}:
                queue = "enterprise_tam" if customer.tier == "enterprise" else "vip_concierge"
                return (
                    "escalate_tier2",
                    f"Angry {customer.tier.upper()} VIP customer de-escalation & retention handoff",
                    queue,
                    "urgent",
                )
        if triage.intent == "angry_escalation" and triage.escalation_risk_score >= 0.80:
            if customer is None and not lookup.lookup_complete:
                return ("request_info", None, "tier1_automated", "medium")
            queue = (
                "enterprise_tam"
                if (customer and customer.tier == "enterprise")
                else "vip_concierge"
                if (customer and customer.vip_flag)
                else "tier2_escalations"
            )
            return (
                "escalate_tier2",
                "High-risk customer escalation / legal or chargeback threat",
                queue,
                "urgent",
            )

        # 2. Missing required account or order verification -> ask clarification (NEVER hallucinate!)
        if not lookup.lookup_complete:
            return ("request_info", None, "tier1_automated", "medium")

        # 3. Account inquiry (order tracking / policy question) -> resolve with verified info
        if triage.intent == "account_inquiry":
            return ("info_resolved", None, "tier1_automated", "low")

        # 4. Billing error / goodwill credit path
        if triage.intent == "billing_error" or triage.requests_credit_only:
            if lookup.eligible_credit_usd > 0 and not any(
                v.startswith("credit_exceeds_tier_cap") for v in lookup.policy_violations
            ):
                return ("partial_credit", None, "tier1_automated", "medium")
            reason = (
                "; ".join(lookup.policy_violations)
                if lookup.policy_violations
                else "Billing credit exceeds automated tier threshold"
            )
            queue = "enterprise_tam" if (customer and customer.tier == "enterprise") else "tier2_billing"
            return ("escalate_tier2", reason, queue, "high")

        # 5. Policy exception / threshold / 90d cap / expired window / final-sale checks
        if (
            lookup.exceeds_tier_refund_cap
            or lookup.exceeds_90d_refund_limit
            or len(lookup.policy_violations) > 0
            or triage.intent == "policy_exception"
        ):
            reason = "; ".join(lookup.policy_violations) or "Explicit policy exception requested"
            queue = (
                "enterprise_tam"
                if (customer and customer.tier == "enterprise")
                else "vip_concierge"
                if (customer and customer.vip_flag)
                else "tier2_policy_exceptions"
            )
            priority = "urgent" if (customer and customer.vip_flag) else "high"
            return ("escalate_tier2", reason, queue, priority)

        # 6. Eligible single-order or multi-order auto-refund
        if lookup.total_eligible_refund_usd > 0 and all(
            o.eligible_for_auto_refund for o in lookup.orders if o.found
        ):
            return ("auto_refund", None, "tier1_automated", "medium")

        return (
            "escalate_tier2",
            "Order ineligible for automated Tier-1 resolution",
            "tier2_specialists",
            "high",
        )

    @staticmethod
    def _build_request_info_response(customer_name: str, missing_reasons: list[str]) -> str:
        needs_customer = any("customer" in r for r in missing_reasons)
        needs_order = any("order" in r for r in missing_reasons)
        not_found = [r.split(":", 1)[1] for r in missing_reasons if r.startswith("order_not_found:")]

        if not_found:
            return (
                f"Hi {customer_name}, we could not locate order ID(s) {', '.join(not_found)} in our records. "
                "Could you double-check your order confirmation number and reply with the exact ORD-XXXX ID "
                "and account email so we can assist right away?"
            )
        if needs_customer and needs_order:
            return (
                f"Hi {customer_name}, I would be happy to help resolve this quickly. "
                "To protect your account and verify eligibility, please share your account email "
                "(or customer ID) along with the order number(s) (format: ORD-XXXX)."
            )
        if needs_order:
            return (
                f"Hi {customer_name}, I located your account, and to make sure we take action on the exact right "
                "purchase, could you please confirm the specific order number(s) (format: ORD-XXXX) you'd like us to review?"
            )
        return (
            f"Hi {customer_name}, please confirm your account email address or customer ID so we can "
            "securely verify your profile and complete your request."
        )

    @staticmethod
    def _build_info_response(customer_name: str, lookup: LookupHandoff) -> str:
        parts = [f"Hi {customer_name}, here are your verified account details:"]
        if lookup.orders:
            o = lookup.orders[0]
            if o.tracking_number:
                parts.append(
                    f"Order {o.order_id} ({', '.join(o.product_names)}) is currently '{o.status}' "
                    f"via {o.shipping_carrier} (Tracking: {o.tracking_number})."
                )
            else:
                parts.append(f"Order {o.order_id} is currently '{o.status}' (${o.total_amount_usd:.2f}).")
        if lookup.policy:
            p = lookup.policy
            parts.append(
                f"Your {p.tier.title()} tier policy ({p.policy_id} v{p.version}) provides a "
                f"{p.return_window_days}-day return window (+{p.damaged_item_bonus_days} days for damaged items) "
                f"and instant automated refunds up to ${p.auto_refund_max_usd:.0f}."
            )
        return " ".join(parts)

    @staticmethod
    def _build_escalation_response(
        customer_name: str,
        tier: str | None,
        sentiment: str,
        order_ids: list[str],
        queue: str,
        reason: str,
    ) -> str:
        empathy = (
            "I sincerely apologize for the frustration and disruption this has caused. "
            if sentiment in {"angry", "urgent_angry", "frustrated"}
            else "Thank you for reaching out regarding your order. "
        )
        tier_label = (
            "Dedicated Enterprise Technical Account Manager"
            if queue == "enterprise_tam"
            else "VIP Concierge Specialist"
            if queue == "vip_concierge"
            else "Tier-2 Resolution Specialist"
        )
        order_ref = f" for order(s) {', '.join(order_ids)}" if order_ids else ""
        return (
            f"Hi {customer_name}, {empathy}I have prioritized and escalated your case{order_ref} "
            f"to a {tier_label} ({queue}) with full context already attached so you won't need to repeat yourself. "
            f"Reason noted: {reason}. You will receive a direct follow-up shortly."
        )
