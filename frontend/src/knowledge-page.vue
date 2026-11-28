<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from './api.js'
import documents from './documents.vue'
import { count, location } from './formats.js'

const props = defineProps({ libraryId: { type: String, default: null } })
const home = '/knowledge-bases'
const detail = props.libraryId !== null
const libraries = ref([])
const list_loading = ref(true)
const list_error = ref('')
const files = ref([])
const files_loading = ref(false)
const files_error = ref('')
const files_busy = ref(false)
const files_feedback = ref('')
const progress = ref('')
const notice = ref('')

const action = ref(null)
const action_dialog = ref(null)
const name_field = ref(null)
const name = ref('')
const action_error = ref('')
const action_busy = ref(false)
const preview = ref(null)
const preview_dialog = ref(null)

const library = computed(() => libraries.value.find(item => String(item.id) === props.libraryId))
const sections = computed(() => [
  { title: '使用中', items: libraries.value.filter(item => !item.archived) },
  { title: '已归档', items: libraries.value.filter(item => item.archived) },
])
const labels = {
  create: '新建知识库', rename: '重命名知识库', archive: '归档知识库',
  restore: '恢复知识库', remove: '移出文档', delete: '删除知识库',
}
const stages = {
  queued: '等待处理', parsing: '解析与切块', embedding: '向量化',
  indexing: '写入索引', complete: '索引就绪',
}

let poll = null
let files_request = 0
let preview_request = 0

function href(id) {
  return `${home}/${id}`
}

async function load() {
  list_loading.value = true
  list_error.value = ''
  try {
    libraries.value = await api.listKnowledgeBases()
    if (library.value) {
      window.document.title = `${library.value.name} · 知识库管理`
      await load_files()
    }
  } catch (error) {
    list_error.value = error.message
  } finally {
    list_loading.value = false
  }
}

async function load_files(quiet = false) {
  if (!library.value) return
  clearTimeout(poll)
  const request = ++files_request
  if (!quiet) files_loading.value = true
  try {
    const items = await api.listDocuments(library.value.id)
    if (request !== files_request) return
    files.value = items
    files_error.value = ''
    const current = preview.value?.item
    const row = current && items.find(item => item.id === current.id)
    if (row && preview_dialog.value.open && (
      current.current_version?.id !== row.current_version?.id ||
      current.latest_version?.id !== row.latest_version?.id ||
      current.latest_version?.stage !== row.latest_version?.stage ||
      current.latest_version?.status !== row.latest_version?.status
    )) void load_preview(current.id)
    if (items.some(item => item.latest_version?.status === 'processing')) {
      poll = setTimeout(() => { void load_files(true) }, 1500)
    }
  } catch (error) {
    if (request === files_request) files_error.value = error.message
  } finally {
    if (request === files_request) files_loading.value = false
  }
}

async function load_preview(id) {
  const request = ++preview_request
  const item = preview.value?.id === id ? preview.value.item : null
  preview.value = { id, item, loading: true, error: '' }
  if (!preview_dialog.value.open) preview_dialog.value.showModal()
  try {
    const item = await api.getDocument(id)
    if (request === preview_request) preview.value = { id, item, loading: false, error: '' }
  } catch (error) {
    if (request === preview_request) preview.value = { id, item: null, loading: false, error: error.message }
  }
}

function clear_preview() {
  preview_request += 1
  preview.value = null
}

async function show_action(kind, item = null) {
  action.value = { kind, item }
  action_error.value = ''
  notice.value = ''
  name.value = item?.name || ''
  await nextTick()
  action_dialog.value.showModal()
  name_field.value?.select()
}

function confirm_remove(id) {
  const item = files.value.find(item => item.id === id)
  if (item) void show_action('remove', item)
}

