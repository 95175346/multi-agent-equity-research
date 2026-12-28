import type { AnalystOption, NodeState, ResearchDepth, ResearchTask } from '../types'

export const ANALYST_OPTIONS: AnalystOption[] = [
  { id: 'market_analyst', label: '市场分析师', default: true },
  { id: 'fundamentals_analyst', label: '基本面分析师', default: true },
  { id: 'index_analyst', label: '大盘分析师' },
  { id: 'sector_analyst', label: '板块分析师' },
  { id: 'news_analyst', label: '新闻分析师' },
  { id: 'social_analyst', label: '社交媒体分析师' },
  { id: 'chip_analyst', label: '筹码分析师' },
  { id: 'valuation_analyst', label: '估值分析师' },
]

export const ANALYST_DESCRIPTIONS: Record<string, string> = {
  market_analyst: '量价趋势、均线与 MACD',
  fundamentals_analyst: '财务质量、成长与现金流',
  index_analyst: '指数趋势、宽度与市场环境',
  sector_analyst: '行业归属、板块资金与热度',
  news_analyst: '公告与新闻证据链',
  social_analyst: '市场情绪与讨论热度',
  chip_analyst: '筹码分布与成本区间',
  valuation_analyst: '历史分位、同业估值与 DCF',
}

export const DEPTHS: ResearchDepth[] = ['快速', '基础', '标准', '深度', '全面']

export const NODE_LABELS: Record<string, string> = {
  market_analyst: '市场',
  fundamentals_analyst: '基本面',
  index_analyst: '大盘',
  sector_analyst: '板块',
  news_analyst: '新闻',
  social_analyst: '社交媒体',
  chip_analyst: '筹码',
  valuation_analyst: '估值',
  join: '分析师汇合',
  bull_researcher: '乐观研究员',
  bear_researcher: '审慎研究员',
  merge_opening: '首轮汇合',
  bull_researcher_sequential: '乐观发言',
  bear_researcher_sequential: '审慎发言',
  merge_sequential: '轮次汇合',
  research_manager: '研究经理',
  risk_handoff: '风险交接',
  risk_self_debate: '风险自我辩论',
  risky_analyst: '高弹性',
  safe_analyst: '防御',
  neutral_analyst: '基准',
  risk_assessment: '风险评估',
  final_brief: '研究整合员',
  end: '完成',
}

export const REPORT_LABELS: Record<string, string> = {
  market_report: '市场分析',
  fundamentals_report: '基本面分析',
  index_report: '大盘分析',
  sector_report: '板块分析',
  news_report: '新闻分析',
  sentiment_report: '社交媒体分析',
  chip_report: '筹码分析',
  valuation_report: '估值分析',
  bull_report: '乐观研究员',
  bear_report: '审慎研究员',
  risk_assessment: '风险评估',
  risky_opinion: '高弹性情景',
  safe_opinion: '防御情景',
  neutral_opinion: '基准情景',
}

export interface ProgressStage {
  key: string
  label: string
  status: NodeState
}

const TERMINAL = new Set(['completed', 'partial', 'failed'])

export function buildProgressStages(task: Partial<ResearchTask>): ProgressStage[] {
  const nodes = task.node_status || {}
  const analysts = task.enabled_analysts?.length
    ? task.enabled_analysts
    : ['market_analyst', 'fundamentals_analyst']
  const hasResearchers = task.with_researchers ?? Boolean(nodes.bull_researcher || nodes.bear_researcher)
  const hasManager = task.with_manager ?? Boolean(nodes.research_manager)
  const hasRisk = task.with_risk ?? Boolean(nodes.risk_handoff || nodes.risk_assessment)
  const hasFinalBrief = task.with_final_brief ?? Boolean(nodes.final_brief || task.trader_investment_plan)
  const depth = task.research_depth || '标准'
  const selfDebate = task.risk_self_debate ?? (
    Boolean(nodes.risk_self_debate) ||
    (!nodes.risky_analyst && !nodes.safe_analyst && !nodes.neutral_analyst && ['深度', '全面'].includes(depth))
  )

  const keys: string[] = [...analysts]
  keys.push('join')
  if (hasResearchers) keys.push('bull_researcher', 'bear_researcher', 'merge_opening')
  if (hasManager) keys.push('research_manager')
  if (hasRisk) {
    keys.push('risk_handoff')
    if (selfDebate) {
      keys.push('risk_self_debate')
    } else {
      keys.push('risky_analyst', 'safe_analyst', 'neutral_analyst')
    }
    keys.push('risk_assessment')
  }
  if (hasFinalBrief) keys.push('final_brief')
  keys.push('end')

  const terminal = TERMINAL.has(task.status || '')
  let runningMarked = false
  const stages = keys.map(key => {
    let status: NodeState = nodes[key] || 'pending'
    if (terminal && status === 'pending') status = 'skipped'
    if (!terminal && task.status === 'running' && status === 'pending' && !runningMarked) {
      status = 'running'
      runningMarked = true
    }
    return { key, label: NODE_LABELS[key] || key, status }
  })

  // Some completed tasks omit a separate join marker; keep the visual timeline truthful.
  if (task.status === 'completed') {
    return stages.map(stage => stage.status === 'skipped' && nodes[stage.key] ? { ...stage, status: 'completed' } : stage)
  }
  return stages
}

export function completedProgress(stages: ProgressStage[]): number {
  const relevant = stages.filter(stage => stage.status !== 'skipped')
  if (!relevant.length) return 0
  const done = relevant.filter(stage => stage.status === 'completed').length
  return Math.round(done / relevant.length * 100)
}

export function statusLabel(status: NodeState | string): string {
  return {
    pending: '等待中',
    running: '执行中',
    completed: '已完成',
    failed: '失败',
    skipped: '已跳过',
    blocked: '上游阻断',
  }[status] || status
}

export function taskStatusLabel(status: string): string {
  return {
    queued: '排队中',
    pending: '等待中',
    running: '研究中',
    completed: '已完成',
    partial: '部分完成',
    failed: '失败',
  }[status] || status
}

export function formatDateTime(value?: string | null): string {
  if (!value) return '—'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit',
  }).format(parsed)
}
