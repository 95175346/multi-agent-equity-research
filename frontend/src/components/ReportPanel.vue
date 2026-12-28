<template>
  <section class="report-panel">
    <header class="report-panel__header">
      <div>
        <span v-if="eyebrow" class="eyebrow">{{ eyebrow }}</span>
        <h3>{{ title }}</h3>
      </div>
      <button v-if="downloadable" class="button button--ghost button--small" type="button" @click="$emit('download')">
        下载 Markdown
      </button>
    </header>
    <div v-if="text && text.trim()" class="markdown-body" v-html="html"></div>
    <p v-else class="report-empty">{{ emptyText }}</p>
    <p v-if="error" class="inline-error">{{ error }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { renderMarkdown } from '../utils/markdown'

const props = withDefaults(defineProps<{
  title: string
  text?: string | null
  eyebrow?: string
  emptyText?: string
  error?: string | null
  downloadable?: boolean
}>(), {
  text: '',
  eyebrow: '',
  emptyText: '暂无可用正文',
  error: '',
  downloadable: false,
})

defineEmits<{ download: [] }>()

const html = computed(() => renderMarkdown(props.text))
</script>
