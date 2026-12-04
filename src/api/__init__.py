"""FastAPI REST & MCP JSON-RPC service for the Multi-Agent CRM Resolution Pipeline."""

from src.api.app import app, create_app

__all__ = ["app", "create_app"]
