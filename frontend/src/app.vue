<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import chat from './chat.vue'
import experiment from './experiment.vue'
import inspector from './inspector.vue'
import { api } from './api.js'
import { knowledge_ids, method_name } from './formats.js'
import { suggest_questions } from './question-suggestions.js'
import { useWorkbench } from './use-workbench.js'

const {
  libraries, sessions, selectedSession, sessionId, conversation, stream,
  librariesById, libraryState, knowledgeState, params, chatError, notice, loading, errors,
  reports, currentOperation, operationBusy, loadReports, changeMemory,
  loadLibraries, loadSessions, selectSession, loadConversation, createSession, updateSession, ask, saveParams,
} = useWorkbench()

const view = ref('chat')
const chatview = ref(null)
const panel = ref('')
const compare_id = ref(null)
const navOpen = ref(false)
const archiveView = ref(false)
const query = ref('')
const selectedTrace = ref(null)
const traceBack = ref('memory')
const selectedCitation = ref(null)
const citationMessageId = ref(null)
const citationBack = ref('')
const dialog = ref(null)
const action = ref(null)
const nameField = ref(null)
const name = ref('')
const method = ref('rolling')
const chosenLibraries = ref([])
const actionBusy = ref(false)
const actionError = ref('')
const compress_dialog = ref(null)
const compress_method = ref('rolling')
const compression_job = ref(null)
const featured_report = ref(null)
const compress_methods = ['rolling', 'recent', 'mem0', 'llmlingua', 'full']

const sidebar_key = 'rag-workbench-sidebar-width'
const sidebar_min = 200
const window_width = ref(window.innerWidth)
const saved_width = ref(null)
const resizing = ref(false)
let drag

try {
  const width = Number(localStorage.getItem(sidebar_key))
  if (Number.isInteger(width) && width >= sidebar_min && width <= 420) saved_width.value = width
} catch {
  // 本地存储不可用时，宽度仍可在当前页面调整。
}

const sidebar_max = computed(() => Math.min(420, Math.floor(window_width.value * 0.4)))
const sidebar_width = computed(() => {
  const initial = Math.max(216, Math.min(246, Math.round(window_width.value * 0.17)))
  return limit_width(saved_width.value ?? initial)
})

function limit_width(width) {
  return Math.max(sidebar_min, Math.min(sidebar_max.value, width))
}

function sync_width() {
  window_width.value = window.innerWidth
}

onMounted(() => window.addEventListener('resize', sync_width))
onUnmounted(() => window.removeEventListener('resize', sync_width))

function store_width() {
  try {
    localStorage.setItem(sidebar_key, String(sidebar_width.value))
  } catch {
    // 当前页面保留已调整的宽度。
  }
}

function start_resize(event) {
  if (!event.isPrimary || event.button !== 0) return
  event.currentTarget.setPointerCapture(event.pointerId)
  drag = { id: event.pointerId, x: event.clientX, width: sidebar_width.value }
  resizing.value = true
}

function move_resize(event) {
  if (drag?.id !== event.pointerId) return
  saved_width.value = limit_width(Math.round(drag.width + event.clientX - drag.x))
}

function finish_resize(event) {
  if (drag?.id !== event.pointerId) return
  drag = null
  resizing.value = false
  if (saved_width.value != null) store_width()
}

function resize_with_key(event) {
  const widths = {
    ArrowLeft: sidebar_width.value - 16,
    ArrowRight: sidebar_width.value + 16,
    Home: sidebar_min,
    End: sidebar_max.value,
  }
  if (!Object.hasOwn(widths, event.key)) return
  event.preventDefault()
  saved_width.value = limit_width(widths[event.key])
  store_width()
}

const search = computed(() => query.value.trim().toLocaleLowerCase())
const visibleSessions = computed(() => sessions.value.filter(item =>
  Boolean(item.archived) === archiveView.value &&
  (!search.value || [item.title, sessionContext(item)].join(' ').toLocaleLowerCase().includes(search.value)),
))
const visibleLibraries = computed(() => libraries.value.filter(item => !search.value || item.name.toLocaleLowerCase().includes(search.value)))
const currentLibraries = computed(() => knowledge_ids(conversation.value ?? selectedSession.value))
const suggested = ref([])
const followup_cache = new Map()
const followup_anchor = ref(null)
const last_answer_id = computed(() => conversation.value?.messages?.findLast(item => item.role === 'assistant')?.id ?? null)
const suggestion_sources = computed(() => {
  if (!conversation.value || conversation.value.archived || view.value !== 'chat') return ''
  return currentLibraries.value.filter(id => librariesById.value.get(id)?.archived === false).join(',')
})

