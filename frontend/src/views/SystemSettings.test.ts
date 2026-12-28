// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/research', () => ({
  configApi: {
    summary: vi.fn(),
    health: vi.fn(),
    models: vi.fn(),
    test: vi.fn(),
  },
}))

import { configApi } from '../api/research'
import SystemSettings from './SystemSettings.vue'

const summary = {
  app_name: '多智能体投研协作平台',
  app_version: '0.1.0',
  config_version: 'abcdef1234567890abcdef',
  requires_restart: true,
  reload_scope: 'MongoDB、Redis、模型目录和环境变量修改后需重启 backend 与 worker',
  mongodb: {
    configured: true,
    scheme: 'mongodb',
    hosts: 'mongo.internal:27017',
    database: 'multi_agent_research',
    tls: true,
    auth_source_configured: true,
    database_in_uri_matches: true,
  },
  redis: { configured: true, scheme: 'redis', host: 'redis.internal', port: 6379, db: 0, tls: false, auth_configured: false },
  queue: { visibility_timeout_seconds: 300, max_attempts: 3, poll_interval_seconds: 1, cleanup_interval_seconds: 30 },
  research: { demo_mode: false, market_analyst_lookback_days: 60 },
  data_source: {
    name: 'akshare',
    enabled: true,
    timeout_seconds: 15,
    max_retries: 1,
    market_lookback_days: 60,
    quote_lookback_days: 1861,
    financial_years: 5,
    news_window_days: 7,
  },
  model_catalog: {},
}

const models = {
  status: 'ok',
  version: '2.0',
  default_model: 'qwen-flash',
  reflection_model: 'qwen-flash',
  roles: { analyst: 'qwen-flash', final_brief: 'qwen-flash' },
  providers: [
    { id: 'dashscope', type: 'openai_compatible', configured: true, requires_api_key: true },
    { id: 'deepseek', type: 'deepseek', configured: false, requires_api_key: true },
  ],
  models: [
    {
      id: 'qwen-flash',
      provider: 'dashscope',
      model_name: 'qwen-flash',
      available: true,
      availability_reason: 'ok',
      max_tokens: 6000,
      temperature: 0.2,
      thinking: false,
      pricing: { currency: 'CNY', input_price_per_1k: 0.00015, output_price_per_1k: 0.0015 },
    },
    {
      id: 'deepseek-v4-flash',
      provider: 'deepseek',
      model_name: 'deepseek-v4-flash',
      available: false,
      availability_reason: 'missing_api_key',
      max_tokens: 4000,
      temperature: 0.2,
      thinking: true,
      reasoning_effort: 'high',
      pricing: { currency: 'CNY', input_price_per_1k: null, output_price_per_1k: null },
    },
  ],
  embedding: {
    provider: 'dashscope',
    model_name: 'text-embedding-v4',
    dimensions: 1024,
    available: true,
    availability_reason: 'ok',
  },
  base_urls: {},
}

const health = {
  ready: true,
  ready_for_research: false,
  ready_for_memory: false,
  config_version: summary.config_version,
  components: {
    mongodb: { status: 'ok', ok: true, database: 'multi_agent_research', latency_ms: 5 },
    redis: { status: 'ok', ok: true, db: 0, latency_ms: 2 },
    model_catalog: { status: 'ok', ok: true, version: '2.0' },
    models: { default: { model_id: 'qwen-flash', available: true }, reflection: { model_id: 'qwen-flash', available: true }, roles: {} },
    embedding: { status: 'ok', available: true },
    indexes: { status: 'ok', missing: [] },
    data_source: {
      status: 'ok',
      enabled: true,
      timeout_seconds: 15,
      max_retries: 1,
      market_lookback_days: 60,
      quote_lookback_days: 1861,
      financial_years: 5,
      news_window_days: 7,
      last_sync: {
        source: 'akshare',
        status: 'completed_with_warnings',
        symbol: '600519',
        analysis_date: '2026-12-24',
        finished_at: '2026-12-24T00:01:00+00:00',
        warnings: ['stock_news_em:TimeoutError'],
      },
    },
    tool_bindings: { status: 'ok', initialized: true, enabled: true, tool_ids: ['ak_news'] },
  },
  warnings: ['默认模型缺少 API Key'],
}

function buttonByText(wrapper: ReturnType<typeof mount>, text: string) {
  const match = wrapper.findAll('button').find((button) => button.text().includes(text))
  if (!match) throw new Error(`button not found: ${text}`)
  return match
}

describe('SystemSettings page', () => {
  beforeEach(() => {
    vi.mocked(configApi.summary).mockResolvedValue(summary)
    vi.mocked(configApi.health).mockResolvedValue(health)
    vi.mocked(configApi.models).mockResolvedValue(models)
    vi.mocked(configApi.test).mockImplementation(async (payload) => ({
      target: payload.target,
      ok: true,
      status: 'ok',
      latency_ms: payload.target === 'redis' ? 25 : 1200,
    }))
  })

  it('renders status, configuration version, sync data and unavailable model hints', async () => {
    const wrapper = mount(SystemSettings)
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('系统设置')
    expect(text).toContain('abcdef123456…')
    expect(text).toContain('基础就绪')
    expect(text).toContain('研究就绪否')
    expect(text).toContain('1861 天')
    expect(text).toContain('deepseek-v4-flash')
    expect(text).toContain('未配置 API Key')
    expect(text).toContain('dashscope · 已配置')
    expect(text).toContain('deepseek · 未配置')
    expect(text).toContain('completed_with_warnings')
    expect(text).toContain('测试 Embedding 连接')
    expect(text).toContain('修改后需重启')
  })

  it('runs infrastructure, model and embedding connection tests only on explicit clicks', async () => {
    const wrapper = mount(SystemSettings)
    await flushPromises()
    expect(configApi.test).not.toHaveBeenCalled()

    await buttonByText(wrapper, '连接测试').trigger('click')
    await flushPromises()
    expect(configApi.test).toHaveBeenCalledWith({ target: 'mongodb', model_id: null })
    expect(wrapper.text()).toContain('连接成功 · 1.20 s')

    const deepseekRow = wrapper.findAll('tbody tr').find((row) => row.text().includes('deepseek-v4-flash'))
    if (!deepseekRow) throw new Error('deepseek row not found')
    await deepseekRow.findAll('button')[0].trigger('click')
    await flushPromises()
    expect(configApi.test).toHaveBeenCalledWith({ target: 'model', model_id: 'deepseek-v4-flash' })

    await buttonByText(wrapper, '测试 Embedding 连接').trigger('click')
    await flushPromises()
    expect(configApi.test).toHaveBeenCalledWith({ target: 'embedding', model_id: null })
  })
})
