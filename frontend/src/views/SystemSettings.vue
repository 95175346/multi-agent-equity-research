<template>
  <main class="settings-page">
    <header class="page-heading">
      <div>
        <span class="eyebrow">System Configuration</span>
        <h1>系统设置</h1>
        <p>查看当前部署配置、基础设施连接、模型目录、角色映射和数据同步状态。基础设施与模型配置修改后需要重启后端和 Worker。</p>
      </div>
      <button class="button button--ghost" type="button" :disabled="loading" @click="refresh">
        {{ loading ? '刷新中…' : '刷新状态' }}
      </button>
    </header>

    <p v-if="error" class="notice notice--error">{{ error }}</p>

    <section v-if="health" class="card card--padding status-overview">
      <div class="section-title">
        <h2>运行状态</h2>
        <span class="status-badge" :class="toneClass(health.ready ? 'ok' : 'failed')">
          {{ health.ready ? '基础就绪' : '存在异常' }}
        </span>
      </div>
      <div class="summary-grid">
        <div class="metric-tile">
          <span>配置版本</span>
          <strong class="version-value" :title="health.config_version || ''">{{ shortVersion(health.config_version) }}</strong>
        </div>
        <div class="metric-tile">
          <span>研究就绪</span>
          <strong>{{ health.ready_for_research ? '是' : '否' }}</strong>
        </div>
        <div class="metric-tile">
          <span>记忆就绪</span>
          <strong>{{ health.ready_for_memory ? '是' : '否' }}</strong>
        </div>
      </div>
      <p v-if="!health.ready_for_research" class="notice notice--warning">
        默认研究模型尚未就绪，请在本地环境变量中配置对应 API Key 后重启服务。
      </p>
      <div v-if="health.warnings?.length" class="notice notice--info warning-block">
        <strong>需要注意</strong>
        <ul>
          <li v-for="warning in health.warnings" :key="warning">{{ warning }}</li>
        </ul>
      </div>
    </section>

    <div class="settings-grid">
      <section class="card card--padding">
        <div class="section-title">
          <h2>基础设施连接</h2>
          <span class="muted small">显式测试才会访问外部服务</span>
        </div>
        <div class="component-list">
          <article v-for="item in infraItems" :key="item.target" class="component-row">
            <div class="component-main">
              <strong>{{ item.label }}</strong>
              <small>{{ item.detail }}</small>
            </div>
            <div class="component-actions">
              <span class="status-badge" :class="toneClass(item.component?.status)">
                {{ componentStatusLabel(item.component?.status) }}
              </span>
              <button
                class="button button--ghost button--small"
                type="button"
                :disabled="Boolean(testing[item.target])"
                @click="runTest(item.target)"
              >
                {{ testing[item.target] ? '测试中…' : '连接测试' }}
              </button>
            </div>
            <p v-if="testResults[item.target]" class="test-result" :class="testResultClass(testResults[item.target])">
              {{ testResultText(testResults[item.target]) }}
            </p>
          </article>
        </div>
        <div v-if="summary" class="detail-list">
          <div><span>MongoDB 数据库</span><strong>{{ summary.mongodb?.database || '—' }}</strong></div>
          <div><span>MongoDB TLS</span><strong>{{ summary.mongodb?.tls ? '已启用' : '未启用' }}</strong></div>
          <div><span>Redis DB</span><strong>{{ summary.redis?.db ?? '—' }}</strong></div>
          <div><span>Redis TLS</span><strong>{{ summary.redis?.tls ? '已启用' : '未启用' }}</strong></div>
        </div>
      </section>

      <section class="card card--padding">
        <div class="section-title">
          <h2>数据源与初始化</h2>
          <span class="pill">AKShare</span>
        </div>
        <div class="detail-list">
          <div><span>数据源状态</span><strong>{{ dataSourceEnabled ? '已启用' : '已禁用' }}</strong></div>
          <div><span>超时 / 重试</span><strong>{{ dataSource.timeout_seconds ?? '—' }} 秒 / {{ dataSource.max_retries ?? '—' }} 次</strong></div>
          <div><span>行情回看</span><strong>{{ dataSource.quote_lookback_days ?? '—' }} 天</strong></div>
          <div><span>市场分析 / 财务期间 / 新闻窗口</span><strong>{{ dataSource.market_lookback_days ?? '—' }} 天 / {{ dataSource.financial_years ?? '—' }} 年 / {{ dataSource.news_window_days ?? '—' }} 天</strong></div>
          <div><span>最近同步</span><strong>{{ lastSyncText }}</strong></div>
          <div><span>工具绑定</span><strong>{{ toolBindingText }}</strong></div>
          <div><span>数据库索引</span><strong>{{ indexStatusText }}</strong></div>
        </div>
        <p v-if="lastSync?.warnings?.length" class="notice notice--warning warning-block">
          最近同步有 {{ lastSync.warnings.length }} 条警告：{{ lastSync.warnings.join('；') }}
        </p>
      </section>
    </div>

    <section class="card card--padding model-section">
      <div class="section-title">
        <h2>模型目录</h2>
        <span class="status-badge" :class="toneClass(health?.components?.model_catalog?.status)">
          {{ componentStatusLabel(health?.components?.model_catalog?.status) }}
        </span>
      </div>
      <div v-if="modelsPayload" class="detail-list catalog-meta">
        <div><span>默认模型</span><strong>{{ modelsPayload.default_model || '—' }}</strong></div>
        <div><span>反思模型</span><strong>{{ modelsPayload.reflection_model || '—' }}</strong></div>
        <div><span>Embedding</span><strong>{{ embeddingLabel }}</strong></div>
        <div><span>模型目录版本</span><strong>{{ modelsPayload.version || '—' }}</strong></div>
      </div>
      <div v-if="modelsPayload?.embedding?.provider" class="embedding-test">
        <button
          class="button button--ghost button--small"
          type="button"
          :disabled="Boolean(testing.embedding)"
          @click="runTest('embedding')"
        >
          {{ testing.embedding ? '测试中…' : '测试 Embedding 连接' }}
        </button>
        <span
          v-if="testResults.embedding"
          class="test-result"
          :class="testResultClass(testResults.embedding)"
        >{{ testResultText(testResults.embedding) }}</span>
      </div>

      <div v-if="providers.length" class="provider-list">
        <h3>供应商密钥状态</h3>
        <div class="provider-row">
          <span v-for="provider in providers" :key="provider.id" class="pill">
            {{ provider.id }} · {{ provider.configured ? '已配置' : '未配置' }}
          </span>
        </div>
      </div>

      <div v-if="modelsPayload?.models?.length" class="table-wrap">
        <table class="settings-table">
          <thead>
            <tr>
              <th>模型</th>
              <th>状态</th>
              <th>参数</th>
              <th>估算价格</th>
              <th>连接测试</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="model in modelsPayload.models" :key="model.id">
              <td>
                <strong>{{ model.id }}</strong>
                <small>{{ model.provider }} / {{ model.model_name }}</small>
              </td>
              <td>
                <span class="status-badge" :class="toneClass(model.available ? 'ok' : 'failed')">
                  {{ modelAvailabilityLabel(model) }}
                </span>
              </td>
              <td>
                <small>{{ modelParamText(model) }}</small>
              </td>
              <td>
                <small>{{ pricingText(model) }}</small>
              </td>
              <td>
                <button
                  class="button button--ghost button--small"
                  type="button"
                  :disabled="Boolean(testing[`model:${model.id}`])"
                  @click="runTest('model', model.id)"
                >
                  {{ testing[`model:${model.id}`] ? '测试中…' : '测试' }}
                </button>
                <p v-if="testResults[`model:${model.id}`]" class="test-result" :class="testResultClass(testResults[`model:${model.id}`])">
                  {{ testResultText(testResults[`model:${model.id}`]) }}
                </p>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div v-if="roleEntries.length" class="role-section">
        <h3>角色模型映射</h3>
        <div class="provider-row">
          <span v-for="[role, modelId] in roleEntries" :key="role" class="pill">
            {{ role }} → {{ modelId }}
          </span>
        </div>
      </div>
    </section>

    <section v-if="summary" class="card card--padding config-section">
      <div class="section-title">
        <h2>配置说明</h2>
        <span class="pill">修改后需重启</span>
      </div>
      <div class="detail-list">
        <div><span>配置版本</span><strong class="version-value">{{ summary.config_version || '—' }}</strong></div>
        <div><span>生效范围</span><strong>{{ summary.reload_scope }}</strong></div>
        <div><span>队列租约 / 重试</span><strong>{{ summary.queue?.visibility_timeout_seconds ?? '—' }} 秒 / {{ summary.queue?.max_attempts ?? '—' }} 次</strong></div>
      </div>
      <p class="notice notice--info">API Key、数据库密码只从环境变量或宿主机 Secret 注入。当前页面不提供修改密钥、数据库地址或写入配置文件的能力。</p>
    </section>
    <PromptManager />
  </main>
