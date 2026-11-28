<script setup>
import { computed, ref } from 'vue'
import { documentState } from './formats.js'

const props = defineProps({
  documents: { type: Array, default: () => [] },
  knowledgeBase: Object,
  heading: { type: String, default: '资料问答' },
  loading: Boolean,
  error: { type: String, default: '' },
  readonly: Boolean,
  busy: Boolean,
  progress: { type: String, default: '' },
  selectedId: { type: Number, default: null },
})

const emit = defineEmits(['upload', 'preview', 'replace', 'remove', 'retry', 'refresh'])

const filters = [
  { value: 'all', label: '全部文档' },
  { value: 'ready', label: '可问答' },
  { value: 'processing', label: '处理中' },
  { value: 'failed', label: '处理失败' },
]
const states = {
  ready: '可问答',
  processing: '处理中',
  failed: '处理失败',
}
const stages = {
  queued: '等待处理',
  parsing: '解析与切块',
  embedding: '向量化',
  indexing: '写入索引',
}
const filetypes = { txt: 'TXT', md: 'MD', markdown: 'MD', pdf: 'PDF' }
const accept = '.txt,.md,.markdown,.pdf,text/plain,text/markdown,application/pdf'
const formatter = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

const query = ref('')
const status = ref('all')
const uploadinput = ref(null)
const replaceinput = ref(null)
const replaceid = ref(null)

const rows = computed(() => props.documents.map((document) => {
  const { current_version: current, latest_version: latest } = document
  const updated = new Date(document.updated_at)
  const replacement = current && latest && current.id !== latest.id ? latest : null

  return {
    id: document.id,
    name: document.filename,
    type: filetypes[document.file_type] || '文档',
    state: documentState(document),
    version: (current ?? latest)?.number,
    pending: replacement?.status === 'processing',
    replacementfailed: replacement?.status === 'failed',
    indexing: latest?.status === 'processing',
    stage: stages[latest?.stage],
    error: latest?.error_message,
    date: document.updated_at,
    time: Number.isFinite(updated.getTime()) ? formatter.format(updated) : '—',
  }
}))

const counts = computed(() => {
  const total = { all: rows.value.length, ready: 0, processing: 0, failed: 0 }
  for (const row of rows.value) {
    if (row.state in states) total[row.state] += 1
  }
  return total
})

const visible = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  return rows.value.filter((row) =>
    (status.value === 'all' || status.value === row.state) && row.name.toLowerCase().includes(keyword),
  )
})

function chooseReplacement(id) {
  replaceid.value = id
  replaceinput.value.click()
}

function uploadFiles(event) {
  const files = Array.from(event.target.files)
  event.target.value = ''
  if (files.length && !props.readonly && !props.busy) emit('upload', files)
}

function replaceFile(event) {
  const [file] = event.target.files
  const id = replaceid.value
  event.target.value = ''
  replaceid.value = null
  if (file && id !== null && !props.readonly && !props.busy) emit('replace', { id, file })
}
</script>

