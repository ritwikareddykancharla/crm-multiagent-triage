"""Model Context Protocol (MCP) JSON-RPC 2.0 server, in-process client, and stdio entrypoint."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from src.crm_db.database import DatabaseManager, create_database_manager
from src.crm_db.seed import seed_enterprise_data
from src.mcp_server.fault_injector import FaultInjector
from src.mcp_server.protocol import (
    IdempotencyConflictError,
    JSONRPCError,
    JSONRPCRequest,
    JSONRPCResponse,
    MCPTimeoutError,
    MCPToolDefinition,
    ToolExecutionError,
)
from src.mcp_server.tools import CRMToolRegistry


class CRMToolServer:
    """MCP JSON-RPC 2.0 server exposing CRM read and idempotent mutating tools."""

    PROTOCOL_VERSION = "2024-11-05"
    SERVER_NAME = "crm-multiagent-mcp-server"
    SERVER_VERSION = "1.0.0"

    def __init__(
        self,
        db_manager: DatabaseManager,
        fault_injector: FaultInjector | None = None,
    ) -> None:
        self.db = db_manager
        self.fault_injector = fault_injector or FaultInjector(timeout_rate=0.0)
        self.registry = CRMToolRegistry(db_manager=db_manager, fault_injector=self.fault_injector)

    def handle_request(self, request: JSONRPCRequest) -> JSONRPCResponse:
        """Process a JSON-RPC 2.0 MCP request envelope."""
        try:
            if request.method == "initialize":
                return JSONRPCResponse(
                    id=request.id,
                    result={
                        "protocolVersion": self.PROTOCOL_VERSION,
                        "serverInfo": {
                            "name": self.SERVER_NAME,
                            "version": self.SERVER_VERSION,
                        },
                        "capabilities": {"tools": {"listChanged": False}},
                    },
                )

            if request.method == "tools/list":
                tools = [t.model_dump() for t in self.registry.list_tools()]
                return JSONRPCResponse(id=request.id, result={"tools": tools})

            if request.method == "tools/call":
                tool_name = str(request.params.get("name", ""))
                arguments = dict(request.params.get("arguments", {}))
                if not tool_name:
                    return JSONRPCResponse(
                        id=request.id,
                        error=JSONRPCError(code=-32602, message="Missing tool name in tools/call"),
                    )
                payload = self.registry.execute_tool(tool_name, arguments)
                return JSONRPCResponse(
                    id=request.id,
                    result={
                        "content": [{"type": "text", "text": json.dumps(payload)}],
                        "structuredContent": payload,
                        "isError": False,
                    },
                )

            return JSONRPCResponse(
                id=request.id,
                error=JSONRPCError(code=-32601, message=f"Method not found: {request.method}"),
            )

        except MCPTimeoutError as exc:
            return JSONRPCResponse(
                id=request.id,
                error=JSONRPCError(
                    code=-32008,
                    message=str(exc),
                    data={
                        "error_type": "MCPTimeoutError",
                        "tool_name": exc.tool_name,
                        "phase": exc.phase,
                        "idempotency_key": exc.idempotency_key,
                    },
                ),
            )
        except IdempotencyConflictError as exc:
            return JSONRPCResponse(
                id=request.id,
                error=JSONRPCError(
                    code=-32009,
                    message=str(exc),
                    data={
                        "error_type": "IdempotencyConflictError",
                        "key": exc.key,
                        "tool_name": exc.tool_name,
                    },
                ),
            )
        except ToolExecutionError as exc:
            return JSONRPCResponse(
                id=request.id,
                error=JSONRPCError(
                    code=-32000,
                    message=str(exc),
                    data={"error_type": "ToolExecutionError"},
                ),
            )


class MCPClient:
    """Typed in-process MCP JSON-RPC 2.0 client for agent tool invocations."""

    def __init__(self, server: CRMToolServer) -> None:
        self.server = server
        self._initialized = False

    def initialize(self) -> dict[str, Any]:
        req = JSONRPCRequest(id=f"init-{uuid.uuid4().hex[:6]}", method="initialize")
        resp = self.server.handle_request(req)
        if resp.error:
            raise ToolExecutionError(resp.error.message)
        self._initialized = True
        return resp.result or {}

    def list_tools(self) -> list[MCPToolDefinition]:
        req = JSONRPCRequest(id=f"list-{uuid.uuid4().hex[:6]}", method="tools/list")
        resp = self.server.handle_request(req)
        if resp.error:
            raise ToolExecutionError(resp.error.message)
        raw_tools = (resp.result or {}).get("tools", [])
        return [MCPToolDefinition.model_validate(t) for t in raw_tools]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Invoke an MCP tool through the JSON-RPC 2.0 envelope and unpack structuredContent."""
        if not self._initialized:
            self.initialize()

        req = JSONRPCRequest(
            id=f"call-{uuid.uuid4().hex[:8]}",
            method="tools/call",
            params={"name": name, "arguments": arguments},
        )
        resp = self.server.handle_request(req)
        if resp.error is not None:
            data = resp.error.data or {}
            err_type = data.get("error_type")
            if err_type == "MCPTimeoutError":
                raise MCPTimeoutError(
                    tool_name=str(data.get("tool_name", name)),
                    phase=str(data.get("phase", "unknown")),
                    idempotency_key=data.get("idempotency_key"),
                    message=resp.error.message,
                )
            if err_type == "IdempotencyConflictError":
                raise IdempotencyConflictError(
                    key=str(data.get("key", "")),
                    tool_name=str(data.get("tool_name", name)),
                )
            raise ToolExecutionError(resp.error.message)

        result = resp.result or {}
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        content = result.get("content", [])
        if content and isinstance(content[0], dict) and "text" in content[0]:
            return json.loads(content[0]["text"])
        return {}


async def _run_stdio_mcp_server() -> None:
    """Run an official MCP SDK stdio server exposing all CRM tools."""
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import TextContent, Tool

    from src.config import get_settings

    settings = get_settings()
    db_manager = create_database_manager(settings.database_url)
    with db_manager.session() as session:
        seed_enterprise_data(session)

    fault_injector = FaultInjector(
        timeout_rate=settings.mcp_timeout_rate,
        seed=settings.mcp_fault_seed,
    )
    crm_server = CRMToolServer(db_manager=db_manager, fault_injector=fault_injector)
    mcp_app = Server(CRMToolServer.SERVER_NAME)

    @mcp_app.list_tools()
    async def list_tools() -> list[Tool]:
        return [
            Tool(
                name=t.name,
                description=t.description,
                inputSchema=t.inputSchema,
            )
            for t in crm_server.registry.list_tools()
        ]

    @mcp_app.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any] | None) -> list[TextContent]:
        payload = crm_server.registry.execute_tool(name, arguments or {})
        return [TextContent(type="text", text=json.dumps(payload, indent=2))]

    async with stdio_server() as (read_stream, write_stream):
        await mcp_app.run(
            read_stream,
            write_stream,
            mcp_app.create_initialization_options(),
        )


if __name__ == "__main__":
    asyncio.run(_run_stdio_mcp_server())
