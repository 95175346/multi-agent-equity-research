<template>
  <main class="workbench">
    <header class="page-heading">
      <div>
        <span class="eyebrow">Multi-Agent Equity Research</span>
        <h1>单股研究工作台</h1>
        <p>选择 A 股标的、分析师与研究深度，系统将按并行取证、多空研究、研究裁决、风险研究和最终整合的顺序完成六阶段研究。</p>
      </div>
      <RouterLink to="/reports" class="button button--ghost">查看研究报告</RouterLink>
    </header>

    <div class="workbench-grid">
      <aside class="research-form card card--padding" aria-label="新建研究任务">
        <div class="section-title">
          <h2>新建研究</h2>
          <span class="status-badge">单股</span>
        </div>
        <form class="form-stack" @submit.prevent="submitTask">
          <div class="field-row">
            <div class="field">
              <label for="symbol">股票代码</label>
              <input id="symbol" v-model.trim="form.symbol" maxlength="6" inputmode="numeric" placeholder="例如 600519" autocomplete="off" />
            </div>
            <div class="field">
              <label for="analysis-date">分析日期</label>
              <input id="analysis-date" v-model="form.analysis_date" type="date" />
            </div>
          </div>

          <div class="field">
            <label for="model">模型配置</label>
            <select id="model" v-model="form.model">
              <option
                v-for="model in availableModels"
                :key="model.id"
                :value="model.id"
                :disabled="!isModelAvailable(model)"
              >
                {{ modelOptionLabel(model) }}
              </option>
            </select>
            <p v-if="meta && !hasAvailableModel" class="notice notice--warning">
              当前没有可用模型，请先到“系统设置”检查 API Key 配置。
            </p>
            <small v-else-if="selectedModel && !selectedModelAvailable" class="inline-error">
              {{ selectedModel.id }}：{{ modelAvailabilityLabel(selectedModel) }}，请先在“系统设置”检查 API Key。
            </small>
            <small v-if="meta?.demo_mode">
              当前服务运行在演示模式，流程使用内置脚本模型<template v-if="meta.demo_fixture">；固定样例为 {{ meta.demo_fixture.symbol }} / {{ meta.demo_fixture.analysis_date }}</template>。
            </small>
          </div>

          <fieldset class="analyst-fieldset">
            <legend>分析师</legend>
            <div class="analyst-grid">
              <button
                v-for="analyst in analystChoices"
                :key="analyst.id"
                type="button"
                class="analyst-choice"
                :class="{ 'is-selected': form.enabled_analysts.includes(analyst.id) }"
                :aria-pressed="form.enabled_analysts.includes(analyst.id)"
                @click="toggleAnalyst(analyst.id)"
              >
                <span class="analyst-choice__check" aria-hidden="true">{{ form.enabled_analysts.includes(analyst.id) ? '✓' : '+' }}</span>
                <span>
                  <strong>{{ analyst.label }}</strong>
                  <small>{{ analyst.description }}</small>
                </span>
              </button>
            </div>
          </fieldset>

          <div class="field">
            <label for="depth">研究深度</label>
            <select id="depth" v-model="form.research_depth">
              <option v-for="depth in availableDepths" :key="depth" :value="depth">
                {{ depth }} · 多空研究 {{ depthRounds[depth] }} 轮
              </option>
            </select>
            <small>深度决定多空讨论轮次；深度与全面档默认使用单节点风险自我辩论。</small>
          </div>

          <label class="switch-row">
            <input v-model="form.with_reflection" type="checkbox" />
            <span>
              <strong>启用历史经验记忆</strong>
              <small>召回同股历史研究并保存本轮反思，默认关闭。</small>
            </span>
          </label>

          <div class="pipeline-note">
            默认执行完整六阶段链路：分析师并行取证 → 多空研究员 → 研究经理 → 风险研究 → 风险评估 → 最终简报。
          </div>

          <p v-if="formError" class="notice notice--error">{{ formError }}</p>
          <button class="button button--wide" type="submit" :disabled="submitting || !formValid">
            {{ submitting ? '正在提交…' : '开始研究' }}
          </button>
        </form>
      </aside>

      <section class="workspace" aria-live="polite">
        <div v-if="!taskId" class="workspace-empty card">
          <span class="workspace-empty__mark">研</span>
          <h2>从一份可追溯的研究开始</h2>
          <p>提交后，任务先写入 MongoDB，再进入 Redis 队列，由独立 Worker 执行。页面会持续轮询任务状态，并展示每个阶段的报告与最终简报。</p>
          <div class="stage-preview" aria-hidden="true">
            <span>分析师取证</span><i></i><span>多空辩论</span><i></i><span>研究裁决</span><i></i><span>风险复核</span><i></i><span>最终简报</span>
          </div>
        </div>

        <div v-else-if="!task" class="workspace-loading card card--padding">
          <span class="loader" aria-hidden="true"></span>
          <div>
            <h3>{{ loadingTask ? '正在读取任务状态' : '任务已提交，等待 Worker 领取' }}</h3>
            <p>任务 ID：{{ taskId }}</p>
            <p v-if="pollError" class="inline-error">{{ pollError }}</p>
          </div>
        </div>

        <template v-else>
          <header class="task-header card">
            <div>
              <div class="task-header__topline">
                <span class="eyebrow">研究任务</span>
                <span class="status-badge" :class="`is-${task.status}`">{{ taskStatusLabel(task.status) }}</span>
              </div>
              <h2>{{ task.symbol }} <span>· {{ task.analysis_date }}</span></h2>
              <div class="task-meta">
                <span class="pill">模型 {{ task.model }}</span>
                <span class="pill">深度 {{ task.research_depth || '标准' }}</span>
                <span class="pill">分析师 {{ task.enabled_analysts?.length || 0 }} 位</span>
                <span class="pill">记忆 {{ task.with_reflection ? '开启' : '关闭' }}</span>
                <button class="pill pill--button" type="button" @click="copyTaskId">{{ copied ? '已复制任务 ID' : `任务 ID ${shortTaskId}` }}</button>
              </div>
            </div>
            <div class="task-header__actions">
              <RouterLink v-if="task.status === 'completed' || task.status === 'partial'" class="button button--ghost button--small" :to="{ name: 'reports', query: { report: task.task_id } }">查看归档</RouterLink>
              <span v-if="task.updated_at" class="muted task-updated">更新于 {{ formatDateTime(task.updated_at) }}</span>
            </div>
          </header>

          <div v-if="task.error" class="notice notice--error">{{ task.error }}</div>
          <div v-if="pollError" class="notice notice--warning">{{ pollError }}</div>

          <ProgressTimeline :task="task" />

          <section class="task-content card card--padding">
            <nav class="tabs" aria-label="研究内容">
              <button v-for="tab in tabs" :key="tab.key" type="button" class="tab" :class="{ 'is-active': activeTab === tab.key }" @click="activeTab = tab.key">
                {{ tab.label }}
              </button>
            </nav>

            <p v-if="downloadError" class="notice notice--error">{{ downloadError }}</p>

            <div v-if="activeTab === 'final'" class="tab-panel">
              <ReportPanel
                title="最终研究简报"
                eyebrow="研究整合员"
                :text="finalBriefText"
                :empty-text="finalBriefEmptyText"
                :downloadable="Boolean(finalBriefText)"
                @download="downloadFinal"
              />
            </div>

            <div v-else-if="activeTab === 'decision'" class="tab-panel">
              <div class="section-title">
                <div>
                  <span class="eyebrow">研究经理</span>
                  <h3>研究裁决</h3>
                </div>
                <button v-if="task.manager_decision || task.investment_plan" class="button button--ghost button--small" type="button" @click="downloadDecision">下载 Markdown</button>
              </div>
              <DecisionView :decision="task.manager_decision" :raw-text="managerRawText" :warning="managerWarning" />
            </div>

            <div v-else-if="activeTab === 'risk'" class="tab-panel">
              <div class="section-title">
                <div>
                  <span class="eyebrow">风险研究</span>
                  <h3>风险情景与评估</h3>
                </div>
              </div>
              <div v-if="task.risk_metrics || task.with_risk" class="risk-meta">
                <span v-if="task.risk_metrics?.mode" class="pill">{{ task.risk_metrics.mode === 'self_debate' ? '单节点自我辩论' : '三方串行讨论' }}</span>
                <span v-if="task.risk_metrics?.status" class="pill">状态 {{ task.risk_metrics.status }}</span>
                <span v-if="task.risk_metrics?.completed_rounds != null && task.risk_metrics?.max_rounds != null" class="pill">轮次 {{ task.risk_metrics.completed_rounds }} / {{ task.risk_metrics.max_rounds }}</span>
                <span v-if="task.risk_assessment_status" class="pill">风险评估 {{ task.risk_assessment_status }}</span>
              </div>
              <div v-if="riskPanels.length" class="stack-list">
                <ReportPanel
                  v-for="panel in riskPanels"
                  :key="panel.key"
                  :title="panel.title"
                  :text="panel.text"
                  :error="panel.error"
                  :downloadable="Boolean(panel.text)"
                  :empty-text="panel.emptyText"
                  @download="downloadReport(panel.key)"
                />
              </div>
              <p v-else class="empty-copy">风险研究尚未开始，或本次任务未启用风险阶段。</p>
            </div>

            <div v-else-if="activeTab === 'discussion'" class="tab-panel">
              <div class="section-title">
                <div>
                  <span class="eyebrow">多空研究</span>
                  <h3>双方观点与讨论历史</h3>
                </div>
              </div>
              <div class="two-column-reports">
                <ReportPanel title="乐观研究员" :text="task.reports?.bull_report || ''" :downloadable="Boolean(task.reports?.bull_report)" @download="downloadResearcher('bull_report')" />
                <ReportPanel title="审慎研究员" :text="task.reports?.bear_report || ''" :downloadable="Boolean(task.reports?.bear_report)" @download="downloadResearcher('bear_report')" />
              </div>
              <div v-if="debateTurns.length" class="turn-list">
                <details v-for="turn in debateTurns" :key="`${turn.round_number}-${turn.sequence_number}`" class="turn-item" :open="turn.round_number === 1">
                  <summary>
                    <strong>第 {{ turn.round_number }} 轮 · {{ turn.speaker === 'bull' ? '乐观研究员' : '审慎研究员' }}</strong>
                    <span>{{ statusLabel(turn.status) }}</span>
                  </summary>
                  <p v-if="turn.error_summary" class="inline-error">{{ turn.error_summary }}</p>
                  <div v-else class="markdown-body" v-html="renderMarkdown(turn.output_text)"></div>
                </details>
              </div>
              <p v-else-if="task.status === 'completed' || task.status === 'partial' || task.status === 'failed'" class="empty-copy">本次任务未保存多空发言记录。</p>
              <p v-else class="empty-copy">多空讨论将在分析师汇合后开始。</p>
            </div>

            <div v-else-if="activeTab === 'analysts'" class="tab-panel">
              <div class="section-title">
                <div>
                  <span class="eyebrow">并行取证</span>
                  <h3>分析师报告</h3>
                </div>
              </div>
              <div class="analyst-report-grid">
                <article v-for="card in analystCards" :key="card.id" class="analyst-report-card">
                  <header>
                    <div>
                      <h4>{{ card.label }}</h4>
                      <span class="status-badge" :class="`is-${card.status}`">{{ statusLabel(card.status) }}</span>
                    </div>
                    <button v-if="card.text" class="button button--ghost button--small" type="button" @click="downloadReport(card.reportKey)">下载</button>
                  </header>
                  <p v-if="card.error" class="inline-error">{{ card.error }}</p>
                  <div v-if="card.text" class="markdown-body" v-html="renderMarkdown(card.text)"></div>
                  <p v-else class="report-empty">{{ card.status === 'failed' ? '该分析师执行失败，未生成报告。' : '报告尚未生成。' }}</p>
                </article>
              </div>
            </div>

            <div v-else class="tab-panel diagnostics-panel">
              <div class="section-title">
                <div>
                  <span class="eyebrow">运行记录</span>
                  <h3>节点与错误诊断</h3>
                </div>
              </div>
              <div class="diagnostic-grid">
                <div v-for="stage in diagnosticStages" :key="stage.key" class="diagnostic-row">
                  <span>{{ stage.label }}</span>
                  <span class="status-badge" :class="`is-${stage.status}`">{{ statusLabel(stage.status) }}</span>
                </div>
              </div>
              <div v-if="errorItems.length" class="error-list">
                <h4>已记录错误</h4>
                <p v-for="item in errorItems" :key="item" class="notice notice--error">{{ item }}</p>
              </div>
              <details v-if="task.model_settings && Object.keys(task.model_settings).length" class="raw-details">
                <summary>模型参数摘要</summary>
                <pre>{{ JSON.stringify(task.model_settings, null, 2) }}</pre>
              </details>
              <p class="muted diagnostic-task-id">任务 ID：{{ task.task_id }}</p>
            </div>
          </section>
        </template>
      </section>
    </div>
  </main>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { researchApi } from '../api/research'
