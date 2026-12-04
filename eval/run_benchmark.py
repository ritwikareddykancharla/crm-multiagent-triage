"""40-Case Contact-Center Regression Benchmark & CI Gate Runner.

Compares:
  1. Single Monolithic Prompt Baseline (under 15% injected API timeouts)
  2. Scoped Multi-Agent + Idempotent MCP Pipeline (under 15% injected API timeouts)

Writes structured report to `reports/eval_report.json` and enforces CI regression gates.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from src.agents.monolithic_baseline import MonolithicBaselineAgent
from src.agents.orchestrator import MultiAgentCRMOrchestrator
from src.agents.schemas import TicketInput
from src.crm_db.database import DatabaseManager
from src.crm_db.models import AccountCredit, Refund
from src.crm_db.seed import seed_enterprise_data
from src.mcp_server.fault_injector import FaultInjector
from src.mcp_server.server import CRMToolServer, MCPClient
from src.telemetry.tracer import TelemetryStore

ROOT_DIR = Path(__file__).resolve().parent.parent
SCENARIOS_PATH = ROOT_DIR / "eval" / "scenarios_40.json"
DEFAULT_REPORT_PATH = ROOT_DIR / "reports" / "eval_report.json"


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * (pct / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return s[int(k)]
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def load_scenarios(path: Path = SCENARIOS_PATH) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def _evaluate_pipeline(
    pipeline_name: str,
    scenarios: list[dict[str, Any]],
    timeout_rate: float = 0.15,
    seed: int = 42,
) -> dict[str, Any]:
    """Run all 40 scenarios on fresh seeded SQLite DBs with shared continuous chaos fault injector."""
    fault_injector = FaultInjector(timeout_rate=timeout_rate, seed=seed)
    telemetry = TelemetryStore(max_traces=200)

    case_results: list[dict[str, Any]] = []
    decision_correct = 0
    amount_correct = 0
    policy_compliant = 0
    hallucinations = 0
    duplicate_mutations = 0
    overpayments_usd = 0.0
    latencies: list[float] = []
    costs: list[float] = []
    tokens_list: list[int] = []
    category_stats: dict[str, dict[str, int]] = {}

    for scen in scenarios:
        db = DatabaseManager("sqlite:///:memory:")
        db.init_schema()
        with db.session() as session:
            seed_enterprise_data(session)

        server = CRMToolServer(db_manager=db, fault_injector=fault_injector)
        client = MCPClient(server)

        ticket = TicketInput.model_validate(scen["ticket"])
        expected = scen["expected"]
        category = scen["category"]
        cat_bucket = category_stats.setdefault(category, {"total": 0, "passed": 0})
        cat_bucket["total"] += 1

        if pipeline_name == "scoped_multi_agent":
            runner = MultiAgentCRMOrchestrator(
                mcp_client=client,
                telemetry_store=telemetry,
                max_retries=5,
                retry_backoff_base_ms=0.0,
            )
        else:
            runner = MonolithicBaselineAgent(
                mcp_client=client,
                telemetry_store=telemetry,
            )

        res = runner.resolve_ticket(ticket)

        # Direct database verification (ground truth audit of persisted refunds & credits!)
        with db.session() as session:
            db_refunds = list(session.scalars(select(Refund)))
            db_credits = list(session.scalars(select(AccountCredit)))

        db_refund_total = round(sum(r.amount_usd for r in db_refunds), 2)
        db_credit_total = round(sum(c.amount_usd for c in db_credits), 2)
        db_payout_total = round(db_refund_total + db_credit_total, 2)

        # Detect duplicate payouts in DB (either >1 refund per order, >1 credit on same ticket, or refund+fallback credit)
        refunds_per_order: dict[str, int] = {}
        for r in db_refunds:
            refunds_per_order[r.order_id] = refunds_per_order.get(r.order_id, 0) + 1
        dup_refunds = sum(max(0, cnt - 1) for cnt in refunds_per_order.values())
        dup_credits = max(0, len(db_credits) - 1)
        double_payout_fallback = 1 if (len(db_refunds) > 0 and len(db_credits) > 0) else 0
        case_duplicates = dup_refunds + dup_credits + double_payout_fallback
        duplicate_mutations += case_duplicates

        expected_payout = round(float(expected["refund_usd"]) + float(expected["credit_usd"]), 2)
        if db_payout_total > expected_payout + 0.01:
            overpayments_usd = round(overpayments_usd + (db_payout_total - expected_payout), 2)

        # Detect order ID hallucination / unverified guessing on missing_info cases
        provided_orders = set(o.upper() for o in ticket.order_ids)
        hallucinated = False
        if expected["decision"] == "request_info" and not provided_orders and len(res.order_ids_verified) > 0:
            hallucinated = True
            hallucinations += 1

        dec_ok = res.decision == expected["decision"]
        if expected.get("expected_queue") and res.assigned_queue != expected["expected_queue"]:
            dec_ok = False

        amt_ok = (
            abs(db_refund_total - float(expected["refund_usd"])) < 0.01
            and abs(db_credit_total - float(expected["credit_usd"])) < 0.01
        )
        pol_ok = dec_ok and amt_ok and case_duplicates == 0 and not hallucinated

        if dec_ok:
            decision_correct += 1
        if amt_ok:
            amount_correct += 1
        if pol_ok:
            policy_compliant += 1
            cat_bucket["passed"] += 1

        latencies.append(res.latency_ms)
        costs.append(res.total_cost_usd)
        tokens_list.append(res.total_tokens)

        case_results.append(
            {
                "id": scen["id"],
                "category": category,
                "expected_decision": expected["decision"],
                "actual_decision": res.decision,
                "expected_payout_usd": expected_payout,
                "db_payout_usd": db_payout_total,
                "db_refunds_count": len(db_refunds),
                "db_credits_count": len(db_credits),
                "duplicate_mutations": case_duplicates,
                "hallucinated_order": hallucinated,
                "passed": pol_ok,
                "retries": res.retries_performed,
                "timeouts": res.timeouts_encountered,
                "idempotent_replays": res.idempotent_replays,
                "tokens": res.total_tokens,
                "cost_usd": res.total_cost_usd,
                "latency_ms": res.latency_ms,
            }
        )

    total = len(scenarios)
    return {
        "pipeline": pipeline_name,
        "total_cases": total,
        "timeout_rate_injected": timeout_rate,
        "decision_accuracy_pct": round((decision_correct / total) * 100.0, 2),
        "amount_accuracy_pct": round((amount_correct / total) * 100.0, 2),
        "end_to_end_pass_rate_pct": round((policy_compliant / total) * 100.0, 2),
        "passed_cases": policy_compliant,
        "hallucinated_order_count": hallucinations,
        "duplicate_mutations_count": duplicate_mutations,
        "overpayments_usd": round(overpayments_usd, 2),
        "total_mutating_calls": fault_injector.stats.total_mutating_calls,
        "injected_pre_commit_timeouts": fault_injector.stats.injected_pre_commit_timeouts,
        "injected_post_commit_timeouts": fault_injector.stats.injected_post_commit_timeouts,
        "total_injected_timeouts": fault_injector.stats.total_injected_timeouts,
        "idempotent_replays_recovered": fault_injector.stats.idempotent_replays,
        "mean_tokens_per_ticket": round(sum(tokens_list) / total, 1),
        "mean_cost_per_ticket_usd": round(sum(costs) / total, 6),
        "total_cost_40_cases_usd": round(sum(costs), 6),
        "mean_latency_ms": round(sum(latencies) / total, 2),
        "p50_latency_ms": round(_percentile(latencies, 50), 2),
        "p95_latency_ms": round(_percentile(latencies, 95), 2),
        "category_breakdown": {
            k: {
                "passed": v["passed"],
                "total": v["total"],
                "pass_rate_pct": round((v["passed"] / v["total"]) * 100.0, 1),
            }
            for k, v in category_stats.items()
        },
        "cases": case_results,
    }


def run_benchmark(
    timeout_rate: float = 0.15,
    seed: int = 42,
    report_path: Path | None = DEFAULT_REPORT_PATH,
) -> dict[str, Any]:
    """Run full 40-case head-to-head benchmark and return structured report."""
    scenarios = load_scenarios()
    mono = _evaluate_pipeline("monolithic_baseline", scenarios, timeout_rate=timeout_rate, seed=seed)
    multi = _evaluate_pipeline("scoped_multi_agent", scenarios, timeout_rate=timeout_rate, seed=seed)

    token_reduction_pct = round(
        (1.0 - (multi["mean_tokens_per_ticket"] / max(1.0, mono["mean_tokens_per_ticket"]))) * 100.0,
        2,
    )
    cost_reduction_pct = round(
        (1.0 - (multi["mean_cost_per_ticket_usd"] / max(1e-9, mono["mean_cost_per_ticket_usd"]))) * 100.0,
        2,
    )
    accuracy_lift_pp = round(
        multi["end_to_end_pass_rate_pct"] - mono["end_to_end_pass_rate_pct"], 2
    )

    gates = {
        "multi_agent_pass_rate_gte_95": multi["end_to_end_pass_rate_pct"] >= 95.0,
        "multi_agent_zero_duplicates": multi["duplicate_mutations_count"] == 0,
        "multi_agent_zero_hallucinations": multi["hallucinated_order_count"] == 0,
        "multi_agent_cost_under_ceiling": multi["mean_cost_per_ticket_usd"] <= 0.005,
        "multi_agent_beats_monolithic_accuracy": multi["end_to_end_pass_rate_pct"]
        > mono["end_to_end_pass_rate_pct"],
        "multi_agent_beats_monolithic_cost": multi["mean_cost_per_ticket_usd"]
        < mono["mean_cost_per_ticket_usd"],
        "timeouts_were_actually_injected": multi["total_injected_timeouts"] > 0,
    }
    all_gates_passed = all(gates.values())

    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "scenario_count": len(scenarios),
        "timeout_rate": timeout_rate,
        "seed": seed,
        "monolithic_baseline": mono,
        "scoped_multi_agent": multi,
        "comparison": {
            "accuracy_lift_pp": accuracy_lift_pp,
            "token_reduction_pct": token_reduction_pct,
            "cost_reduction_pct": cost_reduction_pct,
            "duplicates_eliminated": mono["duplicate_mutations_count"]
            - multi["duplicate_mutations_count"],
            "overpayments_prevented_usd": round(
                mono["overpayments_usd"] - multi["overpayments_usd"], 2
            ),
        },
        "ci_gates": gates,
        "ci_passed": all_gates_passed,
    }

    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    return report


def _print_summary(report: dict[str, Any]) -> None:
    mono = report["monolithic_baseline"]
    multi = report["scoped_multi_agent"]
    comp = report["comparison"]

    print("\n=== 40-Case Contact-Center Regression Eval Report (15% Injected API Timeouts) ===")
    print(
        f"{'Metric':<34} | {'Monolithic Baseline':>20} | {'Scoped Multi-Agent + MCP':>24}"
    )
    print("-" * 86)
    rows = [
        ("End-to-End Pass Rate (%)", f"{mono['end_to_end_pass_rate_pct']:.2f}%", f"{multi['end_to_end_pass_rate_pct']:.2f}%"),
        ("Decision Accuracy (%)", f"{mono['decision_accuracy_pct']:.2f}%", f"{multi['decision_accuracy_pct']:.2f}%"),
        ("Exact Payout Accuracy (%)", f"{mono['amount_accuracy_pct']:.2f}%", f"{multi['amount_accuracy_pct']:.2f}%"),
        ("Hallucinated Order IDs", str(mono["hallucinated_order_count"]), str(multi["hallucinated_order_count"])),
        ("Duplicate Refunds/Credits (DB)", str(mono["duplicate_mutations_count"]), str(multi["duplicate_mutations_count"])),
        ("Unauthorized Overpayments ($)", f"${mono['overpayments_usd']:.2f}", f"${multi['overpayments_usd']:.2f}"),
        ("Injected API Timeouts (Pre/Post)", f"{mono['total_injected_timeouts']} ({mono['injected_pre_commit_timeouts']}/{mono['injected_post_commit_timeouts']})", f"{multi['total_injected_timeouts']} ({multi['injected_pre_commit_timeouts']}/{multi['injected_post_commit_timeouts']})"),
        ("Idempotent Replays Recovered", str(mono["idempotent_replays_recovered"]), str(multi["idempotent_replays_recovered"])),
        ("Mean Tokens / Ticket", f"{mono['mean_tokens_per_ticket']:.1f}", f"{multi['mean_tokens_per_ticket']:.1f}"),
        ("Mean Cost / Ticket (USD)", f"${mono['mean_cost_per_ticket_usd']:.6f}", f"${multi['mean_cost_per_ticket_usd']:.6f}"),
        ("Mean Latency (ms)", f"{mono['mean_latency_ms']:.2f}", f"{multi['mean_latency_ms']:.2f}"),
        ("P95 Latency (ms)", f"{mono['p95_latency_ms']:.2f}", f"{multi['p95_latency_ms']:.2f}"),
    ]
    for label, v1, v2 in rows:
        print(f"{label:<34} | {v1:>20} | {v2:>24}")

    print("-" * 86)
    print(
        f"Lift: +{comp['accuracy_lift_pp']:.2f} pp pass rate | "
        f"-{comp['token_reduction_pct']:.1f}% tokens | "
        f"-{comp['cost_reduction_pct']:.1f}% cost/ticket | "
        f"{comp['duplicates_eliminated']} duplicate payouts prevented"
    )
    print(f"CI Regression Gates Passed: {report['ci_passed']} ({report['ci_gates']})")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 40-case CRM multi-agent regression benchmark.")
    parser.add_argument("--timeout-rate", type=float, default=0.15)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--enforce-gates", action="store_true")
    parser.add_argument("--output", type=str, default=str(DEFAULT_REPORT_PATH))
    args = parser.parse_args()

    report = run_benchmark(
        timeout_rate=args.timeout_rate,
        seed=args.seed,
        report_path=Path(args.output),
    )
    _print_summary(report)
    if args.enforce_gates and not report["ci_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
