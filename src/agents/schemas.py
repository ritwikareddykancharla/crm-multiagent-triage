"""Strictly typed Pydantic v2 handoff contracts passed between scoped agents.

Design invariant: raw unbounded chat transcripts are NEVER forwarded across agent hops;
each agent passes only its typed structured handoff model to the next stage.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

IntentType = Literal[
    "refund_request",
    "multi_order_dispute",
    "damaged_item",
    "billing_error",
    "account_inquiry",
    "policy_exception",
    "angry_escalation",
]

SentimentType = Literal["calm", "frustrated", "angry", "urgent_angry"]

DecisionType = Literal[
    "auto_refund",
    "partial_credit",
    "request_info",
    "escalate_tier2",
    "info_resolved",
]


class TicketInput(BaseModel):
    """Incoming contact-center ticket payload."""

    ticket_id: str = Field(..., min_length=2)
    customer_id: str | None = None
    customer_email: str | None = None
    order_ids: list[str] = Field(default_factory=list)
    subject: str = "Customer Support Request"
    message: str = Field(..., min_length=2)
    channel: str = "chat"


class TriageHandoff(BaseModel):
    """Compact typed handoff emitted by Agent 1 (Intent & Tier Triage) -> Agent 2 (Lookup)."""

    ticket_id: str
    intent: IntentType
    sentiment: SentimentType
    escalation_risk_score: float = Field(..., ge=0.0, le=1.0)
    customer_id: str | None = None
    customer_email: str | None = None
    customer_tier: Literal["standard", "gold", "enterprise"] | None = None
    vip_flag: bool = False
    extracted_order_ids: list[str] = Field(default_factory=list)
    requested_amount_usd: float | None = None
    requests_credit_only: bool = False
    mentions_damaged: bool = False
    mentions_wrong_item: bool = False
    mentions_policy_exception: bool = False
    missing_fields: list[str] = Field(default_factory=list)
    needs_clarification: bool = False
    key_facts: list[str] = Field(default_factory=list)


class CustomerProfileSummary(BaseModel):
    """Scoped customer fields needed for policy and resolution decisions."""

    customer_id: str
    email: str
    full_name: str
    company_name: str | None = None
    tier: Literal["standard", "gold", "enterprise"]
    lifetime_value_usd: float
    prior_refunds_90d: int
    vip_flag: bool


class PolicySummary(BaseModel):
    """Active versioned tier refund policy rules."""

    policy_id: str
    version: str
    tier: Literal["standard", "gold", "enterprise"]
    return_window_days: int
    damaged_item_bonus_days: int
    auto_refund_max_usd: float
    max_goodwill_credit_usd: float
    max_refunds_90d_auto: int
    final_sale_refundable: bool
    vip_auto_escalate_on_angry: bool


class OrderEligibility(BaseModel):
    """Per-order policy evaluation computed by Agent 2 (Knowledge & Order Lookup)."""

    order_id: str
    found: bool
    belongs_to_customer: bool = True
    status: str = "unknown"
    total_amount_usd: float = 0.0
    billed_amount_usd: float = 0.0
    billing_overcharge_usd: float = 0.0
    already_refunded_usd: float = 0.0
    days_since_delivery: int | None = None
    effective_window_days: int = 30
    within_return_window: bool = False
    has_final_sale_item: bool = False
    has_wrong_item_flag: bool = False
    tracking_number: str | None = None
    shipping_carrier: str | None = None
    eligible_for_auto_refund: bool = False
    recommended_refund_usd: float = 0.0
    recommended_credit_usd: float = 0.0
    ineligibility_reasons: list[str] = Field(default_factory=list)
    product_names: list[str] = Field(default_factory=list)


class LookupHandoff(BaseModel):
    """Compact typed handoff emitted by Agent 2 (Lookup) -> Agent 3 (Action & Escalation)."""

    ticket_id: str
    customer_profile: CustomerProfileSummary | None = None
    policy: PolicySummary | None = None
    orders: list[OrderEligibility] = Field(default_factory=list)
    prior_tickets_count: int = 0
    total_eligible_refund_usd: float = 0.0
    total_requested_refund_usd: float = 0.0
    eligible_credit_usd: float = 0.0
    exceeds_tier_refund_cap: bool = False
    exceeds_90d_refund_limit: bool = False
    policy_violations: list[str] = Field(default_factory=list)
    lookup_complete: bool = True
    missing_info_reasons: list[str] = Field(default_factory=list)
    dispute_summary: str = ""


class ResolutionResult(BaseModel):
    """Final structured output emitted by Agent 3 (Action & Escalation)."""

    ticket_id: str
    pipeline: str = "scoped_multi_agent"
    decision: DecisionType
    intent: IntentType
    sentiment: SentimentType
    customer_id: str | None = None
    customer_tier: str | None = None
    order_ids_verified: list[str] = Field(default_factory=list)
    refund_issued_usd: float = 0.0
    credit_issued_usd: float = 0.0
    refund_ids: list[str] = Field(default_factory=list)
    credit_ids: list[str] = Field(default_factory=list)
    escalated: bool = False
    escalation_reason: str | None = None
    assigned_queue: str = "tier1_automated"
    ticket_status: str = "resolved"
    customer_response: str
    audit_summary: str
    trace_id: str
    idempotency_keys_used: list[str] = Field(default_factory=list)
    retries_performed: int = 0
    timeouts_encountered: int = 0
    idempotent_replays: int = 0
    triage_handoff: TriageHandoff | None = None
    lookup_handoff: LookupHandoff | None = None
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    latency_ms: float = 0.0