import DecisionView from '../components/DecisionView.vue'
import ProgressTimeline from '../components/ProgressTimeline.vue'
import ReportPanel from '../components/ReportPanel.vue'
import type { AnalystName, ManagerDecision, ResearchDepth, ResearchMeta, ResearchTask } from '../types'
import { ANALYST_DESCRIPTIONS, ANALYST_OPTIONS, DEPTHS, REPORT_LABELS, buildProgressStages, formatDateTime, statusLabel, taskStatusLabel } from '../utils/progress'
import { isModelAvailable, modelAvailabilityLabel, modelOptionLabel } from '../utils/settings'
import { renderMarkdown } from '../utils/markdown'

const ANALYST_REPORT_KEYS: Record<AnalystName, string> = {
  market_analyst: 'market_report',
  fundamentals_analyst: 'fundamentals_report',
  index_analyst: 'index_report',
  sector_analyst: 'sector_report',
  news_analyst: 'news_report',
  social_analyst: 'sentiment_report',
  chip_analyst: 'chip_report',
  valuation_analyst: 'valuation_report',
}

const depthRounds: Record<ResearchDepth, number> = {
  '快速': 1, '基础': 1, '标准': 1, '深度': 2, '全面': 3,
}

const tabs = [
  { key: 'final', label: '最终简报' },
  { key: 'decision', label: '研究裁决' },
  { key: 'risk', label: '风险研究' },
  { key: 'discussion', label: '多空研究' },
  { key: 'analysts', label: '分析师报告' },
  { key: 'diagnostics', label: '执行诊断' },
]

