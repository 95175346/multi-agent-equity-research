<template>
  <main class="reports-page">
    <header class="page-heading">
      <div>
        <span class="eyebrow">Research Archive</span>
        <h1>研究报告</h1>
        <p>查看已完成、部分完成或失败的研究任务归档。每份归档保留阶段报告、研究裁决、风险材料、讨论历史和最终简报，可整份导出 Markdown。</p>
      </div>
      <RouterLink to="/workspace" class="button">新建研究</RouterLink>
    </header>

    <section class="filters card card--padding" aria-label="报告筛选">
      <div class="filters__grid">
        <div class="field">
          <label for="filter-symbol">股票代码</label>
          <input id="filter-symbol" v-model.trim="filters.symbol" maxlength="6" inputmode="numeric" placeholder="六位代码" @keydown.enter.prevent="search(1)" />
        </div>
        <div class="field">
          <label for="filter-date">分析日期</label>
          <input id="filter-date" v-model="filters.analysis_date" type="date" />
        </div>
        <div class="field">
          <label for="filter-status">任务状态</label>
          <select id="filter-status" v-model="filters.status">
            <option value="">全部</option>
            <option value="completed">已完成</option>
            <option value="partial">部分完成</option>
            <option value="failed">失败</option>
          </select>
        </div>
        <div class="field">
          <label for="filter-depth">研究深度</label>
          <select id="filter-depth" v-model="filters.research_depth">
            <option value="">全部</option>
            <option v-for="depth in DEPTHS" :key="depth" :value="depth">{{ depth }}</option>
          </select>
        </div>
        <div class="field">
          <label for="filter-memory">历史记忆</label>
          <select id="filter-memory" v-model="filters.with_reflection">
            <option value="">全部</option>
            <option value="true">开启</option>
            <option value="false">关闭</option>
          </select>
        </div>
        <div class="filters__actions">
          <button class="button" type="button" :disabled="loading" @click="search(1)">{{ loading ? '查询中…' : '筛选' }}</button>
          <button class="button button--ghost" type="button" @click="resetFilters">重置</button>
        </div>
      </div>
    </section>

    <div class="reports-layout" :class="{ 'has-detail': Boolean(selectedId) }">
      <section class="report-list" aria-label="研究报告列表">
        <p v-if="listError" class="notice notice--error">{{ listError }}</p>
        <div v-if="loading && !rows.length" class="card card--padding loading-card">
          <span class="loader" aria-hidden="true"></span>
          <span>正在读取研究报告…</span>
        </div>
        <div v-else-if="!rows.length" class="card card--padding report-list__empty">
          <h3>暂无匹配报告</h3>
          <p>调整筛选条件，或从研究工作台发起一份新的单股研究。</p>
        </div>
        <div v-else class="report-rows">
          <article v-for="row in rows" :key="row.task_id" class="report-row card" :class="{ 'is-active': row.task_id === selectedId }">
            <button type="button" class="report-row__main" @click="openReport(row.task_id)">
              <span class="report-row__symbol">{{ row.symbol }}</span>
              <span class="report-row__summary">
                <strong>{{ row.analysis_date }} · {{ row.model }}</strong>
                <small>{{ row.research_depth || '标准' }} · {{ row.report_count || 0 }} 份报告 · {{ row.view || '暂无裁决' }}</small>
              </span>
            </button>
            <div class="report-row__meta">
              <span class="status-badge" :class="`is-${row.status}`">{{ taskStatusLabel(row.status) }}</span>
              <small>{{ formatDateTime(row.created_at) }}</small>
            </div>
          </article>
        </div>

        <div v-if="total > pageSize" class="pagination" aria-label="分页">
          <button class="button button--ghost button--small" type="button" :disabled="page <= 1 || loading" @click="search(page - 1)">上一页</button>
          <span>第 {{ page }} / {{ totalPages }} 页 · 共 {{ total }} 条</span>
          <button class="button button--ghost button--small" type="button" :disabled="page >= totalPages || loading" @click="search(page + 1)">下一页</button>
        </div>
      </section>

      <aside v-if="selectedId" class="report-detail card" aria-label="报告详情">
        <div v-if="detailLoading && !detail" class="card--padding loading-card">
          <span class="loader" aria-hidden="true"></span>
          <span>正在读取归档详情…</span>
        </div>
        <template v-else-if="detail">
          <header class="detail-header">
            <div>
              <div class="task-header__topline">
                <span class="eyebrow">归档详情</span>
                <span class="status-badge" :class="`is-${detail.status}`">{{ taskStatusLabel(detail.status) }}</span>
              </div>
              <h2>{{ detail.symbol }} <span>· {{ detail.analysis_date }}</span></h2>
              <div class="detail-meta">
                <span class="pill">{{ detail.model }}</span>
                <span class="pill">{{ detail.research_depth || '标准' }}</span>
                <span class="pill">{{ detail.report_count ?? Object.keys(detail.reports || {}).length }} 份报告</span>
                <span class="pill">记忆 {{ detail.with_reflection ? '开启' : '关闭' }}</span>
                <span v-if="detail.duration_seconds != null" class="pill">{{ formatDuration(detail.duration_seconds) }}</span>
                <span v-if="detail.recorded_tokens != null" class="pill">{{ detail.recorded_tokens }} tokens</span>
              </div>
            </div>
            <div class="detail-header__actions">
              <button class="button button--small" type="button" :disabled="downloading" @click="downloadArchive">导出 Markdown</button>
              <button class="button button--ghost button--small" type="button" @click="closeReport">关闭</button>
            </div>
          </header>

          <p v-if="downloadError" class="notice notice--error">{{ downloadError }}</p>
          <p v-if="detail.manager_warning" class="notice notice--warning">{{ detail.manager_warning }}</p>
          <p v-if="detail.error" class="notice notice--error">{{ detail.error }}</p>

          <nav class="tabs detail-tabs" aria-label="归档内容">
            <button v-for="tab in detailTabs" :key="tab.key" type="button" class="tab" :class="{ 'is-active': detailTab === tab.key }" @click="detailTab = tab.key">
              {{ tab.label }}
            </button>
          </nav>

          <div v-if="detailTab === 'final'" class="detail-tab-panel">
            <ReportPanel
              title="最终研究简报"
              eyebrow="研究整合员"
              :text="finalText"
              :empty-text="detail.status === 'failed' ? '任务失败，未生成最终简报。' : '该归档未保存最终简报。'"
            />
          </div>

          <div v-else-if="detailTab === 'decision'" class="detail-tab-panel">
            <DecisionView :decision="detail.manager_decision" :raw-text="decisionRawText" :warning="detail.manager_warning" />
          </div>

          <div v-else-if="detailTab === 'risk'" class="detail-tab-panel">
            <div v-if="detail.risk_metrics || detail.with_risk" class="risk-meta">
              <span v-if="detail.risk_metrics?.mode" class="pill">{{ detail.risk_metrics.mode === 'self_debate' ? '单节点自我辩论' : '三方串行讨论' }}</span>
              <span v-if="detail.risk_metrics?.status" class="pill">状态 {{ detail.risk_metrics.status }}</span>
              <span v-if="detail.risk_assessment_status" class="pill">风险评估 {{ detail.risk_assessment_status }}</span>
            </div>
            <div v-if="riskReports.length" class="stack-list">
              <ReportPanel v-for="item in riskReports" :key="item.key" :title="item.label" :text="item.text" />
            </div>
            <p v-else class="empty-copy">该归档未包含风险研究正文。</p>
          </div>

          <div v-else-if="detailTab === 'discussion'" class="detail-tab-panel">
            <div class="two-column-reports">
              <ReportPanel title="乐观研究员" :text="detail.reports?.bull_report || ''" />
              <ReportPanel title="审慎研究员" :text="detail.reports?.bear_report || ''" />
            </div>
            <div v-if="detail.turns?.length" class="turn-list">
              <details v-for="(turn, index) in detail.turns" :key="index" class="turn-item">
                <summary>
                  <strong>第 {{ turn.round_number }} 轮 · {{ turn.speaker === 'bull' ? '乐观研究员' : '审慎研究员' }}</strong>
                  <span>{{ statusLabel(turn.status) }}</span>
                </summary>
                <p v-if="turn.error_summary" class="inline-error">{{ turn.error_summary }}</p>
                <div v-else class="markdown-body" v-html="renderMarkdown(turn.output_text)"></div>
              </details>
            </div>
            <p v-else class="empty-copy">该归档未保存多空发言历史。</p>
          </div>

          <div v-else-if="detailTab === 'analysts'" class="detail-tab-panel">
            <div v-if="analystReports.length" class="stack-list">
              <ReportPanel v-for="item in analystReports" :key="item.key" :title="item.label" :text="item.text" />
            </div>
            <p v-else class="empty-copy">该归档未包含分析师报告。</p>
          </div>

          <div v-else class="detail-tab-panel">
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
            <p class="muted detail-task-id">任务 ID：{{ detail.task_id }}</p>
          </div>
        </template>
        <div v-else-if="detailError" class="card--padding">
          <p class="notice notice--error">{{ detailError }}</p>
        </div>
      </aside>
    </div>
  </main>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { researchApi } from '../api/research'