</template>

<script setup lang="ts">
import PromptManager from "./PromptManager.vue"
import { computed, onMounted, reactive, ref } from 'vue'

import { configApi } from '../api/research'
import type {
  ConfigHealthReport,
  ConfigModelsPayload,
  ConfigSummary,
  ConfigTestResult,
  ModelOption,
} from '../types'
import {
  componentStatusLabel,
  componentTone,
  formatLatency,
  formatPrice,
  modelAvailabilityLabel,
} from '../utils/settings'

const summary = ref<ConfigSummary | null>(null)
const health = ref<ConfigHealthReport | null>(null)
const modelsPayload = ref<ConfigModelsPayload | null>(null)
const loading = ref(false)
const error = ref('')
const testing = reactive<Record<string, boolean>>({})
const testResults = reactive<Record<string, ConfigTestResult>>({})

type TestTarget = 'mongodb' | 'redis' | 'model' | 'embedding'

const infraItems = computed(() => {
  const components = health.value?.components
  return [
    {
      target: 'mongodb' as TestTarget,
      label: 'MongoDB',
      component: components?.mongodb,
      detail: `数据库 ${components?.mongodb?.database || summary.value?.mongodb?.database || '—'}`,
    },
    {
      target: 'redis' as TestTarget,
      label: 'Redis',
      component: components?.redis,
      detail: `DB ${components?.redis?.db ?? summary.value?.redis?.db ?? '—'}`,
    },
  ]
})