const meta = ref<ResearchMeta | null>(null)
const form = reactive({
  symbol: '600519',
  analysis_date: localToday(),
  model: 'qwen-flash',
  enabled_analysts: ['market_analyst', 'fundamentals_analyst'] as AnalystName[],
  research_depth: '标准' as ResearchDepth,
  with_reflection: false,
})
const submitting = ref(false)
const formError = ref('')
const taskId = ref('')
const task = ref<ResearchTask | null>(null)
const loadingTask = ref(false)
const pollError = ref('')
const activeTab = ref('final')
const downloadError = ref('')
const copied = ref(false)
let pollTimer: number | undefined
let requestSequence = 0

const ACTIVE_STATUSES = new Set(['queued', 'pending', 'running'])

const availableModels = computed(() => meta.value?.models || [])
const hasAvailableModel = computed(() => availableModels.value.some(isModelAvailable))
const selectedModel = computed(() => availableModels.value.find(item => item.id === form.model))
const selectedModelAvailable = computed(() => Boolean(selectedModel.value && isModelAvailable(selectedModel.value)))
const availableDepths = computed(() => meta.value?.depths?.length ? meta.value.depths : DEPTHS)
const analystChoices = computed(() => {
  const byId = new Map((meta.value?.analysts || []).map(item => [item.id, item]))
  return ANALYST_OPTIONS.map(item => ({
    ...item,
    label: byId.get(item.id)?.label || item.label,
    description: ANALYST_DESCRIPTIONS[item.id] || '',
  }))
})
const formValid = computed(() => (
  /^\d{6}$/.test(form.symbol)
  && /^\d{4}-\d{2}-\d{2}$/.test(form.analysis_date)
  && Boolean(form.model)
  && hasAvailableModel.value
  && selectedModelAvailable.value
  && form.enabled_analysts.length > 0
))
const shortTaskId = computed(() => taskId.value ? `${taskId.value.slice(0, 8)}…${taskId.value.slice(-4)}` : '')

