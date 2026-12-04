export interface TriageHandoff {
  ticket_id: string;
  intent: string;
  sentiment: string;
  escalation_risk_score: number;
  customer_id: string | null;
  customer_email: string | null;
  customer_tier: string | null;
  vip_flag: boolean;
  extracted_order_ids: string[];
  missing_fields: string[];
  needs_clarification: boolean;
  key_facts: string[];
}

export interface OrderEligibility {
  order_id: string;
  found: boolean;
  status: string;
  total_amount_usd: number;
  billing_overcharge_usd: number;
  days_since_delivery: number | null;
  effective_window_days: number;
  within_return_window: boolean;
  has_final_sale_item: boolean;
  eligible_for_auto_refund: boolean;
  recommended_refund_usd: number;
  recommended_credit_usd: number;
  ineligibility_reasons: string[];
  product_names: string[];
}

export interface LookupHandoff {
  ticket_id: string;
  prior_tickets_count: number;
  total_eligible_refund_usd: number;
  total_requested_refund_usd: number;
  eligible_credit_usd: number;
  exceeds_tier_refund_cap: boolean;
  exceeds_90d_refund_limit: boolean;
  policy_violations: string[];
  lookup_complete: boolean;
  missing_info_reasons: string[];
  dispute_summary: string;
  orders: OrderEligibility[];
}

export interface ResolutionResult {
  ticket_id: string;
  pipeline: string;
  decision: string;
  intent: string;
  sentiment: string;
  customer_id: string | null;
  customer_tier: string | null;
  order_ids_verified: string[];
  refund_issued_usd: number;
  credit_issued_usd: number;
  refund_ids: string[];
  credit_ids: string[];
  escalated: boolean;
  escalation_reason: string | null;
  assigned_queue: string;
  ticket_status: string;
  customer_response: string;
  audit_summary: string;
  trace_id: string;
  idempotency_keys_used: string[];
  retries_performed: number;
  timeouts_encountered: number;
  idempotent_replays: number;
  triage_handoff: TriageHandoff | null;
  lookup_handoff: LookupHandoff | null;
  total_tokens: number;
  total_cost_usd: number;
  latency_ms: number;
}

export interface SpanRecord {
  span_id: string;
  parent_span_id: string | null;
  trace_id: string;
  name: string;
  kind: string;
  agent_name: string;
  start_offset_ms: number;
  duration_ms: number;
  status: string;
  model: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  attributes: Record<string, unknown>;
}

export interface TraceRecord {
  trace_id: string;
  ticket_id: string;
  pipeline: string;
  decision: string;
  started_at: string;
  duration_ms: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  total_cost_usd: number;
  mcp_calls: number;
  retries: number;
  timeouts_injected: number;
  idempotent_replays: number;
  spans: SpanRecord[];
}

export interface CostSummary {
  total_traces: number;
  pipeline_filter: string;
  total_cost_usd: number;
  mean_cost_per_ticket_usd: number;
  mean_tokens_per_ticket: number;
  mean_latency_ms: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
  total_mcp_calls: number;
  total_timeouts_injected: number;
  total_retries: number;
  total_idempotent_replays: number;
  decisions_breakdown: Record<string, number>;
  fault_injector?: {
    total_mutating_calls: number;
    injected_pre_commit_timeouts: number;
    injected_post_commit_timeouts: number;
    idempotent_replays: number;
  };
}

export interface PipelineEvalMetrics {
  pipeline: string;
  total_cases: number;
  decision_accuracy_pct: number;
  amount_accuracy_pct: number;
  end_to_end_pass_rate_pct: number;
  passed_cases: number;
  hallucinated_order_count: number;
  duplicate_mutations_count: number;
  overpayments_usd: number;
  total_injected_timeouts: number;
  injected_pre_commit_timeouts: number;
  injected_post_commit_timeouts: number;
  idempotent_replays_recovered: number;
  mean_tokens_per_ticket: number;
  mean_cost_per_ticket_usd: number;
  mean_latency_ms: number;
  p95_latency_ms: number;
  category_breakdown: Record<
    string,
    { passed: number; total: number; pass_rate_pct: number }
  >;
}

export interface BenchmarkReport {
  generated_at: string;
  scenario_count: number;
  timeout_rate: number;
  monolithic_baseline: PipelineEvalMetrics;
  scoped_multi_agent: PipelineEvalMetrics;
  comparison: {
    accuracy_lift_pp: number;
    token_reduction_pct: number;
    cost_reduction_pct: number;
    duplicates_eliminated: number;
    overpayments_prevented_usd: number;
  };
  ci_gates: Record<string, boolean>;
  ci_passed: boolean;
}