const dataSource = computed<Record<string, any>>(() => {
  return health.value?.components?.data_source || summary.value?.data_source || {}
})
const dataSourceEnabled = computed(() => dataSource.value.enabled !== false)
const lastSync = computed<Record<string, any> | null>(() => dataSource.value.last_sync || null)
const lastSyncText = computed(() => {
  const item = lastSync.value
  if (!item) return '尚未初始化'
  const subject = [item.symbol, item.analysis_date].filter(Boolean).join(' / ')
  return `${item.status || '已完成'}${subject ? ` · ${subject}` : ''}${item.finished_at ? ` · ${String(item.finished_at).slice(0, 19)}` : ''}`
})
const toolBindingText = computed(() => {
  const item = health.value?.components?.tool_bindings
  if (!item) return '—'
  return item.initialized ? (item.enabled === false ? '已禁用' : '已初始化') : '未初始化'
})
const indexStatusText = computed(() => {
  const item = health.value?.components?.indexes
  if (!item) return '—'
  if (item.status === 'ok') return '已就绪'
  if (item.missing?.length) return `缺少 ${item.missing.length} 项`
  return componentStatusLabel(item.status)
})
const providers = computed(() => modelsPayload.value?.providers || [])
const roleEntries = computed(() => Object.entries(modelsPayload.value?.roles || {}))
const embeddingLabel = computed(() => {
  const embedding = modelsPayload.value?.embedding || {}
  if (!embedding.provider && !embedding.model_name) return '未配置'
  return `${embedding.provider} / ${embedding.model_name} · ${embedding.available ? '可用' : '未就绪'}`
})

function shortVersion(value?: string | null): string {
  if (!value) return '—'
  return value.length > 12 ? `${value.slice(0, 12)}…` : value
}

function toneClass(status?: string | null): string {
  const tone = componentTone(status)
  if (tone === 'good') return 'is-completed'
  if (tone === 'warn') return 'is-partial'
  if (tone === 'bad') return 'is-failed'
  return ''
}

function modelParamText(model: ModelOption): string {
  const tokens = model.max_tokens ?? '—'
  const temperature = model.temperature ?? '—'
  const mode = model.thinking ? `thinking / ${model.reasoning_effort || 'default'}` : '普通'
  return `${tokens} tokens · ${temperature} · ${mode}`
}

