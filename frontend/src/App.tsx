import { useEffect, useState } from "react";
import { api } from "./api";
import type {
  BenchmarkReport,
  CostSummary,
  ResolutionResult,
  TraceRecord,
} from "./types";

interface PresetScenario {
  label: string;
  customer_id: string;
  order_ids: string;
  subject: string;
  message: string;
  timeout_rate: number;
}

const PRESETS: PresetScenario[] = [
  {
    label: "Standard Eligible Refund",
    customer_id: "CUST-1001",
    order_ids: "ORD-5001",
    subject: "Return USB-C Dock",
    message:
      "Hi, I'd like to return order ORD-5001 for a full refund. The dock doesn't fit my desk setup.",
    timeout_rate: 0.15,
  },
  {
    label: "Multi-Order Dispute (Gold VIP)",
    customer_id: "CUST-2002",
    order_ids: "ORD-6003, ORD-6004",
    subject: "Wrong items in two orders",
    message:
      "Both ORD-6003 and ORD-6004 arrived with the wrong items (wrong adapter and wrong rail kit). Please refund both orders.",
    timeout_rate: 0.3,
  },
  {
    label: "Angry Enterprise VIP Escalation",
    customer_id: "CUST-3003",
    order_ids: "ORD-7006",
    subject: "SLA breach & contract cancellation",
    message:
      "We are furious about the failures on ORD-7006. This is a breach of SLA. We are cancelling our contract and involving our attorney unless an executive escalates immediately!",
    timeout_rate: 0.15,
  },
  {
    label: "Expired Window Policy Exception",
    customer_id: "CUST-1001",
    order_ids: "ORD-5002",
    subject: "Late return keyboard",
    message:
      "I know it has been over a month, can you still refund order ORD-5002?",
    timeout_rate: 0.15,
  },
  {
    label: "Missing Order ID (No Hallucination)",
    customer_id: "CUST-1001",
    order_ids: "",
    subject: "Refund my order",
    message:
      "Please refund one of my recent orders, I don't have the order number handy.",
    timeout_rate: 0.0,
  },
  {
    label: "Enterprise Billing Overcharge ($320)",
    customer_id: "CUST-3003",
    order_ids: "ORD-7005",
    subject: "Duplicate customs fee on ORD-7005",
    message:
      "We spotted a billing error on ORD-7005: a duplicate $320 customs brokerage fee was charged. Please apply account credit.",
    timeout_rate: 0.35,
  },
];

type TabKey = "simulator" | "traces" | "benchmarks" | "architecture";