async function save_action() {
  if (action_busy.value || files_busy.value) return
  const { kind, item } = action.value
  const value = name.value.trim()
  action_error.value = ''
  if (['create', 'rename'].includes(kind) && !value) {
    action_error.value = '请输入知识库名称'
    name_field.value?.focus()
    return
  }
  action_busy.value = true
  try {
    if (kind === 'create') {
      const created = await api.createKnowledgeBase({ name: value })
      window.location.assign(href(created.id))
      return
    }
    if (kind === 'remove') {
      await api.removeDocument(item.id)
      notice.value = '文档已移出'
      await load_files()
    } else if (kind === 'delete') {
      await api.removeKnowledgeBase(item.id)
      if (detail) {
        window.location.assign(home)
        return
      }
      libraries.value = libraries.value.filter(library => library.id !== item.id)
      notice.value = '知识库已删除'
    } else {
      const payload = kind === 'rename' ? { name: value } : { archived: kind === 'archive' }
      const updated = await api.updateKnowledgeBase(item.id, payload)
      libraries.value = libraries.value.map(item => item.id === updated.id ? updated : item)
      if (library.value) window.document.title = `${library.value.name} · 知识库管理`
      notice.value = `${labels[kind]}成功`
    }
    action_dialog.value.close()
  } catch (error) {
    action_error.value = error.message
  } finally {
    action_busy.value = false
  }
}

async function update_files(task, pending) {
  if (files_busy.value || !library.value || library.value.archived) return
  clearTimeout(poll)
  files_request += 1
  files_loading.value = false
  files_busy.value = true
  progress.value = pending
  notice.value = ''
  files_feedback.value = ''
  try {
    const message = await task()
    await load_files()
    notice.value = message
  } catch (error) {
    await load_files()
    files_feedback.value = error.message
  } finally {
    files_busy.value = false
    progress.value = ''
  }
}

function upload(items) {
  return update_files(async () => {
    const result = await api.uploadDocuments(library.value.id, items)
    if (!result.rejected.length) return '文档已接收并提交索引'
    const reasons = result.rejected.map(item => `${item.filename}：${item.message}`)
    return [`已接收 ${result.items.length} 份文档，${result.rejected.length} 份未接收`, ...reasons].join('\n')
  }, '正在上传文档…')
}

function replace({ id, file }) {
  return update_files(async () => {
    await api.replaceDocument(id, file)
    return '新版已接收，索引就绪后自动切换'
  }, '正在提交新版…')
}

function retry(id) {
  return update_files(async () => {
    await api.retryDocument(id)
    return '已重新提交索引任务'
  }, '正在安排重试…')
}

function refresh_files() {
  files_feedback.value = ''
  return load_files()
}

onMounted(() => {
  window.document.title = '知识库管理'
  void load()
})
onBeforeUnmount(() => {
  clearTimeout(poll)
  files_request += 1
  preview_request += 1
})
</script>

