import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { api } from './api.js'
import { defaults, knowledge_ids } from './formats.js'

function remember(key, value) {
  try {
    localStorage.setItem('rag-workbench-' + key, JSON.stringify(value))
  } catch {
    // 浏览器禁用本地存储时，会话参数仍在当前页面有效。
  }
}

function recalled(key) {
  try {
    return JSON.parse(localStorage.getItem('rag-workbench-' + key))
  } catch {
    return null
  }
}

export function useWorkbench() {
  const libraries = ref([])
  const sessions = ref([])
  const sessionId = ref(null)
  const conversation = ref(null)
  const stream = ref(null)
  const paramsBySession = reactive(recalled('params') || {})
  const seenSessions = recalled('sessions') || {}
  const loading = reactive({ libraries: false, sessions: true, conversation: false, sessionCreate: false })
  const errors = reactive({ libraries: '', sessions: '', conversation: '' })
  const askErrors = reactive({})
  const reports = reactive({ items: [], loaded: false, loading: false, error: '' })
  const requests = { libraries: 0, sessions: 0, conversation: 0, sessionCreate: 0, reports: 0 }
  const operation = ref(null)
  const notice = ref('')
  let noticeTimer
  let askController

  const selectedSession = computed(() => sessions.value.find(item => item.id === sessionId.value))
  const librariesById = computed(() => new Map(libraries.value.map(item => [item.id, item])))
  const knowledgeState = computed(() => libraryState(conversation.value ?? selectedSession.value))
  const currentOperation = computed(() => operation.value?.id === sessionId.value ? operation.value : null)
  const operationBusy = computed(() => Boolean(operation.value?.busy))
  const params = computed(() => ({ ...defaults, ...paramsBySession[sessionId.value] }))
  const chatError = computed(() => errors.conversation || askErrors[sessionId.value] || '')

  function libraryState(item) {
    const ids = knowledge_ids(item)
    if (!ids.length) return 'active'
    const bases = ids.map(id => librariesById.value.get(id))
    if (bases.some(base => base && !base.archived)) return 'active'
    return bases.some(base => !base) ? 'unavailable' : 'archived'
  }

  function notify(message) {
    notice.value = message
    clearTimeout(noticeTimer)
    noticeTimer = setTimeout(() => { notice.value = '' }, 4300)
  }

  function saveParams(next) {
    if (!conversation.value || conversation.value.archived || knowledgeState.value !== 'active') return
    paramsBySession[sessionId.value] = { ...next }
    remember('params', paramsBySession)
    notify('参数已应用于本会话的后续提问')
  }

  async function loadLibraries() {
    if (loading.libraries) return
    const request = ++requests.libraries
    loading.libraries = true
    errors.libraries = ''
    try {
      const items = await api.listKnowledgeBases()
      if (request !== requests.libraries) return
      libraries.value = items
    } catch (error) {
      if (request === requests.libraries) errors.libraries = error.message
    } finally {
      if (request === requests.libraries) loading.libraries = false
    }
  }

  async function loadSessions(select = false) {
    const request = ++requests.sessions
    loading.sessions = true
    errors.sessions = ''
    try {
      const items = await api.listAllConversations()
      if (request !== requests.sessions) return
      sessions.value = items
      if (!items.length) {
        for (const id of Object.keys(paramsBySession)) delete paramsBySession[id]
        for (const key of Object.keys(seenSessions)) delete seenSessions[key]
        remember('params', {})
        remember('sessions', {})
        remember('session', null)
        sessionId.value = null
        conversation.value = null
      }
      if (select && sessionId.value == null) {
        const remembered = [recalled('session'), seenSessions.direct, seenSessions[recalled('library')]]
        const saved = remembered.map(id => items.find(item => item.id === id)).find(Boolean)
        const next = saved || items.find(item => !item.archived) || items[0]
        if (next) await selectSession(next.id)
      }
    } catch (error) {
      if (request === requests.sessions) errors.sessions = error.message
    } finally {
      if (request === requests.sessions) loading.sessions = false
    }
  }

  async function selectSession(id, item = null) {
    if (sessionId.value !== id) {
      ++requests.reports
      Object.assign(reports, { items: [], loaded: false, loading: false, error: '' })
    }
    sessionId.value = id
    conversation.value = item
    remember('session', id)
    const bases = knowledge_ids(item ?? selectedSession.value)
    for (const key of bases.length ? bases : ['direct']) seenSessions[key] = id
    remember('sessions', seenSessions)
    if (item) {
      ++requests.conversation
      loading.conversation = false
      errors.conversation = ''
    } else {
      await loadConversation(id)
    }
  }

  async function loadConversation(id = sessionId.value, quiet = false) {
    if (id == null || id !== sessionId.value) return
    const request = ++requests.conversation
    if (!quiet) {
      loading.conversation = true
      errors.conversation = ''
      delete askErrors[id]
    }
    try {
      const item = await api.getConversation(id)
      if (request !== requests.conversation || id !== sessionId.value) return
      conversation.value = keepTiming(item)
    } catch (error) {
      if (request === requests.conversation && !quiet) errors.conversation = error.message
    } finally {
      if (request === requests.conversation) loading.conversation = false
    }
  }

  function keepTiming(item) {
    if (item.id !== conversation.value?.id) return item
    const complete = new Map(conversation.value.messages?.map(message => [message.id, message.run?.complete_ms]))
    for (const message of item.messages ?? []) {
      const duration = complete.get(message.id)
      if (message.run && Number.isFinite(duration) && message.run.complete_ms == null) message.run.complete_ms = duration
    }
    return item
  }

  async function createSession(title, method, ids) {
    if (loading.sessionCreate) return null
    if (!ids.length) throw new Error('请选择至少一个知识库')
    if (ids.some(id => librariesById.value.get(id)?.archived !== false)) throw new Error('所选知识库不可用，请重新选择')
    const request = ++requests.sessionCreate
    loading.sessionCreate = true
    try {
      const item = await api.createConversation({ title, compression_method: method, knowledge_base_ids: ids })
      if (request !== requests.sessionCreate) return null
      ++requests.sessions
      loading.sessions = false
      errors.sessions = ''
      delete paramsBySession[item.id]
      remember('params', paramsBySession)
      sessions.value = [item, ...sessions.value.filter(session => session.id !== item.id)]
      await selectSession(item.id, item)
      notify('会话已创建')
      return item
    } finally {
      loading.sessionCreate = false
    }
  }

  function applySession(id, item) {
    const { messages, memory, token_usage, ...view } = item
    sessions.value = sessions.value.map(session => session.id === id ? { ...session, ...view } : session)
    if (sessionId.value !== id) return
    ++requests.conversation
    loading.conversation = false
    errors.conversation = ''
    conversation.value = { ...conversation.value, ...keepTiming(item) }
  }

  async function updateSession(id, payload) {
    if (stream.value?.conversation_id === id || (operationBusy.value && operation.value.id === id)) throw new Error('此会话正在处理，请稍后再试')
    applySession(id, await api.updateConversation(id, payload))
    notify(payload.archived == null ? '会话名称已保存' : payload.archived ? '会话已归档' : '会话已恢复')
  }

  async function loadReports(id = sessionId.value) {
    if (id == null || id !== sessionId.value) return
    const request = ++requests.reports
    reports.loading = true
    reports.error = ''
    try {
      const items = await api.listCompressionReports(id)
      if (request !== requests.reports) return
      reports.items = items
      reports.loaded = true
    } catch (error) {
      if (request === requests.reports) reports.error = error.message
    } finally {
      if (request === requests.reports) reports.loading = false
    }
  }

  async function changeMemory(kind, method) {
    const id = sessionId.value
    if (!conversation.value || conversation.value.archived || knowledgeState.value !== 'active' || stream.value || operationBusy.value) return null
    operation.value = { id, kind, busy: true, error: '' }
    try {
      if (kind === 'method') {
        applySession(id, await api.updateConversation(id, { compression_method: method }))
        notify('会话压缩方式已更新')
        return null
      }
      const data = await api.compressConversation(id, { ...params.value }, method)
      if (data.compression_method) {
        sessions.value = sessions.value.map(item => item.id === id ? { ...item, compression_method: data.compression_method } : item)
      }
      if (sessionId.value === id && conversation.value?.id === id) {
        ++requests.conversation
        loading.conversation = false
        conversation.value = {
          ...conversation.value,
          compression_method: data.compression_method ?? conversation.value.compression_method,
          memory: data.memory ?? conversation.value.memory,
          token_usage: data.token_usage ?? conversation.value.token_usage,
        }
        if (data.report) reports.items = [data.report, ...reports.items.filter(item => item.id !== data.report.id)]
      }
      return { report: data.report }
    } catch (error) {
      operation.value.error = error.message
      return kind === 'compress' ? { error: error.message } : null
    } finally {
      operation.value.busy = false
    }
  }

  async function ask(question) {
    if (stream.value || currentOperation.value?.busy || loading.sessionCreate) return
    const id = sessionId.value
    if (!conversation.value || conversation.value.archived || knowledgeState.value !== 'active') return
    delete askErrors[id]
    const payload = { question, params: { ...params.value } }
    stream.value = { conversation_id: id, question, params: payload.params, text: '', phase: 'started', steps: {} }
    askController = new AbortController()
    let completed
    try {
      const started = performance.now()
      await api.ask(id, payload, (event, data) => {
        if (!stream.value) return
        if (event === 'started') {
          stream.value.params = data.params ?? payload.params
        } else if (event === 'step') {
          const phase = data.step || data.stage || data.name || data.phase
          if (phase) {
            stream.value.phase = phase
            stream.value.phase_status = data.status
            stream.value.steps[phase] = data
          }
          if (data.memory) stream.value.memory = data.memory
          else if (phase === 'context' && data.after_tokens != null) stream.value.history_tokens = data.after_tokens
        } else if (event === 'delta') {
          stream.value.phase = 'answer'
          const text = data.text ?? ''
          if (text && stream.value.first_delta_ms == null) stream.value.first_delta_ms = performance.now() - started
          stream.value.text += text
        } else if (event === 'done') {
          completed = data
        }
      }, askController.signal)
      if (completed && conversation.value?.id === id) {
        ++requests.conversation
        loading.conversation = false
        const messages = [...(conversation.value.messages ?? [])]
        const answer = completed.message
        const saved = answer?.run && Number.isFinite(completed.complete_ms)
          ? { ...answer, run: { ...answer.run, complete_ms: completed.complete_ms } }
          : answer
        for (const message of [completed.user_message, saved].filter(Boolean)) {
          if (!messages.some(item => item.id === message.id)) messages.push(message)
        }
        conversation.value = {
          ...conversation.value, messages, memory: completed.memory ?? conversation.value.memory,
          token_usage: completed.token_usage ?? conversation.value.token_usage,
        }
      }
    } catch (error) {
      if (error.name !== 'AbortError') askErrors[id] = error.message
    } finally {
      askController = null
      if (id === sessionId.value && (!conversation.value || !completed?.user_message || !completed?.message)) await loadConversation(id, true)
      stream.value = null
      if (completed) {
        if (id === sessionId.value && (reports.loaded || reports.loading)) void loadReports(id)
        await loadSessions()
        if (id === sessionId.value && conversation.value) {
          const item = sessions.value.find(session => session.id === id)
          if (item) conversation.value = { ...conversation.value, title: item.title, updated_at: item.updated_at }
        }
      }
    }
    return completed?.message?.id
  }

  function refreshLibrariesAndSources() {
    void loadLibraries()
    const id = sessionId.value
    if (knowledge_ids(conversation.value ?? selectedSession.value).length && !loading.conversation && stream.value?.conversation_id !== id && !currentOperation.value?.busy) void loadConversation(id, true)
  }

  onMounted(() => {
    void loadSessions(true)
    void loadLibraries()
    window.addEventListener('focus', refreshLibrariesAndSources)
  })
  onUnmounted(() => {
    window.removeEventListener('focus', refreshLibrariesAndSources)
    clearTimeout(noticeTimer)
    askController?.abort()
    for (const key of Object.keys(requests)) requests[key]++
  })

  return {
    libraries, sessions, selectedSession, sessionId, conversation, stream,
    librariesById, libraryState, knowledgeState, params, chatError, notice, loading, errors,
    reports, currentOperation, operationBusy, loadReports, changeMemory,
    loadLibraries, loadSessions, selectSession, loadConversation, createSession, updateSession, ask, saveParams,
  }
}
