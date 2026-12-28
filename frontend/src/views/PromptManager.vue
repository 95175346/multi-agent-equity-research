<template>
  <section class="card card--padding prompts">
    <h2>提示词管理</h2>
    <p>管理员可发布新版本或恢复整套历史模板。已提交任务继续使用原版本。</p>
    <form v-if="!data" @submit.prevent="unlock">
      <input v-model="key" type="password" required placeholder="PROMPT_ADMIN_KEY" aria-label="提示词管理员密钥" />
      <button class="button button--ghost" :disabled="busy">解锁</button>
    </form>
    <template v-else>
      <div class="row">
        <span>当前版本 {{ data.profiles?.[data.revision] }} · {{ data.revision.slice(0, 12) }}</span>
        <button type="button" :disabled="busy" @click="lock">锁定</button>
      </div>
      <div class="row">
        <select v-model="role" aria-label="选择模板" :disabled="busy" @change="pick">
          <option v-for="(_, name) in data.templates" :key="name" :value="name">{{ name }}</option>
        </select>
        <select v-model="field" aria-label="选择字段" :disabled="busy" @change="reset">
          <option v-for="name in fields" :key="name">{{ name }}</option>
        </select>
      </div>
      <textarea v-model="draft" :disabled="busy" rows="12" aria-label="提示词正文" />
      <div class="row">
        <button class="button button--primary" :disabled="busy || !draft.trim() || draft === original"
          @click="save(false)">发布此字段</button>
        <select v-model="restore" aria-label="历史版本" :disabled="busy">
          <option value="">选择模板套件或历史版本</option>
          <option value="community">Community v1 · 默认模板</option>
          <option v-for="id in data.history.filter(id => id !== data?.revision)" :key="id" :value="id">
            {{ data.profiles?.[id] }} · {{ id.slice(0, 12) }}
          </option>
        </select>
        <button :disabled="busy || !restore" @click="save(true)">切换整套模板</button>
      </div>
    </template>
    <p role="status">{{ message }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { configRequest } from '../api/research'

interface Catalog {
  revision: string
  history: string[]
  profiles?: Record<string, string>
  templates: Record<string, Record<string, string>>
}
const data = ref<Catalog>()
const key = ref('')
const role = ref('')
const field = ref('')
const draft = ref('')
const restore = ref('')
const message = ref('')
const busy = ref(false)
const fields = computed(() => Object.keys(data.value?.templates[role.value] || {}))
const original = computed(() => data.value?.templates[role.value]?.[field.value] || '')
const headers = () => ({ 'X-Prompt-Admin-Key': key.value })

function reset() { draft.value = original.value }
function pick() { field.value = fields.value[0] || ''; reset() }
function lock() {
  data.value = undefined
  key.value = draft.value = message.value = restore.value = ''
}
async function refresh() {
  data.value = await configRequest<Catalog>('/prompts', { headers: headers(), cache: 'no-store' })
  restore.value = ''
  if (!data.value.templates[role.value]) role.value = Object.keys(data.value.templates)[0] || ''
  if (!fields.value.includes(field.value)) pick()
  reset()
}
async function unlock() {
  busy.value = true
  message.value = ''
  try { await refresh() }
  catch (e) { message.value = (e as Error).message }
  finally { busy.value = false }
}
async function save(rollback: boolean) {
  if (!window.confirm(rollback ? '确认对后续任务切换所有角色和反思模板？' : '确认对后续任务发布这个字段？')) return
  busy.value = true
  const change = rollback ? { restore: restore.value } : { role: role.value, field: field.value, text: draft.value }
  try {
    await configRequest('/prompts', { method: 'POST', headers: headers(),
      body: JSON.stringify({ expected: data.value?.revision, ...change }) })
    await refresh()
    message.value = '版本已生效'
  } catch (e) { message.value = (e as Error).message }
  finally { busy.value = false }
}
</script>

<style scoped>
.prompts { display: grid; gap: 14px; min-width: 0; }
.row, form { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
input, select, textarea, button { max-width: 100%; border: 1px solid #94a3b8; border-radius: 8px; padding: 9px; }
textarea { width: 100%; line-height: 1.6; resize: vertical; }
button:disabled { opacity: .5; }
</style>