<template>
  <header class="knowledge-header">
    <a :href="home" class="brand">
      <span class="brand-mark" aria-hidden="true"><i></i></span>
      <span>知识库管理</span>
    </a>
    <a class="button" href="/">返回工作台</a>
  </header>

  <main class="knowledge-main" aria-label="知识库管理">
    <nav v-if="detail" class="knowledge-back" aria-label="页面导航">
      <a :href="home">← 全部知识库</a>
    </nav>

    <div v-if="!detail" class="knowledge-title">
      <h1>知识库</h1>
      <button class="button primary" type="button" @click="show_action('create')">新建知识库</button>
    </div>

    <p v-if="notice" class="knowledge-notice" role="status">{{ notice }}</p>
    <p v-if="list_loading && !library" role="status">正在加载知识库…</p>
    <div v-else-if="list_error" class="knowledge-problem">
      <p class="error-text" role="alert">{{ list_error }}</p>
      <button class="button" type="button" @click="load">重新加载</button>
    </div>
    <template v-else-if="!detail">
      <section v-for="section in sections" :key="section.title" class="knowledge-section">
        <h2>{{ section.title }}</h2>
        <p v-if="!section.items.length" class="knowledge-empty">暂无{{ section.title === '已归档' ? '归档' : '' }}知识库</p>
        <ul v-else class="knowledge-list">
          <li v-for="item in section.items" :key="item.id">
            <div class="library-name">
              <a :href="href(item.id)">{{ item.name }}</a>
              <p v-if="item.description">{{ item.description }}</p>
            </div>
            <div class="knowledge-actions">
              <button class="button" type="button" :aria-label="`重命名 ${item.name}`" @click="show_action('rename', item)">重命名</button>
              <button class="button" type="button" :aria-label="`${item.archived ? '恢复' : '归档'} ${item.name}`" @click="show_action(item.archived ? 'restore' : 'archive', item)">
                {{ item.archived ? '恢复' : '归档' }}
              </button>
              <button class="button danger" type="button" :aria-label="`删除 ${item.name}`" @click="show_action('delete', item)">删除</button>
            </div>
          </li>
        </ul>
      </section>
    </template>
    <p v-else-if="!library" class="error-text" role="alert">找不到该知识库</p>
    <documents
      v-else
      :heading="library.name"
      :knowledge-base="library"
      :documents="files"
      :loading="files_loading"
      :error="files_feedback || files_error"
      :readonly="library.archived"
      :busy="files_busy"
      :progress="progress"
      :selected-id="preview?.id ?? null"
      @upload="upload"
      @preview="load_preview"
      @replace="replace"
      @retry="retry"
      @remove="confirm_remove"
      @refresh="refresh_files"
    >
      <template #libraries>
        <div class="library-tools">
          <p v-if="library.description">{{ library.description }}</p>
          <div class="knowledge-actions">
            <button class="button" type="button" :disabled="files_busy" @click="show_action('rename', library)">重命名知识库</button>
            <button class="button" type="button" :disabled="files_busy" @click="show_action(library.archived ? 'restore' : 'archive', library)">
              {{ library.archived ? '恢复知识库' : '归档知识库' }}
            </button>
            <button class="button danger" type="button" :disabled="files_busy" @click="show_action('delete', library)">删除知识库</button>
          </div>
        </div>
      </template>
    </documents>
  </main>

  <dialog
    ref="action_dialog"
    class="action-dialog"
    aria-labelledby="knowledge-action-title"
    @cancel="action_busy && $event.preventDefault()"
  >
    <form v-if="action" @submit.prevent="save_action">
      <h2 id="knowledge-action-title">{{ labels[action.kind] }}</h2>
      <label v-if="['create', 'rename'].includes(action.kind)" class="form-field">
        <span>名称</span>
        <input ref="name_field" v-model="name" maxlength="120" :disabled="action_busy" autofocus required>
      </label>
      <p v-else-if="action.kind === 'remove'">将「{{ action.item.filename }}」从当前知识库移出？</p>
      <p v-else-if="action.kind === 'delete'">删除「{{ action.item.name }}」？库内文档将从检索中移除，历史会话和引用仍可查看。</p>
      <p v-else>确认{{ action.kind === 'archive' ? '归档' : '恢复' }}「{{ action.item.name }}」？</p>
      <p v-if="action_error" class="error-text" role="alert">{{ action_error }}</p>
      <div class="dialog-actions">
        <button class="button" type="button" :disabled="action_busy" @click="action_dialog.close()">取消</button>
        <button class="button" :class="['remove', 'delete'].includes(action.kind) ? 'danger' : 'primary'" type="submit" :disabled="action_busy">
          {{ action.kind === 'create' ? '创建' : action.kind === 'rename' ? '保存' : labels[action.kind] }}
        </button>
      </div>
    </form>
  </dialog>

  <dialog ref="preview_dialog" class="action-dialog knowledge-preview" aria-labelledby="knowledge-preview-title" @close="clear_preview">
    <div class="dialog-heading">
      <h2 id="knowledge-preview-title">文档预览</h2>
      <button class="button" type="button" autofocus @click="preview_dialog.close()">关闭</button>
    </div>
    <template v-if="preview">
      <p v-if="preview.loading" role="status">正在加载文档…</p>
      <div v-if="preview.error" class="knowledge-problem">
        <p class="error-text" role="alert">{{ preview.error }}</p>
        <button class="button" type="button" @click="load_preview(preview.id)">重新加载</button>
      </div>
      <template v-if="preview.item">
        <section class="preview-section">
          <h3>{{ preview.item.filename }}</h3>
          <p v-if="preview.item.current_version">当前版本 v{{ preview.item.current_version.number }}</p>
          <p>最新版本 v{{ preview.item.latest_version.number }} · {{
            preview.item.latest_version.status === 'failed' ? '处理失败' : stages[preview.item.latest_version.stage]
          }}</p>
          <p v-if="preview.item.latest_version.error_message" class="error-text">{{ preview.item.latest_version.error_message }}</p>
          <blockquote v-if="preview.item.preview">{{ preview.item.preview }}</blockquote>
        </section>
        <section class="preview-section">
          <h3>文档切片</h3>
          <p>每片上限 {{ count(preview.item.max_chunk_tokens) }} token · 目标重叠 {{ count(preview.item.chunk_overlap_tokens) }} token</p>
          <p v-if="!preview.item.chunks.length">暂无可预览片段。</p>
          <details v-for="(chunk, index) in preview.item.chunks" :key="chunk.id ?? index">
            <summary>{{ location(chunk) || '片段 ' + (index + 1) }} · {{ count(chunk.token_count ?? chunk.tokens) }} token</summary>
            <blockquote>{{ chunk.text || chunk.content }}</blockquote>
          </details>
        </section>
      </template>
    </template>
  </dialog>