watch([suggestion_sources, sessionId, last_answer_id, followup_anchor], async ([key, id, answer, anchor], _, on_cleanup) => {
  suggested.value = []
  if (!key) return
  const controller = new AbortController()
  on_cleanup(() => controller.abort())
  if (answer != null) {
    const cached = followup_cache.get(id)
    if (cached?.answer === answer && cached.key === key) {
      suggested.value = cached.items
      return
    }
    if (answer !== anchor) return
    try {
      const items = await api.listFollowups(id, answer, controller.signal)
      if (controller.signal.aborted) return
      if (items.length) followup_cache.set(id, { answer, key, items })
      suggested.value = items
    } catch {
      // 当前轮的推荐不可用时，留空以免混入其他会话或开场问题。
    }
    return
  }
  const results = await Promise.allSettled(key.split(',').map(async value => {
    const id = Number(value)
    const library = librariesById.value.get(id)
    return { library, docs: await api.listDocuments(id, controller.signal) }
  }))
  if (controller.signal.aborted) return
  suggested.value = suggest_questions(results.flatMap(result => result.status === 'fulfilled' ? [result.value] : []))
}, { immediate: true })

async function ask_with_followups(question) {
  const id = sessionId.value
  const answer = await ask(question)
  if (answer != null && id === sessionId.value) followup_anchor.value = answer
}
const activeLibraries = computed(() => libraries.value.filter(item => !item.archived))
const libraryIssue = computed(() => knowledgeState.value === 'unavailable' && !loading.libraries ? errors.libraries || '无法读取此会话的知识库。' : '')
const chatIssue = computed(() => (!conversation.value && errors.sessions) || chatError.value || libraryIssue.value)
const chatRetryLabel = computed(() => {
  if (!conversation.value && errors.sessions) return '重试加载会话列表'
  if (libraryIssue.value && !chatError.value) return '重试加载知识库'
  return '刷新会话'
})
const readOnly = computed(() => Boolean(conversation.value?.archived) || knowledgeState.value !== 'active')
const controlsBusy = computed(() => Boolean(stream.value) || operationBusy.value)
const chat_busy = computed(() => Boolean(stream.value) || Boolean(currentOperation.value?.busy))
const activeTrace = computed(() => {
  const messages = conversation.value?.messages ?? []
  const trace = selectedTrace.value
  if (trace) {
    const message = messages.find(item => item.id === trace.message?.id)
    return message ? { ...trace, message } : trace
  }
  if (stream.value?.conversation_id === sessionId.value) return null
  const index = messages.findLastIndex(item => item.role === 'assistant' && item.run)
  if (index === -1) return null
  const question = messages.slice(0, index).findLast(item => item.role === 'user')
  return { message: messages[index], question: question?.content }
})
const activeCitation = computed(() => {
  const citation = selectedCitation.value
  const message = conversation.value?.messages?.find(item => item.id === citationMessageId.value)
  return message?.citations?.find(item => item.number === citation?.number) ?? citation
})

function sessionContext(item) {
  const ids = knowledge_ids(item)
  if (!ids.length) return '普通会话'
  return ids.map(id => {
    const library = librariesById.value.get(id)
    const label = library?.name || '知识库 ' + id
    return library?.archived ? label + '（已归档）' : label
  }).join('、')
}

function closePanel() {
  panel.value = ''
  compare_id.value = null
}

function showView(next) {
  if (next === view.value) return
  closePanel()
  navOpen.value = false
  view.value = next
  selectedTrace.value = null
}

function showPanel(next) {
  if (next === 'memory') selectedTrace.value = null
  panel.value = next
  if (next === 'reports') void loadReports()
}

function togglePanel(next) {
  if (panel.value === next) closePanel()
  else showPanel(next)
}

function compare(id) {
  showPanel('memory')
  compare_id.value = id
}

function closeOverlay() {
  navOpen.value = false
  closePanel()
}

watch(sessionId, () => {
  featured_report.value = null
  selectedTrace.value = null
  selectedCitation.value = null
  citationMessageId.value = null
  if (panel.value) closePanel()
})

watch([() => selectedSession.value?.id, () => selectedSession.value?.archived], ([id, archived]) => {
  if (id != null) archiveView.value = Boolean(archived)
})

function openTrace(trace, back = 'memory') {
  selectedTrace.value = trace
  traceBack.value = back
  panel.value = 'trace'
}

