"""LangFuse & OpenTelemetry-compatible tracer for multi-agent CRM cost and latency telemetry."""

from __future__ import annotations

import base64
import math
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import BaseModel, Field

# Published USD pricing per 1,000,000 tokens (input, output)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "claude-3-5-haiku-20241022": (0.80, 4.00),
    "claude-3-5-sonnet-20241022": (3.00, 15.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "anthropic.claude-3-5-haiku-20241022-v1:0": (0.80, 4.00),
    # Offline deterministic models mirror real production model economics
    "deterministic-haiku": (0.80, 4.00),
    "deterministic-sonnet": (3.00, 15.00),
}


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator (~4 chars/token) matching BPE averages."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def compute_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Calculate exact USD cost for an LLM invocation."""
    in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, (0.80, 4.00))
    cost = (prompt_tokens / 1_000_000.0) * in_rate + (completion_tokens / 1_000_000.0) * out_rate
    return round(cost, 8)


class SpanRecord(BaseModel):
    """Single traced operation (OpenTelemetry / LangFuse observation schema)."""

    span_id: str
    parent_span_id: str | None = None
    trace_id: str
    name: str
    kind: str  # agent | llm_call | mcp_tool | handoff | retry | fault_injected
    agent_name: str
    start_offset_ms: float
    duration_ms: float
    status: str = "ok"  # ok | error | timeout | replayed
    model: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    attributes: dict[str, Any] = Field(default_factory=dict)


class TraceRecord(BaseModel):
    """Complete end-to-end contact-center ticket trace."""

    trace_id: str
    ticket_id: str
    pipeline: str  # scoped_multi_agent | monolithic_baseline
    decision: str = "pending"
    started_at: str
    duration_ms: float = 0.0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    mcp_calls: int = 0
    retries: int = 0
    timeouts_injected: int = 0
    idempotent_replays: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
    spans: list[SpanRecord] = Field(default_factory=list)


