// --- SSE Event Types ---

export interface SSEEvent {
  event?: string;
  data: string;
}

export interface AgentTurnStartEvent {
  agent: string;
  input: string;
}

export interface InferenceStartEvent {
  model: string;
  engine: string;
  turn: number;
}

export interface InferenceEndEvent {
  model: string;
  engine: string;
  turn: number;
}

export interface ToolCallStartEvent {
  tool: string;
  arguments: string;
}

export interface ToolCallEndEvent {
  tool: string;
  success: boolean;
  latency: number;
}

// --- Chat Types ---

export interface ToolCallInfo {
  id: string;
  tool: string;
  arguments: string;
  status: 'running' | 'success' | 'error';
  result?: string;
  latency?: number;
}

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export interface MessageTelemetry {
  engine?: string;
  model_id?: string;
  tokens_per_sec?: number;
  ttft_ms?: number;
  total_ms?: number;
  complexity_score?: number;
  complexity_tier?: string;
  suggested_max_tokens?: number;
  orchestration?: OrchestrationSummary;
}

/** What JARVIS actually did: the plan it validated and each delegated step. */
export interface OrchestrationFailure {
  category?: string;
  message?: string;
  retry_safety?: string;
  retryable?: boolean;
  correlation_id?: string;
}

export interface OrchestrationSummary {
  /** Every step completed without an unresolved problem. NOT proof of outcome. */
  ok: boolean;
  /**
   * Grade of the tool evidence behind this answer. `none` means no tool ran,
   * so nothing was verified — never read `ok` alone.
   */
  tool_evidence?: 'verified' | 'unverified' | 'failed' | 'none';
  verified_tools?: number;
  failed_tools?: number;
  unverified_tools?: number;
  /** Steps that recovered by dropping the tool, so contributed no evidence. */
  abandoned_steps?: number;
  degraded?: boolean;
  needs_attention: string[];
  plan?: {
    source: string;
    /** Why the plan fell back, when it did. */
    notes?: string;
    steps: Array<{ step: number; goal: string; agent: string; kind: string }>;
  };
  steps?: Array<{
    step: number | null;
    agent: string;
    model: string;
    verified_tools: number;
    failed_tools: number;
    unverified_tools: number;
    recovered: boolean;
    /** Wall-clock time this step occupied, measured by the coordinator. */
    duration_ms?: number;
    /** Never ran because a dependency did not succeed. Not a failure of this step. */
    blocked?: boolean;
    /** The specialist replaced during recovery, when reassignment happened. */
    reassigned_from?: string;
    /** Why an earlier attempt of this step failed, kept when a later one succeeded. */
    prior_failure?: string;
    /** Recovery answered without any tool although an earlier attempt tried one. */
    abandoned_tool?: boolean;
    /**
     * Tools this step's prose says it used, when no call to them succeeded.
     * The answer carries a matching denial sentence; this is the structured form.
     */
    claimed_tools?: string[];
    /** What shared memory contributed: counts only, never content. */
    memory?: {
      used: boolean;
      results?: number;
      facts?: number;
      tokens?: number;
      error?: string;
      /** Which query retrieved it: the step's own goal, or the user's wording. */
      query?: 'step' | 'turn';
      /** Documents a positive `context_min_score` removed before they arrived. */
      dropped?: number;
      /** Documents the token budget removed because they did not fit. */
      dropped_by_budget?: number;
      /** Facts the token budget refused or cleared to fit a document. */
      facts_dropped?: number;
    };
    error: string;
    /** Why a tool call failed, when one did. */
    tool_error?: string;
    /** Classified failure for this step: category, message, retry safety. */
    failure?: {
      category?: string;
      message?: string;
      retry_safety?: string;
      retryable?: boolean;
      correlation_id?: string;
    };
    /** How the step recovered, or why it was not retried. */
    recovery?: {
      attempts?: number;
      recovered?: boolean;
      reassigned_from?: string;
      initial_failure?: OrchestrationFailure;
      retry_blocked?: OrchestrationFailure;
    };
    /** Stable `task/stepN` identity, usable to join a log line to a receipt. */
    correlation_id?: string;
  }>;
  /** Identity of this run. Receipts carry it as `parent_task_id`. */
  task_id?: string;
  /** Project scope the run executed in, when one was resolved. */
  project?: string;
  /**
   * Measured stage latency in milliseconds. Distinct from the transport-level
   * `total_ms`: this says whether planning, tool steps or synthesis was slow.
   */
  timings?: {
    plan_ms?: number;
    steps_ms?: number;
    synthesis_ms?: number;
    total_ms?: number;
  };
  /**
   * Step tallies. `failed` counts steps whose work did not complete, including
   * one that recovered by dropping its tool; `partial` is true when any step
   * is missing.
   */
  progress?: {
    total: number;
    completed: number;
    blocked: number;
    failed: number;
    partial: boolean;
  };
  /** Operation receipts the executor minted, reduced to counts. */
  receipts_summary?: {
    total: number;
    execution: Record<string, number>;
    verification: Record<string, number>;
    failures?: Record<string, number>;
  };
  /**
   * One entry per operation the executor actually recorded, read from the
   * process ledger by task id — never from the answer's own claims. This is
   * what lets the UI separate "executed", "verified", "blocked" and "failed".
   */
  receipts?: Array<{
    operation_id: string;
    /** Tool family, e.g. `code`, `file`, `network`, `browser`. */
    type?: string;
    requested_action?: string;
    /** `succeeded`, `failed` or `blocked`. */
    execution_status: string;
    /** `verified`, `not_verified`, `verification_failed`. */
    verification_status: string;
    responsible?: string;
    /** Present when a human approval authorised the call; joins it to the decision. */
    confirmation_id?: string;
    input_refs?: string[];
    output_refs?: string[];
    /**
     * What an independent check actually re-observed, e.g.
     * `{ content_read_back_matched: true }`. Only the executor's registered
     * verifier can set these, so their presence is the receipt's proof, not a
     * claim copied from the tool or from the page.
     */
    evidence?: Record<string, boolean | number | string | null>;
    error?: string;
    timestamp?: number;
  }>;
  /** Failures by category, plus how many were recovered or refused a retry. */
  failures?: {
    by_category: Record<string, number>;
    recovered?: number;
    retry_blocked?: number;
  };
  /** One entry per error, with the step and correlation id that produced it. */
  errors?: Array<{
    step: number | null;
    message: string;
    category?: string;
    correlation_id?: string;
    recovered?: boolean;
  }>;
  /** What this run could not do, in the user's terms. */
  limitations?: string[];
  /** Whether the answer's numbers agree with the verified tool values. */
  synthesis?: {
    consistent: boolean;
    conflicts: string[];
    verified_values: string[];
    withheld?: boolean;
  };
  /**
   * Is each source about the question, and does each claim have a retrieved
   * passage behind it? `term_coverage` is a countable fraction, not confidence.
   */
  research_quality?: {
    sources_used: number;
    sources_rejected: number;
    /**
     * Sources whose fetch was checked by a second fetch of the same URL and
     * matched. Lower than `sources_used` means "read", not "reproducible".
     */
    sources_verified?: number;
    rejected?: Array<{ url: string; host: string; reason: string }>;
    claim_status?: Record<string, number>;
    claims?: Array<{
      claim: string;
      verification: string;
      source_url?: string;
      passage_ref?: string;
      term_coverage?: number;
    }>;
    contradictions?: Array<{
      subject: string[];
      left: string;
      right: string;
    }>;
    stale_sources?: number;
    withheld_from_synthesis?: number;
  };
  /** Step indexes that genuinely ran concurrently; empty means the run was serial. */
  parallel_groups?: number[][];
  /** Steps that reported contradictory results for the same artifact. */
  conflicts?: string[];
  /**
   * Registered agents the planner was not offered, with the reason. These steps
   * would have failed here, so JARVIS said so instead of trying them.
   */
  unavailable_agents?: Array<{ agent: string; reason: string }>;
}

