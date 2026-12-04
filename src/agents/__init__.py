"""Scoped Multi-Agent CRM Orchestration and Monolithic Baseline."""

from src.agents.llm_provider import (
    BaseLLMProvider,
    DeterministicEngineProvider,
    create_llm_provider,
)
from src.agents.lookup import KnowledgeOrderLookupAgent
from src.agents.monolithic_baseline import MonolithicBaselineAgent
from src.agents.orchestrator import MultiAgentCRMOrchestrator
from src.agents.resolver import ActionEscalationAgent
from src.agents.schemas import (
    CustomerProfileSummary,
    LookupHandoff,
    OrderEligibility,
    PolicySummary,
    ResolutionResult,
    TicketInput,
    TriageHandoff,
)
from src.agents.triage import IntentTierTriageAgent

__all__ = [
    "ActionEscalationAgent",
    "BaseLLMProvider",
    "CustomerProfileSummary",
    "DeterministicEngineProvider",
    "IntentTierTriageAgent",
    "KnowledgeOrderLookupAgent",
    "LookupHandoff",
    "MonolithicBaselineAgent",
    "MultiAgentCRMOrchestrator",
    "OrderEligibility",
    "PolicySummary",
    "ResolutionResult",
    "TicketInput",
    "TriageHandoff",
    "create_llm_provider",
]
