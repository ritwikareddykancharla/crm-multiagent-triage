"""Agent 1: Scoped Intent & Tier Triage Agent."""

from __future__ import annotations

import json
import re

from src.agents.llm_provider import BaseLLMProvider
from src.agents.schemas import IntentType, SentimentType, TicketInput, TriageHandoff
from src.mcp_server.server import MCPClient
from src.telemetry.tracer import TraceContext

ORDER_ID_RE = re.compile(r"\bORD-\d{4,6}\b", re.IGNORECASE)
CUST_ID_RE = re.compile(r"\bCUST-\d{4,6}\b", re.IGNORECASE)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
DOLLAR_RE = re.compile(r"\$\s*(\d+(?:,\d{3})*(?:\.\d{1,2})?)")

ANGRY_KEYWORDS = (
    "unacceptable",
    "furious",
    "outraged",
    "cancel my contract",
    "canceling our contract",
    "cancelling our contract",
    "chargeback",
    "dispute with my bank",
    "lawyer",
    "legal action",
    "attorney",
    "executive",
    "ceo",
    "ridiculous",
    "worst service",
    "terrible",
    "competitor",
    "escalate immediately",
    "switching to",
    "breach of sla",
)

FRUSTRATED_KEYWORDS = (
    "frustrated",
    "disappointed",
    "still waiting",
    "delayed",
    "again",
    "not happy",
    "unhappy",
    "annoyed",
)

DAMAGED_KEYWORDS = (
    "damaged",
    "broken",
    "cracked",
    "defective",
    "shattered",
    "dead on arrival",
    "doa",
    "malfunctioning",
    "dented",
)

WRONG_ITEM_KEYWORDS = (
    "wrong item",
    "wrong items",
    "wrong model",
    "wrong adapter",
    "wrong voltage",
    "wrong product",
    "swapped",
    "received the wrong",
    "sent me the wrong",
    "mixed up",
)

BILLING_KEYWORDS = (
    "overcharged",
    "overcharge",
    "double charged",
    "double-charged",
    "billing error",
    "invoice error",
    "charged twice",
    "extra fee",
    "duplicate fee",
    "duplicate charge",
    "surcharge",
)

CREDIT_KEYWORDS = (
    "goodwill credit",
    "account credit",
    "store credit",
    "credit for the delay",
    "shipping delay credit",
    "partial credit",
    "credit my account",
)

EXCEPTION_KEYWORDS = (
    "exception",
    "waive the policy",
    "past the return window",
    "outside the return window",
    "even though it's final sale",
    "final sale",
    "special approval",
    "override",
)

INQUIRY_KEYWORDS = (
    "where is my order",
    "tracking number",
    "shipping status",
    "order status",
    "when will my order arrive",
    "what is my return window",
    "what is our refund policy",
    "policy details",
    "check the status",
)

REFUND_KEYWORDS = (
    "refund",
    "return",
    "money back",
    "reimburse",
    "reimbursement",
)

TRIAGE_SYSTEM_PROMPT = (
    "You are Agent 1 (Intent & Tier Triage). Classify contact-center ticket intent, "
    "sentiment, escalation risk, customer identifiers, and missing required fields. "
    "Return compact structured JSON only."
)


