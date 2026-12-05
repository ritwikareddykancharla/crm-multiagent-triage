import type {
  BenchmarkReport,
  CostSummary,
  ResolutionResult,
  TraceRecord,
} from "./types";
import { demoEngine, STATIC_BENCHMARK_REPORT } from "./demoEngine";

const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "";

let demoModeActive = false;

export function isDemoMode(): boolean {
  return demoModeActive;
}

async function fetchJsonWithTimeout<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = 1500
): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(`${API_BASE}${path}`, {
      headers: { "Content-Type": "application/json" },
      signal: controller.signal,
      ...init,
    });
    if (!resp.ok) {
      const body = await resp.text();
      throw new Error(`HTTP ${resp.status}: ${body}`);
    }
    const contentType = resp.headers.get("content-type") ?? "";
    if (!contentType.includes("application/json")) {
      throw new Error("Non-JSON response (static hosting)");
    }
    return (await resp.json()) as T;
  } finally {
    window.clearTimeout(timer);
  }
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

export interface HealthResponse {
  status: string;
  llm_provider: string;
  mcp_tools_registered: number;
  mode?: "fastapi" | "client_demo";
}

export const api = {
  health: async (): Promise<HealthResponse> => {
    try {
      const live = await fetchJsonWithTimeout<HealthResponse>("/health", undefined, 1200);
      demoModeActive = false;
      return { ...live, mode: "fastapi" };
    } catch {
      demoModeActive = true;
      return {
        status: "ok",
        llm_provider: "browser-deterministic-sim",
        mcp_tools_registered: 9,
        mode: "client_demo",
      };
    }
  },

  resolveTicket: async (payload: ResolvePayload): Promise<ResolutionResult> => {
    if (demoModeActive) {
      return demoEngine.resolveTicket(payload);
    }
    try {
      return await fetchJsonWithTimeout<ResolutionResult>(
        "/api/v1/tickets/resolve",
        {
          method: "POST",
          body: JSON.stringify(payload),
        },
        4000
      );
    } catch {
      demoModeActive = true;
      return demoEngine.resolveTicket(payload);
    }
  },

  costSummary: async (): Promise<CostSummary> => {
    if (demoModeActive) {
      return demoEngine.getCostSummary();
    }
    try {
      return await fetchJsonWithTimeout<CostSummary>("/api/v1/metrics/cost-summary");
    } catch {
      demoModeActive = true;
      return demoEngine.getCostSummary();
    }
  },

  traces: async (
    limit = 25
  ): Promise<{ count: number; traces: TraceRecord[] }> => {
    if (demoModeActive) {
      return demoEngine.getTraces(limit);
    }
    try {
      return await fetchJsonWithTimeout<{ count: number; traces: TraceRecord[] }>(
        `/api/v1/traces?limit=${limit}`
      );
    } catch {
      demoModeActive = true;
      return demoEngine.getTraces(limit);
    }
  },

  latestBenchmark: async (): Promise<BenchmarkReport> => {
    if (demoModeActive) {
      return STATIC_BENCHMARK_REPORT;
    }
    try {
      return await fetchJsonWithTimeout<BenchmarkReport>("/api/v1/benchmarks/latest");
    } catch {
      demoModeActive = true;
      return STATIC_BENCHMARK_REPORT;
    }
  },
};