const finalBriefText = computed(() => {
  const value = task.value
  if (!value) return ''
  const status = value.node_status?.final_brief
  if (status && status !== 'completed') return ''
  return value.trader_investment_plan?.trim() || ''
})
const finalBriefEmptyText = computed(() => {
  const current = task.value
  if (!current) return '等待任务状态。'
  if (current.final_brief_error) return current.final_brief_error
  const state = current.node_status?.final_brief
  if (state === 'running') return '研究整合员正在生成最终简报…'
  if (state === 'failed') return '研究整合员执行失败，未生成正文。'
  if (state === 'blocked') return '上游风险评估未完成，研究整合员尚未启动。'
  if (current.status === 'completed' || current.status === 'partial' || current.status === 'failed') return '本次任务未保存最终简报。'
  return '研究整合、风险评估完成后，将在这里生成最终简报。'
})
const managerRawText = computed(() => {
  const current = task.value
  if (!current) return ''
  return current.manager_decision ? '' : (current.investment_plan || '')
})
const managerWarning = computed(() => {
  const metrics = task.value?.manager_metrics as Record<string, unknown> | undefined
  return typeof metrics?.validation_warning === 'string' ? metrics.validation_warning : ''
})
const riskPanels = computed(() => {
  const current = task.value
  if (!current) return []
  const keys = ['risky_opinion', 'safe_opinion', 'neutral_opinion', 'risk_assessment']
  return keys.filter(key => current.reports?.[key] || current.node_status?.[key === 'risk_assessment' ? 'risk_assessment' : 'risk_self_debate']).map(key => ({
    key,
    title: REPORT_LABELS[key] || key,
    text: current.reports?.[key] || '',
    error: key === 'risk_assessment' ? current.risk_assessment_error || '' : '',
    emptyText: current.status === 'running' ? '该阶段尚未生成正文。' : '暂无可用正文。',
  }))
})
const debateTurns = computed(() => task.value?.investment_debate_state?.turn_history || [])
const analystCards = computed(() => {
  const current = task.value
  if (!current) return []
  return (current.enabled_analysts || []).map(id => {
    const reportKey = ANALYST_REPORT_KEYS[id]
    const option = ANALYST_OPTIONS.find(item => item.id === id)
    const branch = current.branch_results?.[id]
    return {
      id,
      label: option?.label || id,
      reportKey,
      status: branch?.status || current.node_status?.[id] || 'pending',
      text: current.reports?.[reportKey] || '',
      error: branch?.error || current.errors?.[id] || current.errors?.[reportKey] || '',
    }
  })
})
const diagnosticStages = computed(() => task.value ? buildProgressStages(task.value) : [])
const errorItems = computed(() => {
  const current = task.value
  if (!current) return []
  const items: string[] = []
  if (current.error) items.push(current.error)
  for (const [key, value] of Object.entries(current.errors || {})) items.push(`${key}：${value}`)
  for (const [key, branch] of Object.entries(current.branch_results || {})) {
    if (branch.error) items.push(`${key}：${branch.error}`)
  }
  return [...new Set(items)]
})

