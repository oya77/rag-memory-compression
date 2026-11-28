import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { api } from './api.js'
import { defaults } from './formats.js'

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
  const loading = reactive({ libraries: false, sessions: true, conversation: false, sessionCreate: false, firstMessage: false })
  const errors = reactive({ libraries: '', sessions: '', conversation: '' })
  const askErrors = reactive({})
  const requests = { libraries: 0, sessions: 0, conversation: 0, sessionCreate: 0 }
  const notice = ref('')
  let noticeTimer
  let askController

  const selectedSession = computed(() => sessions.value.find(item => item.id === sessionId.value))
  const sessionLibraryId = computed(() => (conversation.value ?? selectedSession.value)?.knowledge_base_id ?? null)
  const librariesById = computed(() => new Map(libraries.value.map(item => [item.id, item])))
  const sessionLibrary = computed(() => librariesById.value.get(sessionLibraryId.value))
  const libraryUnavailable = computed(() => sessionLibraryId.value != null && !sessionLibrary.value)
  const params = computed(() => ({ ...defaults, ...paramsBySession[sessionId.value] }))
  const chatError = computed(() => errors.conversation || askErrors[sessionId.value] || '')

  function notify(message) {
    notice.value = message
    clearTimeout(noticeTimer)
    noticeTimer = setTimeout(() => { notice.value = '' }, 4300)
  }

  function saveParams(next) {
    if (sessionId.value == null) return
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
    if (select) delete askErrors[null]
    try {
      const items = await api.listAllConversations()
      if (request !== requests.sessions) return
      sessions.value = items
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
    sessionId.value = id
    conversation.value = item
    remember('session', id)
    seenSessions[sessionLibraryId.value ?? 'direct'] = id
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
      if (quiet && conversation.value?.id === id) {
        const complete = new Map(conversation.value.messages?.map(message => [message.id, message.run?.complete_ms]))
        for (const message of item.messages ?? []) {
          const duration = complete.get(message.id)
          if (message.run && Number.isFinite(duration) && message.run.complete_ms == null) message.run.complete_ms = duration
        }
      }
      conversation.value = item
    } catch (error) {
      if (request === requests.conversation && !quiet) errors.conversation = error.message
    } finally {
      if (request === requests.conversation) loading.conversation = false
    }
  }

  async function createSession(title, method, kb = null, announce = true) {
    if (loading.sessionCreate) return null
    const selected = librariesById.value.get(kb)
    if (kb != null && (!selected || selected.archived)) throw new Error('所选知识库不可用，请重新选择')
    const request = ++requests.sessionCreate
    loading.sessionCreate = true
    try {
      const item = await api.createConversation(kb, { title, compression_method: method })
      if (request !== requests.sessionCreate) return null
      ++requests.sessions
      loading.sessions = false
      errors.sessions = ''
      sessions.value = [item, ...sessions.value.filter(session => session.id !== item.id)]
      await selectSession(item.id, item)
      if (announce) notify('会话已创建')
      return item
    } finally {
      loading.sessionCreate = false
    }
  }

  async function updateSession(id, payload) {
    const item = await api.updateConversation(id, payload)
    sessions.value = sessions.value.map(session => session.id === id ? { ...session, ...payload, ...item } : session)
    if (conversation.value?.id === id) conversation.value = { ...conversation.value, ...payload, ...item }
    notify(payload.archived == null ? '会话名称已保存' : payload.archived ? '会话已归档' : '会话已恢复')
  }

  async function ask(question) {
    if (stream.value || loading.firstMessage || loading.sessionCreate) return
    if (sessionId.value == null && !loading.sessions && !errors.sessions) {
      loading.firstMessage = true
      delete askErrors[null]
      try {
        const item = await createSession(null, 'rolling', null, false)
        if (!item || item.id !== sessionId.value) return
      } catch (error) {
        if (sessionId.value == null) askErrors[null] = error.message
        return
      } finally {
        loading.firstMessage = false
      }
    }
    const id = sessionId.value
    if (!conversation.value || conversation.value.archived || sessionLibrary.value?.archived || libraryUnavailable.value) return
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
        conversation.value = { ...conversation.value, messages, memory: completed.memory ?? conversation.value.memory }
      }
    } catch (error) {
      if (error.name !== 'AbortError') askErrors[id] = error.message
    } finally {
      askController = null
      if (id === sessionId.value && (!conversation.value || !completed?.user_message || !completed?.message)) await loadConversation(id, true)
      stream.value = null
      if (completed) {
        await loadSessions()
        if (id === sessionId.value && conversation.value) {
          const item = sessions.value.find(session => session.id === id)
          if (item) conversation.value = { ...conversation.value, title: item.title, updated_at: item.updated_at }
        }
      }
    }
  }

  function refreshLibrariesAndSources() {
    void loadLibraries()
    const id = sessionId.value
    if (sessionLibraryId.value != null && !loading.conversation && stream.value?.conversation_id !== id) void loadConversation(id, true)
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
    librariesById, sessionLibrary, libraryUnavailable, params, chatError, notice, loading, errors,
    loadLibraries, loadSessions, selectSession, loadConversation, createSession, updateSession, ask, saveParams,
  }
}
