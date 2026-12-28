import { describe, expect, it } from 'vitest'
import { buildProgressStages, completedProgress } from './progress'

describe('research progress timeline', () => {
  it('keeps stages in execution order and never puts risk before research manager', () => {
    const stages = buildProgressStages({
      status: 'running',
      enabled_analysts: ['market_analyst', 'fundamentals_analyst'],
      research_depth: '标准',
      with_researchers: true,
      with_manager: true,
      with_risk: true,
      with_final_brief: true,
      node_status: {
        market_analyst: 'completed',
        fundamentals_analyst: 'running',
      },
    })
    const keys = stages.map(stage => stage.key)
    expect(keys.indexOf('research_manager')).toBeLessThan(keys.indexOf('risk_handoff'))
    expect(keys.indexOf('risk_handoff')).toBeLessThan(keys.indexOf('risky_analyst'))
    expect(keys.indexOf('risk_assessment')).toBeLessThan(keys.indexOf('final_brief'))
    expect(completedProgress(stages)).toBeGreaterThan(0)
    expect(completedProgress(stages)).toBeLessThan(100)
  })

  it('uses the single-node risk debate for deep and full depths', () => {
    const stages = buildProgressStages({
      status: 'queued',
      enabled_analysts: ['market_analyst'],
      research_depth: '深度',
      with_risk: true,
      node_status: {},
    })
    expect(stages.some(stage => stage.key === 'risk_self_debate')).toBe(true)
    expect(stages.some(stage => stage.key === 'risky_analyst')).toBe(false)
  })
})