function pricingText(model: ModelOption): string {
  const pricing = model.pricing
  if (!pricing || (pricing.input_price_per_1k == null && pricing.output_price_per_1k == null)) return '未配置价格'
  const currency = pricing.currency || 'CNY'
  return `输入 ${formatPrice(pricing.input_price_per_1k, currency)}；输出 ${formatPrice(pricing.output_price_per_1k, currency)}`
}

function testResultText(result?: ConfigTestResult): string {
  if (!result) return ''
  const latency = result.latency_ms != null ? ` · ${formatLatency(result.latency_ms)}` : ''
  if (result.ok) return `连接成功${latency}`
  return `失败：${result.message || result.error_category || '未知错误'}${latency}`
}

function testResultClass(result?: ConfigTestResult): string {
  if (!result) return ''
  return result.ok ? 'is-success' : 'is-failure'
}

async function refresh(): Promise<void> {
  loading.value = true
  error.value = ''
  try {
    const [nextSummary, nextHealth, nextModels] = await Promise.all([
      configApi.summary(),
      configApi.health(),
      configApi.models(),
    ])
    summary.value = nextSummary
    health.value = nextHealth
    modelsPayload.value = nextModels
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '读取系统配置失败'
  } finally {
    loading.value = false
  }
}

async function runTest(target: TestTarget, modelId?: string): Promise<void> {
  const key = target === 'model' && modelId ? `model:${modelId}` : target
  testing[key] = true
  try {
    testResults[key] = await configApi.test({ target, model_id: modelId ?? null })
  } catch (reason) {
    testResults[key] = {
      ok: false,
      target,
      status: 'failed',
      error_category: 'request_failed',
      message: reason instanceof Error ? reason.message : '连接测试失败',
    }
  } finally {
    testing[key] = false
  }
}

onMounted(() => {
  void refresh()
})
</script>

<style scoped>
.settings-page { display: grid; gap: 18px; }
.settings-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; align-items: start; }
.status-overview { display: grid; gap: 14px; }
.summary-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.version-value { font-family: "IBM Plex Mono", Consolas, monospace; font-size: 15px !important; overflow-wrap: anywhere; }
.warning-block { margin-bottom: 0; }
.warning-block ul { margin: 6px 0 0; padding-left: 1.2em; line-height: 1.7; }
.small { font-size: 11px; }
.component-list { display: grid; gap: 10px; }
.component-row { display: grid; grid-template-columns: 1fr auto; gap: 8px 16px; padding: 13px 14px; background: var(--paper-muted); border: 1px solid var(--line); border-radius: 12px; }
.component-main { display: grid; gap: 3px; }
.component-main small { color: var(--ink-faint); font-size: 11px; }
.component-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; justify-content: flex-end; }
.test-result { grid-column: 1 / -1; margin: 0; font-size: 12px; }
.test-result.is-success { color: var(--brand); }
.test-result.is-failure { color: var(--danger); }
.detail-list { display: grid; gap: 8px; margin-top: 14px; }
.detail-list > div { display: flex; justify-content: space-between; gap: 16px; padding: 9px 10px; background: var(--paper-muted); border: 1px solid var(--line); border-radius: 9px; font-size: 12px; }
.detail-list span { color: var(--ink-faint); }
.detail-list strong { text-align: right; font-weight: 600; overflow-wrap: anywhere; }
.catalog-meta { grid-template-columns: 1fr 1fr; }
.model-section { display: grid; gap: 16px; }
.provider-list, .role-section { display: grid; gap: 8px; }
.provider-row { display: flex; gap: 8px; flex-wrap: wrap; }
.table-wrap { overflow-x: auto; }
.embedding-test { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.settings-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.settings-table th, .settings-table td { padding: 11px 10px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }
.settings-table th { color: var(--ink-faint); font-size: 11px; font-weight: 700; white-space: nowrap; }
.settings-table td small { display: block; color: var(--ink-faint); line-height: 1.5; margin-top: 3px; }
.config-section { display: grid; gap: 12px; }
@media (max-width: 1000px) {
  .settings-grid, .catalog-meta { grid-template-columns: 1fr; }
}
@media (max-width: 680px) {
  .summary-grid { grid-template-columns: 1fr; }
  .component-row { grid-template-columns: 1fr; }
  .component-actions { justify-content: flex-start; }
}
</style>