function localToday(): string {
  const now = new Date()
  const adjusted = new Date(now.getTime() - now.getTimezoneOffset() * 60_000)
  return adjusted.toISOString().slice(0, 10)
}

function clearPolling() {
  if (pollTimer !== undefined) window.clearTimeout(pollTimer)
  pollTimer = undefined
}

function schedulePolling() {
  clearPolling()
  pollTimer = window.setTimeout(() => { void loadTask(true) }, 1800)
}

async function loadTask(silent = false) {
  if (!taskId.value) return
  const sequence = ++requestSequence
  if (!silent) loadingTask.value = true
  try {
    const data = await researchApi.task(taskId.value)
    if (sequence !== requestSequence) return
    task.value = data
    pollError.value = ''
    if (ACTIVE_STATUSES.has(data.status)) schedulePolling()
    else clearPolling()
  } catch (error) {
    if (sequence !== requestSequence) return
    pollError.value = error instanceof Error ? error.message : '读取任务状态失败'
    schedulePolling()
  } finally {
    if (sequence === requestSequence) loadingTask.value = false
  }
}

async function startTaskWatch(id: string) {
  clearPolling()
  taskId.value = id
  task.value = null
  sessionStorage.setItem('research_active_task', id)
  await loadTask()
}

function toggleAnalyst(id: AnalystName) {
  const index = form.enabled_analysts.indexOf(id)
  if (index >= 0) {
    if (form.enabled_analysts.length > 1) form.enabled_analysts.splice(index, 1)
  } else {
    form.enabled_analysts.push(id)
  }
}

