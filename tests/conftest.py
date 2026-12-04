"""Shared Pytest fixtures providing isolated seeded DBs, MCP server/client, and FastAPI TestClient."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.agents.orchestrator import MultiAgentCRMOrchestrator
from src.api.app import create_app
from src.config import Settings
from src.crm_db.database import DatabaseManager
from src.crm_db.seed import seed_enterprise_data
from src.mcp_server.fault_injector import FaultInjector
from src.mcp_server.server import CRMToolServer, MCPClient
from src.telemetry.tracer import TelemetryStore


@pytest.fixture()
def seeded_db() -> DatabaseManager:
    db = DatabaseManager("sqlite:///:memory:")
    db.init_schema()
    with db.session() as session:
        seed_enterprise_data(session)
    return db


@pytest.fixture()
def mcp_client(seeded_db: DatabaseManager) -> MCPClient:
    server = CRMToolServer(db_manager=seeded_db, fault_injector=FaultInjector(timeout_rate=0.0))
    return MCPClient(server)


@pytest.fixture()
def orchestrator(mcp_client: MCPClient) -> MultiAgentCRMOrchestrator:
    return MultiAgentCRMOrchestrator(
        mcp_client=mcp_client,
        telemetry_store=TelemetryStore(),
        retry_backoff_base_ms=0.0,
    )


@pytest.fixture()
def api_client(seeded_db: DatabaseManager) -> TestClient:
    settings = Settings(
        database_url="sqlite:///:memory:",
        mcp_timeout_rate=0.0,
        retry_backoff_base_ms=0.0,
        llm_provider="deterministic",
    )
    app = create_app(settings=settings, db_manager=seeded_db)
    return TestClient(app)