function openReportTrace(id) {
  const messages = conversation.value?.messages ?? []
  const index = messages.findIndex(item => item.id === id && item.run)
  if (index === -1) return
  const question = messages.slice(0, index).findLast(item => item.role === 'user')
  openTrace({ message: messages[index], question: question?.content }, 'reports')
}

function open_compress() {
  if (!conversation.value || readOnly.value || controlsBusy.value || loading.conversation) return
  compress_method.value = conversation.value.compression_method === 'full' ? 'rolling' : conversation.value.compression_method
  compress_dialog.value.showModal()
}

async function run_compress(method) {
  if (!conversation.value || readOnly.value || controlsBusy.value || loading.conversation) return
  const job = {
    id: sessionId.value,
    title: conversation.value.title || '新会话',
    method: method ?? conversation.value.compression_method,
  }
  compress_dialog.value?.close()
  closePanel()
  compression_job.value = { ...job, status: 'running' }
  const result = await changeMemory('compress', method)
  compression_job.value = result?.report
    ? { ...job, status: 'finished', report: result.report }
    : { ...job, status: 'error', error: result?.error || '暂时无法生成压缩报告，请稍后重试。' }
}

async function view_compression_report() {
  const job = compression_job.value
  if (!job?.report) return
  showView('chat')
  navOpen.value = false
  if (sessionId.value !== job.id || !conversation.value) await selectSession(job.id)
  if (sessionId.value !== job.id || !conversation.value) return
  featured_report.value = job.report.id
  reports.items = [job.report, ...reports.items.filter(item => item.id !== job.report.id)]
  showPanel('reports')
  if (compression_job.value === job) compression_job.value = null
  await nextTick()
  document.getElementById('current-compression-report')?.focus()
}

function openRetrieval(trace) {
  selectedTrace.value = trace
  traceBack.value = 'memory'
  panel.value = 'retrieval'
}

function openCitation(citation, messageId = activeTrace.value?.message?.id) {
  citationBack.value = ['trace', 'retrieval', 'memory'].includes(panel.value) ? panel.value : ''
  selectedCitation.value = citation
  citationMessageId.value = messageId ?? null
  panel.value = 'citation'
}

function openSession(id) {
  showView('chat')
  navOpen.value = false
  if (id !== sessionId.value || !conversation.value) selectSession(id)
}

async function jump(id) {
  const session = sessionId.value
  if (!conversation.value?.messages?.some(message => message.id === id)) return
  closePanel()
  await nextTick()
  if (session === sessionId.value) chatview.value?.jump(id)
}

function refreshChat() {
  if (errors.sessions || sessionId.value == null) return loadSessions(true)
  if (libraryIssue.value && !chatError.value) return loadLibraries()
  return loadConversation()
}

async function openAction(kind, item = null) {
  action.value = { kind, item }
  name.value = item?.title || ''
  method.value = 'rolling'
  chosenLibraries.value = []
  actionError.value = ''
  dialog.value.showModal()
  await nextTick()
  nameField.value?.focus()
  nameField.value?.select()
}

const actionEdit = computed(() => action.value?.kind === 'sessionEdit')
const actionReadonly = computed(() => libraryState(action.value?.item) !== 'active')

async function runAction(operation = 'save') {
  if (actionBusy.value || !action.value || actionReadonly.value) return
  const { kind, item } = action.value
  const value = name.value.trim()
  actionError.value = ''
  if (operation === 'save' && kind === 'sessionEdit' && !value) {
    actionError.value = '请输入名称'
    return
  }
  actionBusy.value = true
  try {
    if (kind === 'sessionCreate') {
      const created = await createSession(value || null, method.value, chosenLibraries.value)
      if (!created) return
      query.value = ''
      showView('chat')
      navOpen.value = false
    } else {
      await updateSession(item.id, operation === 'archive' ? { archived: !item.archived } : { title: value })
      if (operation === 'archive') archiveView.value = !item.archived
    }
    dialog.value.close()
  } catch (error) {
    actionError.value = error.message
  } finally {
    actionBusy.value = false
  }
}
</script>

