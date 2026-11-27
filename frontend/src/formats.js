export const defaults = {
  top_k: 5,
  rewrite: true,
  trigger_tokens: 6000,
  target_tokens: 3000,
  keep_turns: 4,
}

export function count(value) {
  return value == null ? '—' : Number(value).toLocaleString('zh-CN')
}

export function location(item) {
  return [item.page != null && '第 ' + item.page + ' 页', item.section].filter(Boolean).join(' · ')
}

export function documentName(item) {
  return item?.file_name || item?.filename || item?.name || '文档'
}

export function documentState(item) {
  return item?.status || item?.state
}
