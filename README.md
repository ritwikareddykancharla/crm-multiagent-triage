# Multi-Agent CRM & Contact-Center Resolution Pipeline

**[Live Interactive Demo](https://ritwikareddykancharla.github.io/crm-multiagent-triage/)** · **[Architecture Details](ARCHITECTURE.md)** · **[Editable Excalidraw](docs/architecture.excalidraw)**

A production-shaped **scoped multi-agent CRM & contact-center resolution pipeline** built on **SQLAlchemy 2.0 (PostgreSQL 16 / SQLite)**, **Model Context Protocol (MCP) JSON-RPC 2.0 tools with database-enforced idempotency**, **chaos timeout fault injection**, **LangFuse/OpenTelemetry-compatible cost & latency tracing**, **FastAPI**, and a **Vite + React + TypeScript Ops Dashboard**.

Runs **100% offline out-of-the-box** using a deterministic reasoning engine with realistic token/cost accounting, and automatically activates **Anthropic**, **OpenAI**, **AWS Bedrock**, or **Google Vertex AI** when credentials are configured.

![Architecture Diagram](docs/architecture.svg)

> Try the **[Live Interactive Ops Console & Chaos Simulator](https://ritwikareddykancharla.github.io/crm-multiagent-triage/)** right in your browser (Client-Side Live Demo Mode preloaded with real 40-case benchmark data & 15% chaos timeout recovery) — or edit [`docs/architecture.excalidraw`](docs/architecture.excalidraw) directly in [excalidraw.com](https://excalidraw.com).

---

## Measured 40-Case Benchmark Results (15% Injected API Timeouts)

Measured by running `uv run python -m eval.run_benchmark --timeout-rate 0.15 --seed 42 --enforce-gates` across all 40 realistic contact-center scenarios (`eval/scenarios_40.json`), auditing the live SQLAlchemy database after every ticket:

| Metric | Single Monolithic Prompt Baseline | Scoped Multi-Agent + Idempotent MCP | Delta / Impact |
|---|---:|---:|---|
| **End-to-End Policy Pass Rate** | 42.50% (17/40) | **100.00% (40/40)** | **+57.50 pp** |
| **Decision Accuracy** | 52.50% | **100.00%** | **+47.50 pp** |
| **Exact Payout Accuracy (DB-Verified)** | 52.50% | **100.00%** | **+47.50 pp** |
| **Hallucinated Order IDs** | 2 | **0** | **100% eliminated** |
| **Duplicate Refunds / Credits (DB)** | 7 | **0** | **7 duplicates prevented** |
| **Unauthorized Overpayments** | $1,468.00 | **$0.00** | **$1,468.00 saved** |
| **Injected API Timeouts (Pre / Post-Commit)** | 8 (1 / 7) | **10 (1 / 9)** | Chaos verified |
| **Idempotent Replays Recovered** | 0 | **9** | **100% post-commit recovery** |
| **Mean Tokens / Ticket** | 2,111.2 | **641.1** | **-69.6% tokens** |
| **Mean Cost / Resolved Ticket (USD)** | $0.006550 | **$0.001277** | **-80.5% cost** |
| **Mean Latency / P95 Latency** | 39.46 ms / 68.27 ms | **47.64 ms / 104.51 ms** | Sub-105ms P95 (incl. chaos retries) |
| **CI Regression Gates** | — | **7 / 7 PASSED** | Enforced in GitHub Actions |

Full per-case machine-readable benchmark output is stored in [`reports/eval_report.json`](reports/eval_report.json).

---

## Key Capabilities

1. **Enterprise CRM, Orders, Policies & Idempotency Database (`src/crm_db/`)**
   - SQLAlchemy 2.0 ORM targeting PostgreSQL 16 with automatic SQLite dev/test fallback.
   - Multi-tier customer dataset (`standard`, `gold`, `enterprise`), `orders`, `line_items`, `refunds`, `credits`, `tickets`, `idempotency_keys`, and versioned `refund_policies` (`v2.2` superseded, `v2.3` active).
2. **Model Context Protocol (MCP) Server with Strict Idempotency & Chaos Injection (`src/mcp_server/`)**
   - JSON-RPC 2.0 MCP server (`initialize`, `tools/list`, `tools/call`) available in-process, over HTTP (`/api/v1/mcp/rpc`), and via official `mcp` Python SDK stdio (`python -m src.mcp_server.server`).
   - **5 Read Tools**: `get_customer_profile`, `list_customer_orders`, `get_order_details`, `lookup_tier_policy`, `get_ticket_history`.
   - **4 Mutating Tools** requiring `idempotency_key` + canonical SHA-256 payload hash verification: `issue_refund`, `apply_account_credit`, `update_ticket_status`, `escalate_to_human_tier2`.
   - **Chaos Fault Injector**: Injects configurable `pre_commit` and `post_commit` timeouts to prove agent retries never double-refund or double-credit.
3. **Three Strictly Scoped Agents (`src/agents/`)**
   - **Agent 1 — Intent & Tier Triage (`triage.py`)**: Classifies 7 contact-center intents, scores sentiment/escalation risk, checks missing fields, emits compact `TriageHandoff` (raw transcript dropped).
   - **Agent 2 — Knowledge & Order Lookup (`lookup.py`)**: Uses read-only MCP tools to evaluate return windows (+ damaged bonus days), final-sale flags, 90-day refund caps, multi-order totals, and billing overcharges; emits `LookupHandoff`.
   - **Agent 3 — Action & Escalation (`resolver.py`)**: Executes deterministic resolution (`auto_refund`, `partial_credit`, `request_info`, `escalate_tier2`, `info_resolved`) with idempotent retry recovery and empathetic customer response generation.
   - **Single Monolithic Baseline (`monolithic_baseline.py`)**: Included for honest head-to-head benchmarking.
4. **LangFuse / OpenTelemetry-Compatible Per-Task Observability (`src/telemetry/`)**
   - Records every agent span, handoff, MCP call, injected timeout, idempotent replay, token count, USD cost, and P50/P95 latency. Optional real LangFuse ingestion export via `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`.
5. **FastAPI Service & Vite + React + TypeScript Ops Console (`src/api/`, `frontend/`)**
   - Live ticket simulator with configurable chaos timeout slider (0%–50%), typed handoff viewer, MCP trace waterfall & idempotency retry logs, and benchmark KPI comparison panel.

---

## Quickstart

### 1. Local Backend, Tests & 40-Case Benchmark (`uv`)

```bash
uv sync --extra dev

# Run full test suite (DB idempotency chaos, MCP contracts, 3 agents, telemetry, FastAPI, 40-case gate)
uv run pytest -v

# Lint
uv run ruff check src eval tests

# Run 40-case head-to-head benchmark under 15% injected API timeouts
uv run python -m eval.run_benchmark --timeout-rate 0.15 --seed 42 --enforce-gates

# Start FastAPI server on http://localhost:8000
uv run uvicorn src.api.app:app --reload --port 8000
```

### 2. Ops Dashboard (`frontend/`)

```bash
cd frontend
npm install
npm run dev       # http://localhost:5173 (proxies /api -> localhost:8000)
npm run build     # Production TypeScript + Vite verification
```

### 3. Standalone MCP Stdio Server

```bash
uv run python -m src.mcp_server.server
```

### 4. Full Stack via Docker Compose (PostgreSQL 16 + FastAPI + React/Nginx)

```bash
docker compose up --build
# API: http://localhost:8000/docs
# Ops Dashboard: http://localhost:3000
```

---

## REST & MCP API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Service health, DB status, active LLM provider, registered MCP tools |
| `POST` | `/api/v1/tickets/resolve` | Resolve a ticket via `scoped_multi_agent` or `monolithic_baseline` with optional `timeout_rate` |
| `GET` | `/api/v1/tickets/{ticket_id}` | Inspect persisted ticket, refunds, credits, idempotency keys, and full trace |
| `GET` | `/api/v1/metrics/cost-summary` | LangFuse-style cost/ticket, token usage, P50/P95 latency, retry & replay counters |
| `GET` | `/api/v1/traces` | Recent end-to-end execution traces with nested MCP & retry spans |
| `GET` | `/api/v1/benchmarks/latest` | Latest 40-case head-to-head benchmark report |
| `GET` | `/api/v1/customers` | Seeded enterprise customer directory & orders |
| `POST` | `/api/v1/mcp/rpc` | Direct JSON-RPC 2.0 MCP endpoint (`initialize`, `tools/list`, `tools/call`) |

---

## Cloud Deployment Artifacts

- **AWS ECS Fargate + Bedrock**: [`deploy/aws/ecs-task-definition.json`](deploy/aws/ecs-task-definition.json), [`deploy/aws/iam-policy.json`](deploy/aws/iam-policy.json)
- **GCP Cloud Run + Vertex AI**: [`deploy/gcp/cloud-run-service.yaml`](deploy/gcp/cloud-run-service.yaml)
- **Architecture Diagrams**: See [`ARCHITECTURE.md`](ARCHITECTURE.md)
