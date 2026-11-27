<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { api } from './api.js'
import chat from './chat.vue'
import documents from './documents.vue'
import experiment from './experiment.vue'
import inspector from './inspector.vue'
import { documentName, documentState, method_name } from './formats.js'
import { useWorkbench } from './use-workbench.js'

const {
  libraries, sessions, documents: files, libraryId, sessionLibraryId, sessionId, conversation, stream,
  library, sessionLibrary, params, chatError, documentsBusy, documentProgress, documentFeedback, notice, loading, errors,
  loadLibraries, selectLibrary, selectSessionScope, loadSessions, selectSession, loadConversation, loadDocuments,
  createLibrary, updateLibrary, createSession, updateSession, mutateDocument, ask, saveParams,
} = useWorkbench()

const view = ref('chat')
const chatview = ref(null)
const panel = ref('')
const compare_id = ref(null)
const wide = window.matchMedia('(min-width: 1030px)')
const navOpen = ref(false)
const archiveView = ref(false)
const selectedTrace = ref(null)
const selectedCitation = ref(null)
const citationBack = ref('')
const preview = ref({ id: null, item: null, loading: false, error: '' })
const dialog = ref(null)
const action = ref(null)
const nameField = ref(null)
const name = ref('')
const method = ref('rolling')
const actionBusy = ref(false)
const actionError = ref('')
let previewRequest = 0

const visibleSessions = computed(() => sessions.value.filter(item => Boolean(item.archived) === archiveView.value))
const selectedSession = computed(() => sessions.value.find(item => item.id === sessionId.value))
const sessionDocumentsMatch = computed(() => sessionLibraryId.value != null && sessionLibraryId.value === libraryId.value)
const readyCount = computed(() => files.value.filter(item => documentState(item) === 'ready').length)
const documentsReadonly = computed(() => libraryId.value == null || Boolean(library.value?.archived))
const chatIssue = computed(() => (!conversation.value && errors.sessions) || chatError.value)
const chatRetryLabel = computed(() => !conversation.value && errors.sessions ? '重试加载会话列表' : '刷新会话')
const allowStart = computed(() => sessionLibraryId.value == null && sessionId.value == null && !loading.sessions && !errors.sessions)
const latestTrace = computed(() => {
  const messages = conversation.value?.messages ?? []
  const index = messages.findLastIndex(message => message.role === 'assistant' && message.run)
  if (index === -1) return null
  const question = messages.slice(0, index).findLast(message => message.role === 'user')
  return { message: messages[index], question: question?.content }
})

function closePanel() {
  panel.value = ''
  compare_id.value = null
  ++previewRequest
  preview.value = { id: null, item: null, loading: false, error: '' }
}

function showView(next) {
  if (next === view.value) return
  closePanel()
  navOpen.value = false
  view.value = next
  selectedTrace.value = null
  if (next === 'chat' && sessionId.value != null && wide.matches) panel.value = 'memory'
  if (next === 'documents' && !libraries.value.length && !loading.libraries) void loadLibraries()
}

