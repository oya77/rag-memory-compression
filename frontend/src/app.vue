<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import chat from './chat.vue'
import experiment from './experiment.vue'
import inspector from './inspector.vue'
import { knowledge_ids, method_name } from './formats.js'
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
const wide = window.matchMedia('(min-width: 1030px)')
const navOpen = ref(false)
const archiveView = ref(false)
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

const visibleSessions = computed(() => sessions.value.filter(item => Boolean(item.archived) === archiveView.value))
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
  if (next === 'chat' && sessionId.value != null && wide.matches) panel.value = 'memory'
}

function showPanel(next) {
  if (next === 'memory') selectedTrace.value = null
  panel.value = next
  if (next === 'reports') void loadReports()
}

function toggleMemory() {
  if (panel.value === 'memory') closePanel()
  else showPanel('memory')
}

function compare(id) {
  showPanel('memory')
  compare_id.value = id
}

function sync_layout(event) {
  if (view.value !== 'chat' || sessionId.value == null) return
  if (event.matches && !panel.value) showPanel('memory')
  else if (!event.matches && panel.value === 'memory') closePanel()
}

onMounted(() => wide.addEventListener('change', sync_layout))
onUnmounted(() => wide.removeEventListener('change', sync_layout))

function closeOverlay() {
  navOpen.value = false
  closePanel()
}