class TraceContext:
    """Active per-ticket tracer capturing nested spans, token costs, and retry telemetry."""

    def __init__(
        self,
        ticket_id: str,
        pipeline: str = "scoped_multi_agent",
        store: TelemetryStore | None = None,
    ) -> None:
        self.trace_id = f"trc-{uuid.uuid4().hex[:12]}"
        self.ticket_id = ticket_id
        self.pipeline = pipeline
        self._store = store
        self._t0 = time.perf_counter()
        self._started_at = datetime.now(UTC).isoformat()
        self._spans: list[SpanRecord] = []
        self._span_stack: list[str] = []
        self._metadata: dict[str, Any] = {}

    @property
    def current_parent_id(self) -> str | None:
        return self._span_stack[-1] if self._span_stack else None

    @contextmanager
    def span(
        self,
        name: str,
        kind: str,
        agent_name: str,
        attributes: dict[str, Any] | None = None,
    ):
        """Record a timed span as a context manager."""
        span_id = f"spn-{uuid.uuid4().hex[:10]}"
        parent_id = self.current_parent_id
        start_offset = round((time.perf_counter() - self._t0) * 1000.0, 3)
        t_start = time.perf_counter()
        record = SpanRecord(
            span_id=span_id,
            parent_span_id=parent_id,
            trace_id=self.trace_id,
            name=name,
            kind=kind,
            agent_name=agent_name,
            start_offset_ms=start_offset,
            duration_ms=0.0,
            attributes=dict(attributes or {}),
        )
        self._spans.append(record)
        self._span_stack.append(span_id)
        try:
            yield record
        except Exception as exc:
            record.status = "timeout" if exc.__class__.__name__ == "MCPTimeoutError" else "error"
            record.attributes["error"] = str(exc)
            raise
        finally:
            record.duration_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
            self._span_stack.pop()

    def record_llm_usage(
        self,
        agent_name: str,
        step_name: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        duration_ms: float = 1.2,
        attributes: dict[str, Any] | None = None,
    ) -> SpanRecord:
        """Record an LLM generation span with exact token and USD cost accounting."""
        cost = compute_cost_usd(model, prompt_tokens, completion_tokens)
        start_offset = round((time.perf_counter() - self._t0) * 1000.0, 3)
        span = SpanRecord(
            span_id=f"spn-{uuid.uuid4().hex[:10]}",
            parent_span_id=self.current_parent_id,
            trace_id=self.trace_id,
            name=step_name,
            kind="llm_call",
            agent_name=agent_name,
            start_offset_ms=start_offset,
            duration_ms=round(duration_ms, 3),
            status="ok",
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            attributes=dict(attributes or {}),
        )
        self._spans.append(span)
        return span

    def record_event(
        self,
        name: str,
        kind: str,
        agent_name: str,
        status: str = "ok",
        attributes: dict[str, Any] | None = None,
    ) -> SpanRecord:
        """Record a zero-duration event span (e.g., typed handoff or retry trigger)."""
        start_offset = round((time.perf_counter() - self._t0) * 1000.0, 3)
        span = SpanRecord(
            span_id=f"spn-{uuid.uuid4().hex[:10]}",
            parent_span_id=self.current_parent_id,
            trace_id=self.trace_id,
            name=name,
            kind=kind,
            agent_name=agent_name,
            start_offset_ms=start_offset,
            duration_ms=0.05,
            status=status,
            attributes=dict(attributes or {}),
        )
        self._spans.append(span)
        return span

    def finish(self, decision: str, metadata: dict[str, Any] | None = None) -> TraceRecord:
        """Finalize trace totals, commit to TelemetryStore, and optionally export to LangFuse."""
        total_duration = round((time.perf_counter() - self._t0) * 1000.0, 3)
        prompt_tokens = sum(s.prompt_tokens for s in self._spans)
        completion_tokens = sum(s.completion_tokens for s in self._spans)
        total_cost = round(sum(s.cost_usd for s in self._spans), 8)
        mcp_calls = sum(1 for s in self._spans if s.kind == "mcp_tool")
        retries = sum(1 for s in self._spans if s.kind == "retry")
        timeouts = sum(1 for s in self._spans if s.status == "timeout")
        replays = sum(
            1
            for s in self._spans
            if s.kind == "mcp_tool" and s.attributes.get("idempotent_replay") is True
        )

        merged_meta = dict(self._metadata)
        if metadata:
            merged_meta.update(metadata)

        trace = TraceRecord(
            trace_id=self.trace_id,
            ticket_id=self.ticket_id,
            pipeline=self.pipeline,
            decision=decision,
            started_at=self._started_at,
            duration_ms=total_duration,
            total_prompt_tokens=prompt_tokens,
            total_completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            total_cost_usd=total_cost,
            mcp_calls=mcp_calls,
            retries=retries,
            timeouts_injected=timeouts,
            idempotent_replays=replays,
            metadata=merged_meta,
            spans=list(self._spans),
        )
        if self._store is not None:
            self._store.add_trace(trace)
        return trace


