# Architecture — Multi-Agent CRM & Contact-Center Resolution Pipeline

**[Live Interactive Demo](https://ritwikareddykancharla.github.io/crm-multiagent-triage/)** · **[Editable Excalidraw](docs/architecture.excalidraw)**

![Architecture Diagram](docs/architecture.svg)

## 1. Design Goals & Architectural Principles

Enterprise contact-center automation fails in production for three predictable reasons:
1. **Context bloat & prompt interference**: Stuffing raw multi-turn transcripts, all policy tiers, and full order histories into a single monolithic prompt inflates token cost by 3x–4x and degrades policy rule adherence.
2. **Duplicate financial mutations under network timeouts**: Payment and CRM APIs experience transient post-commit timeouts (the database commits the refund, but the HTTP response drops). Naive agent retries generate duplicate refunds or credits.
3. **Unchecked order hallucination & missing-info guessing**: Unscoped prompts guess the customer's latest order when an order ID is missing or ignore tier-specific escalation gates.

This repository addresses all three with:
- **Three strictly scoped agents** communicating exclusively through **typed Pydantic v2 handoff contracts** (`TriageHandoff`, `LookupHandoff`, `ResolutionResult`) — raw customer transcripts are dropped after Agent 1.
- **Model Context Protocol (MCP) JSON-RPC 2.0 tool server** separating read tools from mutating tools, where every mutating tool enforces **database-persisted idempotency keys + canonical SHA-256 payload hashing** inside a single atomic transaction.
- **Built-in chaos fault injector** (`pre_commit` and `post_commit` timeouts at configurable `timeout_rate`) verified continuously in a 40-case CI regression gate.
- **LangFuse / OpenTelemetry-compatible per-task tracer** capturing every agent span, MCP tool call, timeout/retry event, token count, USD cost per resolved ticket, and P50/P95 latency.

---

## 2. Three-Agent Typed Handoff Flow

```mermaid
flowchart LR
    T["Incoming TicketInput (Chat / Email)"] --> A1["Agent 1: Intent & Tier Triage (src/agents/triage.py)"]
    A1 -- "MCP Read: get_customer_profile" --> MCP_R["MCP Read Tool Layer"]
    A1 -- "Typed Pydantic Handoff: TriageHandoff (raw transcript dropped)" --> A2["Agent 2: Knowledge & Order Lookup (src/agents/lookup.py)"]
    A2 -- "MCP Read: get_order_details, list_customer_orders, lookup_tier_policy, get_ticket_history" --> MCP_R
    MCP_R <--> DB[("PostgreSQL 16 / SQLite CRM DB")]
    A2 -- "Typed Pydantic Handoff: LookupHandoff (exact eligibility & policy violations)" --> A3["Agent 3: Action & Escalation (src/agents/resolver.py)"]
    A3 -- "Idempotent MCP Mutations + Retry Loop" --> MCP_W["MCP Mutating Tool Layer (issue_refund, apply_account_credit, update_ticket_status, escalate_to_human_tier2)"]
    MCP_W <--> DB
    A3 --> OUT["ResolutionResult (Customer Response + Audit Summary)"]
    A1 -. "Spans & Token Cost" .-> TR["LangFuse / OTel Tracer"]
    A2 -. "Spans & Token Cost" .-> TR
    A3 -. "Spans, Retries & Replays" .-> TR
```

### Agent Scope & Tool Permissions

| Stage | Module | Allowed MCP Tools | Input Contract | Output Contract |
|---|---|---|---|---|
| **Agent 1: Triage** | `src/agents/triage.py` | `get_customer_profile` | `TicketInput` | `TriageHandoff` |
| **Agent 2: Lookup** | `src/agents/lookup.py` | `get_customer_profile`, `get_order_details`, `list_customer_orders`, `lookup_tier_policy`, `get_ticket_history` | `TriageHandoff` | `LookupHandoff` |
| **Agent 3: Resolver** | `src/agents/resolver.py` | `issue_refund`, `apply_account_credit`, `update_ticket_status`, `escalate_to_human_tier2` | `TriageHandoff` + `LookupHandoff` | `ResolutionResult` |

---

## 3. MCP Idempotency Sequence Under 15% Post-Commit Timeout Fault Injection

The most dangerous distributed systems failure in payment/refund agents is a **post-commit timeout**: the refund row commits to PostgreSQL, then the network drops before the JSON-RPC response returns.

```mermaid
sequenceDiagram
    participant R as Agent 3 (Resolver)
    participant M as MCP Server (CRMToolServer)
    participant F as FaultInjector (15% timeout_rate)
    participant DB as PostgreSQL (refunds + idempotency_keys)

    Note over R: Deterministic Key: idem:TKT-EV-007:issue_refund:ORD-6001
    R->>M: tools/call issue_refund(order=ORD-6001, $620, key=idem:...)
    M->>F: decide_fault_phase() -> "post_commit"
    M->>DB: BEGIN TX -> Check idempotency_keys (miss)
    M->>DB: INSERT refunds ($620) + INSERT idempotency_keys(key, sha256_hash, response_json)
    DB-->>M: COMMIT OK (Refund persisted!)
    M->>F: trigger_timeout(phase="post_commit")
    F-->>R: JSON-RPC Error -32008 (MCPTimeoutError)

    Note over R: Retry Attempt 2 (reuses EXACT SAME idempotency_key)
    R->>M: tools/call issue_refund(order=ORD-6001, $620, key=idem:...)
    M->>DB: SELECT idempotency_keys WHERE key = 'idem:...'
    DB-->>M: HIT (request_hash matches!)
    Note over M,DB: ZERO new refund rows written!
    M-->>R: Cached response_json (refund_id=REF-..., idempotent_replay=true)
```

If a buggy caller attempts to reuse an existing `idempotency_key` with a **modified payload** (e.g., different refund amount), `CRMToolRegistry` compares the canonical SHA-256 request hash and rejects the call with `IdempotencyConflictError` (JSON-RPC `-32009`).

---

## 4. Cloud Deployment Topology (AWS ECS Fargate & GCP Cloud Run)

```mermaid
flowchart TB
    subgraph ClientLayer["Contact-Center Channels & Ops UI"]
        CH["Chat / Email / Zendesk / Salesforce Webhook"]
        UI["Ops Dashboard (Vite + React + TS)"]
    end

    subgraph AWS["AWS Reference Deployment (deploy/aws/)"]
        ALB["Application Load Balancer"]
        ECS["ECS Fargate Service (crm-multiagent-triage-api)"]
        BR["Amazon Bedrock (Claude 3.5 Haiku / Sonnet)"]
        RDS[("Amazon RDS PostgreSQL 16")]
        SM["AWS Secrets Manager"]
        CW["CloudWatch Logs + LangFuse"]
        ALB --> ECS
        ECS --> BR
        ECS --> RDS
        ECS --> SM
        ECS --> CW
    end

    subgraph GCP["GCP Reference Deployment (deploy/gcp/)"]
        GLB["Cloud Load Balancing"]
        CR["Cloud Run Gen2 Service (min=1, max=20)"]
        VX["Vertex AI (Gemini 2.0 Flash)"]
        CSQL[("Cloud SQL PostgreSQL 16")]
        GSM["Secret Manager"]
        GLB --> CR
        CR --> VX
        CR --> CSQL
        CR --> GSM
    end

    CH --> ALB
    UI --> ALB
    CH -. "Multi-cloud portable" .-> GLB
```

---

## 5. Observability & CI Regression Gates

Every ticket execution emits a `TraceRecord` containing nested `SpanRecord` objects (`agent`, `llm_call`, `mcp_tool`, `handoff`, `retry`) with exact token counts and USD costs computed from published model pricing tables. When `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are provided, traces export asynchronously to LangFuse without blocking ticket resolution.

GitHub Actions (`.github/workflows/ci.yml`) runs `eval/run_benchmark.py --timeout-rate 0.15 --seed 42 --enforce-gates` on every pull request and blocks merges if:
- End-to-end 40-case pass rate drops below **95%**
- **Any** duplicate refund or credit is persisted in the database (`> 0`)
- **Any** order ID is hallucinated on missing-info tickets (`> 0`)
- Mean cost per resolved ticket exceeds **$0.005**
- Scoped multi-agent fails to outperform the monolithic baseline on both accuracy and cost
