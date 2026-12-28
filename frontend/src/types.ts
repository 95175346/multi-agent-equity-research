export type AnalystName =
  | 'market_analyst'
  | 'fundamentals_analyst'
  | 'index_analyst'
  | 'sector_analyst'
  | 'news_analyst'
  | 'social_analyst'
  | 'chip_analyst'
  | 'valuation_analyst'

export type ResearchDepth = '快速' | '基础' | '标准' | '深度' | '全面'
export type TaskStatus = 'queued' | 'pending' | 'running' | 'completed' | 'partial' | 'failed'
export type NodeState = 'pending' | 'running' | 'completed' | 'failed' | 'skipped' | 'blocked'

export interface AnalystOption {
  id: AnalystName
  label: string
  default?: boolean
}

export interface ModelPricing {
  currency?: string | null
  input_price_per_1k?: number | null
  output_price_per_1k?: number | null
  cached_input_price_per_1k?: number | null
  reasoning_output_price_per_1k?: number | null
  pricing_version?: string | null
  pricing_note?: string | null
}

export interface ModelOption {
  id: string
  provider?: string | null
  model_name?: string | null
  enabled?: boolean
  available?: boolean
  availability_reason?: string | null
  capabilities?: string[]
  context_window?: number | null
  max_tokens?: number | null
  token_param?: string | null
  temperature?: number | null
  thinking?: boolean | null
  reasoning_effort?: string | null
  pricing?: ModelPricing | null
}

export interface ConfigProvider {
  id: string
  type?: string | null
  configured: boolean
  requires_api_key?: boolean
  api_key_env?: string | null
}

export interface ConfigSummary {
  app_name: string
  app_version: string
  config_version: string | null
  requires_restart: boolean
  reload_scope: string
  mongodb: {
    configured?: boolean
    scheme?: string
    database?: string
    tls?: boolean
    auth_source_configured?: boolean
    database_in_uri_matches?: boolean
  }
  redis: {
    configured?: boolean
    scheme?: string
    db?: number
    tls?: boolean
    auth_configured?: boolean
  }
  queue: {
    visibility_timeout_seconds?: number
    max_attempts?: number
    poll_interval_seconds?: number
    cleanup_interval_seconds?: number
  }
  research: {
    demo_mode?: boolean
    market_analyst_lookback_days?: number
  }
  data_source: {
    name?: string
    enabled?: boolean
    timeout_seconds?: number
    max_retries?: number
    market_lookback_days?: number
    quote_lookback_days?: number
    financial_years?: number
    news_window_days?: number
    last_sync?: Record<string, any> | null
  }
  model_catalog: Record<string, any>
}

export interface ComponentHealth {
  status?: string
  ok?: boolean
  latency_ms?: number
  error_category?: string | null
  message?: string
  target?: string
  database?: string
  database_exists?: boolean | null
  db?: number
  available?: boolean
  availability_reason?: string
  model_id?: string | null
  version?: string | null
  missing?: string[]
  [key: string]: unknown
}

export interface ConfigHealthReport {
  ready: boolean
  ready_for_research: boolean
  ready_for_memory: boolean
  config_version: string | null
  components: {
    mongodb: ComponentHealth
    redis: ComponentHealth
    model_catalog: ComponentHealth
    models: Record<string, any>
    embedding: ComponentHealth
    indexes: ComponentHealth
    data_source: ComponentHealth & { last_sync?: Record<string, any> | null }
    tool_bindings: ComponentHealth
  }
  warnings: string[]
}

export interface ConfigModelsPayload {
  status: string
  version?: string | null
  default_model: string | null
  reflection_model: string | null
  roles: Record<string, string>
  providers: ConfigProvider[]
  models: ModelOption[]
  embedding: Record<string, unknown>
  base_urls?: Record<string, string | null>
}

export interface ConfigTestRequest {
  target: 'mongodb' | 'redis' | 'model' | 'embedding'
  model_id?: string | null
}

export interface ConfigTestResult {
  ok: boolean
  target: string
  status: string
  latency_ms?: number
  error_category?: string | null
  message?: string
  model_id?: string | null
  dimensions?: number
}

