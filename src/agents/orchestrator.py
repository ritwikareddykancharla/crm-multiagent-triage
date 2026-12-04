"""Scoped Multi-Agent Orchestrator chaining Triage -> Lookup -> Resolver with typed handoffs."""

from __future__ import annotations

from datetime import datetime

from src.agents.llm_provider import BaseLLMProvider, DeterministicEngineProvider
from src.agents.lookup import KnowledgeOrderLookupAgent
from src.agents.resolver import ActionEscalationAgent
from src.agents.schemas import ResolutionResult, TicketInput
from src.agents.triage import IntentTierTriageAgent
from src.config import REFERENCE_NOW
from src.mcp_server.server import MCPClient
from src.telemetry.tracer import TelemetryStore, TraceContext


class MultiAgentCRMOrchestrator:
    """Orchestrates the 3 strictly scoped contact-center agents over typed Pydantic handoffs."""

    def __init__(
        self,
        mcp_client: MCPClient,
        telemetry_store: TelemetryStore | None = None,
        llm_provider: BaseLLMProvider | None = None,
        reference_now: datetime | None = None,
        max_retries: int = 4,
        retry_backoff_base_ms: float = 2.0,
    ) -> None:
        self.mcp = mcp_client
        self.telemetry = telemetry_store or TelemetryStore()
        self.llm = llm_provider or DeterministicEngineProvider()
        self.triage_agent = IntentTierTriageAgent(mcp_client=mcp_client, llm=self.llm)
        self.lookup_agent = KnowledgeOrderLookupAgent(
            mcp_client=mcp_client,
            llm=self.llm,
            reference_now=reference_now or REFERENCE_NOW,
        )
        self.resolver_agent = ActionEscalationAgent(
            mcp_client=mcp_client,
            llm=self.llm,
            max_retries=max_retries,
            retry_backoff_base_ms=retry_backoff_base_ms,
        )

    def resolve_ticket(self, ticket: TicketInput) -> ResolutionResult:
        """Execute Triage -> Lookup -> Action & Escalation with end-to-end observability."""
        trace = TraceContext(
            ticket_id=ticket.ticket_id,
            pipeline="scoped_multi_agent",
            store=self.telemetry,
        )

        # Agent 1: Intent & Tier Triage -> TriageHandoff (drops raw transcript)
        triage_handoff = self.triage_agent.run(ticket, trace)

        # Agent 2: Knowledge & Order Lookup -> LookupHandoff (MCP read-only tools)
        lookup_handoff = self.lookup_agent.run(triage_handoff, trace)

        # Agent 3: Action & Escalation -> ResolutionResult (idempotent MCP mutating tools)
        result = self.resolver_agent.run(triage_handoff, lookup_handoff, trace)

        finished_trace = trace.finish(
            decision=result.decision,
            metadata={
                "intent": result.intent,
                "sentiment": result.sentiment,
                "customer_tier": result.customer_tier,
                "escalated": result.escalated,
                "refund_issued_usd": result.refund_issued_usd,
                "credit_issued_usd": result.credit_issued_usd,
            },
        )
        result.total_tokens = finished_trace.total_tokens
        result.total_cost_usd = finished_trace.total_cost_usd
        result.latency_ms = finished_trace.duration_ms
        return result