<template>
  <section class="documents-view" :aria-label="heading" :aria-busy="loading || busy">
    <div class="document-heading">
      <h1>{{ heading }}</h1>
      <button v-if="!readonly" class="button primary" type="button" :disabled="busy" @click="uploadinput.click()">
        <span aria-hidden="true">＋</span> 上传文档
      </button>
      <input ref="uploadinput" :accept="accept" type="file" multiple hidden @change="uploadFiles">
      <input ref="replaceinput" :accept="accept" type="file" hidden @change="replaceFile">
    </div>

    <slot name="libraries" />
    <p v-if="knowledgeBase?.archived" class="document-notice">知识库已归档，可回看文档。恢复知识库后可更新资料。</p>
    <p v-if="progress" class="document-notice" role="status">{{ progress }}</p>
    <p v-if="error" class="document-notice document-error" role="alert">{{ error }}</p>

    <template v-if="!knowledgeBase">
      <p v-if="loading" class="document-notice" role="status">正在加载知识库…</p>
      <button v-else-if="error" class="button" type="button" @click="emit('refresh')">重试加载知识库</button>
      <p v-else class="document-notice">创建知识库并上传文件后，即可在资料会话中查询文档。</p>
    </template>
    <div v-if="knowledgeBase" class="document-stats" role="group" aria-label="按索引状态筛选">
      <button
        v-for="filter in filters"
        :key="filter.value"
        type="button"
        :data-status="filter.value"
        :aria-pressed="status === filter.value"
        @click="status = filter.value"
      >
        <span>{{ filter.label }}</span>
        <strong>{{ counts[filter.value] }}</strong>
      </button>
    </div>

    <div v-if="knowledgeBase" class="document-controls">
      <input v-model="query" type="search" aria-label="搜索文件名" placeholder="搜索文件名…">
      <div class="document-tools">
        <select v-model="status" aria-label="索引状态">
          <option v-for="filter in filters" :key="filter.value" :value="filter.value">
            {{ filter.value === 'all' ? '全部状态' : filter.label }}
          </option>
        </select>
        <button class="button" type="button" :disabled="loading || busy" @click="emit('refresh')">刷新</button>
      </div>
    </div>

    <div v-if="knowledgeBase" class="document-table-wrap">
      <table class="document-table" aria-label="知识库文档">
        <thead>
          <tr>
            <th scope="col">文件名</th>
            <th scope="col">索引状态</th>
            <th scope="col" class="document-date">更新时间</th>
            <th v-if="!readonly" scope="col" class="document-actions">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="loading && !rows.length">
            <td :colspan="readonly ? 3 : 4" class="document-empty" role="status">正在加载文档…</td>
          </tr>
          <tr v-else-if="!visible.length">
            <td :colspan="readonly ? 3 : 4" class="document-empty">
              <template v-if="error && !rows.length">暂时无法显示文档，请刷新重试。</template>
              <template v-else-if="query.trim() || status !== 'all'">没有符合筛选条件的文档。</template>
              <template v-else-if="readonly">暂无文档。</template>
              <template v-else>暂无文档。上传 TXT、Markdown 或文字版 PDF 后即可建立索引。</template>
            </td>
          </tr>
          <tr v-for="row in visible" :key="row.id" :data-current="selectedId === row.id">
            <td>
              <button
                class="file-title"
                type="button"
                :aria-current="selectedId === row.id ? 'true' : undefined"
                :title="`预览 ${row.name}`"
                @click="emit('preview', row.id)"
              >
                <span class="file-type" :data-type="row.type" aria-hidden="true">{{ row.type }}</span>
                <span class="file-label">
                  <span>{{ row.name }}</span>
                  <small v-if="row.version" class="file-meta">版本 {{ row.version }}</small>
                  <time class="file-meta compact-date" :datetime="row.date">{{ row.time }}</time>
                </span>
              </button>
            </td>
            <td>
              <span class="document-state" :data-status="row.state" :title="row.state === 'failed' ? row.error : undefined">
                {{ states[row.state] || '待处理' }}
              </span>
              <small v-if="row.pending" class="document-pending">
                新版处理中<span v-if="row.stage"> · {{ row.stage }}</span>
              </small>
              <small v-else-if="row.replacementfailed" class="document-pending document-error" :title="row.error">
                新版处理失败
              </small>
              <small v-else-if="row.state === 'processing' && row.stage" class="document-pending">{{ row.stage }}</small>
            </td>
            <td class="document-date"><time :datetime="row.date">{{ row.time }}</time></td>
            <td v-if="!readonly" class="document-actions">
              <button
                v-if="(row.state === 'ready' || row.state === 'failed') && !row.indexing"
                class="button row-action"
                type="button"
                :aria-label="`替换 ${row.name}`"
                :disabled="busy"
                @click="chooseReplacement(row.id)"
              >替换</button>
              <button
                v-if="row.state === 'failed' || row.replacementfailed"
                class="button row-action"
                type="button"
                :aria-label="`重试 ${row.name}`"
                :disabled="busy"
                @click="emit('retry', row.id)"
              >重试</button>
              <button
                class="button row-action remove-action"
                type="button"
                :aria-label="`移出 ${row.name}`"
                :disabled="busy"
                @click="emit('remove', row.id)"
              >移出</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.documents-view {
  height: 100%;
  min-height: 0;
  min-width: 0;
  overflow: auto;
  padding: clamp(16px, 3vw, 34px);
  container-type: inline-size;
}

.document-heading, .document-controls, .document-tools {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
}

.document-heading { margin-bottom: 20px; }
.document-heading h1 { margin: 0; font-size: clamp(23px, 3vw, 32px); }
.document-controls { margin-bottom: 10px; }

