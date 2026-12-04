import type {
  BenchmarkReport,
  CostSummary,
  ResolutionResult,
  TraceRecord,
} from "./types";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "";

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!resp.ok) {
    const body = await resp.text();
    throw new Error(`HTTP ${resp.status}: ${body}`);
  }
  return (await resp.json()) as T;
}

export interface ResolvePayload {
  customer_id?: string;
  customer_email?: string;
  order_ids: string[];
  subject: string;
  message: string;
  channel: string;
  pipeline: "scoped_multi_agent" | "monolithic_baseline";
  timeout_rate: number;
}

export const api = {
  health: () =>
    fetchJson<{
      status: string;
      llm_provider: string;
      mcp_tools_registered: number;
    }>("/health"),
  resolveTicket: (payload: ResolvePayload) =>
    fetchJson<ResolutionResult>("/api/v1/tickets/resolve", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  costSummary: () => fetchJson<CostSummary>("/api/v1/metrics/cost-summary"),
  traces: (limit = 25) =>
    fetchJson<{ count: number; traces: TraceRecord[] }>(
      `/api/v1/traces?limit=${limit}`
    ),
  latestBenchmark: () =>
    fetchJson<BenchmarkReport>("/api/v1/benchmarks/latest"),
};