async function submitTask() {
  formError.value = ''
  downloadError.value = ''
  if (!formValid.value) {
    formError.value = !hasAvailableModel.value
      ? '当前没有可用模型，请先到“系统设置”检查 API Key 配置。'
      : '请填写六位股票代码、选择可用模型，并至少选择一位分析师。'
    return
  }
  submitting.value = true
  try {
    const response = await researchApi.submit({
      symbol: form.symbol,
      analysis_date: form.analysis_date,
      model: form.model,
      enabled_analysts: [...form.enabled_analysts],
      research_depth: form.research_depth,
      with_researchers: true,
      with_manager: true,
      with_risk: true,
      with_final_brief: true,
      with_reflection: form.with_reflection,
      risk_self_debate: null,
    })
    activeTab.value = 'final'
    await startTaskWatch(response.task_id)
  } catch (error) {
    formError.value = error instanceof Error ? error.message : '提交研究任务失败'
  } finally {
    submitting.value = false
  }
}

async function runDownload(action: () => Promise<void>) {
  downloadError.value = ''
  try {
    await action()
  } catch (error) {
    downloadError.value = error instanceof Error ? error.message : '下载失败'
  }
}

function downloadFinal() {
  if (!task.value) return
  void runDownload(() => researchApi.downloadFinalBrief(task.value!.task_id))
}

function downloadDecision() {
  if (!task.value) return
  void runDownload(() => researchApi.downloadDecision(task.value!.task_id))
}

function downloadReport(reportKey: string) {
  if (!task.value) return
  void runDownload(() => researchApi.downloadReport(task.value!.task_id, reportKey))
}

function downloadResearcher(reportKey: 'bull_report' | 'bear_report') {
  if (!task.value) return
  void runDownload(() => researchApi.downloadResearcherReport(task.value!.task_id, reportKey))
}

