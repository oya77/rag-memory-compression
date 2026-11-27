import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { api } from './api.js'
import { defaults, documentState } from './formats.js'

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
  const documents = ref([])
  const libraryId = ref(null)
  const sessionLibraryId = ref(null)
  const sessionId = ref(null)
  const conversation = ref(null)
  const stream = ref(null)
  const paramsBySession = reactive(recalled('params') || {})
  const seenSessions = recalled('sessions') || {}
  const loading = reactive({ libraries: false, sessions: true, documents: false, conversation: false, sessionCreate: false, firstMessage: false })
  const errors = reactive({ libraries: '', sessions: '', documents: '', conversation: '' })
  const askErrors = reactive({})
  const requests = { libraries: 0, sessions: 0, documents: 0, conversation: 0 }
  const documentBusyId = ref(null)
  const documentProgress = ref('')
  const documentFeedback = ref('')
  const notice = ref('')
  let noticeTimer
  let documentTimer
  let askController
  let scopeRequest = 0

  const library = computed(() => libraries.value.find(item => item.id === libraryId.value))
  const sessionLibrary = computed(() => libraries.value.find(item => item.id === sessionLibraryId.value))
  const params = computed(() => ({ ...defaults, ...paramsBySession[sessionId.value] }))
  const chatError = computed(() => errors.conversation || askErrors[sessionId.value] || '')
  const documentsBusy = computed(() => documentBusyId.value != null)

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
    const request = ++requests.libraries
    loading.libraries = true
    errors.libraries = ''
    try {
      const items = await api.listKnowledgeBases()
      if (request !== requests.libraries) return
      libraries.value = items
      if (libraryId.value == null) {
        const saved = items.find(item => item.id === recalled('library'))
        const selected = saved || items.find(item => !item.archived) || items[0]
        if (selected) await selectLibrary(selected.id)
      }
    } catch (error) {
      if (request === requests.libraries) errors.libraries = error.message
    } finally {
      if (request === requests.libraries) loading.libraries = false
    }
  }

  async function selectLibrary(id) {
    if (id === libraryId.value) return
    libraryId.value = id
    remember('library', id)
    documentFeedback.value = ''
    documents.value = []
    await loadDocuments(id)
  }

  async function selectSessionScope(id) {
    if (id === sessionLibraryId.value) return
    ++scopeRequest
    sessionLibraryId.value = id
    ++requests.conversation
    sessionId.value = null
    conversation.value = null
    loading.conversation = false
    errors.conversation = ''
    sessions.value = []
    await loadSessions(id, true)
  }

  async function loadSessions(id = sessionLibraryId.value, select = false) {
    if (id !== sessionLibraryId.value) return
    const request = ++requests.sessions
    loading.sessions = true
    errors.sessions = ''
    if (select) delete askErrors[null]
    try {
      const items = await api.listConversations(id)
      if (request !== requests.sessions || id !== sessionLibraryId.value) return
      sessions.value = items
      if (select && sessionId.value == null) {
        const saved = sessions.value.find(item => item.id === seenSessions[id ?? 'direct'])
        const next = saved || sessions.value.find(item => !item.archived) || sessions.value[0]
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
    seenSessions[sessionLibraryId.value ?? 'direct'] = id
    remember('sessions', seenSessions)
    conversation.value = item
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
      if (request === requests.conversation && id === sessionId.value) conversation.value = item
    } catch (error) {
      if (request === requests.conversation && !quiet) errors.conversation = error.message
    } finally {
      if (request === requests.conversation) loading.conversation = false
    }
  }

  async function loadDocuments(id = libraryId.value, quiet = false) {
    if (id == null || id !== libraryId.value) return
    clearTimeout(documentTimer)
    const request = ++requests.documents
    if (!quiet) {
      loading.documents = true
      errors.documents = ''
    }
    try {
      const items = await api.listDocuments(id)
      if (request !== requests.documents || id !== libraryId.value) return
      documents.value = items
      errors.documents = ''
    } catch (error) {
      if (request === requests.documents) errors.documents = error.message
    } finally {
      if (request === requests.documents && id === libraryId.value) {
        loading.documents = false
        if (documents.value.some(item => documentState(item) === 'processing' || item.latest_version?.status === 'processing')) {
          documentTimer = setTimeout(() => loadDocuments(id, true), 2200)
        }
      }
    }
  }

  async function createLibrary(name) {
    const item = await api.createKnowledgeBase({ name })
    libraries.value = [...libraries.value, item]
    await selectLibrary(item.id)
    notify('知识库已创建')
  }

  async function updateLibrary(id, payload) {
    const item = await api.updateKnowledgeBase(id, payload)
    libraries.value = libraries.value.map(library => library.id === id ? { ...library, ...payload, ...item } : library)
    notify(payload.archived == null ? '知识库名称已保存' : payload.archived ? '知识库已归档' : '知识库已恢复')
  }

  async function createSession(title, method, announce = true) {
    if (sessionLibrary.value?.archived || loading.sessionCreate) return null
    const scope = scopeRequest
    loading.sessionCreate = true
    try {
      const item = await api.createConversation(sessionLibraryId.value, { title, compression_method: method })
      if (scope !== scopeRequest) return null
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

  async function mutateDocument(operation, args, progress, success) {
    const id = libraryId.value
    if (id == null || library.value?.archived || documentBusyId.value != null) return false
    documentBusyId.value = id
    documentProgress.value = progress
    errors.documents = ''
    documentFeedback.value = ''
    try {
      const data = await operation(...args)
      if (id === libraryId.value) {
        await loadDocuments(id, true)
        if (id === libraryId.value) notify(success(data))
      }
      return true
    } catch (error) {
      if (id === libraryId.value) {
        await loadDocuments(id, true)
        if (id === libraryId.value) documentFeedback.value = error.message
      }
      return false
    } finally {
      documentBusyId.value = null
      documentProgress.value = ''
    }
  }

  async function ask(question) {
    if (stream.value || loading.firstMessage || loading.sessionCreate) return
    if (sessionId.value == null && sessionLibraryId.value == null && !loading.sessions && !errors.sessions) {
      loading.firstMessage = true
      delete askErrors[null]
      const scope = scopeRequest
      try {
        const item = await createSession(null, 'rolling', false)
        if (!item || item.id !== sessionId.value) return
      } catch (error) {
        if (scope === scopeRequest && sessionId.value == null) askErrors[null] = error.message
        return
      } finally {
        loading.firstMessage = false
      }
    }
    const id = sessionId.value
    const kb = sessionLibraryId.value
    if (!conversation.value || conversation.value.archived || sessionLibrary.value?.archived) return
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
        await loadSessions(kb)
        if (id === sessionId.value && conversation.value) {
          const item = sessions.value.find(session => session.id === id)
          if (item) conversation.value = { ...conversation.value, title: item.title, updated_at: item.updated_at }
        }
      }
    }
  }

  onMounted(() => loadSessions(null, true))
  onUnmounted(() => {
    clearTimeout(noticeTimer)
    clearTimeout(documentTimer)
    askController?.abort()
    scopeRequest++
    for (const key of Object.keys(requests)) requests[key]++
  })

  return {
    libraries, sessions, documents, libraryId, sessionLibraryId, sessionId, conversation, stream,
    library, sessionLibrary, params, chatError, documentsBusy, documentProgress, documentFeedback, notice, loading, errors,
    loadLibraries, selectLibrary, selectSessionScope, loadSessions, selectSession, loadConversation, loadDocuments,
    createLibrary, updateLibrary, createSession, updateSession, mutateDocument, ask, saveParams, notify,
  }
}
