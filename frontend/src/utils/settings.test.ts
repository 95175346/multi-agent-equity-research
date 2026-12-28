import { describe, expect, it } from 'vitest'
import {
  componentStatusLabel,
  componentTone,
  formatLatency,
  formatPrice,
  isModelAvailable,
  modelAvailabilityLabel,
  modelOptionLabel,
} from './settings'

describe('configuration display helpers', () => {
  it('marks missing API key models unavailable without hiding their names', () => {
    const model = { id: 'deepseek-v4-flash', available: false, availability_reason: 'missing_api_key' }
    expect(isModelAvailable(model)).toBe(false)
    expect(modelAvailabilityLabel(model)).toBe('未配置 API Key')
    expect(modelOptionLabel(model)).toContain('未配置 API Key')
    expect(isModelAvailable({ available: true })).toBe(true)
  })

  it('maps component statuses to stable labels and tones', () => {
    expect(componentStatusLabel('ok')).toBe('正常')
    expect(componentStatusLabel('failed')).toBe('异常')
    expect(componentTone('ok')).toBe('good')
    expect(componentTone('warning')).toBe('warn')
    expect(componentTone('failed')).toBe('bad')
  })

  it('formats latency and configured prices without inventing values', () => {
    expect(formatLatency(42)).toBe('42 ms')
    expect(formatLatency(1250)).toBe('1.25 s')
    expect(formatPrice(null)).toBe('未配置')
    expect(formatPrice(0.0015, 'CNY')).toBe('0.0015 CNY/千 Token')
  })
})
