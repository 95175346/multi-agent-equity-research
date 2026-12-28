<template>
  <section class="progress-card" aria-label="任务执行进度">
    <div class="progress-card__head">
      <div>
        <span class="eyebrow">执行进度</span>
        <strong>{{ percent }}%</strong>
      </div>
      <span class="muted">{{ completedCount }} / {{ activeCount }} 个阶段完成</span>
    </div>
    <div class="progress-track" role="progressbar" :aria-valuenow="percent" aria-valuemin="0" aria-valuemax="100">
      <div class="progress-track__fill" :class="progressTone" :style="{ width: `${percent}%` }"></div>
    </div>
    <ol class="stage-track">
      <li v-for="(stage, index) in stages" :key="stage.key" class="stage-item" :class="`is-${stage.status}`">
        <span class="stage-item__marker" aria-hidden="true">{{ marker(stage.status, index) }}</span>
        <span class="stage-item__body">
          <strong>{{ stage.label }}</strong>
          <small>{{ statusLabel(stage.status) }}</small>
        </span>
      </li>
    </ol>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { ResearchTask } from '../types'
import { buildProgressStages, completedProgress, statusLabel } from '../utils/progress'

const props = defineProps<{ task: Partial<ResearchTask> }>()
const stages = computed(() => buildProgressStages(props.task))
const percent = computed(() => completedProgress(stages.value))
const activeCount = computed(() => stages.value.filter(stage => stage.status !== 'skipped').length)
const completedCount = computed(() => stages.value.filter(stage => stage.status === 'completed').length)
const progressTone = computed(() => {
  if (props.task.status === 'failed') return 'is-danger'
  if (props.task.status === 'completed') return 'is-success'
  if (props.task.status === 'partial') return 'is-warning'
  return ''
})

function marker(status: string, index: number): string {
  if (status === 'completed') return '✓'
  if (status === 'failed' || status === 'blocked') return '!'
  if (status === 'running') return '•'
  if (status === 'skipped') return '–'
  return String(index + 1)
}
</script>