</template>

<style scoped>
.knowledge-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  min-height: 60px;
  gap: 8px 16px;
  padding: 8px clamp(12px, 4vw, 34px);
  border-bottom: 1px solid var(--border);
  background: var(--header);
}
.knowledge-header a { color: var(--text); text-decoration: none; }
.knowledge-main {
  max-width: 1100px;
  margin-inline: auto;
  padding: clamp(16px, 4vw, 40px);
}
.knowledge-main :deep(.documents-view) { height: auto; padding: 0; }
.knowledge-main :deep(.document-heading h1) { overflow-wrap: anywhere; }
.knowledge-back { margin-bottom: 16px; }
.knowledge-back a, .library-name a { color: var(--accent); text-underline-offset: 3px; }
.knowledge-title, .knowledge-list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 16px;
}
.knowledge-title { margin-bottom: 22px; }
.knowledge-title h1 { font-size: clamp(23px, 3vw, 32px); }
.knowledge-section + .knowledge-section { margin-top: 24px; }
.knowledge-list { list-style: none; margin: 8px 0 0; padding: 0; }
.knowledge-list li {
  margin-top: 6px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--surface);
}
.library-name { min-width: 0; flex: 1 1 210px; overflow-wrap: anywhere; }
.library-name a { font-weight: 650; }
.library-name p, .library-tools p, .knowledge-empty, .preview-section p:not(.error-text) { color: var(--muted); }
.knowledge-empty { margin-top: 8px; }
.library-tools { display: grid; justify-items: start; gap: 8px; margin-bottom: 16px; }
.knowledge-actions, .knowledge-problem { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.knowledge-notice {
  margin-bottom: 14px;
  padding: 7px 10px;
  border-radius: 6px;
  background: var(--surface-alt);
  color: var(--text);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.knowledge-preview { width: min(760px, calc(100vw - 28px)); max-height: calc(100dvh - 40px); }
.knowledge-preview .dialog-heading { margin-bottom: 12px; }
.preview-section { display: grid; gap: 5px; margin: 12px 0; overflow-wrap: anywhere; }
.preview-section blockquote {
  margin: 5px 0 0;
  padding: 8px 10px;
  border-left: 2px solid var(--border);
  background: var(--surface-alt);
  white-space: pre-wrap;
}
.preview-section summary { color: var(--accent); cursor: pointer; }
</style>
