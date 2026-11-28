const root = '/api/v1'

async function fetchResponse(path, options) {
  try {
    return await fetch(`${root}${path}`, options)
  } catch (error) {
    if (error instanceof TypeError && !options?.signal?.aborted) {
      throw new Error('无法连接到后端服务', { cause: error })
    }
    throw error
  }
}

function responseError(response, body) {
  const message = body?.message || body?.detail
  return Object.assign(
    new Error(typeof message === 'string' ? message : `请求失败（${response.status}）`),
    { status: response.status, code: body?.code }
  )
}

async function request(path, options) {
  const response = await fetchResponse(path, options)
  if (response.status === 204) return null

  const body = await response.json().catch(() => null)
  if (!response.ok || body?.code >= 400) throw responseError(response, body)
  if (!body || !Object.hasOwn(body, 'data')) throw new Error('服务返回了无法识别的响应')
  return body.data
}

function json(method, payload) {
  return {
    method,
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  }
}

function upload(field, files) {
  const body = new FormData()
  for (const file of files) body.append(field, file)
  return { method: 'POST', body }
}

async function ask(id, payload, onEvent, signal) {
  const options = json('POST', payload)
  options.headers.accept = 'text/event-stream'
  const response = await fetchResponse(`/conversations/${id}/ask`, { ...options, signal })
  if (!response.ok) {
    throw responseError(response, await response.json().catch(() => null))
  }
  const type = response.headers.get('content-type')?.split(';')[0].trim().toLowerCase()
  if (type !== 'text/event-stream' || !response.body) throw new Error('服务未返回问答流')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  const disconnected = '问答连接已中断，未收到完整结果'
  let pending = ''
  let event = 'message'
  let dataLines = []

  try {
    while (true) {
      const { done, value } = await reader.read().catch((error) => {
        if (signal?.aborted) throw error
        throw new Error(disconnected, { cause: error })
      })
      pending += decoder.decode(value, { stream: !done })

      // 末尾的回车留到下一包，避免跨包的 CRLF 被误读为事件结束。
      const hasTrailingCr = !done && pending.endsWith('\r')
      const complete = hasTrailingCr ? pending.slice(0, -1) : pending
      const lines = complete.replace(/\r\n?/g, '\n').split('\n')
      pending = lines.pop() + (hasTrailingCr ? '\r' : '')

      for (const line of lines) {
        if (!line) {
          if (dataLines.length) {
            const source = dataLines.join('\n')
            let data
            try {
              data = JSON.parse(source)
            } catch {
              throw new Error('问答流返回了无法识别的数据')
            }
            onEvent(event, data)
            if (event === 'done') return data
            if (event === 'error') throw new Error(data?.message || '问答失败')
          }
          event = 'message'
          dataLines = []
          continue
        }

        const colon = line.indexOf(':')
        const field = colon < 0 ? line : line.slice(0, colon)
        const entry = colon < 0 ? '' : line.slice(colon + 1).replace(/^ /, '')
        if (field === 'event') event = entry || 'message'
        if (field === 'data') dataLines.push(entry)
      }

      if (done) throw new Error(disconnected)
    }
  } finally {
    void reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

function conversations_path(kb) {
  return kb == null ? '/conversations' : `/knowledge-bases/${kb}/conversations`
}

export const api = {
  listKnowledgeBases: () => request('/knowledge-bases'),
  createKnowledgeBase: (payload) => request('/knowledge-bases', json('POST', payload)),
  updateKnowledgeBase: (id, payload) => request(`/knowledge-bases/${id}`, json('PATCH', payload)),
  removeKnowledgeBase: (id) => request(`/knowledge-bases/${id}`, { method: 'DELETE' }),
  listDocuments: (kb, signal) => request(`/knowledge-bases/${kb}/documents`, { signal }),
  uploadDocuments: (kb, files) => request(`/knowledge-bases/${kb}/documents`, upload('files', files)),
  getDocument: (id) => request(`/documents/${id}`),
  replaceDocument: (id, file) => request(`/documents/${id}/replace`, upload('file', [file])),
  retryDocument: (id) => request(`/documents/${id}/retry`, { method: 'POST' }),
  removeDocument: (id) => request(`/documents/${id}`, { method: 'DELETE' }),
  listConversations: (kb) => request(conversations_path(kb)),
  listAllConversations: () => request('/conversations?include_knowledge=true'),
  createConversation: (payload) => request('/conversations', json('POST', payload)),
  getConversation: (id) => request(`/conversations/${id}`),
  listFollowups: (id, answer, signal) => request(`/conversations/${id}/followups/${answer}`, { signal, cache: 'no-store' }),
  updateConversation: (id, payload) => request(`/conversations/${id}`, json('PATCH', payload)),
  compressConversation: (id, params, compression_method) => request(`/conversations/${id}/compress`, json('POST', { params, compression_method })),
  listCompressionReports: (id) => request(`/conversations/${id}/compression-reports`),
  runExperiment: (payload, signal) => request('/memory-experiments/run', { ...json('POST', payload), signal }),
  ask,
}