class TelemetryStore:
    """Thread-safe in-memory trace store with LangFuse OTLP/REST optional export."""

    def __init__(
        self,
        max_traces: int = 500,
        langfuse_public_key: str | None = None,
        langfuse_secret_key: str | None = None,
        langfuse_host: str = "https://cloud.langfuse.com",
    ) -> None:
        self._traces: deque[TraceRecord] = deque(maxlen=max_traces)
        self._lock = threading.Lock()
        self.langfuse_public_key = langfuse_public_key
        self.langfuse_secret_key = langfuse_secret_key
        self.langfuse_host = langfuse_host.rstrip("/")

    def add_trace(self, trace: TraceRecord) -> None:
        with self._lock:
            self._traces.appendleft(trace)
        if self.langfuse_public_key and self.langfuse_secret_key:
            self._export_to_langfuse(trace)

    def list_traces(self, limit: int = 50, pipeline: str | None = None) -> list[TraceRecord]:
        with self._lock:
            items = list(self._traces)
        if pipeline:
            items = [t for t in items if t.pipeline == pipeline]
        return items[:limit]

    def get_by_ticket(self, ticket_id: str) -> TraceRecord | None:
        with self._lock:
            for t in self._traces:
                if t.ticket_id == ticket_id:
                    return t
        return None

    def clear(self) -> None:
        with self._lock:
            self._traces.clear()

    def cost_summary(self, pipeline: str | None = None) -> dict[str, Any]:
        """Compute LangFuse-style cost-per-resolution, token efficiency, and p50/p95 latency."""
        traces = self.list_traces(limit=500, pipeline=pipeline)
        if not traces:
            return {
                "total_traces": 0,
                "pipeline_filter": pipeline or "all",
                "total_cost_usd": 0.0,
                "mean_cost_per_ticket_usd": 0.0,
                "mean_tokens_per_ticket": 0.0,
                "mean_latency_ms": 0.0,
                "p50_latency_ms": 0.0,
                "p95_latency_ms": 0.0,
                "total_mcp_calls": 0,
                "total_timeouts_injected": 0,
                "total_retries": 0,
                "total_idempotent_replays": 0,
                "decisions_breakdown": {},
            }

        latencies = sorted(t.duration_ms for t in traces)
        p50 = _percentile(latencies, 50)
        p95 = _percentile(latencies, 95)
        total_cost = sum(t.total_cost_usd for t in traces)
        total_tokens = sum(t.total_tokens for t in traces)
        breakdown: dict[str, int] = {}
        for t in traces:
            breakdown[t.decision] = breakdown.get(t.decision, 0) + 1

        return {
            "total_traces": len(traces),
            "pipeline_filter": pipeline or "all",
            "total_cost_usd": round(total_cost, 6),
            "mean_cost_per_ticket_usd": round(total_cost / len(traces), 6),
            "mean_tokens_per_ticket": round(total_tokens / len(traces), 1),
            "mean_latency_ms": round(sum(latencies) / len(latencies), 2),
            "p50_latency_ms": round(p50, 2),
            "p95_latency_ms": round(p95, 2),
            "total_mcp_calls": sum(t.mcp_calls for t in traces),
            "total_timeouts_injected": sum(t.timeouts_injected for t in traces),
            "total_retries": sum(t.retries for t in traces),
            "total_idempotent_replays": sum(t.idempotent_replays for t in traces),
            "decisions_breakdown": breakdown,
        }

    def _export_to_langfuse(self, trace: TraceRecord) -> None:
        """Best-effort LangFuse ingestion API export when credentials are configured."""
        try:
            creds = f"{self.langfuse_public_key}:{self.langfuse_secret_key}".encode()
            auth_header = f"Basic {base64.b64encode(creds).decode()}"
            batch = [
                {
                    "id": trace.trace_id,
                    "type": "trace-create",
                    "timestamp": trace.started_at,
                    "body": {
                        "id": trace.trace_id,
                        "name": f"{trace.pipeline}:{trace.ticket_id}",
                        "metadata": {
                            "ticket_id": trace.ticket_id,
                            "decision": trace.decision,
                            "retries": trace.retries,
                            "idempotent_replays": trace.idempotent_replays,
                        },
                    },
                }
            ]
            httpx.post(
                f"{self.langfuse_host}/api/public/ingestion",
                headers={"Authorization": auth_header, "Content-Type": "application/json"},
                json={"batch": batch},
                timeout=2.0,
            )
        except Exception:
            # Never break customer ticket resolution due to telemetry export outage
            return


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    low = math.floor(k)
    high = math.ceil(k)
    if low == high:
        return sorted_vals[int(k)]
    return sorted_vals[low] + (sorted_vals[high] - sorted_vals[low]) * (k - low)