class IntentTierTriageAgent:
    """Scoped Agent 1: extracts structured intent, sentiment, tier, and missing fields."""

    name = "triage_agent"

    def __init__(self, mcp_client: MCPClient, llm: BaseLLMProvider) -> None:
        self.mcp = mcp_client
        self.llm = llm

    def run(self, ticket: TicketInput, trace: TraceContext) -> TriageHandoff:
        with trace.span("agent.triage", kind="agent", agent_name=self.name):
            full_text = f"{ticket.subject}\n{ticket.message}".strip()
            lower = full_text.lower()

            # 1. Extract identifiers deterministically (never hallucinate IDs)
            extracted_orders = self._extract_order_ids(ticket, full_text)
            customer_id = ticket.customer_id
            if not customer_id:
                m_cust = CUST_ID_RE.search(full_text)
                if m_cust:
                    customer_id = m_cust.group(0).upper()

            customer_email = ticket.customer_email
            if not customer_email:
                m_email = EMAIL_RE.search(full_text)
                if m_email:
                    customer_email = m_email.group(0).lower()

            requested_amount = self._extract_dollar_amount(full_text)

            # 2. Sentiment & escalation risk scoring
            sentiment, risk_score = self._score_sentiment(lower)

            # 3. Intent classification
            mentions_damaged = any(k in lower for k in DAMAGED_KEYWORDS)
            mentions_wrong_item = any(k in lower for k in WRONG_ITEM_KEYWORDS)
            mentions_billing = any(k in lower for k in BILLING_KEYWORDS)
            requests_credit_only = any(k in lower for k in CREDIT_KEYWORDS)
            mentions_exception = any(k in lower for k in EXCEPTION_KEYWORDS)
            mentions_inquiry = any(k in lower for k in INQUIRY_KEYWORDS)
            mentions_refund = any(k in lower for k in REFUND_KEYWORDS)

            intent = self._classify_intent(
                extracted_orders=extracted_orders,
                sentiment=sentiment,
                risk_score=risk_score,
                mentions_damaged=mentions_damaged,
                mentions_wrong_item=mentions_wrong_item,
                mentions_billing=mentions_billing,
                requests_credit_only=requests_credit_only,
                mentions_exception=mentions_exception,
                mentions_inquiry=mentions_inquiry,
                mentions_refund=mentions_refund,
            )

            # 4. Resolve customer tier via scoped MCP read tool if identifier is available
            customer_tier = None
            vip_flag = False
            if customer_id or customer_email:
                with trace.span(
                    "mcp.get_customer_profile",
                    kind="mcp_tool",
                    agent_name=self.name,
                    attributes={"customer_id": customer_id, "email": customer_email},
                ):
                    profile_resp = self.mcp.call_tool(
                        "get_customer_profile",
                        {
                            k: v
                            for k, v in {
                                "customer_id": customer_id,
                                "email": customer_email,
                            }.items()
                            if v is not None
                        },
                    )
                if profile_resp.get("found") and profile_resp.get("customer"):
                    cust = profile_resp["customer"]
                    customer_id = cust["customer_id"]
                    customer_email = cust["email"]
                    customer_tier = cust["tier"]
                    vip_flag = bool(cust["vip_flag"])
                    if vip_flag and sentiment in {"angry", "urgent_angry"}:
                        risk_score = min(1.0, round(max(risk_score, 0.90), 2))

            # 5. Detect missing required identifiers
            missing_fields: list[str] = []
            order_required = intent in {
                "refund_request",
                "multi_order_dispute",
                "damaged_item",
                "billing_error",
                "policy_exception",
            }
            if not customer_id and not customer_email and not extracted_orders:
                missing_fields.append("customer_identifier")
            if order_required and not extracted_orders:
                missing_fields.append("order_id")
            if intent == "account_inquiry" and not customer_id and not customer_email and not extracted_orders:
                if "customer_identifier" not in missing_fields:
                    missing_fields.append("customer_identifier")

            needs_clarification = bool(missing_fields) and not (
                intent == "angry_escalation" and customer_id is not None
            )

            key_facts = self._build_key_facts(
                intent=intent,
                sentiment=sentiment,
                customer_tier=customer_tier,
                extracted_orders=extracted_orders,
                requested_amount=requested_amount,
                mentions_damaged=mentions_damaged,
                mentions_wrong_item=mentions_wrong_item,
                mentions_billing=mentions_billing,
                requests_credit_only=requests_credit_only,
                mentions_exception=mentions_exception,
            )

            handoff = TriageHandoff(
                ticket_id=ticket.ticket_id,
                intent=intent,
                sentiment=sentiment,
                escalation_risk_score=risk_score,
                customer_id=customer_id,
                customer_email=customer_email,
                customer_tier=customer_tier,
                vip_flag=vip_flag,
                extracted_order_ids=extracted_orders,
                requested_amount_usd=requested_amount,
                requests_credit_only=requests_credit_only,
                mentions_damaged=mentions_damaged,
                mentions_wrong_item=mentions_wrong_item,
                mentions_policy_exception=mentions_exception,
                missing_fields=missing_fields,
                needs_clarification=needs_clarification,
                key_facts=key_facts,
            )

            # Record compact LLM triage classification telemetry (scoped prompt only!)
            user_prompt = f"Subject: {ticket.subject}\nChannel: {ticket.channel}\nMessage: {ticket.message}"
            llm_resp = self.llm.complete(
                system_prompt=TRIAGE_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                model_tier="fast",
                deterministic_output=json.dumps(handoff.model_dump(exclude_none=True)),
            )
            trace.record_llm_usage(
                agent_name=self.name,
                step_name="llm.triage_classify",
                model=llm_resp.model,
                prompt_tokens=llm_resp.prompt_tokens,
                completion_tokens=llm_resp.completion_tokens,
                duration_ms=llm_resp.duration_ms,
                attributes={"intent": intent, "sentiment": sentiment, "tier": customer_tier},
            )
            trace.record_event(
                name="handoff.triage_to_lookup",
                kind="handoff",
                agent_name=self.name,
                attributes={
                    "intent": intent,
                    "order_ids": extracted_orders,
                    "missing_fields": missing_fields,
                    "raw_transcript_dropped": True,
                },
            )
            return handoff

    @staticmethod
    def _extract_order_ids(ticket: TicketInput, full_text: str) -> list[str]:
        seen: list[str] = []
        for oid in ticket.order_ids:
            norm = oid.strip().upper()
            if norm and norm not in seen:
                seen.append(norm)
        for match in ORDER_ID_RE.findall(full_text):
            norm = match.upper()
            if norm not in seen:
                seen.append(norm)
        return seen

    @staticmethod
    def _extract_dollar_amount(full_text: str) -> float | None:
        m = DOLLAR_RE.search(full_text)
        if not m:
            return None
        try:
            return round(float(m.group(1).replace(",", "")), 2)
        except ValueError:
            return None

    @staticmethod
    def _score_sentiment(lower: str) -> tuple[SentimentType, float]:
        angry_hits = sum(1 for k in ANGRY_KEYWORDS if k in lower)
        frustrated_hits = sum(1 for k in FRUSTRATED_KEYWORDS if k in lower)
        exclamations = lower.count("!")
        if angry_hits >= 2 or any(
            k in lower
            for k in (
                "lawyer",
                "legal action",
                "attorney",
                "chargeback",
                "cancel my contract",
                "canceling our contract",
                "cancelling our contract",
                "breach of sla",
            )
        ):
            return "urgent_angry", 0.95
        if angry_hits >= 1 or (frustrated_hits >= 2 and exclamations >= 2):
            return "angry", 0.80
        if frustrated_hits >= 1 or exclamations >= 2:
            return "frustrated", 0.45
        return "calm", 0.15

    @staticmethod
    def _classify_intent(
        extracted_orders: list[str],
        sentiment: SentimentType,
        risk_score: float,
        mentions_damaged: bool,
        mentions_wrong_item: bool,
        mentions_billing: bool,
        requests_credit_only: bool,
        mentions_exception: bool,
        mentions_inquiry: bool,
        mentions_refund: bool,
    ) -> IntentType:
        if len(extracted_orders) >= 2 and (mentions_wrong_item or mentions_damaged or mentions_refund):
            return "multi_order_dispute"
        if sentiment in {"angry", "urgent_angry"} and risk_score >= 0.80 and not mentions_billing:
            return "angry_escalation"
        if mentions_billing:
            return "billing_error"
        if mentions_exception:
            return "policy_exception"
        if mentions_damaged:
            return "damaged_item"
        if requests_credit_only and not mentions_refund:
            return "billing_error"
        if mentions_inquiry and not mentions_refund and not mentions_damaged:
            return "account_inquiry"
        if mentions_wrong_item:
            return "multi_order_dispute" if len(extracted_orders) >= 2 else "refund_request"
        if mentions_refund:
            return "refund_request"
        return "account_inquiry"

    @staticmethod
    def _build_key_facts(
        intent: str,
        sentiment: str,
        customer_tier: str | None,
        extracted_orders: list[str],
        requested_amount: float | None,
        mentions_damaged: bool,
        mentions_wrong_item: bool,
        mentions_billing: bool,
        requests_credit_only: bool,
        mentions_exception: bool,
    ) -> list[str]:
        facts = [f"intent={intent}", f"sentiment={sentiment}"]
        if customer_tier:
            facts.append(f"tier={customer_tier}")
        if extracted_orders:
            facts.append(f"orders={','.join(extracted_orders)}")
        if requested_amount is not None:
            facts.append(f"mentioned_amount=${requested_amount:.2f}")
        if mentions_damaged:
            facts.append("item_reported_damaged")
        if mentions_wrong_item:
            facts.append("wrong_item_shipped")
        if mentions_billing:
            facts.append("billing_discrepancy_reported")
        if requests_credit_only:
            facts.append("credit_requested")
        if mentions_exception:
            facts.append("explicit_policy_exception_requested")
        return facts
