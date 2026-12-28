import type { ComponentHealth, ModelOption } from '../types'

export function isModelAvailable(model: Pick<ModelOption, 'available'>): boolean {
  return model.available !== false
}

export function modelAvailabilityLabel(model: Pick<ModelOption, 'available' | 'availability_reason'>): string {
  if (isModelAvailable(model)) return '可用'
  switch (model.availability_reason) {
    case 'missing_api_key': return '未配置 API Key'
    case 'disabled': return '已禁用'
    case 'unknown_model': return '未知模型'
    default: return '不可用'
  }
}

export function modelOptionLabel(model: Pick<ModelOption, 'id' | 'available' | 'availability_reason'>): string {
  return isModelAvailable(model) ? model.id : `${model.id}（${modelAvailabilityLabel(model)}）`
}

export function componentStatusLabel(value?: string | null): string {
  switch (value) {
    case 'ok':
    case 'passed': return '正常'
    case 'warning':
    case 'warning_config': return '注意'
    case 'failed':
    case 'error': return '异常'
    case 'missing': return '待初始化'
    case 'unavailable': return '不可用'
    case 'not_configured': return '未配置'
    case 'demo_mode': return '演示模式'
    default: return value || '未知'
  }
}

export function componentTone(value?: string | null): 'good' | 'warn' | 'bad' | 'neutral' {
  if (value === 'ok' || value === 'passed') return 'good'
  if (value === 'warning' || value === 'missing' || value === 'not_configured' || value === 'demo_mode') return 'warn'
  if (value === 'failed' || value === 'error' || value === 'unavailable') return 'bad'
  return 'neutral'
}

export function formatLatency(ms?: number | null): string {
  if (ms === undefined || ms === null) return '—'
  if (ms < 1000) return `${ms} ms`
  return `${(ms / 1000).toFixed(2)} s`
}

export function formatPrice(value?: number | null, currency = 'CNY'): string {
  if (value === undefined || value === null) return '未配置'
  return `${value} ${currency}/千 Token`
}

export function componentOk(component?: ComponentHealth | null): boolean {
  return Boolean(component && (component.ok === true || component.status === 'ok'))
}