function showPanel(next) {
  if (next === 'memory') selectedTrace.value = null
  panel.value = next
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

watch(libraryId, () => {
  if (panel.value === 'document') closePanel()
})

watch(sessionLibraryId, () => {
  archiveView.value = false
  navOpen.value = false
  closePanel()
})

watch(sessionId, id => {
  selectedTrace.value = null
  selectedCitation.value = null
  if (panel.value && panel.value !== 'document') closePanel()
  if (id != null && view.value === 'chat' && wide.matches) panel.value = 'memory'
})

watch([() => selectedSession.value?.id, () => selectedSession.value?.archived], ([id, archived]) => {
  if (id != null) archiveView.value = Boolean(archived)
})

watch(() => files.value.find(item => item.id === preview.value.id)?.latest_version, (item, old) => {
  if (panel.value === 'document' && item && old && (item.id !== old.id || item.stage !== old.stage || item.status !== old.status)) {
    openDocument(preview.value.id)
  }
})

async function openDocument(id) {
  const request = ++previewRequest
  preview.value = { id, item: preview.value.id === id ? preview.value.item : null, loading: true, error: '' }
  panel.value = 'document'
  try {
    const item = await api.getDocument(id)
    if (request === previewRequest) preview.value = { id, item, loading: false, error: '' }
  } catch (error) {
    if (request === previewRequest) preview.value = { id, item: null, loading: false, error: error.message }
  }
}

function openTrace(trace) {
  selectedTrace.value = trace
  panel.value = 'trace'
}

function openRetrieval(trace) {
  selectedTrace.value = trace
  panel.value = 'retrieval'
}

function openCitation(citation) {
  citationBack.value = ['trace', 'retrieval', 'memory'].includes(panel.value) ? panel.value : ''
  selectedCitation.value = citation
  panel.value = 'citation'
}

function openSession(id) {
  showView('chat')
  navOpen.value = false
  if (id !== sessionId.value || !conversation.value) selectSession(id)
}

function openSessionScope(id) {
  showView('chat')
  navOpen.value = false
  void selectSessionScope(id)
}

function openSessionDocuments() {
  showView('documents')
  if (sessionLibraryId.value != null) void selectLibrary(sessionLibraryId.value)
}

async function jump(id) {
  const session = sessionId.value
  if (!conversation.value?.messages?.some(message => message.id === id)) return
  if (window.matchMedia('(max-width: 1029px)').matches) closePanel()
  await nextTick()
  if (session === sessionId.value) chatview.value?.jump(id)
}

function refreshChat() {
  if (errors.sessions || sessionId.value == null) return loadSessions(sessionLibraryId.value, true)
  return loadConversation()
}

async function openAction(kind, item = null) {
  action.value = { kind, item }
  name.value = item?.name || item?.title || ''
  method.value = 'rolling'
  actionError.value = ''
  dialog.value.showModal()
  await nextTick()
  nameField.value?.focus()
  nameField.value?.select()
}

function confirmRemove(id) {
  const item = files.value.find(item => item.id === id)
  if (item) return openAction('documentRemove', item)
}

const actionTitle = computed(() => ({
  libraryCreate: '新建知识库',
  libraryEdit: '知识库管理',
  sessionCreate: '新建会话',
  sessionEdit: '会话管理',
  documentRemove: '移出文档',
})[action.value?.kind])

const actionLibrary = computed(() => action.value?.kind.startsWith('library'))
const actionEdit = computed(() => action.value?.kind.endsWith('Edit'))

async function runAction(operation = 'save') {
  if (actionBusy.value || !action.value) return
  const { kind, item } = action.value
  const value = name.value.trim()
  actionError.value = ''
  if (operation === 'save' && kind !== 'documentRemove' && !value && kind !== 'sessionCreate') {
    actionError.value = '请输入名称'
    return
  }
  actionBusy.value = true
  try {
    if (kind === 'libraryCreate') {
      await createLibrary(value)
    } else if (kind === 'libraryEdit') {
      await updateLibrary(item.id, operation === 'archive' ? { archived: !item.archived } : { name: value })
    } else if (kind === 'sessionCreate') {
      const created = await createSession(value || null, method.value)
      if (!created) return
      showView('chat')
      navOpen.value = false
    } else if (kind === 'sessionEdit') {
      await updateSession(item.id, operation === 'archive' ? { archived: !item.archived } : { title: value })
      if (operation === 'archive') archiveView.value = !item.archived
    } else if (kind === 'documentRemove') {
      const ok = await mutateDocument(api.removeDocument, [item.id], '正在移出文档…', () => '文档已移出')
      if (!ok) {
        actionError.value = documentFeedback.value || errors.documents || '暂时无法移出该文档'
        return
      }
      if (preview.value.id === item.id) closePanel()
    }
    dialog.value.close()
  } catch (error) {
    actionError.value = error.message
  } finally {
    actionBusy.value = false
  }
}

async function upload(files) {
  let rejected = []
  await mutateDocument(api.uploadDocuments, [libraryId.value, files], '正在上传文档…', result => {
    rejected = result.rejected ?? []
    return rejected.length ? '已接收 ' + (result.items?.length ?? 0) + ' 份文档，另有 ' + rejected.length + ' 份未接收' : '文档已接收，正在建立索引'
  })
  if (rejected.length) documentFeedback.value = rejected.map(item => item.filename + '：' + item.message).join('\n')
}

async function replace({ id, file }) {
  const ok = await mutateDocument(api.replaceDocument, [id, file], '正在提交新版…', () => '新版已接收，索引就绪后自动切换')
  if (ok && preview.value.id === id) openDocument(id)
}

async function retry(id) {
  const ok = await mutateDocument(api.retryDocument, [id], '正在安排重试…', () => '已重新提交索引任务')
  if (ok && preview.value.id === id) openDocument(id)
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

    <aside class="navigation" aria-label="会话列表">
      <button class="button primary new-session" type="button" :disabled="loading.sessions || loading.sessionCreate || sessionLibrary?.archived" @click="openAction('sessionCreate')">＋ {{ sessionLibrary ? '新建资料会话' : '新建会话' }}</button>
      <button v-if="sessionLibraryId != null" class="button quiet return-session" type="button" @click="openSessionScope(null)">← 返回普通会话</button>

      <div class="session-tools">
        <div class="section-line">
          <span class="session-scope" :title="sessionLibrary?.name">{{ sessionLibraryId != null ? `资料会话 · ${sessionLibrary?.name ?? ''}` : '普通会话' }}</span>
          <button class="button compact quiet" type="button" :aria-pressed="archiveView" :disabled="loading.sessions" @click="archiveView = !archiveView">归档</button>
        </div>
        <p v-if="loading.sessions && !sessions.length" class="side-status">正在加载会话…</p>
        <div v-else-if="errors.sessions" class="side-status" role="alert">
          {{ errors.sessions }} <button class="button quiet compact" type="button" @click="loadSessions(sessionLibraryId, true)">重试</button>
        </div>
        <p v-else-if="!visibleSessions.length" class="side-status">{{ archiveView ? '暂无归档会话' : '暂无会话' }}</p>
        <ul v-else class="session-list">
          <li v-for="item in visibleSessions" :key="item.id" :class="{ selected: item.id === sessionId }">
            <button class="session-select" type="button" :aria-current="item.id === sessionId ? 'true' : undefined" :title="item.title" @click="openSession(item.id)"><i aria-hidden="true"></i><span>{{ item.title || '新会话' }}</span></button>
            <button class="button icon quiet session-more" type="button" :aria-label="'管理会话：' + (item.title || '新会话')" @click="openAction('sessionEdit', item)">···</button>
          </li>
        </ul>
      </div>
      <div v-if="sessionLibrary && (sessionLibrary.archived || sessionDocumentsMatch)" class="navigation-footer"><i v-if="!sessionLibrary.archived && readyCount" aria-hidden="true"></i>{{ sessionLibrary.archived ? '知识库已归档' : readyCount + ' 份文档可问答' }}</div>
    </aside>

    <nav class="toolbar" aria-label="工作台" :class="{ 'chat-toolbar': view === 'chat' }">
      <button type="button" :aria-pressed="view === 'chat'" @click="showView('chat')">会话</button>
      <button type="button" :aria-pressed="view === 'experiment'" @click="showView('experiment')">压缩实验</button>
      <button type="button" :aria-pressed="view === 'documents'" @click="showView('documents')">资料问答</button>
    </nav>

    <main class="workspace">
      <chat
        v-show="view === 'chat'"
        ref="chatview"
        :conversation="conversation"
        :knowledge-base="sessionLibrary"
        :allow-start="allowStart"
        :ready-count="readyCount"
        :documents-loading="!sessionDocumentsMatch || loading.documents"
        :documents-error="sessionDocumentsMatch ? errors.documents : ''"
        :params="params"
        :stream="stream"
        :loading="(loading.sessions && !conversation) || loading.conversation"
        :error="chatIssue"
        :retry-label="chatRetryLabel"
        :busy="Boolean(stream) || loading.firstMessage"
        :memory-open="panel === 'memory'"
        @ask="ask"
        @memory="toggleMemory"
        @params="panel = 'settings'"
        @trace="openTrace"
        @retrieval="openRetrieval"
        @citation="openCitation"
        @compare="compare"
        @documents="openSessionDocuments"
        @create="openAction('sessionCreate')"
        @refresh="refreshChat"
      />
      <documents
        v-if="view === 'documents'"
        :key="libraryId"
        :knowledge-base="library"
        :documents="files"
        :loading="loading.documents || loading.libraries"
        :error="documentFeedback || errors.documents || errors.libraries"
        :readonly="documentsReadonly"
        :busy="documentsBusy"
        :progress="documentsBusy ? documentProgress : ''"
        :selected-id="preview.id"
        @upload="upload"
        @preview="openDocument"
        @replace="replace"
        @remove="confirmRemove"
        @retry="retry"
        @refresh="documentFeedback = ''; library ? loadDocuments() : loadLibraries()"
      >
        <template #libraries>
          <div class="library-tools">
            <label class="form-field">
              知识库
              <select :value="libraryId ?? ''" :disabled="loading.libraries || !libraries.length" @change="selectLibrary(Number($event.target.value))">
                <option value="" disabled>{{ loading.libraries ? '正在加载…' : '选择知识库' }}</option>
                <option v-for="item in libraries" :key="item.id" :value="item.id">{{ item.name }}{{ item.archived ? '（已归档）' : '' }}</option>
              </select>
            </label>
            <div class="library-actions">
              <button class="button" type="button" :disabled="loading.libraries" @click="openAction('libraryCreate')">＋ 新建知识库</button>
              <button v-if="library" class="button" type="button" @click="openAction('libraryEdit', library)">管理知识库</button>
              <button v-if="library" class="button primary" type="button" @click="openSessionScope(library.id)">打开资料会话</button>
            </div>
          </div>
        </template>
      </documents>
      <experiment v-show="view === 'experiment'" :conversation="conversation" />
    </main>

    <inspector
      v-if="panel"
      :key="panel"
      :panel="panel"
      :compare-id="compare_id"
      :params="params"
      :conversation="conversation"
      :trace="selectedTrace || (stream?.conversation_id === sessionId ? null : latestTrace)"
      :stream="stream?.conversation_id === sessionId ? stream : null"
      :citation="selectedCitation"
      :citation-back="citationBack"
      :preview="preview"
      :documents="view === 'documents' || sessionDocumentsMatch ? files : []"
      :documents-loaded="libraryId != null && (view === 'documents' || sessionDocumentsMatch) && !loading.documents && !errors.documents"
      @close="closePanel"
      @panel="showPanel"
      @apply-params="saveParams"
      @citation="openCitation"
      @jump="jump"
      @compared="compare_id = null"
      @retry-preview="openDocument(preview.id)"
    />

    <button v-if="panel || navOpen" class="overlay" type="button" aria-label="关闭侧栏" @click="closeOverlay"></button>

    <dialog ref="dialog" class="action-dialog" aria-labelledby="action-title" @cancel="actionBusy && $event.preventDefault()">
      <form v-if="action" @submit.prevent="runAction()">
        <div class="dialog-heading">
          <h2 id="action-title">{{ actionTitle }}</h2>
          <button class="button icon quiet" type="button" aria-label="关闭" :disabled="actionBusy" @click="dialog.close()">×</button>
        </div>
        <p v-if="action.kind === 'documentRemove'">移出「{{ documentName(action.item) }}」后，新问题将从当前知识库中检索其他可用文档。<template v-if="action.item.latest_version?.status === 'processing'">正在进行的索引任务将取消。</template>历史引用仍可查看。</p>
        <label v-else class="form-field">
          {{ actionLibrary ? '知识库名称' : '会话名称' }}
          <input ref="nameField" v-model="name" maxlength="120" :required="action.kind !== 'sessionCreate'" autocomplete="off" :placeholder="action.kind === 'sessionCreate' ? '留空时使用首个问题作为标题' : ''" :disabled="actionBusy">
        </label>
        <label v-if="action.kind === 'sessionCreate'" class="form-field">
          压缩方式
          <select v-model="method" :disabled="actionBusy">
            <option value="rolling">滚动摘要</option>
            <option value="mem0">Mem0</option>
          </select>
        </label>
        <p v-else-if="action.kind === 'sessionEdit'" class="panel-muted">压缩方式 · {{ method_name(action.item.compression_method) }}</p>
        <p v-if="actionError" class="error-text" role="alert">{{ actionError }}</p>
        <div class="dialog-actions">
          <button v-if="actionEdit" class="button" type="button" :disabled="actionBusy || (!actionLibrary && sessionLibrary?.archived)" @click="runAction('archive')">{{ action.item.archived ? '恢复' : '归档' }}{{ actionLibrary ? '知识库' : '会话' }}</button>
          <button v-else class="button" type="button" :disabled="actionBusy" @click="dialog.close()">取消</button>
          <button class="button" :class="action.kind === 'documentRemove' ? 'danger' : 'primary'" type="submit" :disabled="actionBusy || (action.kind === 'sessionEdit' && sessionLibrary?.archived)">{{ actionBusy ? '正在处理…' : action.kind === 'documentRemove' ? '确认移出' : actionEdit ? '保存名称' : '创建' }}</button>
        </div>
      </form>
    </dialog>
    <div class="toast" role="status" v-if="notice">{{ notice }}</div>
  </div>
</template>