export function App() {
  const [tab, setTab] = useState<TabKey>("simulator");
  const [backendHealthy, setBackendHealthy] = useState<boolean | null>(null);
  const [runMode, setRunMode] = useState<"fastapi" | "client_demo">("client_demo");
  const [providerName, setProviderName] = useState<string>("deterministic");
  const [toolsCount, setToolsCount] = useState<number>(9);

  // Simulator form state
  const [customerId, setCustomerId] = useState("CUST-2002");
  const [orderIdsText, setOrderIdsText] = useState("ORD-6003, ORD-6004");
  const [subject, setSubject] = useState("Wrong items in two orders");
  const [message, setMessage] = useState(
    "Both ORD-6003 and ORD-6004 arrived with the wrong items (wrong adapter and wrong rail kit). Please refund both orders."
  );
  const [pipeline, setPipeline] = useState<
    "scoped_multi_agent" | "monolithic_baseline"
  >("scoped_multi_agent");
  const [timeoutRate, setTimeoutRate] = useState<number>(0.15);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [latestResult, setLatestResult] = useState<ResolutionResult | null>(
    null
  );

  // Telemetry & benchmarks state
  const [costSummary, setCostSummary] = useState<CostSummary | null>(null);
  const [traces, setTraces] = useState<TraceRecord[]>([]);
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null);
  const [benchmark, setBenchmark] = useState<BenchmarkReport | null>(null);

  const refreshTelemetry = async () => {
    try {
      const h = await api.health();
      setBackendHealthy(h.status === "ok");
      setRunMode(h.mode ?? "fastapi");
      setProviderName(h.llm_provider);
      setToolsCount(h.mcp_tools_registered);

      const [cost, tr, bench] = await Promise.all([
        api.costSummary(),
        api.traces(25),
        api.latestBenchmark(),
      ]);
      setCostSummary(cost);
      setTraces(tr.traces);
      if (tr.traces.length > 0 && !selectedTraceId) {
        setSelectedTraceId(tr.traces[0].trace_id);
      }
      setBenchmark(bench);
    } catch {
      setBackendHealthy(false);
    }
  };

  useEffect(() => {
    void refreshTelemetry();
  }, []);

  const applyPreset = (p: PresetScenario) => {
    setCustomerId(p.customer_id);
    setOrderIdsText(p.order_ids);
    setSubject(p.subject);
    setMessage(p.message);
    setTimeoutRate(p.timeout_rate);
  };

  const handleResolve = async () => {
    setLoading(true);
    setError(null);
    try {
      const parsedOrders = orderIdsText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await api.resolveTicket({
        customer_id: customerId.trim() || undefined,
        order_ids: parsedOrders,
        subject,
        message,
        channel: "chat",
        pipeline,
        timeout_rate: timeoutRate,
      });
      setLatestResult(res);
      setSelectedTraceId(res.trace_id);
      await refreshTelemetry();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  const activeTrace =
    traces.find((t) => t.trace_id === selectedTraceId) ?? traces[0] ?? null;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <h1>Multi-Agent CRM &amp; Contact-Center Ops Console</h1>
          <p>
            Scoped Triage → Lookup → Action/Escalation • Idempotent MCP Tools •
            LangFuse-style Telemetry
          </p>
        </div>
        <div className="status-pills">
          <span className={`pill ${backendHealthy ? "ok" : "warn"}`}>
            {backendHealthy === null
              ? "Checking..."
              : runMode === "client_demo"
              ? "Mode: Live Browser Demo"
              : "API: FastAPI Online"}
          </span>
          <span className="pill">LLM: {providerName}</span>
          <span className="pill">MCP Tools: {toolsCount}</span>
          {benchmark && (
            <span className={`pill ${benchmark.ci_passed ? "ok" : "danger"}`}>
              40-Case CI Gate: {benchmark.ci_passed ? "7/7 PASS" : "FAIL"}
            </span>
          )}
          <a
            className="pill link-pill"
            href="https://github.com/ritwikareddykancharla/crm-multiagent-triage"
            target="_blank"
            rel="noreferrer"
          >
            GitHub Repo ↗
          </a>
        </div>
      </header>

      {runMode === "client_demo" && (
        <div className="demo-banner">
          <strong>Client-Side Live Demo Mode active</strong> — Preloaded with the real 40-case
          benchmark data (<code>reports/eval_report.json</code>) and an interactive 3-agent +
          idempotent MCP + chaos timeout simulator. Try toggling between{" "}
          <strong>Scoped 3-Agent</strong> and <strong>Monolithic Baseline</strong> with the chaos
          slider cranked to 35%!
        </div>
      )}

      <nav className="tabs">
        <button
          className={`tab-btn ${tab === "simulator" ? "active" : ""}`}
          onClick={() => setTab("simulator")}
        >
          1. Live Ticket Simulator
        </button>
        <button
          className={`tab-btn ${tab === "traces" ? "active" : ""}`}
          onClick={() => setTab("traces")}
        >
          2. MCP Trace Waterfall &amp; Idempotency Logs ({traces.length})
        </button>
        <button
          className={`tab-btn ${tab === "benchmarks" ? "active" : ""}`}
          onClick={() => setTab("benchmarks")}
        >
          3. Cost, Latency &amp; 40-Case Eval Benchmarks
        </button>
        <button
          className={`tab-btn ${tab === "architecture" ? "active" : ""}`}
          onClick={() => setTab("architecture")}
        >
          4. Architecture Diagram
        </button>
      </nav>

      {tab === "simulator" && (
        <div className="grid-2">
          <section className="card">
            <h2>Simulate Incoming Contact-Center Ticket</h2>
            <div className="preset-row">
              {PRESETS.map((p) => (
                <button
                  key={p.label}
                  className="preset-btn"
                  onClick={() => applyPreset(p)}
                >
                  {p.label}
                </button>
              ))}
            </div>

            <div className="row-inline">
              <div className="field">
                <label>Customer ID (optional)</label>
                <input
                  value={customerId}
                  onChange={(e) => setCustomerId(e.target.value)}
                  placeholder="CUST-1001"
                />
              </div>
              <div className="field">
                <label>Order IDs (comma-separated)</label>
                <input
                  value={orderIdsText}
                  onChange={(e) => setOrderIdsText(e.target.value)}
                  placeholder="ORD-5001, ORD-5002"
                />
              </div>
            </div>

            <div className="field">
              <label>Subject</label>
              <input
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
              />
            </div>

            <div className="field">
              <label>Customer Message</label>
              <textarea
                rows={4}
                value={message}
                onChange={(e) => setMessage(e.target.value)}
              />
            </div>

            <div className="row-inline">
              <div className="field">
                <label>Pipeline Architecture</label>
                <select
                  value={pipeline}
                  onChange={(e) =>
                    setPipeline(
                      e.target.value as
                        | "scoped_multi_agent"
                        | "monolithic_baseline"
                    )
                  }
                >
                  <option value="scoped_multi_agent">
                    Scoped 3-Agent + Idempotent MCP
                  </option>
                  <option value="monolithic_baseline">
                    Single Monolithic Prompt Baseline
                  </option>
                </select>
              </div>
              <div className="field">
                <label>
                  Chaos API Timeout Rate: {Math.round(timeoutRate * 100)}%
                </label>
                <input
                  type="range"
                  min={0}
                  max={0.5}
                  step={0.05}
                  value={timeoutRate}
                  onChange={(e) => setTimeoutRate(Number(e.target.value))}
                />
              </div>
            </div>

            <button
              className="primary-btn"
              disabled={loading}
              onClick={() => void handleResolve()}
            >
              {loading
                ? "Running Multi-Agent MCP Pipeline..."
                : "Resolve Ticket"}
            </button>
            {error && (
              <div className="audit-box" style={{ color: "#ef4444" }}>
                Error: {error}
              </div>
            )}
          </section>

          <section className="card">
            <h2>Resolution &amp; Typed Agent Handoffs</h2>
            {!latestResult ? (
              <p style={{ color: "var(--muted)" }}>
                Select a contact-center preset and click <strong>Resolve Ticket</strong> to inspect
                the 3-agent typed Pydantic handoffs, MCP idempotency keys, and retry recovery.
              </p>
            ) : (
              <div>
                <div className="status-pills" style={{ marginBottom: 10 }}>
                  <span className="pill ok">Decision: {latestResult.decision}</span>
                  <span className="pill">Status: {latestResult.ticket_status}</span>
                  <span className="pill">Queue: {latestResult.assigned_queue}</span>
                  <span className="pill">
                    Cost: ${latestResult.total_cost_usd.toFixed(6)} ({latestResult.total_tokens} tok)
                  </span>
                  <span className="pill">
                    Timeouts/Replays: {latestResult.timeouts_encountered}/
                    {latestResult.idempotent_replays}
                  </span>
                </div>

                <div className="handoff-grid">
                  <div className="handoff-box">
                    <h4>1. Triage Handoff</h4>
                    <div>Intent: <strong>{latestResult.intent}</strong></div>
                    <div>Sentiment: {latestResult.sentiment}</div>
                    <div>Tier: {latestResult.customer_tier ?? "unverified"}</div>
                    <div>
                      Risk:{" "}
                      {latestResult.triage_handoff
                        ? latestResult.triage_handoff.escalation_risk_score
                        : "-"}
                    </div>
                  </div>
                  <div className="handoff-box">
                    <h4>2. Lookup Handoff</h4>
                    <div>
                      Orders: {latestResult.order_ids_verified.join(", ") || "None"}
                    </div>
                    <div>
                      Violations:{" "}
                      {latestResult.lookup_handoff?.policy_violations.length ?? 0}
                    </div>
                    <div>
                      Eligible Refund: $
                      {(
                        latestResult.lookup_handoff?.total_eligible_refund_usd ?? 0
                      ).toFixed(2)}
                    </div>
                  </div>
                  <div className="handoff-box">
                    <h4>3. Action &amp; Idempotency</h4>
                    <div>Refund Issued: ${latestResult.refund_issued_usd.toFixed(2)}</div>
                    <div>Credit Issued: ${latestResult.credit_issued_usd.toFixed(2)}</div>
                    <div>Retries: {latestResult.retries_performed}</div>
                    <div>Idem Keys: {latestResult.idempotency_keys_used.length}</div>
                  </div>
                </div>

                <div className="response-box">
                  <strong>Customer Response:</strong>
                  <div style={{ marginTop: 4 }}>{latestResult.customer_response}</div>
                </div>

                <div className="audit-box">
                  <strong>Audit Summary:</strong> {latestResult.audit_summary}
                  {latestResult.idempotency_keys_used.length > 0 && (
                    <div className="mono" style={{ marginTop: 6 }}>
                      Keys: {latestResult.idempotency_keys_used.join(" | ")}
                    </div>
                  )}
                </div>
              </div>
            )}
          </section>
        </div>
      )}

      {tab === "traces" && (
        <div className="grid-2">
          <section className="card">
            <h2>Recent Ticket Traces</h2>
            {traces.length === 0 ? (
              <p style={{ color: "var(--muted)" }}>
                No live traces recorded yet. Run a ticket in the Live Simulator tab.
              </p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>Ticket</th>
                    <th>Decision</th>
                    <th>Retries</th>
                    <th>Cost</th>
                    <th>ms</th>
                  </tr>
                </thead>
                <tbody>
                  {traces.map((t) => (
                    <tr
                      key={t.trace_id}
                      onClick={() => setSelectedTraceId(t.trace_id)}
                      style={{
                        cursor: "pointer",
                        background:
                          activeTrace?.trace_id === t.trace_id
                            ? "rgba(56, 189, 248, 0.12)"
                            : undefined,
                      }}
                    >
                      <td className="mono">{t.ticket_id}</td>
                      <td>{t.decision}</td>
                      <td>
                        {t.retries} (replays: {t.idempotent_replays})
                      </td>
                      <td className="mono">${t.total_cost_usd.toFixed(5)}</td>
                      <td className="mono">{t.duration_ms.toFixed(1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <section className="card">
            <h2>MCP Span Waterfall &amp; Retry Timeline</h2>
            {!activeTrace ? (
              <p style={{ color: "var(--muted)" }}>
                Select a trace to inspect its span waterfall.
              </p>
            ) : (
              <div>
                <div className="status-pills" style={{ marginBottom: 12 }}>
                  <span className="pill mono">{activeTrace.trace_id}</span>
                  <span className="pill">{activeTrace.pipeline}</span>
                  <span className="pill">
                    Tokens: {activeTrace.total_tokens}
                  </span>
                  <span className="pill ok">
                    Replays: {activeTrace.idempotent_replays}
                  </span>
                </div>
                {activeTrace.spans.map((spn) => {
                  const total = Math.max(activeTrace.duration_ms, 0.5);
                  const leftPct = Math.min(
                    96,
                    (spn.start_offset_ms / total) * 100
                  );
                  const widthPct = Math.max(
                    2,
                    Math.min(100 - leftPct, (spn.duration_ms / total) * 100)
                  );
                  const statusClass =
                    spn.status === "timeout"
                      ? "status-timeout"
                      : spn.status === "replayed"
                      ? "status-replayed"
                      : "";
                  return (
                    <div key={spn.span_id} className="waterfall-row">
                      <div className="mono" title={spn.name}>
                        {spn.name}
                      </div>
                      <div style={{ color: "var(--muted)" }}>{spn.kind}</div>
                      <div className="bar-track">
                        <div
                          className={`bar-fill kind-${spn.kind} ${statusClass}`}
                          style={{
                            left: `${leftPct}%`,
                            width: `${widthPct}%`,
                          }}
                        />
                      </div>
                      <div className="mono" style={{ textAlign: "right" }}>
                        {spn.duration_ms.toFixed(2)}ms
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </div>
      )}

      {tab === "benchmarks" && (
        <div>
          <div className="kpi-grid">
            <div className="card">
              <div className="kpi-label">Multi-Agent 40-Case Pass Rate</div>
              <div className="kpi-value" style={{ color: "var(--green)" }}>
                {benchmark
                  ? `${benchmark.scoped_multi_agent.end_to_end_pass_rate_pct.toFixed(1)}%`
                  : "--"}
              </div>
              <div className="kpi-sub">
                +{benchmark?.comparison.accuracy_lift_pp.toFixed(1) ?? "0"} pp vs
                Monolithic
              </div>
            </div>
            <div className="card">
              <div className="kpi-label">Duplicate Refunds/Credits (15% Chaos)</div>
              <div className="kpi-value" style={{ color: "var(--green)" }}>
                {benchmark
                  ? benchmark.scoped_multi_agent.duplicate_mutations_count
                  : "--"}
              </div>
              <div className="kpi-sub">
                Monolithic caused{" "}
                {benchmark?.monolithic_baseline.duplicate_mutations_count ?? 0}{" "}
                duplicates
              </div>
            </div>
            <div className="card">
              <div className="kpi-label">Cost / Resolved Ticket</div>
              <div className="kpi-value" style={{ color: "var(--accent)" }}>
                {benchmark
                  ? `$${benchmark.scoped_multi_agent.mean_cost_per_ticket_usd.toFixed(6)}`
                  : "--"}
              </div>
              <div className="kpi-sub">
                -{benchmark?.comparison.cost_reduction_pct.toFixed(1) ?? "0"}%
                vs Monolithic
              </div>
            </div>
            <div className="card">
              <div className="kpi-label">Live Ops P95 Latency</div>
              <div className="kpi-value">
                {costSummary
                  ? `${costSummary.p95_latency_ms.toFixed(2)} ms`
                  : benchmark
                  ? `${benchmark.scoped_multi_agent.p95_latency_ms.toFixed(2)} ms`
                  : "--"}
              </div>
              <div className="kpi-sub">
                Live traces: {costSummary?.total_traces ?? 0} | Replays:{" "}
                {costSummary?.total_idempotent_replays ?? 0}
              </div>
            </div>
          </div>

          {benchmark && (
            <section className="card">
              <h2>
                Head-to-Head 40-Case Regression Benchmark (
                {Math.round(benchmark.timeout_rate * 100)}% Injected API
                Timeouts)
              </h2>
              <table>
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>Single Monolithic Prompt Baseline</th>
                    <th>Scoped Multi-Agent + Idempotent MCP</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>End-to-End Policy Pass Rate</td>
                    <td>
                      {benchmark.monolithic_baseline.end_to_end_pass_rate_pct.toFixed(
                        2
                      )}
                      %
                    </td>
                    <td style={{ color: "var(--green)", fontWeight: 700 }}>
                      {benchmark.scoped_multi_agent.end_to_end_pass_rate_pct.toFixed(
                        2
                      )}
                      %
                    </td>
                  </tr>
                  <tr>
                    <td>Decision Accuracy</td>
                    <td>
                      {benchmark.monolithic_baseline.decision_accuracy_pct.toFixed(
                        2
                      )}
                      %
                    </td>
                    <td>
                      {benchmark.scoped_multi_agent.decision_accuracy_pct.toFixed(
                        2
                      )}
                      %
                    </td>
                  </tr>
                  <tr>
                    <td>Duplicate Refunds / Credits (DB Verified)</td>
                    <td style={{ color: "var(--red)", fontWeight: 700 }}>
                      {benchmark.monolithic_baseline.duplicate_mutations_count}
                    </td>
                    <td style={{ color: "var(--green)", fontWeight: 700 }}>
                      {benchmark.scoped_multi_agent.duplicate_mutations_count}
                    </td>
                  </tr>
                  <tr>
                    <td>Hallucinated Order IDs</td>
                    <td style={{ color: "var(--amber)" }}>
                      {benchmark.monolithic_baseline.hallucinated_order_count}
                    </td>
                    <td style={{ color: "var(--green)" }}>
                      {benchmark.scoped_multi_agent.hallucinated_order_count}
                    </td>
                  </tr>
                  <tr>
                    <td>Unauthorized Overpayments</td>
                    <td style={{ color: "var(--red)" }}>
                      ${benchmark.monolithic_baseline.overpayments_usd.toFixed(2)}
                    </td>
                    <td style={{ color: "var(--green)" }}>
                      ${benchmark.scoped_multi_agent.overpayments_usd.toFixed(2)}
                    </td>
                  </tr>
                  <tr>
                    <td>Injected Timeouts → Idempotent Replays</td>
                    <td>
                      {benchmark.monolithic_baseline.total_injected_timeouts} →{" "}
                      {benchmark.monolithic_baseline.idempotent_replays_recovered}
                    </td>
                    <td>
                      {benchmark.scoped_multi_agent.total_injected_timeouts} →{" "}
                      {benchmark.scoped_multi_agent.idempotent_replays_recovered}
                    </td>
                  </tr>
                  <tr>
                    <td>Mean Tokens / Ticket</td>
                    <td className="mono">
                      {benchmark.monolithic_baseline.mean_tokens_per_ticket.toFixed(
                        1
                      )}
                    </td>
                    <td className="mono">
                      {benchmark.scoped_multi_agent.mean_tokens_per_ticket.toFixed(
                        1
                      )}{" "}
                      (-{benchmark.comparison.token_reduction_pct.toFixed(1)}%)
                    </td>
                  </tr>
                  <tr>
                    <td>Mean Cost / Resolved Ticket (USD)</td>
                    <td className="mono">
                      $
                      {benchmark.monolithic_baseline.mean_cost_per_ticket_usd.toFixed(
                        6
                      )}
                    </td>
                    <td className="mono">
                      $
                      {benchmark.scoped_multi_agent.mean_cost_per_ticket_usd.toFixed(
                        6
                      )}{" "}
                      (-{benchmark.comparison.cost_reduction_pct.toFixed(1)}%)
                    </td>
                  </tr>
                </tbody>
              </table>
            </section>
          )}

          {benchmark && (
            <section className="card" style={{ marginTop: 18 }}>
              <h2>Category Breakdown Across All 40 Contact-Center Scenarios</h2>
              <table>
                <thead>
                  <tr>
                    <th>Scenario Category</th>
                    <th>Cases</th>
                    <th>Monolithic Baseline</th>
                    <th>Scoped 3-Agent + Idempotent MCP</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(benchmark.scoped_multi_agent.category_breakdown).map(
                    ([cat, sc]) => {
                      const mono = benchmark.monolithic_baseline.category_breakdown[cat];
                      return (
                        <tr key={cat}>
                          <td className="mono">{cat}</td>
                          <td>{sc.total}</td>
                          <td style={{ color: mono && mono.pass_rate_pct < 60 ? "var(--red)" : "var(--amber)" }}>
                            {mono ? `${mono.passed}/${mono.total} (${mono.pass_rate_pct.toFixed(1)}%)` : "-"}
                          </td>
                          <td style={{ color: "var(--green)", fontWeight: 700 }}>
                            {sc.passed}/{sc.total} ({sc.pass_rate_pct.toFixed(1)}%)
                          </td>
                        </tr>
                      );
                    }
                  )}
                </tbody>
              </table>
            </section>
          )}
        </div>
      )}

      {tab === "architecture" && (
        <section className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10, marginBottom: 14 }}>
            <h2 style={{ margin: 0 }}>Scoped Multi-Agent &amp; Idempotent MCP Architecture</h2>
            <div className="status-pills">
              <a
                className="pill link-pill"
                href="https://github.com/ritwikareddykancharla/crm-multiagent-triage/blob/main/docs/architecture.excalidraw"
                target="_blank"
                rel="noreferrer"
              >
                Editable Excalidraw ↗
              </a>
              <a
                className="pill link-pill"
                href="https://github.com/ritwikareddykancharla/crm-multiagent-triage/blob/main/ARCHITECTURE.md"
                target="_blank"
                rel="noreferrer"
              >
                ARCHITECTURE.md ↗
              </a>
            </div>
          </div>
          <div className="arch-frame">
            <img
              src="./architecture.svg"
              alt="crm-multiagent-triage Scoped Multi-Agent and Idempotent MCP Architecture Diagram"
              style={{ width: "100%", height: "auto", display: "block", borderRadius: 12 }}
            />
          </div>
        </section>
      )}
    </div>
  );
}
