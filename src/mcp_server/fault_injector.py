"""Chaos / timeout fault injector for proving zero-duplicate idempotency under retries."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from src.mcp_server.protocol import MCPTimeoutError


@dataclass
class FaultStats:
    """Telemetry counters for chaos fault injection and idempotent recovery."""

    total_mutating_calls: int = 0
    injected_pre_commit_timeouts: int = 0
    injected_post_commit_timeouts: int = 0
    idempotent_replays: int = 0
    events: list[dict[str, str | int | bool]] = field(default_factory=list)

    @property
    def total_injected_timeouts(self) -> int:
        return self.injected_pre_commit_timeouts + self.injected_post_commit_timeouts


class FaultInjector:
    """Deterministic seeded chaos injector for mutating MCP calls.

    Simulates real-world distributed payment/CRM API timeouts:
    - Post-commit timeout (70% of faults): DB transaction COMMITS, then the response
      times out before reaching the agent. Without idempotency keys, agent retries
      would create duplicate refunds/credits!
    - Pre-commit timeout (30% of faults): Connection drops before DB write; retry
      commits cleanly on the next attempt.
    """

    def __init__(
        self,
        timeout_rate: float = 0.0,
        seed: int = 42,
        post_commit_ratio: float = 0.70,
    ) -> None:
        if not 0.0 <= timeout_rate <= 1.0:
            raise ValueError("timeout_rate must be between 0.0 and 1.0")
        self.timeout_rate = timeout_rate
        self.seed = seed
        self.post_commit_ratio = post_commit_ratio
        self._rng = random.Random(seed)
        self.stats = FaultStats()

    def reset(self, timeout_rate: float | None = None, seed: int | None = None) -> None:
        """Reset RNG state and stats for reproducible test or benchmark runs."""
        if timeout_rate is not None:
            self.timeout_rate = timeout_rate
        if seed is not None:
            self.seed = seed
        self._rng = random.Random(self.seed)
        self.stats = FaultStats()

    def decide_fault_phase(self, tool_name: str, idempotency_key: str | None) -> str | None:
        """Decide whether a mutating call triggers a pre-commit or post-commit timeout."""
        self.stats.total_mutating_calls += 1
        if self.timeout_rate <= 0.0:
            return None
        if self._rng.random() >= self.timeout_rate:
            return None
        phase = "post_commit" if self._rng.random() < self.post_commit_ratio else "pre_commit"
        return phase

    def trigger_timeout(
        self, tool_name: str, phase: str, idempotency_key: str | None
    ) -> None:
        """Record fault telemetry and raise MCPTimeoutError."""
        if phase == "post_commit":
            self.stats.injected_post_commit_timeouts += 1
        else:
            self.stats.injected_pre_commit_timeouts += 1
        self.stats.events.append(
            {
                "tool_name": tool_name,
                "phase": phase,
                "idempotency_key": idempotency_key or "NONE",
            }
        )
        raise MCPTimeoutError(
            tool_name=tool_name,
            phase=phase,
            idempotency_key=idempotency_key,
        )

    def record_idempotent_replay(self, tool_name: str, idempotency_key: str) -> None:
        """Track successful deduplication replay after a post-commit timeout."""
        self.stats.idempotent_replays += 1
        self.stats.events.append(
            {
                "tool_name": tool_name,
                "phase": "idempotent_replay",
                "idempotency_key": idempotency_key,
            }
        )
