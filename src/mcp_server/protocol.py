"""JSON-RPC 2.0 and Model Context Protocol (MCP) envelope definitions and exceptions."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class MCPTimeoutError(TimeoutError):
    """Raised when a simulated or real transport timeout interrupts an MCP tool call."""

    def __init__(
        self,
        tool_name: str,
        phase: str,
        idempotency_key: str | None = None,
        message: str | None = None,
    ) -> None:
        self.tool_name = tool_name
        self.phase = phase  # pre_commit | post_commit
        self.idempotency_key = idempotency_key
        msg = (
            message
            or f"MCP tool '{tool_name}' timed out ({phase}) [idempotency_key={idempotency_key}]"
        )
        super().__init__(msg)


class IdempotencyConflictError(ValueError):
    """Raised when an idempotency key is reused with a different request payload."""

    def __init__(self, key: str, tool_name: str) -> None:
        self.key = key
        self.tool_name = tool_name
        super().__init__(
            f"Idempotency conflict for key '{key}' on tool '{tool_name}': payload hash mismatch."
        )


class ToolExecutionError(RuntimeError):
    """Raised when an MCP tool encounters a domain validation or lookup error."""


class MCPToolDefinition(BaseModel):
    """MCP tool descriptor exposed by `tools/list`."""

    name: str
    description: str
    mutating: bool = False
    requires_idempotency_key: bool = False
    inputSchema: dict[str, Any]


class JSONRPCError(BaseModel):
    """Standard JSON-RPC 2.0 error object."""

    code: int
    message: str
    data: dict[str, Any] | None = None


class JSONRPCRequest(BaseModel):
    """Standard JSON-RPC 2.0 request envelope."""

    jsonrpc: str = "2.0"
    id: str | int = Field(default="1")
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class JSONRPCResponse(BaseModel):
    """Standard JSON-RPC 2.0 response envelope."""

    jsonrpc: str = "2.0"
    id: str | int
    result: dict[str, Any] | None = None
    error: JSONRPCError | None = None