import DecisionView from '../components/DecisionView.vue'
import ReportPanel from '../components/ReportPanel.vue'
import type { ArchiveDetail, ArchiveRow, NodeState } from '../types'
import { DEPTHS, NODE_LABELS, REPORT_LABELS, buildProgressStages, formatDateTime, statusLabel, taskStatusLabel } from '../utils/progress'
import { renderMarkdown } from '../utils/markdown'

const route = useRoute()
const router = useRouter()
const filters = reactive({
  symbol: '',
  analysis_date: '',
  status: '',
  research_depth: '',
  with_reflection: '',
})
const rows = ref<ArchiveRow[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 8
const loading = ref(false)
const listError = ref('')
const selectedId = ref('')
const detail = ref<ArchiveDetail | null>(null)
const detailLoading = ref(false)
const detailError = ref('')
const detailTab = ref('final')
const downloading = ref(false)
const downloadError = ref('')
let searchSequence = 0
let detailSequence = 0

const detailTabs = [
  { key: 'final', label: '最终简报' },
  { key: 'decision', label: '研究裁决' },
  { key: 'risk', label: '风险研究' },
  { key: 'discussion', label: '多空研究' },
  { key: 'analysts', label: '分析师报告' },
  { key: 'diagnostics', label: '过程诊断' },
]
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const finalText = computed(() => {
  if (!detail.value) return ''
  const status = detail.value.node_status?.final_brief
  if (status && status !== 'completed') return ''
  return detail.value.trader_investment_plan?.trim() || ''
})
const decisionRawText = computed(() => {
  if (!detail.value || detail.value.manager_decision) return ''
  return detail.value.manager_raw_text || detail.value.investment_plan || ''
})
const reportOrder = [
  'market_report', 'fundamentals_report', 'index_report', 'sector_report',
  'news_report', 'sentiment_report', 'chip_report', 'valuation_report',
  'risk_assessment', 'risky_opinion', 'safe_opinion', 'neutral_opinion',
  'bull_report', 'bear_report',
]
const riskReportKeys = ['risky_opinion', 'safe_opinion', 'neutral_opinion', 'risk_assessment']
const riskReports = computed(() => riskReportKeys
  .filter(key => detail.value?.reports?.[key])
  .map(key => ({ key, label: REPORT_LABELS[key] || key, text: detail.value!.reports[key] })))
const analystReports = computed(() => reportOrder
  .filter(key => !riskReportKeys.includes(key) && !['bull_report', 'bear_report'].includes(key))
  .filter(key => detail.value?.reports?.[key])
  .map(key => ({ key, label: REPORT_LABELS[key] || key, text: detail.value!.reports[key] })))
const diagnosticStages = computed(() => detail.value ? buildProgressStages(detail.value) : [])
const errorItems = computed(() => {
  if (!detail.value) return []
  const items: string[] = []
  if (detail.value.error) items.push(detail.value.error)
  for (const [key, value] of Object.entries(detail.value.errors || {})) items.push(`${key}：${value}`)
  return [...new Set(items)]
})

function formatDuration(seconds: number): string {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))} 秒`
  const minutes = Math.floor(seconds / 60)
  const rest = Math.round(seconds % 60)
  return `${minutes} 分 ${rest} 秒`
}

async function search(nextPage = 1) {
  const sequence = ++searchSequence
  if (filters.symbol && !/^\d{6}$/.test(filters.symbol)) {
    listError.value = '股票代码应为六位数字。'
    return
  }
  loading.value = true
  listError.value = ''
  try {
    const data = await researchApi.archives({
      ...filters,
      page: nextPage,
      page_size: pageSize,
    })
    if (sequence !== searchSequence) return
    rows.value = data.items
    total.value = data.total
    page.value = nextPage
  } catch (error) {
    if (sequence === searchSequence) listError.value = error instanceof Error ? error.message : '读取研究报告失败'
  } finally {
    if (sequence === searchSequence) loading.value = false
  }
}

function resetFilters() {
  filters.symbol = ''
  filters.analysis_date = ''
  filters.status = ''
  filters.research_depth = ''
  filters.with_reflection = ''
  void search(1)
}

function openReport(taskId: string) {
  void router.replace({ query: { ...route.query, report: taskId } })
}

function closeReport() {
  const query = { ...route.query }
  delete query.report
  void router.replace({ query })
}

async function loadDetail(taskId: string) {
  const sequence = ++detailSequence
  detail.value = null
  detailError.value = ''
  detailLoading.value = true
  try {
    const data = await researchApi.archive(taskId)
    if (sequence !== detailSequence) return
    detail.value = data
    const status = data.node_status?.final_brief
    detailTab.value = (data.trader_investment_plan && (!status || status === 'completed'))
      ? 'final'
      : (data.manager_decision || data.manager_raw_text || data.investment_plan) ? 'decision' : 'diagnostics'
  } catch (error) {
    if (sequence !== detailSequence) return
    detailError.value = error instanceof Error ? error.message : '读取归档详情失败'
  } finally {
    if (sequence === detailSequence) detailLoading.value = false
  }
}

async function downloadArchive() {
  if (!detail.value) return
  downloading.value = true
  downloadError.value = ''
  try {
    await researchApi.downloadArchive(detail.value.task_id)
  } catch (error) {
    downloadError.value = error instanceof Error ? error.message : '下载失败'
  } finally {
    downloading.value = false
  }
}

watch(() => route.query.report, value => {
  const taskId = typeof value === 'string' ? value : ''
  selectedId.value = taskId
  downloadError.value = ''
  if (taskId) void loadDetail(taskId)
  else {
    detail.value = null
    detailError.value = ''
  }
}, { immediate: true })

onMounted(() => { void search(1) })
</script>

<style scoped>
.filters { margin-bottom: 18px; }
.filters__grid { display: grid; grid-template-columns: 1fr 1fr 1fr 1fr 1fr auto; gap: 12px; align-items: end; }
.filters__actions { display: flex; gap: 8px; }
.reports-layout { display: grid; grid-template-columns: 1fr; gap: 18px; align-items: start; }
.reports-layout.has-detail { grid-template-columns: minmax(330px, .78fr) minmax(0, 1.45fr); }
.report-list { display: grid; gap: 14px; min-width: 0; }
.report-rows { display: grid; gap: 9px; }
.report-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 13px 15px; transition: border-color .15s ease, transform .15s ease; }
.report-row.is-active { border-color: var(--brand); box-shadow: 0 0 0 2px rgba(27, 94, 74, .08); }
.report-row__main { border: 0; background: transparent; padding: 0; display: flex; align-items: center; gap: 13px; text-align: left; cursor: pointer; min-width: 0; }
.report-row__symbol { min-width: 68px; font-family: Georgia, serif; font-size: 20px; font-weight: 700; color: var(--brand-deep); }
.report-row__summary { display: grid; gap: 3px; min-width: 0; }
.report-row__summary strong { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.report-row__summary small { color: var(--ink-faint); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.report-row__meta { display: grid; justify-items: end; gap: 5px; flex: 0 0 auto; }
.report-row__meta small { color: var(--ink-faint); font-size: 10px; }
.report-list__empty { text-align: center; padding: 50px 24px; }
.pagination { display: flex; align-items: center; justify-content: center; gap: 12px; color: var(--ink-faint); font-size: 12px; padding: 8px 0; }
.report-detail { padding: 20px; min-width: 0; }
.loading-card { display: flex; align-items: center; gap: 12px; color: var(--ink-soft); }
.loader { width: 20px; height: 20px; border-radius: 50%; border: 3px solid var(--canvas-deep); border-top-color: var(--brand); animation: spin .8s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
.detail-header { display: flex; justify-content: space-between; gap: 20px; align-items: flex-start; padding-bottom: 16px; }
.detail-header h2 { margin: 0 0 12px; font-size: 25px; }
.detail-header h2 span { color: var(--ink-faint); font-family: "Segoe UI", sans-serif; font-size: 15px; font-weight: 500; letter-spacing: 0; }
.detail-header__actions { display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.task-header__topline { display: flex; align-items: center; gap: 10px; }
.detail-meta, .risk-meta { display: flex; gap: 7px; flex-wrap: wrap; }
.detail-tabs { margin-top: 14px; }
.detail-tab-panel { min-height: 240px; }
.stack-list { display: grid; gap: 20px; }
.two-column-reports { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.turn-list { display: grid; gap: 9px; margin-top: 18px; }
.turn-item { border: 1px solid var(--line); border-radius: 11px; background: var(--paper-muted); padding: 0 14px; }
.turn-item summary { cursor: pointer; padding: 12px 0; display: flex; justify-content: space-between; gap: 12px; color: var(--ink-soft); font-size: 13px; }
.turn-item .markdown-body { background: var(--paper); border: 1px solid var(--line); border-radius: 9px; padding: 13px; margin-bottom: 12px; }
.diagnostic-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.diagnostic-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 10px 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--paper-muted); font-size: 13px; }
.error-list { margin-top: 16px; }
.error-list .notice { margin-bottom: 8px; }
.detail-task-id { margin-top: 18px; font-size: 12px; overflow-wrap: anywhere; }

@media (max-width: 1180px) {
  .filters__grid { grid-template-columns: repeat(3, 1fr); }
  .filters__actions { grid-column: span 3; }
}
@media (max-width: 980px) {
  .reports-layout.has-detail { grid-template-columns: 1fr; }
  .report-detail { order: -1; }
}
@media (max-width: 680px) {
  .filters__grid { grid-template-columns: 1fr; }
  .filters__actions { grid-column: auto; }
  .report-row { align-items: flex-start; flex-direction: column; }
  .report-row__meta { justify-items: start; }
  .detail-header { flex-direction: column; }
  .detail-header__actions { justify-content: flex-start; }
  .two-column-reports, .diagnostic-grid { grid-template-columns: 1fr; }
}
</style>