async function copyTaskId() {
  if (!taskId.value) return
  try {
    await navigator.clipboard.writeText(taskId.value)
    copied.value = true
    window.setTimeout(() => { copied.value = false }, 1600)
  } catch {
    copied.value = false
  }
}

onMounted(async () => {
  try {
    const data = await researchApi.meta()
    meta.value = data
    const defaultOption = availableModels.value.find(item => item.id === data.default_model)
    const firstAvailable = availableModels.value.find(isModelAvailable)
    if (defaultOption && isModelAvailable(defaultOption)) form.model = defaultOption.id
    else if (firstAvailable) form.model = firstAvailable.id
    else if (data.default_model) form.model = data.default_model
    else if (availableModels.value.length) form.model = availableModels.value[0].id
    const defaults = data.analysts?.filter(item => item.default).map(item => item.id) || []
    if (defaults.length) form.enabled_analysts = defaults
    if (data.demo_mode && data.demo_fixture) {
      form.symbol = data.demo_fixture.symbol
      form.analysis_date = data.demo_fixture.analysis_date
    }
  } catch {
    meta.value = null
    formError.value = '无法读取模型目录，请检查后端服务与系统设置。'
  }
  const saved = sessionStorage.getItem('research_active_task')
  if (saved) await startTaskWatch(saved)
})

onBeforeUnmount(clearPolling)
</script>

