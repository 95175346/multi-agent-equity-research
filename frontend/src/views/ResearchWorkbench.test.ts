// @vitest-environment happy-dom
import { flushPromises, shallowMount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/research', () => ({
  researchApi: {
    meta: vi.fn(),
    submit: vi.fn(),
    task: vi.fn(),
    archives: vi.fn(),
    archive: vi.fn(),
    downloadArchive: vi.fn(),
    downloadDecision: vi.fn(),
    downloadFinalBrief: vi.fn(),
    downloadReport: vi.fn(),
    downloadResearcherReport: vi.fn(),
  },
}))

import { researchApi } from '../api/research'
import ResearchWorkbench from './ResearchWorkbench.vue'
import type { AnalystName, ModelOption, ResearchDepth, ResearchMeta } from '../types'

function metaWith(models: ModelOption[], defaultModel: string): ResearchMeta {
  return {
    app_name: '多智能体投研协作平台',
    frontend_title: '智能投研工作台',
    default_model: defaultModel,
    models,
    analysts: [{ id: 'market_analyst' as AnalystName, label: '市场分析师', default: true }],
    depths: ['标准' as ResearchDepth],
    demo_mode: false,
    demo_fixture: null,
  }
}

function mountWorkbench() {
  return shallowMount(ResearchWorkbench, {
    global: {
      stubs: {
        RouterLink: { template: '<a><slot /></a>' },
        DecisionView: true,
        ProgressTimeline: true,
        ReportPanel: true,
      },
    },
  })
}

describe('ResearchWorkbench model selection', () => {
  beforeEach(() => {
    sessionStorage.clear()
    vi.mocked(researchApi.meta).mockReset()
  })

  it('selects the first available model when the configured default lacks an API key', async () => {
    vi.mocked(researchApi.meta).mockResolvedValue(metaWith([
      { id: 'deepseek-v4-flash', available: false, availability_reason: 'missing_api_key' },
      { id: 'qwen-flash', available: true, availability_reason: 'ok' },
    ], 'deepseek-v4-flash'))

    const wrapper = mountWorkbench()
    await flushPromises()

    const select = wrapper.find('#model')
    expect((select.element as HTMLSelectElement).value).toBe('qwen-flash')
    const unavailable = select.findAll('option').find((option) => option.text().includes('deepseek-v4-flash'))
    expect(unavailable?.attributes('disabled')).toBeDefined()
    expect(unavailable?.text()).toContain('未配置 API Key')
    expect(wrapper.text()).not.toContain('当前没有可用模型')
  })

  it('blocks submission and shows guidance when every configured model is unavailable', async () => {
    vi.mocked(researchApi.meta).mockResolvedValue(metaWith([
      { id: 'deepseek-v4-flash', available: false, availability_reason: 'missing_api_key' },
    ], 'deepseek-v4-flash'))

    const wrapper = mountWorkbench()
    await flushPromises()

    expect(wrapper.text()).toContain('当前没有可用模型')
    expect(wrapper.text()).toContain('系统设置')
    const submit = wrapper.findAll('button').find((button) => button.text().includes('开始研究'))
    expect(submit?.attributes('disabled')).toBeDefined()
  })
})
