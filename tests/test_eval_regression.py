"""CI regression gate test verifying all 40 contact-center eval cases under 15% API timeouts."""

from __future__ import annotations

from eval.run_benchmark import load_scenarios, run_benchmark


def test_40_case_regression_ci_gate() -> None:
    scenarios = load_scenarios()
    assert len(scenarios) == 40

    report = run_benchmark(timeout_rate=0.15, seed=42, report_path=None)
    multi = report["scoped_multi_agent"]
    mono = report["monolithic_baseline"]

    assert report["ci_passed"] is True
    assert multi["end_to_end_pass_rate_pct"] >= 95.0
    assert multi["duplicate_mutations_count"] == 0
    assert multi["hallucinated_order_count"] == 0
    assert multi["total_injected_timeouts"] > 0
    assert multi["idempotent_replays_recovered"] > 0
    assert multi["mean_cost_per_ticket_usd"] < mono["mean_cost_per_ticket_usd"]
    assert multi["end_to_end_pass_rate_pct"] > mono["end_to_end_pass_rate_pct"]