<style scoped>
.workbench-grid { display: grid; grid-template-columns: 390px minmax(0, 1fr); gap: 20px; align-items: start; }
.research-form { position: sticky; top: 16px; }
.form-stack { display: grid; gap: 16px; }
.analyst-fieldset { border: 0; padding: 0; margin: 0; }
.analyst-fieldset legend { font-size: 12px; font-weight: 700; color: var(--ink-soft); margin-bottom: 8px; }
.analyst-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.analyst-choice {
  text-align: left; border: 1px solid var(--line); background: var(--paper);
  border-radius: 11px; padding: 10px; display: flex; align-items: flex-start; gap: 8px;
  cursor: pointer; min-height: 62px; transition: border-color .15s ease, background .15s ease;
}
.analyst-choice:hover { border-color: rgba(27, 94, 74, .45); }
.analyst-choice.is-selected { border-color: rgba(27, 94, 74, .55); background: var(--brand-soft); }
.analyst-choice__check { width: 18px; height: 18px; flex: 0 0 18px; display: grid; place-items: center; border-radius: 50%; background: var(--canvas-deep); color: var(--ink-faint); font-size: 11px; font-weight: 800; margin-top: 1px; }
.analyst-choice.is-selected .analyst-choice__check { background: var(--brand); color: #fff; }
.analyst-choice strong { display: block; font-size: 12px; line-height: 1.3; }
.analyst-choice small { display: block; color: var(--ink-faint); font-size: 10px; line-height: 1.4; margin-top: 3px; }
.switch-row { display: flex; align-items: flex-start; gap: 10px; padding: 12px; background: var(--paper-muted); border: 1px solid var(--line); border-radius: 11px; cursor: pointer; }
.switch-row input { margin-top: 3px; accent-color: var(--brand); }
.switch-row strong { display: block; font-size: 13px; }
.switch-row small { display: block; color: var(--ink-faint); font-size: 11px; line-height: 1.5; margin-top: 2px; }
.pipeline-note { padding: 11px 12px; border-left: 3px solid var(--accent); background: var(--accent-soft); color: var(--ink-soft); border-radius: 0 9px 9px 0; font-size: 12px; line-height: 1.65; }

.workspace { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; min-width: 0; }
.workspace > * { min-width: 0; }
.workspace-empty { min-height: 480px; display: grid; place-items: center; align-content: center; text-align: center; padding: 48px 30px; }
.workspace-empty__mark { width: 58px; height: 58px; display: grid; place-items: center; border-radius: 18px; background: var(--brand-soft); color: var(--brand); font-family: Georgia, serif; font-size: 27px; margin-bottom: 16px; }
.workspace-empty h2 { margin-bottom: 10px; }
.workspace-empty p { max-width: 590px; color: var(--ink-soft); line-height: 1.8; }
.stage-preview { display: flex; align-items: center; flex-wrap: wrap; justify-content: center; gap: 8px; margin-top: 16px; color: var(--ink-soft); font-size: 12px; font-weight: 650; }
.stage-preview span { padding: 6px 10px; border-radius: 999px; border: 1px solid var(--line); background: var(--paper); }
.stage-preview i { width: 18px; height: 1px; background: var(--line-strong); }
.workspace-loading { display: flex; align-items: center; gap: 14px; }
.loader { width: 22px; height: 22px; border-radius: 50%; border: 3px solid var(--canvas-deep); border-top-color: var(--brand); animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }

.task-header { padding: 20px 22px; display: flex; justify-content: space-between; gap: 20px; align-items: flex-start; }
.task-header__topline { display: flex; align-items: center; gap: 10px; }
.task-header h2 { margin: 0 0 12px; font-size: 27px; }
.task-header h2 span { color: var(--ink-faint); font-family: "Segoe UI", sans-serif; font-size: 16px; font-weight: 500; letter-spacing: 0; }
.task-meta { display: flex; gap: 7px; flex-wrap: wrap; }
.pill--button { cursor: pointer; }
.task-header__actions { display: grid; justify-items: end; gap: 8px; }
.task-updated { font-size: 11px; white-space: nowrap; }
.task-content { min-height: 360px; }
.tab-panel { min-height: 260px; }
.stack-list { display: grid; gap: 20px; }
.two-column-reports { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }
.turn-list { display: grid; gap: 9px; margin-top: 20px; }
.turn-item { border: 1px solid var(--line); border-radius: 11px; background: var(--paper-muted); padding: 0 14px; }
.turn-item summary { cursor: pointer; padding: 12px 0; display: flex; justify-content: space-between; gap: 12px; color: var(--ink-soft); font-size: 13px; }
.turn-item[open] { padding-bottom: 12px; }
.turn-item .markdown-body { background: var(--paper); border: 1px solid var(--line); border-radius: 9px; padding: 13px; }
.analyst-report-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.analyst-report-card { border: 1px solid var(--line); border-radius: 13px; background: var(--paper-muted); padding: 15px; min-width: 0; }
.analyst-report-card > header { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 10px; }
.analyst-report-card h4 { font-size: 14px; color: var(--ink); text-transform: none; letter-spacing: 0; margin: 0 0 6px; }
.diagnostic-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.diagnostic-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 10px 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--paper-muted); font-size: 13px; }
.error-list { margin-top: 18px; }
.error-list .notice { margin-bottom: 8px; }
.raw-details { margin-top: 16px; border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; }
.raw-details summary { cursor: pointer; color: var(--ink-soft); font-size: 13px; }
.raw-details pre { white-space: pre-wrap; overflow-wrap: anywhere; margin: 10px 0 0; font-size: 12px; color: var(--ink-soft); }
.diagnostic-task-id { margin-top: 18px; font-size: 12px; overflow-wrap: anywhere; }

@media (max-width: 1120px) {
  .workbench-grid { grid-template-columns: 340px minmax(0, 1fr); }
}
@media (max-width: 900px) {
  .workbench-grid { grid-template-columns: 1fr; }
  .research-form { position: static; }
  .task-header { flex-direction: column; }
  .task-header__actions { justify-items: start; }
  .two-column-reports, .analyst-report-grid, .diagnostic-grid { grid-template-columns: 1fr; }
}
@media (max-width: 560px) {
  .analyst-grid { grid-template-columns: 1fr; }
  .task-header, .task-content { padding: 16px; }
}
</style>
