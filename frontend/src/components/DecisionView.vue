<template>
  <div v-if="decision" class="decision-view">
    <div class="decision-metrics">
      <div class="metric-tile metric-tile--accent">
        <span>研究倾向</span>
        <strong>{{ decision.analysis_view }}</strong>
      </div>
      <div class="metric-tile">
        <span>信心度</span>
        <strong>{{ Math.round(decision.confidence * 100) }}%</strong>
      </div>
      <div class="metric-tile">
        <span>风险评分</span>
        <strong>{{ decision.risk_score.toFixed(2) }}</strong>
      </div>
    </div>
    <div v-if="warning" class="notice notice--warning">{{ warning }}</div>
    <div class="decision-section">
      <h4>裁决摘要</h4>
      <p>{{ decision.summary }}</p>
    </div>
    <div class="decision-section">
      <h4>多空分歧与裁决依据</h4>
      <p>{{ decision.reasoning }}</p>
    </div>
    <div class="decision-grid">
      <div v-for="group in groups" :key="group.title" class="decision-section">
        <h4>{{ group.title }}</h4>
        <ul v-if="group.items.length" class="bullet-list">
          <li v-for="item in group.items" :key="item">{{ item }}</li>
        </ul>
        <p v-else class="muted">未提供</p>
      </div>
    </div>
    <div class="decision-section">
      <h4>风险提示</h4>
      <p>{{ decision.risk_warning || '未提供' }}</p>
    </div>
  </div>
  <div v-else-if="rawText" class="decision-raw">
    <div class="notice notice--warning">{{ warning || '研究裁决未通过结构校验，以下为待核实原文。' }}</div>
    <pre>{{ rawText }}</pre>
  </div>
  <p v-else class="empty-copy">研究裁决尚未生成。</p>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { ManagerDecision } from '../types'

const props = defineProps<{
  decision?: ManagerDecision | null
  rawText?: string | null
  warning?: string | null
}>()

const groups = computed(() => props.decision ? [
  { title: '核心证据', items: props.decision.core_evidence || [] },
  { title: '不确定性', items: props.decision.uncertainties || [] },
  { title: '失效条件', items: props.decision.invalidation_conditions || [] },
  { title: '观察事项', items: props.decision.watch_items || [] },
] : [])
</script>