.document-stats {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 1px;
  margin-bottom: 18px;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--border);
}

.document-stats button {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 5px;
  min-height: 48px;
  padding: 7px 11px;
  border: 0;
  border-bottom: 2px solid transparent;
  color: var(--muted);
  background: var(--surface);
  cursor: pointer;
  white-space: nowrap;
}

.document-stats button:hover, .document-stats button[aria-pressed='true'] {
  color: var(--text);
  background: var(--surface-alt);
}

.document-stats button[aria-pressed='true'] { border-bottom-color: var(--accent); }
.document-stats button:focus-visible { outline-offset: -3px; }
.document-stats strong { font-size: clamp(15px, 2vw, 21px); font-variant-numeric: tabular-nums; }

.document-controls input, .document-controls select {
  min-height: 36px;
  max-width: 100%;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 7px;
  color: var(--text);
  background: var(--surface-alt);
  font: inherit;
  font-size: 13px;
}

.document-controls input { width: min(100%, 250px); }
.document-controls input::placeholder { color: var(--muted); }

.document-table-wrap {
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
}

.document-table { width: 100%; border-collapse: collapse; text-align: left; }
.document-table :is(th, td) { padding: 10px 9px; border-bottom: 1px solid var(--border); }
.document-table th { color: var(--muted); background: var(--surface-alt); font-size: 12px; white-space: nowrap; }
.document-table tr:last-child td { border-bottom: 0; }
.document-table td:first-child { width: 100%; }
.document-table tbody tr:hover, .document-table tr[data-current='true'] { background: var(--surface-alt); }
.document-table tr[data-current='true'] td:first-child { box-shadow: inset 2px 0 var(--accent); }
.document-table .document-empty { padding: 25px 10px; color: var(--muted); text-align: center; }

.file-title {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  max-width: 100%;
  padding: 2px;
  border: 0;
  color: var(--text);
  background: transparent;
  cursor: pointer;
  font: inherit;
  text-align: left;
}

.file-title:hover { color: var(--accent); }

.file-type {
  display: grid;
  flex: 0 0 32px;
  place-items: center;
  height: 32px;
  border: 1px solid var(--border);
  border-radius: 5px;
  color: var(--accent);
  background: var(--surface-alt);
  font: 700 10px ui-monospace, monospace;
}

.file-type[data-type='PDF'] { color: #992f52; }
.file-type[data-type='TXT'] { color: var(--good); }
.file-label { display: grid; gap: 3px; min-width: 0; overflow-wrap: anywhere; }
.file-meta, .document-date { color: var(--muted); white-space: nowrap; font-size: 11px; }
.compact-date { display: none; }

.document-state, .document-pending { font-size: 12px; }
.document-state { display: inline-flex; align-items: center; gap: 5px; color: var(--muted); white-space: nowrap; }
.document-state::before { width: 6px; height: 6px; border-radius: 50%; background: currentColor; content: ''; }
.document-pending { display: block; margin-top: 4px; color: var(--accent); }
[data-status='ready'] :is(strong), .document-state[data-status='ready'] { color: var(--good); }
[data-status='processing'] :is(strong), .document-state[data-status='processing'] { color: var(--warning); }
[data-status='failed'] :is(strong), .document-state[data-status='failed'] { color: var(--danger); }

.document-actions { white-space: nowrap; }
.row-action {
  min-width: 0;
  min-height: 32px;
  padding: 5px 7px;
  border-color: transparent;
  color: var(--accent);
  background: transparent;
  font-size: 12px;
}
.remove-action { color: var(--muted); }
.remove-action:hover { color: var(--danger); }

.document-notice {
  margin: 0 0 12px;
  padding: 9px 11px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--surface-alt);
  color: var(--muted);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.document-error { color: var(--danger); white-space: pre-wrap; }

@container (max-width: 540px) {
  .document-stats button { padding-inline: 6px; font-size: 11px; }
  .document-table .document-date { display: none; }
  .compact-date { display: block; white-space: normal; }
  .document-table :is(th, td) { padding-inline: 5px; }
}

@container (max-width: 330px) {
  .document-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .document-stats button { padding-inline: 9px; }
  .file-type { flex-basis: 27px; height: 27px; font-size: 9px; }
  .file-title { gap: 4px; }
  .document-actions { min-width: 41px; white-space: normal; }
  .row-action { padding-inline: 4px; }
}
</style>