watch(sessionId, id => {
  selectedTrace.value = null
  selectedCitation.value = null
  citationMessageId.value = null
  if (panel.value) closePanel()
  if (id != null && view.value === 'chat' && wide.matches) panel.value = 'memory'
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

async function compressNow() {
  const id = sessionId.value
  const report = await changeMemory('compress')
  if (!report || id !== sessionId.value) return
  if (panel.value === 'memory') showPanel('reports')
  else if (panel.value === 'reports') void loadReports()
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
  if (!wide.matches) closePanel()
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
  <div class="shell" :class="{ 'has-panel': panel, 'nav-open': navOpen }" @keydown.esc="!dialog?.open && closeOverlay()">
    <header class="masthead">
      <div class="brand">
        <button class="button icon navigation-toggle" type="button" aria-label="会话列表" :aria-expanded="navOpen" @click="navOpen = !navOpen; if (navOpen) closePanel()">☰</button>
        <span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i></span>
        <span>上下文工作台</span>
      </div>
      <span class="mast-status"><i :class="{ offline: errors.sessions, waiting: loading.sessions && !sessions.length }"></i>{{ errors.sessions ? '会话连接异常' : loading.sessions && !sessions.length ? '连接中' : '本地工作台' }}</span>
    </header>

    <aside class="navigation" aria-label="会话和知识库">
      <button class="button primary new-session" type="button" :disabled="loading.sessions || loading.sessionCreate" @click="openAction('sessionCreate')">＋ 新建会话</button>

      <section class="session-tools" aria-labelledby="session-label">
        <div class="section-line">
          <span id="session-label">会话列表</span>
          <button class="button compact quiet" type="button" :aria-pressed="archiveView" :disabled="loading.sessions" @click="archiveView = !archiveView">归档</button>
        </div>
        <p v-if="loading.sessions && !sessions.length" class="side-status" role="status">正在加载会话…</p>
        <div v-else-if="errors.sessions" class="side-status" role="alert">
          {{ errors.sessions }} <button class="button quiet compact" type="button" @click="loadSessions(true)">重试</button>
        </div>
        <p v-else-if="!visibleSessions.length" class="side-status">{{ archiveView ? '暂无归档会话' : '暂无会话' }}</p>
        <ul v-else class="session-list">
          <li v-for="item in visibleSessions" :key="item.id" :class="{ selected: item.id === sessionId }">
            <button class="session-select" type="button" :aria-current="item.id === sessionId ? 'true' : undefined" :aria-label="item.title || '新会话'" :aria-describedby="'session-context-' + item.id" :title="item.title" @click="openSession(item.id)">
              <i aria-hidden="true"></i>
              <span class="session-label">
                <span class="session-title">{{ item.title || '新会话' }}</span>
                <span :id="'session-context-' + item.id" class="session-context" :class="{ 'knowledge-context': knowledge_ids(item).length }" :title="sessionContext(item)">{{ sessionContext(item) }}</span>
              </span>
            </button>
            <button class="button icon quiet session-more" type="button" :aria-label="'管理会话：' + (item.title || '新会话')" @click="openAction('sessionEdit', item)">···</button>
          </li>
        </ul>
      </section>

      <section class="knowledge-tools" aria-labelledby="knowledge-label">
        <div class="section-line">
          <span id="knowledge-label">知识库</span>
          <a class="button compact quiet" href="/knowledge-bases" target="_blank" rel="noopener">管理知识库 <span aria-hidden="true">↗</span></a>
        </div>
        <p v-if="loading.libraries && !libraries.length" class="side-status" role="status">正在加载知识库…</p>
        <div v-else-if="errors.libraries" class="side-status" role="alert">
          {{ errors.libraries }} <button class="button quiet compact" type="button" @click="loadLibraries">重试</button>
        </div>
        <p v-else-if="!libraries.length" class="side-status">暂无知识库</p>
        <ul v-else class="knowledge-list">
          <li v-for="item in libraries" :key="item.id">
            <a :href="'/knowledge-bases/' + item.id" target="_blank" rel="noopener" :title="item.name">
              <span class="knowledge-name">{{ item.name }}</span>
              <span v-if="item.archived" class="knowledge-state">已归档</span>
              <span aria-hidden="true">↗</span>
            </a>
          </li>
        </ul>
      </section>
    </aside>

    <nav class="toolbar" aria-label="工作台" :class="{ 'chat-toolbar': view === 'chat' }">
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
        :params="params"
        :stream="stream"
        :loading="(loading.sessions && !conversation) || loading.conversation"
        :error="chatIssue"
        :retry-label="chatRetryLabel"
        :busy="controlsBusy"
        :memory-open="panel === 'memory'"
        @ask="ask"
        @memory="toggleMemory"
        @params="panel = 'settings'"
        @reports="showPanel('reports')"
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
      :key="panel"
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
      :operation="currentOperation"
      :controls-busy="controlsBusy"
      :readonly="readOnly"
      :documents="[]"
      @close="closePanel"
      @panel="showPanel"
      @apply-params="saveParams"
      @change-method="changeMemory('method', $event)"
      @compress="compressNow"
      @load-reports="loadReports()"
      @report-trace="openReportTrace"
      @citation="openCitation"
      @jump="jump"
      @compared="compare_id = null"
    />

    <button v-if="panel || navOpen" class="overlay" type="button" aria-label="关闭侧栏" @click="closeOverlay"></button>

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
  </div>
</template>

<style scoped>
.session-tools {
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  min-height: 100px;
}

.session-list {
  overflow: auto;
  align-content: start;
  padding: 2px;
}

.session-select { padding-block: 6px; }

.session-label {
  display: grid;
  justify-items: start;
  gap: 3px;
  min-width: 0;
  width: 100%;
}

.session-title { max-width: 100%; }

.session-context {
  max-width: 100%;
  padding: 1px 5px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: var(--surface);
  color: var(--muted);
  font-size: 11px;
  font-weight: 500;
}

.knowledge-context {
  border-color: #bcd8c9;
  background: var(--surface-alt);
  color: var(--accent);
}

.knowledge-tools {
  border-top: 1px solid var(--border);
  padding-top: 10px;
}

.knowledge-list {
  display: grid;
  gap: 3px;
  max-height: min(26vh, 160px);
  margin: 4px 0 0;
  padding: 2px;
  overflow: auto;
  list-style: none;
}

.knowledge-list a {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 4px 6px;
  border-radius: 5px;
  color: var(--text);
  text-decoration: none;
  font-size: 13px;
}

.knowledge-list a:hover {
  background: var(--surface-alt);
}

.knowledge-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.knowledge-state {
  color: var(--muted);
  font-size: 11px;
  white-space: nowrap;
}

.knowledge-tools .button { text-decoration: none; }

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