export interface TimeRange {
  start?: string;
  end?: string;
}

export interface ResearchSource {
  ref: number;
  title?: string;
  sender?: string;
  date?: string;
  url?: string;
}

export interface ResearchSearchTrace {
  id: string;
  query: string;
  person?: string;
  timeRange?: TimeRange | string;
  status: 'pending' | 'complete';
  numHits?: number;
  topTitles?: string[];
}

export type ResearchEvent =
  | {
      type: 'search_call';
      arguments: {
        query: string;
        person?: string;
        time_range?: TimeRange | string;
      };
    }
  | {
      type: 'search_result';
      num_hits: number;
      top_titles?: string[];
      sources?: ResearchSource[];
    }
  | { type: 'synthesis'; text: string }
  | {
      type: 'system_metrics';
      power_w: number;
      energy_j: number;
      duration_s: number;
    }
  | { type: 'done'; usage?: TokenUsage }
  | { type: 'error'; message: string };

export interface LiveEnergyMetrics {
  power_w: number;
  energy_j: number;
  duration_s: number;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: number;
  toolCalls?: ToolCallInfo[];
  researchTraces?: ResearchSearchTrace[];
  researchSources?: ResearchSource[];
  isResearch?: boolean;
  usage?: TokenUsage;
  telemetry?: MessageTelemetry;
  audio?: { url: string };
}

export interface Conversation {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  model: string;
  messages: ChatMessage[];
}

export interface ConversationStore {
  version: 1;
  conversations: Record<string, Conversation>;
  activeId: string | null;
}

// --- Stream State ---

export interface StreamState {
  conversationId: string | null;
  isStreaming: boolean;
  phase: string;
  elapsedMs: number;
  activeToolCalls: ToolCallInfo[];
  content: string;
}

// --- API Types ---

export interface ModelInfo {
  id: string;
  object: string;
  created: number;
  owned_by: string;
}

export interface ProviderSavings {
  provider: string;
  label: string;
  input_cost: number;
  output_cost: number;
  total_cost: number;
  energy_wh: number;
  energy_joules: number;
  flops: number;
}

export interface SavingsData {
  total_calls: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  local_cost: number;
  per_provider: ProviderSavings[];
  token_counting_version?: number;
}

export interface ServerInfo {
  model: string;
  agent: string | null;
  engine: string;
  /** Backend that actually serves `model` when several engines are wrapped. */
  served_by?: string;
  /** Model ids more than one engine advertises; the first engine keeps them. */
  ambiguous_models?: string[];
}

// --- Log Types ---

export interface LogEntry {
  timestamp: number;
  level: 'info' | 'warn' | 'error';
  category: 'server' | 'model' | 'chat' | 'tool';
  message: string;
}
