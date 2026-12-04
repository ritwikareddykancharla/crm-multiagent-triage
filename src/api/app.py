"""FastAPI application exposing ticket resolution, telemetry, MCP JSON-RPC, and benchmark reports."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from src.agents.llm_provider import create_llm_provider
from src.agents.monolithic_baseline import MonolithicBaselineAgent
from src.agents.orchestrator import MultiAgentCRMOrchestrator
from src.agents.schemas import ResolutionResult, TicketInput
from src.config import Settings, get_settings
from src.crm_db.database import DatabaseManager, create_database_manager
from src.crm_db.models import AccountCredit, Customer, Refund, Ticket
from src.crm_db.seed import seed_enterprise_data
from src.mcp_server.fault_injector import FaultInjector
from src.mcp_server.protocol import JSONRPCRequest
from src.mcp_server.server import CRMToolServer, MCPClient
from src.telemetry.tracer import TelemetryStore

REPORT_PATH = Path(__file__).resolve().parent.parent.parent / "reports" / "eval_report.json"


class ResolveTicketRequest(BaseModel):
    """HTTP payload for `/api/v1/tickets/resolve`."""

    ticket_id: str | None = None
    customer_id: str | None = None
    customer_email: str | None = None
    order_ids: list[str] = Field(default_factory=list)
    subject: str = "Customer Support Request"
    message: str = Field(..., min_length=2)
    channel: str = "chat"
    pipeline: Literal["scoped_multi_agent", "monolithic_baseline"] = "scoped_multi_agent"
    timeout_rate: float | None = Field(default=None, ge=0.0, le=0.8)


class AppRuntime:
    """Container holding live DB, MCP server, orchestrator, and telemetry store."""

    def __init__(
        self,
        settings: Settings,
        db_manager: DatabaseManager | None = None,
    ) -> None:
        self.settings = settings
        self.db = db_manager or create_database_manager(settings.database_url)
        with self.db.session() as session:
            seed_enterprise_data(session)

        self.fault_injector = FaultInjector(
            timeout_rate=settings.mcp_timeout_rate,
            seed=settings.mcp_fault_seed,
        )
        self.mcp_server = CRMToolServer(db_manager=self.db, fault_injector=self.fault_injector)
        self.mcp_client = MCPClient(self.mcp_server)
        self.telemetry = TelemetryStore(
            max_traces=500,
            langfuse_public_key=settings.langfuse_public_key,
            langfuse_secret_key=settings.langfuse_secret_key,
            langfuse_host=settings.langfuse_host,
        )
        self.llm = create_llm_provider(settings)


def create_app(
    settings: Settings | None = None,
    db_manager: DatabaseManager | None = None,
) -> FastAPI:
    """Factory creating a fully wired FastAPI instance (cleanly testable with in-memory SQLite)."""
    cfg = settings or get_settings()
    runtime = AppRuntime(settings=cfg, db_manager=db_manager)

    fastapi_app = FastAPI(
        title="Multi-Agent CRM & Contact-Center Resolution Pipeline",
        version="1.0.0",
        description=(
            "Scoped 3-agent CRM resolution pipeline (Triage -> Lookup -> Action/Escalation) "
            "over idempotent MCP tools with chaos timeout fault injection and LangFuse-style observability."
        ),
    )
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    fastapi_app.state.runtime = runtime

    @fastapi_app.get("/health")
    def health() -> dict[str, Any]:
        db_ok = runtime.db.healthcheck()
        return {
            "status": "ok" if db_ok else "degraded",
            "service": cfg.app_name,
            "database_healthy": db_ok,
            "llm_provider": runtime.llm.provider_name,
            "mcp_tools_registered": len(runtime.mcp_server.registry.list_tools()),
            "default_timeout_rate": runtime.fault_injector.timeout_rate,
        }

    @fastapi_app.post("/api/v1/tickets/resolve", response_model=ResolutionResult)
    def resolve_ticket(payload: ResolveTicketRequest) -> ResolutionResult:
        ticket_id = payload.ticket_id or f"TKT-{uuid.uuid4().hex[:8].upper()}"
        ticket_input = TicketInput(
            ticket_id=ticket_id,
            customer_id=payload.customer_id,
            customer_email=payload.customer_email,
            order_ids=payload.order_ids,
            subject=payload.subject,
            message=payload.message,
            channel=payload.channel,
        )

        # Optionally apply per-request chaos timeout rate without mutating global default permanently
        prev_rate = runtime.fault_injector.timeout_rate
        if payload.timeout_rate is not None:
            runtime.fault_injector.timeout_rate = payload.timeout_rate
        try:
            if payload.pipeline == "monolithic_baseline":
                agent = MonolithicBaselineAgent(
                    mcp_client=runtime.mcp_client,
                    telemetry_store=runtime.telemetry,
                    llm_provider=runtime.llm,
                    reference_now=cfg.current_time(),
                )
                return agent.resolve_ticket(ticket_input)

            orchestrator = MultiAgentCRMOrchestrator(
                mcp_client=runtime.mcp_client,
                telemetry_store=runtime.telemetry,
                llm_provider=runtime.llm,
                reference_now=cfg.current_time(),
                max_retries=cfg.max_mutation_retries,
                retry_backoff_base_ms=cfg.retry_backoff_base_ms,
            )
            return orchestrator.resolve_ticket(ticket_input)
        finally:
            runtime.fault_injector.timeout_rate = prev_rate

    @fastapi_app.get("/api/v1/tickets/{ticket_id}")
    def get_ticket(ticket_id: str) -> dict[str, Any]:
        with runtime.db.session() as session:
            ticket = session.get(Ticket, ticket_id)
            if ticket is None:
                raise HTTPException(status_code=404, detail=f"Ticket '{ticket_id}' not found")
            refunds = (
                list(session.scalars(select(Refund).where(Refund.order_id == ticket.order_id)))
                if ticket.order_id
                else []
            )
            credits = (
                list(
                    session.scalars(
                        select(AccountCredit).where(AccountCredit.customer_id == ticket.customer_id)
                    )
                )
                if ticket.customer_id
                else []
            )
            trace = runtime.telemetry.get_by_ticket(ticket_id)
            return {
                "ticket": {
                    "ticket_id": ticket.ticket_id,
                    "customer_id": ticket.customer_id,
                    "order_id": ticket.order_id,
                    "subject": ticket.subject,
                    "status": ticket.status,
                    "priority": ticket.priority,
                    "assigned_queue": ticket.assigned_queue,
                    "resolution_summary": ticket.resolution_summary,
                    "escalation_reason": ticket.escalation_reason,
                },
                "refunds": [
                    {
                        "refund_id": r.refund_id,
                        "order_id": r.order_id,
                        "amount_usd": r.amount_usd,
                        "status": r.status,
                        "idempotency_key": r.idempotency_key,
                    }
                    for r in refunds
                ],
                "credits": [
                    {
                        "credit_id": c.credit_id,
                        "order_id": c.order_id,
                        "amount_usd": c.amount_usd,
                        "status": c.status,
                        "idempotency_key": c.idempotency_key,
                    }
                    for c in credits
                ],
                "trace": trace.model_dump() if trace else None,
            }

    @fastapi_app.get("/api/v1/metrics/cost-summary")
    def metrics_cost_summary(
        pipeline: str | None = Query(default=None),
    ) -> dict[str, Any]:
        summary = runtime.telemetry.cost_summary(pipeline=pipeline)
        summary["fault_injector"] = {
            "total_mutating_calls": runtime.fault_injector.stats.total_mutating_calls,
            "injected_pre_commit_timeouts": runtime.fault_injector.stats.injected_pre_commit_timeouts,
            "injected_post_commit_timeouts": runtime.fault_injector.stats.injected_post_commit_timeouts,
            "idempotent_replays": runtime.fault_injector.stats.idempotent_replays,
        }
        return summary

    @fastapi_app.get("/api/v1/traces")
    def list_traces(
        limit: int = Query(default=30, ge=1, le=200),
        pipeline: str | None = Query(default=None),
    ) -> dict[str, Any]:
        traces = runtime.telemetry.list_traces(limit=limit, pipeline=pipeline)
        return {
            "count": len(traces),
            "traces": [t.model_dump() for t in traces],
        }

    @fastapi_app.get("/api/v1/benchmarks/latest")
    def latest_benchmark() -> dict[str, Any]:
        if REPORT_PATH.exists():
            return json.loads(REPORT_PATH.read_text(encoding="utf-8"))
        from eval.run_benchmark import run_benchmark

        return run_benchmark(timeout_rate=0.15, seed=42, report_path=REPORT_PATH)

    @fastapi_app.get("/api/v1/customers")
    def list_customers() -> dict[str, Any]:
        with runtime.db.session() as session:
            customers = list(
                session.scalars(select(Customer).options(selectinload(Customer.orders)))
            )
            return {
                "count": len(customers),
                "customers": [
                    {
                        "customer_id": c.customer_id,
                        "full_name": c.full_name,
                        "email": c.email,
                        "tier": c.tier,
                        "vip_flag": c.vip_flag,
                        "prior_refunds_90d": c.prior_refunds_90d,
                        "orders": [
                            {
                                "order_id": o.order_id,
                                "status": o.status,
                                "total_amount_usd": o.total_amount_usd,
                                "billed_amount_usd": o.billed_amount_usd,
                            }
                            for o in c.orders
                        ],
                    }
                    for c in customers
                ],
            }

    @fastapi_app.post("/api/v1/mcp/rpc")
    def mcp_rpc(req: JSONRPCRequest) -> dict[str, Any]:
        resp = runtime.mcp_server.handle_request(req)
        return resp.model_dump(exclude_none=True)

    return fastapi_app


app = create_app()