<template>
  <div class="shell" :class="{ 'chat-layout': view === 'chat', 'nav-open': navOpen, resizing }" :style="{ '--chat-nav-width': sidebar_width + 'px' }" @keydown.esc="!dialog?.open && !compress_dialog?.open && closeOverlay()">
    <header class="masthead">
      <div class="brand">
        <button class="button icon navigation-toggle" type="button" aria-label="会话列表" :aria-expanded="navOpen" @click="navOpen = !navOpen; if (navOpen) closePanel()">☰</button>
        <span class="brand-mark" aria-hidden="true"><i></i></span>
        <span>上下文工作台</span>
      </div>
      <span class="mast-status"><i :class="{ offline: errors.sessions, waiting: loading.sessions && !sessions.length }"></i>{{ errors.sessions ? '会话连接异常' : loading.sessions && !sessions.length ? '连接中' : '本地工作台' }}</span>
    </header>

    <aside id="workbench-navigation" class="navigation" aria-label="会话和知识库">
      <div class="navigation-head">
        <button class="button primary new-session" type="button" :disabled="loading.sessions || loading.sessionCreate" @click="openAction('sessionCreate')"><i class="navigation-icon" aria-hidden="true"></i>新建会话</button>
        <div class="navigation-search" role="search" aria-label="搜索侧栏">
          <i class="navigation-icon" aria-hidden="true"></i>
          <input v-model="query" type="search" aria-label="搜索会话或知识库" placeholder="搜索会话或知识库" autocomplete="off" @keydown.esc="query && $event.stopPropagation(); query = ''">
          <button v-if="query" type="button" aria-label="清空搜索" @click="query = ''">×</button>
        </div>
        <button v-if="view === 'chat'" class="button experiment-entry" type="button" @click="showView('experiment')">
          <i class="navigation-icon" aria-hidden="true"></i>压缩实验
        </button>
      </div>

      <section class="session-tools" aria-labelledby="session-label">
        <div class="section-line">
          <h2 id="session-label">会话 <span class="section-count">{{ visibleSessions.length }}</span></h2>
          <div class="session-filter" role="group" aria-label="会话范围">
            <button type="button" :aria-pressed="!archiveView" :disabled="loading.sessions" @click="archiveView = false">最近</button>
            <button type="button" :aria-pressed="archiveView" :disabled="loading.sessions" @click="archiveView = true">归档</button>
          </div>
        </div>
        <p v-if="loading.sessions && !sessions.length" class="side-status" role="status">正在加载会话…</p>
        <div v-else-if="errors.sessions" class="side-status" role="alert">
          {{ errors.sessions }} <button class="button quiet compact" type="button" @click="loadSessions(true)">重试</button>
        </div>
        <p v-else-if="!visibleSessions.length" class="side-status">{{ search ? '未找到相关会话' : archiveView ? '暂无归档会话' : '暂无会话' }}</p>
        <ul v-else class="session-list">
          <li v-for="item in visibleSessions" :key="item.id" :class="{ selected: item.id === sessionId }">
            <button class="session-select" type="button" :aria-current="item.id === sessionId ? 'true' : undefined" :title="item.title || '新会话'" @click="openSession(item.id)">
              <i aria-hidden="true"></i>
              <span class="session-title">{{ item.title || '新会话' }}</span>
            </button>
            <button class="button icon quiet session-more" type="button" :aria-label="'管理会话：' + (item.title || '新会话')" title="管理会话" @click="openAction('sessionEdit', item)">···</button>
          </li>
        </ul>
      </section>

      <section class="knowledge-tools" aria-labelledby="knowledge-label">
        <div class="section-line">
          <h2 id="knowledge-label">知识库 <span class="section-count">{{ visibleLibraries.length }}</span></h2>
          <a class="knowledge-manage" href="/knowledge-bases" target="_blank" rel="noopener" aria-label="管理知识库，在新标签页打开">管理 <span aria-hidden="true">↗</span></a>
        </div>
        <p v-if="loading.libraries && !libraries.length" class="side-status" role="status">正在加载知识库…</p>
        <div v-else-if="errors.libraries" class="side-status" role="alert">
          {{ errors.libraries }} <button class="button quiet compact" type="button" @click="loadLibraries">重试</button>
        </div>
        <p v-else-if="!libraries.length" class="side-status">暂无知识库</p>
        <p v-else-if="!visibleLibraries.length" class="side-status">未找到相关知识库</p>
        <ul v-else class="knowledge-list">
          <li v-for="item in visibleLibraries" :key="item.id">
            <a :href="'/knowledge-bases/' + item.id" target="_blank" rel="noopener" :title="item.name + '（新标签页打开）'" :class="{ linked: currentLibraries.includes(item.id), archived: item.archived }">
              <i class="knowledge-icon" aria-hidden="true"></i>
              <span class="knowledge-label">
                <span class="knowledge-name">{{ item.name }}</span>
                <span v-if="item.archived" class="knowledge-state">已归档</span>
                <span v-else-if="currentLibraries.includes(item.id)" class="knowledge-state">当前会话使用</span>
              </span>
              <span class="external-icon" aria-hidden="true">↗</span>
            </a>
          </li>
        </ul>
      </section>
    </aside>

    <div
      v-if="view === 'chat'"
      class="sidebar-resizer"
      role="separator"
      tabindex="0"
      aria-label="调整会话侧栏宽度"
      aria-controls="workbench-navigation"
      aria-orientation="vertical"
      :aria-valuemin="sidebar_min"
      :aria-valuemax="sidebar_max"
      :aria-valuenow="sidebar_width"
      @pointerdown="start_resize"
      @pointermove="move_resize"
      @pointerup="finish_resize"
      @lostpointercapture="finish_resize"
      @keydown="resize_with_key"
    ></div>

    <nav v-if="view === 'experiment'" class="toolbar" aria-label="工作台">
      <button type="button" :aria-pressed="view === 'chat'" @click="showView('chat')">会话</button>
      <button type="button" :aria-pressed="view === 'experiment'" @click="showView('experiment')">压缩实验</button>
    </nav>

    <main class="workspace">
      <chat
        v-show="view === 'chat'"
        ref="chatview"
        :conversation="conversation"
        :knowledge-label="conversation ? sessionContext(conversation) : ''"
        :knowledge-state="knowledgeState"
        :suggested="suggested"
        :params="params"
        :stream="stream"
        :loading="(loading.sessions && !conversation) || loading.conversation"
        :error="chatIssue"
        :retry-label="chatRetryLabel"
        :busy="chat_busy"
        :compression-busy="operationBusy"
        :panel="panel"
        :compressing="currentOperation?.busy && currentOperation.kind === 'compress'"
        @ask="ask_with_followups"
        @compress="open_compress"
        @panel="togglePanel"
        @trace="openTrace"
        @retrieval="openRetrieval"
        @citation="openCitation"
        @compare="compare"
        @create="openAction('sessionCreate')"
        @refresh="refreshChat"
      />
      <experiment v-show="view === 'experiment'" :conversation="conversation" />
    </main>

    <inspector
      v-if="panel"
      :key="panel === 'reports' ? (featured_report ?? panel) : panel"
      :panel="panel"
      :compare-id="compare_id"
      :params="params"
      :conversation="conversation"
      :trace="activeTrace"
      :stream="stream?.conversation_id === sessionId ? stream : null"
      :citation="activeCitation"
      :citation-back="citationBack"
      :trace-back="traceBack"
      :reports="reports"
      :featured-report="featured_report"
      :operation="currentOperation"
      :controls-busy="controlsBusy"
      :readonly="readOnly"
      :documents="[]"
      @close="closePanel"
      @panel="showPanel"
      @apply-params="saveParams"
      @change-method="changeMemory('method', $event)"
      @compress="run_compress()"
      @load-reports="loadReports()"
      @report-trace="openReportTrace"
      @citation="openCitation"
      @jump="jump"
      @compared="compare_id = null"
    />

    <button v-if="panel || navOpen" class="overlay" type="button" aria-label="关闭侧栏" @click="closeOverlay"></button>

    <dialog ref="compress_dialog" class="action-dialog" aria-labelledby="compress-title">
      <form @submit.prevent="run_compress(compress_method)">
        <h2 id="compress-title">压缩当前会话</h2>
        <label class="form-field">
          压缩方式
          <select v-model="compress_method" :disabled="controlsBusy" autofocus>
            <option v-for="item in compress_methods" :key="item" :value="item">{{ method_name(item) }}</option>
          </select>
        </label>
        <p v-if="compress_method === 'full'" class="panel-muted">完整历史保留全部原话，本次仅生成用量报告。</p>
        <p v-else-if="compress_method !== conversation?.compression_method" class="panel-muted">将从原话重新生成记忆，成功后应用所选方式。原话和历史报告会保留。</p>
        <div class="dialog-actions">
          <button class="button" type="button" :disabled="controlsBusy" @click="compress_dialog.close()">取消</button>
          <button class="button primary" type="submit" :disabled="controlsBusy || readOnly">{{ compress_method === 'full' ? '生成报告' : '开始压缩' }}</button>
        </div>
      </form>
    </dialog>

    <dialog ref="dialog" class="action-dialog" aria-labelledby="action-title" @cancel="actionBusy && $event.preventDefault()">
      <form v-if="action" @submit.prevent="runAction()">
        <div class="dialog-heading">
          <h2 id="action-title">{{ actionEdit ? '会话管理' : '新建会话' }}</h2>
          <button class="button icon quiet" type="button" aria-label="关闭" :disabled="actionBusy" @click="dialog.close()">×</button>
        </div>
        <label class="form-field">
          会话名称
          <input ref="nameField" v-model="name" maxlength="120" :required="actionEdit" autocomplete="off" :placeholder="actionEdit ? '' : '留空时使用首个问题作为标题'" :disabled="actionBusy || actionReadonly">
        </label>
        <template v-if="!actionEdit">
          <label class="form-field">
            压缩方式
            <select v-model="method" :disabled="actionBusy">
              <option value="rolling">滚动摘要</option>
              <option value="mem0">Mem0</option>
              <option value="llmlingua">LLMLingua-2</option>
              <option value="full">完整历史</option>
              <option value="recent">仅近期</option>
            </select>
          </label>
          <fieldset class="session-bases" :disabled="actionBusy">
            <legend>知识库</legend>
            <template v-if="activeLibraries.length">
              <p class="panel-muted">至少选择一个，可同时查询多个知识库。</p>
              <div class="session-bases-options">
                <label v-for="item in activeLibraries" :key="item.id">
                  <input v-model="chosenLibraries" type="checkbox" :value="item.id">
                  <span>{{ item.name }}</span>
                </label>
              </div>
            </template>
            <p v-else-if="loading.libraries" class="panel-muted" role="status">正在加载知识库…</p>
            <p v-else class="panel-muted">
              {{ errors.libraries ? '暂时无法加载知识库。' : '暂无可选知识库，请先创建或恢复一个。' }}
              <button v-if="errors.libraries" class="button quiet compact" type="button" @click="loadLibraries">重试</button>
              <a v-else href="/knowledge-bases" target="_blank" rel="noopener">管理知识库 <span aria-hidden="true">↗</span></a>
            </p>
          </fieldset>
        </template>
        <template v-else>
          <p class="panel-muted">{{ sessionContext(action.item) }} · {{ method_name(action.item.compression_method) }}</p>
          <p v-if="actionReadonly" class="panel-muted">此会话当前只读。</p>
        </template>
        <p v-if="actionError" class="error-text" role="alert">{{ actionError }}</p>
        <div class="dialog-actions">
          <button v-if="actionEdit" class="button" type="button" :disabled="actionBusy || actionReadonly" @click="runAction('archive')">{{ action.item.archived ? '恢复' : '归档' }}会话</button>
          <button v-else class="button" type="button" :disabled="actionBusy" @click="dialog.close()">取消</button>
          <button class="button primary" type="submit" :disabled="actionBusy || actionReadonly || (!actionEdit && !chosenLibraries.length)">{{ actionBusy ? '正在处理…' : actionEdit ? '保存名称' : '创建' }}</button>
        </div>
      </form>
    </dialog>
    <div class="toast" role="status" v-if="notice">{{ notice }}</div>
    <section v-if="compression_job" class="compression-job" aria-label="后台压缩">
      <div class="compression-job-status" role="status">
        <strong>{{ compression_job.status === 'running' ? '正在压缩会话' : compression_job.status === 'error' ? '压缩未完成' : '压缩报告已生成' }}</strong>
        <p class="compression-job-session" :title="compression_job.title">{{ compression_job.title }} · {{ method_name(compression_job.method) }}</p>
        <p v-if="compression_job.error" class="error-text">{{ compression_job.error }}</p>
      </div>
      <progress v-if="compression_job.status === 'running'" aria-label="会话压缩进行中"></progress>
      <div v-else class="compression-job-actions">
        <button v-if="compression_job.report" type="button" class="button compact" @click="view_compression_report">查看报告</button>
        <button type="button" class="button quiet compact" @click="compression_job = null">关闭通知</button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.navigation {
  --nav-surface: #f7f9f8;
  gap: 18px;
  padding: 18px 14px 14px;
  background: var(--nav-surface);
  overflow: hidden;
}
.compression-job {
  position: fixed;
  z-index: 5;
  inset: auto 16px 16px auto;
  width: min(300px, calc(100vw - 32px));
  display: grid;
  gap: 9px;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface);
  box-shadow: 0 6px 25px #14282026;
}
.compression-job-status { display: grid; gap: 4px; min-width: 0; }
.compression-job-status p { margin: 0; font-size: 12px; }
.compression-job-session { overflow: hidden; color: var(--muted); text-overflow: ellipsis; white-space: nowrap; }
.compression-job progress { width: 100%; height: 6px; accent-color: var(--accent); }
.compression-job-actions { display: flex; justify-content: flex-end; gap: 6px; }
@media (max-width: 700px) {
  .compression-job { bottom: 112px; }
}
.navigation-head { display: grid; gap: 12px; flex-shrink: 0; }
.navigation-head > :is(.new-session, .navigation-search, .experiment-entry) {
  justify-content: flex-start;
  gap: 9px;
  padding-inline-start: 12px;
}
.navigation-icon { position: relative; flex: 0 0 14px; height: 14px; }
.experiment-entry, .navigation-search {
  min-height: 40px;
  border: 1px solid #dfe6e2;
  border-radius: 8px;
  background: var(--surface);
  color: var(--muted);
}
.experiment-entry { font-size: 12px; }
.experiment-entry > .navigation-icon {
  background:
    linear-gradient(currentColor, currentColor) left 2px / 14px 1px no-repeat,
    linear-gradient(currentColor, currentColor) left center / 10px 1px no-repeat,
    linear-gradient(currentColor, currentColor) left 11px / 7px 1px no-repeat;
}
.navigation .new-session {
  min-height: 44px;
  padding-block: 9px;
  border-radius: 9px;
  font-size: 13px;
  font-weight: 600;
  box-shadow: 0 2px 3px #133d2910;
  transition: background-color 140ms ease, box-shadow 140ms ease;
}
.new-session > .navigation-icon {
  background:
    linear-gradient(currentColor, currentColor) center / 14px 2px no-repeat,
    linear-gradient(currentColor, currentColor) center / 2px 14px no-repeat;
}
.navigation-search {
  display: flex;
  align-items: center;
  transition: border-color 140ms ease, box-shadow 140ms ease;
}
.navigation-search:focus-within { border-color: var(--accent); box-shadow: 0 0 0 2px #13665312; }
.navigation-search > .navigation-icon { opacity: .65; }
.navigation-search > .navigation-icon::before { content: ''; position: absolute; inset: 0 auto auto 0; width: 11px; height: 11px; border: 1.5px solid currentColor; border-radius: 50%; }
.navigation-search > .navigation-icon::after { content: ''; position: absolute; left: 8px; top: 8px; width: 6px; height: 1.5px; background: currentColor; transform: rotate(45deg); transform-origin: left center; }
.navigation-search input { appearance: none; width: 0; flex: 1; min-width: 0; padding: 9px 0; border: 0; outline: 0; background: transparent; font-size: 12px; }
.navigation-search input::placeholder { color: #7b8a82; }
.navigation-search input::-webkit-search-cancel-button { display: none; }
.navigation-search button { flex: 0 0 40px; align-self: stretch; padding: 0; border: 0; border-radius: 6px; background: transparent; color: var(--muted); font-size: 19px; }
.navigation-search button:hover { color: var(--text); background: var(--surface-alt); }
.navigation .section-line { min-height: 38px; flex-shrink: 0; padding: 0 7px 5px; gap: 10px; }
.section-line h2 { display: flex; align-items: center; gap: 7px; font-size: 12px; line-height: 1.5; font-weight: 600; color: #5c7065; }
.section-count { color: #89958e; font-size: 11px; font-weight: 400; font-variant-numeric: tabular-nums; }
.session-filter { display: flex; gap: 1px; }
.session-filter button { position: relative; min-width: 40px; min-height: 40px; padding: 5px 8px; border: 0; border-radius: 6px; background: transparent; color: #7d8d83; font-size: 11px; }
.session-filter button[aria-pressed='true'] { color: var(--accent); font-weight: 600; background: #e8eeea; }
.session-filter button:hover:not(:disabled) { color: var(--text); background: #e8eeea; }
.session-tools { display: flex; flex-direction: column; flex: 1 1 0; min-height: 96px; }
.session-list { display: grid; flex: 1; align-content: start; min-height: 0; gap: 5px; overflow: auto; list-style: none; margin: 0; padding: 2px; }
.session-list li { --row-surface: var(--nav-surface); position: relative; display: grid; grid-template-columns: minmax(0, 1fr) 40px; gap: 0; border: 1px solid transparent; border-radius: 9px; background: var(--row-surface); transition: background-color 140ms ease, border-color 140ms ease; }
.session-list li:hover, .session-list li:focus-within { --row-surface: #edf1ee; }
.session-list li.selected { --row-surface: #e3efe8; border-color: #d5e5dc; box-shadow: none; }
.session-list li.selected::before { content: ''; position: absolute; inset: 12px auto 12px -1px; width: 3px; border-radius: 0 3px 3px 0; background: var(--accent); }
.session-select { display: flex; align-items: center; gap: 10px; min-width: 0; min-height: 44px; padding: 8px 2px 8px 12px; border: 0; border-radius: 8px; background: transparent; text-align: left; color: #64796c; font-size: 13px; }
.session-select > i { position: relative; flex: 0 0 15px; width: 15px; height: 12px; border: 1.4px solid currentColor; border-radius: 4px; }
.session-select > i::after { content: ''; position: absolute; left: 3px; bottom: -4px; width: 5px; height: 5px; border-left: 1.4px solid currentColor; border-bottom: 1.4px solid currentColor; background: var(--row-surface); transform: skewY(-32deg); }
.session-title { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; min-width: 0; overflow: hidden; overflow-wrap: anywhere; white-space: normal; color: #344a3d; font-weight: 500; line-height: 1.45; }
.selected .session-title { color: #173d2d; font-weight: 650; }
.selected .session-select { color: var(--accent); }
.navigation .session-more { align-self: center; min-width: 40px; min-height: 40px; padding: 0; border: 0; border-radius: 7px; font-size: 20px; letter-spacing: 1px; color: #6d8175; opacity: 0; transition: opacity 140ms ease, background-color 140ms ease; }
.session-list li:hover .session-more, .session-list li:focus-within .session-more, .selected .session-more { opacity: 1; }
.navigation .session-more:hover { background: #d5e3da; color: #173d2d; }
.knowledge-tools { display: flex; flex-direction: column; flex: 0 0 auto; min-height: 96px; max-height: 36%; padding-top: 13px; border-top: 1px solid #e1e7e3; }
.knowledge-manage { display: inline-flex; align-items: center; gap: 5px; min-height: 40px; padding: 4px 6px; border-radius: 6px; color: #74857a; font-size: 11px; text-decoration: none; }
.knowledge-manage:hover { color: var(--accent); background: #e8eeea; }
.knowledge-manage > span { font-size: 14px; }
.knowledge-list { display: grid; gap: 4px; min-height: 0; margin: 0; padding: 2px; overflow: auto; list-style: none; }
.knowledge-list a { display: flex; align-items: center; gap: 11px; min-height: 46px; padding: 9px 10px; border: 1px solid transparent; border-radius: 8px; color: #687e6f; text-decoration: none; transition: background-color 140ms ease; }
.knowledge-list a:hover { background: #edf1ee; }
.knowledge-list a:focus-visible { outline-offset: -1px; }
.knowledge-icon { position: relative; flex: 0 0 25px; width: 25px; height: 27px; border: 1px solid #dce5df; border-radius: 5px; background: #fff; }
.knowledge-icon::before { content: ''; position: absolute; inset: 5px auto 5px 5px; width: 2px; border-radius: 1px; background: #a4b5aa; }
.knowledge-icon::after { content: ''; position: absolute; left: 11px; top: 8px; width: 7px; height: 1px; background: #9aac9f; box-shadow: 0 4px #9aac9f, 0 8px #9aac9f; }
.linked .knowledge-icon { border-color: #bdd7c9; background: #eaf3ee; }
.linked .knowledge-icon::before { background: var(--accent); }
.knowledge-label { display: grid; gap: 3px; min-width: 0; flex: 1; }
.knowledge-name { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; overflow-wrap: anywhere; color: #3f5648; font-size: 12px; line-height: 1.5; }
.knowledge-state { color: var(--accent); font-size: 10px; line-height: 1.4; }
.archived .knowledge-state { color: #8b948e; }
.external-icon { flex-shrink: 0; align-self: center; color: #97a69c; font-size: 14px; }
.knowledge-list a:hover .external-icon { color: var(--accent); }
.session-list, .knowledge-list { scrollbar-width: thin; scrollbar-color: #d1ddd5 transparent; overscroll-behavior: contain; scrollbar-gutter: stable; }
.navigation .side-status { padding: 12px 9px; color: #7a8b80; font-size: 12px; }
@media (hover: none) { .navigation .session-more { opacity: 1; } }
@media (max-height: 540px) { .navigation { gap: 10px; padding-top: 12px; } .navigation-head { gap: 8px; } .knowledge-tools { padding-top: 6px; } .session-select { min-height: 56px; padding-block: 8px; } }
@media (prefers-reduced-motion: reduce) { .navigation *, .navigation *::before, .navigation *::after { transition: none; } }
.session-bases {
  display: grid;
  gap: 6px;
  min-width: 0;
  margin: 0;
  padding: 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
}

.session-bases legend { padding-inline: 3px; font-size: 13px; }
.session-bases a { color: var(--accent); }
.session-bases-options { display: grid; gap: 4px; max-height: 180px; overflow: auto; padding: 2px; }
.session-bases-options label { display: flex; gap: 7px; align-items: flex-start; min-height: 30px; overflow-wrap: anywhere; cursor: pointer; }
.session-bases-options input { margin-top: 4px; accent-color: var(--accent); }
</style>