export interface ResearchMeta {
  app_name: string
  frontend_title: string
  default_model: string | null
  models: ModelOption[]
  analysts: AnalystOption[]
  depths: ResearchDepth[]
  demo_mode: boolean
  demo_fixture?: { symbol: string; analysis_date: string } | null
}

export interface ResearchTaskRequest {
  symbol: string
  analysis_date: string
  model: string
  enabled_analysts: AnalystName[]
  research_depth: ResearchDepth
  with_researchers: boolean
  with_manager: boolean
  with_risk: boolean
  with_final_brief: boolean
  with_reflection: boolean
  risk_self_debate?: boolean | null
}

export interface DebateTurn {
  round_number: number
  sequence_number: number
  speaker: 'bull' | 'bear'
  status: 'completed' | 'failed'
  output_text: string
  error_summary?: string | null
  error_stage?: string | null
  report_refs?: string[]
}

export interface DebateState {
  status: string
  max_rounds: number
  completed_rounds: number
  turn_history: DebateTurn[]
  stop_reason?: string | null
}

export interface ManagerDecision {
  analysis_view: '乐观' | '审慎' | '中性'
  confidence: number
  risk_score: number
  summary: string
  reasoning: string
  core_evidence: string[]
  uncertainties: string[]
  invalidation_conditions: string[]
  watch_items: string[]
  risk_warning: string
}

export interface BranchResult {
  status: 'completed' | 'failed'
  error?: string | null
  error_stage?: string | null
  error_category?: string | null
  report_checks?: string[]
}

export interface RiskMetrics {
  mode: 'serial' | 'self_debate'
  status: 'running' | 'completed' | 'failed' | 'blocked'
  scheduled_count?: number
  completed_rounds?: number | null
  max_rounds?: number | null
  valid_opinions?: number
  degraded?: boolean
  error?: string | null
  turns?: Array<Record<string, unknown>>
}

export interface ResearchTask {
  task_id: string
  source?: string
  status: TaskStatus
  symbol: string
  analysis_date: string
  model: string
  company_name?: string
  research_depth?: ResearchDepth
  enabled_analysts: AnalystName[]
  with_researchers?: boolean
  with_manager?: boolean
  with_risk?: boolean
  with_final_brief?: boolean
  with_reflection?: boolean
  risk_self_debate?: boolean | null
  node_status: Record<string, NodeState>
  reports: Record<string, string>
  branch_results?: Record<string, BranchResult>
  errors?: Record<string, string>
  error?: string | null
  error_detail?: Record<string, unknown> | null
  model_settings?: Record<string, unknown>
  config_version?: string | null
  resolved_models?: Record<string, string>
  investment_plan?: string
  manager_decision?: ManagerDecision
  manager_metrics?: Record<string, unknown>
  investment_debate_state?: DebateState | null
  risk_metrics?: RiskMetrics | null
  risk_assessment_status?: string
  risk_assessment_error?: string | null
  final_trade_decision?: Record<string, unknown> | null
  trader_investment_plan?: string
  final_brief_error?: string | null
  created_at?: string
  updated_at?: string
  duration_seconds?: number | null
}

export interface ArchiveRow {
  task_id: string
  symbol: string
  analysis_date: string
  model: string
  status: 'completed' | 'partial' | 'failed'
  research_depth?: ResearchDepth
  with_reflection?: boolean
  with_risk?: boolean
  with_final_brief?: boolean
  report_count?: number
  view?: string | null
  created_at?: string
  duration_seconds?: number | null
  node_status?: Record<string, NodeState>
  errors?: Record<string, string>
  error?: string | null
  manager_warning?: string | null
}

export interface ArchiveDetail extends ResearchTask {
  report_count?: number
  turns?: DebateTurn[]
  manager_raw_text?: string | null
  manager_warning?: string | null
  risk_mode?: string
  recorded_tokens?: number | null
  recorded_attempts?: number | null
}

export interface ApiEnvelope<T> {
  success: boolean
  data: T
  message: string
  timestamp: string
}
