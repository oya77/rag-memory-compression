export const defaults = {
  top_k: 5,
  rewrite: true,
  trigger_tokens: 4000,
  target_tokens: 2000,
  keep_turns: 4,
}

export function count(value) {
  return value == null ? '—' : Number(value).toLocaleString('zh-CN')
}

export function reported_tokens(value) {
  return value == null ? '未报告' : count(value)
}

export function knowledge_ids(item) {
  if (Array.isArray(item?.knowledge_base_ids)) return item.knowledge_base_ids
  return item?.knowledge_base_id != null ? [item.knowledge_base_id] : []
}

export function location(item) {
  return [item.page != null && '第 ' + item.page + ' 页', item.section].filter(Boolean).join(' · ')
}

export function documentName(item) {
  return item?.file_name || item?.filename || item?.name || '文档'
}

export function documentState(item) {
  if (item?.current_version?.status === 'ready') return 'ready'
  return item?.status || item?.latest_version?.status || item?.state
}

export function traceStep(trace, key) {
  if (Array.isArray(trace)) return trace.find(item => [item.step, item.stage, item.name, item.phase].includes(key))
  return trace?.[key]
}

export function retrievedChunks(trace) {
  const step = traceStep(trace, 'retrieve')
  const chunks = step?.chunks ?? step?.retrieved ?? step?.results ?? step?.hits ?? trace?.retrieved
  return Array.isArray(chunks) ? chunks : null
}

export function answerRoute(run) {
  const trace = run?.trace
  return run?.route ?? traceStep(trace, 'route')?.route ?? (retrievedChunks(trace) ? 'knowledge' : undefined)
}

export function routeName(route) {
  if (route === 'chat') return '普通回答'
  if (route === 'knowledge') return '知识库回答'
  return '助手回答'
}

export function method_name(method) {
  return { full: '完整历史', recent: '仅近期', rolling: '滚动摘要', mem0: 'Mem0', llmlingua: 'LLMLingua-2' }[method] ?? method
}
