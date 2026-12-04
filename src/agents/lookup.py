"""Agent 2: Scoped Knowledge & Order Lookup Agent (MCP Read-Only Tools)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from src.agents.llm_provider import BaseLLMProvider
from src.agents.schemas import (
    CustomerProfileSummary,
    LookupHandoff,
    OrderEligibility,
    PolicySummary,
    TriageHandoff,
)
from src.config import REFERENCE_NOW
from src.mcp_server.server import MCPClient
from src.telemetry.tracer import TraceContext

LOOKUP_SYSTEM_PROMPT = (
    "You are Agent 2 (Knowledge & Order Lookup). Verify customer profile, order eligibility, "
    "delivery windows, and active tier policy using MCP read tools. Emit compact structured eligibility JSON."
)


class KnowledgeOrderLookupAgent:
    """Scoped Agent 2: queries read-only MCP tools and computes deterministic policy eligibility."""

    name = "lookup_agent"

    def __init__(
        self,
        mcp_client: MCPClient,
        llm: BaseLLMProvider,
        reference_now: datetime | None = None,
    ) -> None:
        self.mcp = mcp_client
        self.llm = llm
        self.reference_now = reference_now or REFERENCE_NOW

    def run(self, triage: TriageHandoff, trace: TraceContext) -> LookupHandoff:
        with trace.span("agent.lookup", kind="agent", agent_name=self.name):
            customer_id = triage.customer_id
            customer_email = triage.customer_email
            missing_reasons: list[str] = []
            raw_orders: list[dict] = []

            # 1. Inspect explicitly referenced order IDs first (may also reveal customer_id)
            for oid in triage.extracted_order_ids:
                with trace.span(
                    "mcp.get_order_details",
                    kind="mcp_tool",
                    agent_name=self.name,
                    attributes={"order_id": oid},
                ):
                    resp = self.mcp.call_tool("get_order_details", {"order_id": oid})
                if resp.get("found") and resp.get("order"):
                    order_data = resp["order"]
                    raw_orders.append(order_data)
                    if not customer_id:
                        customer_id = order_data["customer_id"]
                else:
                    missing_reasons.append(f"order_not_found:{oid}")

            # 2. Fetch full customer profile if not yet loaded
            customer_profile: CustomerProfileSummary | None = None
            if customer_id or customer_email:
                with trace.span(
                    "mcp.get_customer_profile",
                    kind="mcp_tool",
                    agent_name=self.name,
                    attributes={"customer_id": customer_id, "email": customer_email},
                ):
                    prof_resp = self.mcp.call_tool(
                        "get_customer_profile",
                        {
                            k: v
                            for k, v in {"customer_id": customer_id, "email": customer_email}.items()
                            if v is not None
                        },
                    )
                if prof_resp.get("found") and prof_resp.get("customer"):
                    c = prof_resp["customer"]
                    customer_profile = CustomerProfileSummary(
                        customer_id=c["customer_id"],
                        email=c["email"],
                        full_name=c["full_name"],
                        company_name=c.get("company_name"),
                        tier=c["tier"],
                        lifetime_value_usd=float(c["lifetime_value_usd"]),
                        prior_refunds_90d=int(c["prior_refunds_90d"]),
                        vip_flag=bool(c["vip_flag"]),
                    )
                    customer_id = customer_profile.customer_id
                else:
                    missing_reasons.append("customer_not_found")
            else:
                missing_reasons.append("missing_customer_identifier")

            # 3. Fetch active versioned tier policy & ticket history if customer resolved
            policy: PolicySummary | None = None
            prior_tickets_count = 0
            if customer_profile is not None:
                with trace.span(
                    "mcp.lookup_tier_policy",
                    kind="mcp_tool",
                    agent_name=self.name,
                    attributes={"tier": customer_profile.tier},
                ):
                    pol_resp = self.mcp.call_tool(
                        "lookup_tier_policy", {"tier": customer_profile.tier}
                    )
                if pol_resp.get("found") and pol_resp.get("policy"):
                    p = pol_resp["policy"]
                    policy = PolicySummary(
                        policy_id=p["policy_id"],
                        version=p["version"],
                        tier=p["tier"],
                        return_window_days=int(p["return_window_days"]),
                        damaged_item_bonus_days=int(p["damaged_item_bonus_days"]),
                        auto_refund_max_usd=float(p["auto_refund_max_usd"]),
                        max_goodwill_credit_usd=float(p["max_goodwill_credit_usd"]),
                        max_refunds_90d_auto=int(p["max_refunds_90d_auto"]),
                        final_sale_refundable=bool(p["final_sale_refundable"]),
                        vip_auto_escalate_on_angry=bool(p["vip_auto_escalate_on_angry"]),
                    )

                with trace.span(
                    "mcp.get_ticket_history",
                    kind="mcp_tool",
                    agent_name=self.name,
                    attributes={"customer_id": customer_profile.customer_id},
                ):
                    hist_resp = self.mcp.call_tool(
                        "get_ticket_history", {"customer_id": customer_profile.customer_id}
                    )
                prior_tickets_count = int(hist_resp.get("ticket_count", 0))

            # 4. If no order ID was supplied, inspect customer's order list to check ambiguity
            if customer_profile is not None and not triage.extracted_order_ids:
                with trace.span(
                    "mcp.list_customer_orders",
                    kind="mcp_tool",
                    agent_name=self.name,
                    attributes={"customer_id": customer_profile.customer_id},
                ):
                    list_resp = self.mcp.call_tool(
                        "list_customer_orders", {"customer_id": customer_profile.customer_id}
                    )
                customer_orders = list_resp.get("orders", [])
                if triage.intent == "account_inquiry":
                    # Account inquiries can safely summarize the latest order or tier policy
                    if customer_orders:
                        raw_orders.append(customer_orders[0])
                elif triage.intent == "angry_escalation":
                    if customer_orders:
                        raw_orders.append(customer_orders[0])
                else:
                    # NEVER guess or hallucinate which order to refund when order_id is missing!
                    missing_reasons.append("missing_order_id")

            # 5. Evaluate per-order eligibility against tier policy
            order_evals: list[OrderEligibility] = []
            policy_violations: list[str] = []
            exceeds_90d_limit = False

            if customer_profile is not None and policy is not None:
                if customer_profile.prior_refunds_90d >= policy.max_refunds_90d_auto:
                    exceeds_90d_limit = True
                    policy_violations.append(
                        f"prior_refunds_90d_exceeded:{customer_profile.prior_refunds_90d}/{policy.max_refunds_90d_auto}"
                    )

            for raw in raw_orders:
                ev = self._evaluate_order(raw, triage, customer_profile, policy)
                order_evals.append(ev)
                for reason in ev.ineligibility_reasons:
                    if reason not in policy_violations:
                        policy_violations.append(reason)

            # Handle order-ownership mismatch
            for ev in order_evals:
                if not ev.belongs_to_customer:
                    missing_reasons.append(f"order_customer_mismatch:{ev.order_id}")

            # Compute aggregate refund/credit totals
            total_requested_refund = round(
                sum(o.total_amount_usd - o.already_refunded_usd for o in order_evals if o.found),
                2,
            )
            total_eligible_refund = round(
                sum(o.recommended_refund_usd for o in order_evals if o.eligible_for_auto_refund),
                2,
            )
            eligible_credit = round(sum(o.recommended_credit_usd for o in order_evals), 2)

            exceeds_tier_cap = False
            if policy is not None and total_requested_refund > policy.auto_refund_max_usd:
                if triage.intent in {
                    "refund_request",
                    "multi_order_dispute",
                    "damaged_item",
                    "policy_exception",
                }:
                    exceeds_tier_cap = True
                    policy_violations.append(
                        f"amount_exceeds_tier_cap:${total_requested_refund:.2f}>${policy.auto_refund_max_usd:.2f}"
                    )

            if triage.mentions_policy_exception and "explicit_policy_exception_requested" not in policy_violations:
                policy_violations.append("explicit_policy_exception_requested")

            lookup_complete = len(missing_reasons) == 0
            dispute_summary = self._summarize_lookup(
                customer_profile, policy, order_evals, policy_violations, missing_reasons
            )

            handoff = LookupHandoff(
                ticket_id=triage.ticket_id,
                customer_profile=customer_profile,
                policy=policy,
                orders=order_evals,
                prior_tickets_count=prior_tickets_count,
                total_eligible_refund_usd=total_eligible_refund,
                total_requested_refund_usd=total_requested_refund,
                eligible_credit_usd=eligible_credit,
                exceeds_tier_refund_cap=exceeds_tier_cap,
                exceeds_90d_refund_limit=exceeds_90d_limit,
                policy_violations=policy_violations,
                lookup_complete=lookup_complete,
                missing_info_reasons=missing_reasons,
                dispute_summary=dispute_summary,
            )

            # Scoped LLM synthesis call (only receives compact TriageHandoff + verified DB facts)
            compact_prompt = json.dumps(
                {
                    "triage": triage.model_dump(exclude_none=True),
                    "orders_checked": [o.order_id for o in order_evals],
                    "policy_violations": policy_violations,
                    "missing_info_reasons": missing_reasons,
                }
            )
            llm_resp = self.llm.complete(
                system_prompt=LOOKUP_SYSTEM_PROMPT,
                user_prompt=compact_prompt,
                model_tier="fast",
                deterministic_output=json.dumps(
                    {
                        "lookup_complete": lookup_complete,
                        "eligible_refund_usd": total_eligible_refund,
                        "eligible_credit_usd": eligible_credit,
                        "policy_violations": policy_violations,
                    }
                ),
            )
            trace.record_llm_usage(
                agent_name=self.name,
                step_name="llm.lookup_verify",
                model=llm_resp.model,
                prompt_tokens=llm_resp.prompt_tokens,
                completion_tokens=llm_resp.completion_tokens,
                duration_ms=llm_resp.duration_ms,
                attributes={"orders_verified": len(order_evals), "lookup_complete": lookup_complete},
            )
            trace.record_event(
                name="handoff.lookup_to_resolver",
                kind="handoff",
                agent_name=self.name,
                attributes={
                    "lookup_complete": lookup_complete,
                    "policy_violations": policy_violations,
                    "total_eligible_refund_usd": total_eligible_refund,
                    "eligible_credit_usd": eligible_credit,
                },
            )
            return handoff

    def _evaluate_order(
        self,
        raw: dict,
        triage: TriageHandoff,
        customer: CustomerProfileSummary | None,
        policy: PolicySummary | None,
    ) -> OrderEligibility:
        oid = raw["order_id"]
        belongs = customer is None or raw["customer_id"] == customer.customer_id
        total_amt = float(raw["total_amount_usd"])
        billed_amt = float(raw["billed_amount_usd"])
        overcharge = float(raw.get("billing_overcharge_usd", max(0.0, billed_amt - total_amt)))
        already_refunded = float(raw.get("refunded_amount_usd", 0.0))
        items = raw.get("line_items", [])
        has_final_sale = any(bool(li.get("is_final_sale")) for li in items)
        has_wrong_item = any(bool(li.get("wrong_item_flag")) for li in items)
        product_names = [li["product_name"] for li in items]

        days_since_delivery: int | None = None
        if raw.get("delivered_at"):
            dt = datetime.fromisoformat(raw["delivered_at"])
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            days_since_delivery = max(0, (self.reference_now - dt).days)

        base_window = policy.return_window_days if policy else 30
        bonus_days = (
            policy.damaged_item_bonus_days
            if (policy and (triage.mentions_damaged or triage.intent == "damaged_item"))
            else 0
        )
        effective_window = base_window + bonus_days
        within_window = days_since_delivery is not None and days_since_delivery <= effective_window

        ineligibility: list[str] = []
        remaining = round(max(0.0, total_amt - already_refunded), 2)

        if raw["status"] == "refunded" or remaining <= 0.0:
            ineligibility.append(f"already_refunded:{oid}")
        if raw["status"] in {"shipped", "processing"} and triage.intent in {
            "refund_request",
            "damaged_item",
        }:
            ineligibility.append(f"order_not_yet_delivered:{oid}")
        if has_final_sale and (policy is None or not policy.final_sale_refundable):
            ineligibility.append(f"final_sale_non_refundable:{oid}")
        if days_since_delivery is not None and not within_window:
            ineligibility.append(
                f"return_window_expired:{oid}:{days_since_delivery}d>{effective_window}d"
            )
        if policy and remaining > policy.auto_refund_max_usd and triage.intent in {
            "refund_request",
            "multi_order_dispute",
            "damaged_item",
            "policy_exception",
        }:
            ineligibility.append(
                f"order_exceeds_auto_refund_cap:{oid}:${remaining:.2f}>${policy.auto_refund_max_usd:.2f}"
            )

        # Compute recommended credit for billing error or goodwill credit requests
        recommended_credit = 0.0
        if triage.intent == "billing_error" or triage.requests_credit_only:
            if overcharge > 0:
                recommended_credit = overcharge
            elif triage.requested_amount_usd is not None:
                recommended_credit = triage.requested_amount_usd
            elif policy:
                recommended_credit = min(30.0, policy.max_goodwill_credit_usd)

            if policy and recommended_credit > policy.max_goodwill_credit_usd:
                ineligibility.append(
                    f"credit_exceeds_tier_cap:${recommended_credit:.2f}>${policy.max_goodwill_credit_usd:.2f}"
                )
                recommended_credit = 0.0

        eligible_auto_refund = (
            belongs
            and len(ineligibility) == 0
            and within_window
            and remaining > 0
            and (policy is None or remaining <= policy.auto_refund_max_usd)
        )

        return OrderEligibility(
            order_id=oid,
            found=True,
            belongs_to_customer=belongs,
            status=raw["status"],
            total_amount_usd=total_amt,
            billed_amount_usd=billed_amt,
            billing_overcharge_usd=overcharge,
            already_refunded_usd=already_refunded,
            days_since_delivery=days_since_delivery,
            effective_window_days=effective_window,
            within_return_window=within_window,
            has_final_sale_item=has_final_sale,
            has_wrong_item_flag=has_wrong_item,
            tracking_number=raw.get("tracking_number"),
            shipping_carrier=raw.get("shipping_carrier"),
            eligible_for_auto_refund=eligible_auto_refund,
            recommended_refund_usd=remaining if eligible_auto_refund else 0.0,
            recommended_credit_usd=round(recommended_credit, 2),
            ineligibility_reasons=ineligibility,
            product_names=product_names,
        )

    @staticmethod
    def _summarize_lookup(
        customer: CustomerProfileSummary | None,
        policy: PolicySummary | None,
        orders: list[OrderEligibility],
        violations: list[str],
        missing: list[str],
    ) -> str:
        parts = []
        if customer:
            parts.append(f"Customer {customer.customer_id} ({customer.tier}, VIP={customer.vip_flag})")
        else:
            parts.append("Customer unverified")
        if policy:
            parts.append(
                f"Policy {policy.policy_id} (window={policy.return_window_days}d, auto_cap=${policy.auto_refund_max_usd:.0f})"
            )
        if orders:
            parts.append(f"Orders verified: {', '.join(o.order_id for o in orders)}")
        if violations:
            parts.append(f"Violations: {', '.join(violations)}")
        if missing:
            parts.append(f"Missing: {', '.join(missing)}")
        return " | ".join(parts)
