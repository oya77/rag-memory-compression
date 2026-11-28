<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { answerRoute, count, defaults, documentName, knowledge_ids, location, method_name, reported_tokens, retrievedChunks, routeName, traceStep } from './formats.js'
import comparison from './comparison.vue'

const props = defineProps({
  panel: { type: String, required: true },
  compareId: Number,
  conversation: Object,
  trace: Object,
  stream: Object,
  citation: Object,
  citationBack: String,
  traceBack: String,
  preview: Object,
  params: { type: Object, required: true },
  documents: { type: Array, required: true },
  documentsLoaded: Boolean,
  reports: Object,
  featuredReport: String,
  operation: Object,
  controlsBusy: Boolean,
  readonly: Boolean,
})
const emit = defineEmits(['close', 'panel', 'apply-params', 'citation', 'retry-preview', 'jump', 'compared', 'change-method', 'compress', 'load-reports', 'report-trace'])

const settings = reactive({ ...props.params })
const settingsError = ref('')
const settingsSaved = ref(false)

const titles = {
  memory: '历史压缩',
  reports: '压缩报告',
  trace: '本轮过程',
  retrieval: '资料来源',
  settings: '会话参数',
  citation: '引用原文',
  document: '文档详情',
}
const blocks = [
  { key: 'context', name: '会话上下文与压缩' },
  { key: 'route', name: '问答路径' },
  { key: 'rewrite', name: '追问改写' },
  { key: 'retrieve', name: '文档检索' },
  { key: 'answer', name: '生成回答' },
]
const stages = { queued: '等待处理', parsing: '解析与切片', embedding: '生成向量', indexing: '写入索引', complete: '索引就绪' }
const method = computed(() => props.conversation?.compression_method ?? 'rolling')
const memory = computed(() => props.conversation?.memory)
const usage = computed(() => props.conversation?.token_usage)
const items = computed(() => memory.value?.summary_items)
const sources = computed(() => {
  let round = 0
  return new Map((props.conversation?.messages ?? []).map((message, index) => {
    if (message.role === 'user') round++
    const role = message.role === 'user' ? '用户' : '助手'
    const label = [role, round && `第 ${round} 轮`, `第 ${index + 1} 条消息`].filter(Boolean).join(' · ')
    return [message.id, { ...message, label }]
  }))
})

const clock = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Shanghai' })

function timestamp(value) {
  const date = new Date(value)
  return value && !Number.isNaN(date.valueOf()) ? clock.format(date) : ''
}

function read_snapshot(snapshot) {
  if (!Number.isInteger(snapshot?.tokens) || snapshot.tokens < 0 || typeof snapshot.summary !== 'string' || !Array.isArray(snapshot.message_ids)) return null
  const messages = snapshot.message_ids.map(id => sources.value.get(id))
  if (messages.some(message => typeof message?.content !== 'string')) return null
  const summary_items = Array.isArray(snapshot.summary_items) ? snapshot.summary_items.map(item => ({
    text: item.text,
    sources: (item.source_message_ids ?? []).map(id => ({ id, message: sources.value.get(id) })),
  })) : null
  return { tokens: snapshot.tokens, summary: snapshot.summary, summary_items, messages }
}

function read_comparison(snapshot, label) {
  const before = read_snapshot(snapshot?.before)
  const after = read_snapshot(snapshot?.after)
  return before && after ? { before, after, label } : null
}

const records = computed(() => {
  const result = []
  for (const message of props.conversation?.messages ?? []) {
    const step = traceStep(message.run?.trace, 'context')
    if ((step?.compression_status ?? step?.status) !== 'compressed' && (step?.compression_status ?? step?.status) !== 'truncated') continue
    const date = timestamp(message.created_at)
    const number = step.compressions ?? result.length + 1
    result.push({ id: message.id, step, number, label: `第 ${number} 次${date ? ' · ' + date : ''}` })
  }
  return result.reverse()
})
const record_id = ref(null)
const record = computed(() => records.value.find(item => item.id === record_id.value) ?? records.value[0])
const record_before = computed(() => record.value?.step.before_tokens ?? memory.value?.before_tokens ?? 0)
const record_after = computed(() => record.value?.step.after_tokens ?? memory.value?.after_tokens ?? 0)
const record_scale = computed(() => Math.max(record_before.value, record_after.value, 1))
const percentage = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 })
const record_saving = computed(() => record_before.value > 0
  ? percentage.format((record_before.value - record_after.value) / record_before.value)
  : '—')
const record_comparison = computed(() => {
  const selected = record.value
  return selected ? read_comparison(selected.step.comparison, selected.label + ' · ' + method_name(selected.step.compression_method ?? method.value)) : null
})
const selected_comparison = ref(null)
const reportCompareError = ref(null)
const methodChoice = ref('rolling')
const reportStatuses = { compressed: '已压缩', truncated: '已截断', fallback: '已回退', skipped: '已跳过' }
const report_items = computed(() => {
  const items = props.reports?.items ?? []
  const current = items.find(report => report.id === props.featuredReport)
  return current ? [current, ...items.filter(report => report.id !== current.id)] : items
})
const returnPanel = computed(() => props.panel === 'trace' && props.traceBack === 'reports' ? 'reports' : 'memory')

watch([method, () => props.conversation?.id], ([value]) => { methodChoice.value = value }, { immediate: true })

function report_source(report) {
  return report.source === 'manual' ? '手动压缩' : '自动压缩'
}

function open_report_comparison(report) {
  const label = [report_source(report), timestamp(report.created_at), method_name(report.method)].filter(Boolean).join(' · ')
  selected_comparison.value = read_comparison(report.comparison, label)
  reportCompareError.value = selected_comparison.value ? null : report.id
}

function report_width(report, value) {
  return 100 * (value ?? 0) / Math.max(report.before_tokens ?? 0, report.after_tokens ?? 0, 1) + '%'
}

watch(() => props.compareId, id => {
  if (id == null) return
  record_id.value = id
  if (record.value?.id === id) selected_comparison.value = record_comparison.value
  emit('compared')
}, { immediate: true })

const covered = computed(() => {
  if (memory.value?.covered_message_id == null) return null
  const index = props.conversation?.messages?.findIndex(item => item.id === memory.value.covered_message_id) ?? -1
  return index < 0 ? '截至消息 #' + memory.value.covered_message_id : '第 1–' + (index + 1) + ' 条消息'
})
const run = computed(() => props.trace?.message?.run)
const live = computed(() => Boolean(props.stream && !run.value))
const traceData = computed(() => live.value ? props.stream.steps : run.value?.trace)
const effectiveParams = computed(() => live.value ? props.stream.params : run.value?.params)
const first_delta = computed(() => live.value ? props.stream.first_delta_ms : traceData.value?.first_delta_ms)
const complete = computed(() => run.value?.complete_ms)

function getStep(key) {
  return traceStep(traceData.value, key) || {}
}

const context = computed(() => getStep('context'))
const trace_method = computed(() => context.value.compression_method ?? method.value)
const compression_status = computed(() => context.value.compression_status ?? context.value.status)
const route = computed(() => live.value ? getStep('route').route : answerRoute(run.value))
const title = computed(() => titles[props.panel])
const visibleBlocks = computed(() => blocks.filter(({ key }) => {
  if (key === 'route') return live.value || Boolean(route.value)
  if (key === 'rewrite' || key === 'retrieve') return route.value !== 'chat'
  return true
}))
const retrieved = computed(() => retrievedChunks(traceData.value))
const citations = computed(() => props.trace?.message?.citations ?? [])
const citationStatuses = computed(() => new Map(citations.value.filter(item => item.version_id != null).map(item => [item.version_id, item.status])))
const source_items = computed(() => retrieved.value?.length ? retrieved.value : citations.value)
const historical_tokens = computed(() => props.stream?.history_tokens ?? memory.value?.history_tokens ?? 0)
const current_threshold = computed(() => props.stream?.params?.trigger_tokens ?? props.params.trigger_tokens)
const budget_status = computed(() => {
  if (props.operation?.busy && props.operation.kind === 'compress') return '压缩中'
  if (live.value && context.value.compression_status === 'fallback') return '本轮已回退'
  if (live.value && context.value.compression_status === 'compressed') return '本轮已压缩'
  if (live.value && props.stream.steps.history_compress?.status === 'running' && props.stream.steps.history_check?.should_compress) return '压缩中'
  return historical_tokens.value > current_threshold.value ? '超出阈值' : '阈值内'
})
const history_stages = computed(() => [
  { key: 'history_check', label: '阈值检查' },
  { key: 'history_split', label: '历史分段与近期窗口' },
  { key: 'history_compress', label: trace_method.value === 'mem0' ? '提取、写入与召回' : trace_method.value === 'llmlingua' ? '本地分类与原话抽取' : '生成并合并摘要' },
  { key: 'history_assemble', label: '组装历史上下文' },
  { key: 'history_save', label: '保存本轮回答' },
].map(stage => ({ ...stage, data: live.value ? props.stream.steps[stage.key] : context.value.pipeline?.[stage.key] })))
const stage_status = { running: '进行中', done: '完成', skipped: '跳过', fallback: '回退', error: '失败' }
const show_stages = computed(() => live.value || history_stages.value.some(stage => stage.data))
const citedNumbers = computed(() => new Set(citations.value.map(source => Number(source.number))))
const original = computed(() => props.trace?.question || getStep('rewrite').original_question || (live.value ? props.stream.question : ''))
const rewritten = computed(() => run.value?.rewritten_question || getStep('rewrite').rewritten_question || getStep('rewrite').query)
const selectedDocument = computed(() => props.preview?.item)
const currentVersion = computed(() => selectedDocument.value?.current_version)
const latestVersion = computed(() => selectedDocument.value?.latest_version)
const budgetFill = computed(() => Math.min(100, (memory.value?.history_tokens || 0) / (settings.trigger_tokens || 1) * 100))
const budgetTarget = computed(() => Math.min(100, (settings.target_tokens || 0) / (settings.trigger_tokens || 1) * 100))

const tokenNames = {
  input_tokens: '输入 token', output_tokens: '输出 token', total_tokens: '总 token',
  history_tokens: '历史 token', query_tokens: '问题 token', retrieval_tokens: '检索片段 token',
  context_tokens: '上下文 token', prompt_tokens: '提示词 token', completion_tokens: '回答 token',
  summary: '摘要', compression: '历史压缩', route: '分流与改写', rewrite: '改写', rerank: '检索精排', answer: '回答', total: '整轮合计',
}
const tokenRows = computed(() => {
  const explicit = run.value?.tokens || {}
  return Object.entries(explicit).flatMap(([key, value]) => {
    if (typeof value === 'number' || value === null) return [{ name: tokenNames[key] || key, value }]
    if (!value || typeof value !== 'object') return []
    return Object.entries(value)
      .filter(([, amount]) => typeof amount === 'number' || amount === null)
      .map(([field, amount]) => ({ name: (tokenNames[key] || key) + ' ' + (tokenNames[field] || field), value: amount }))
  })
})

function duration(step) {
  const value = step.duration_ms ?? step.elapsed_ms ?? step.ms
  return value == null ? '—' : count(Math.round(value)) + ' ms'
}

function chunkLocation(item) {
  const source = location(item)
  if (source) return source
  const legacyIndex = /^\d+:(\d+)$/.exec(item.chunk_id ?? '')?.[1]
  const index = item.chunk_index ?? (legacyIndex == null ? null : Number(legacyIndex))
  return Number.isInteger(index) && index >= 0 ? '文档第 ' + (index + 1) + ' 个片段' : ''
}

function wasCited(item) {
  return item.cited ?? citedNumbers.value.has(Number(item.number))
}

function citeStatus(citation) {
  const status = citationStatuses.value.get(citation.version_id) ?? citation.status
  if (['removed', 'deleted'].includes(status)) return '已移出'
  const document = props.documents.find(item => item.id === citation.document_id)
  if (props.documentsLoaded && citation.document_id != null && !document) return '已移出'
  const current = document?.current_version
  if (current && citation.version_id != null && citation.version_id !== current.id) return '旧版'
  if (['old', 'outdated', 'superseded', 'previous'].includes(status)) return '旧版'
  return ''
}

function submit() {
  if (props.readonly) return
  settingsError.value = ''
  if (settings.target_tokens >= settings.trigger_tokens) {
    settingsError.value = '压缩目标须低于触发阈值'
    return
  }
  emit('apply-params', { ...settings })
  settingsSaved.value = true
}

function reset() {
  Object.assign(settings, defaults)
  settingsError.value = ''
  settingsSaved.value = false
}

function quick() {
  Object.assign(settings, { trigger_tokens: 200, target_tokens: 150, keep_turns: 1 })
  settingsError.value = ''
  settingsSaved.value = false
}
</script>

<template>
  <aside class="inspector" :aria-label="title">
    <div class="inspector-heading">
      <h2>{{ title }}</h2>
      <button class="button icon quiet" type="button" aria-label="关闭详情" @click="emit('close')">×</button>
    </div>

    <nav v-if="['trace', 'settings', 'reports'].includes(panel)" class="inspector-tabs" aria-label="会话详情">
      <button type="button" @click="emit('panel', returnPanel)">返回{{ titles[returnPanel] }}</button>
    </nav>

    <div class="inspector-content">
      <template v-if="panel === 'memory'">
        <p v-if="!conversation" class="panel-muted">选择会话后查看历史预算和压缩记录。</p>
        <template v-else>
          <section class="panel-section compression-card budget-card" aria-label="历史预算">
            <div class="panel-line"><h3>历史预算</h3><span class="badge" :class="budget_status === '阈值内' ? 'good' : 'warning'">{{ budget_status }}</span></div>
            <div class="history-total"><strong>{{ count(historical_tokens) }}</strong><span class="panel-muted">/ {{ count(current_threshold) }} token</span></div>
            <div class="budget" role="meter" aria-label="历史 token 触发阈值" aria-valuemin="0" :aria-valuemax="current_threshold" :aria-valuenow="Math.min(historical_tokens, current_threshold)" :aria-valuetext="`${count(historical_tokens)} / ${count(current_threshold)} token`">
              <i :style="{ width: Math.min(100, historical_tokens * 100 / current_threshold) + '%' }"></i>
            </div>
            <div class="budget-details"><div><span>压缩目标</span><strong>{{ count(stream?.params?.target_tokens ?? params.target_tokens) }} <small>token</small></strong></div><div><span>近期保留</span><strong>{{ count(stream?.params?.keep_turns ?? params.keep_turns) }} <small>轮</small></strong></div></div>
            <div class="budget-footer"><span>当前方式 · {{ method_name(method) }}</span><button class="button quiet compact" type="button" @click="emit('panel', 'settings')">调整参数 <span aria-hidden="true">↗</span></button></div>
          </section>

          <section class="panel-section compression-card" aria-label="累计模型用量">
            <h3>累计模型用量 <span class="panel-muted">token</span></h3>
            <div class="budget-details usage-details">
              <div><span>输入</span><strong>{{ reported_tokens(usage?.input_tokens) }}</strong></div>
              <div><span>输出</span><strong>{{ reported_tokens(usage?.output_tokens) }}</strong></div>
              <div><span>合计</span><strong>{{ reported_tokens(usage?.total_tokens) }}</strong></div>
            </div>
            <p v-if="usage?.unknown_runs > 0" class="panel-muted">{{ count(usage.unknown_runs) }} 次用量未完整报告，以上为已知用量。</p>
          </section>

          <section class="panel-section compression-card operation-card" aria-label="会话压缩操作" :aria-busy="Boolean(operation?.busy)">
            <div class="panel-line"><h3>压缩方式</h3></div>
            <div class="record-actions memory-method">
              <label class="form-field">
                <span class="sr-only">选择压缩方式</span>
                <select v-model="methodChoice" :disabled="readonly || controlsBusy">
                  <option value="rolling">滚动摘要</option>
                  <option value="mem0">Mem0</option>
                  <option value="llmlingua">LLMLingua-2</option>
                  <option value="full">完整历史</option>
                  <option value="recent">仅近期</option>
                </select>
              </label>
              <button class="button compact" type="button" :disabled="readonly || controlsBusy || methodChoice === method" @click="emit('change-method', methodChoice)">{{ operation?.busy && operation.kind === 'method' ? '正在应用…' : '应用方式' }}</button>
            </div>
            <p v-if="methodChoice !== method" class="panel-muted">切换会重置当前记忆，保留原话和历史报告。</p>
            <p v-if="method === 'full'" class="panel-muted">每轮带入完整原话。生成报告可记录当前用量。</p>
            <p v-if="method === 'recent'" class="panel-muted">每轮按最近轮数和目标预算保留原话，截断结果自动保存报告。</p>
            <p v-if="method === 'llmlingua'" class="panel-muted">本地分类器抽取原话，逐段保留出处。抽取可能丢失早期名称、数字和更正，请结合报告核对。</p>
            <div class="record-actions operation-actions">
              <button class="button primary compact" type="button" :disabled="readonly || controlsBusy || methodChoice !== method" @click="emit('compress')">{{ operation?.busy && operation.kind === 'compress' ? '正在处理…' : method === 'full' ? '生成报告' : method === 'recent' ? '应用窗口' : '立即压缩' }}</button>
              <button class="button compact" type="button" @click="emit('panel', 'reports')">查看压缩报告</button>
            </div>
            <p v-if="readonly" class="panel-muted">当前会话只读。</p>
            <p v-if="operation?.busy" class="panel-muted" role="status">{{ operation.kind === 'compress' ? '正在生成压缩报告…' : '正在更新压缩方式…' }}</p>
            <p v-if="operation?.error" class="error-text" role="alert">{{ operation.error }}</p>
          </section>

          <section class="panel-section compression-card record-card" aria-label="压缩记录">
            <div class="panel-line"><h3>压缩记录</h3><span class="badge">{{ count(memory?.compressions ?? records.length) }} 次</span></div>
            <template v-if="record || memory?.compressions">
              <div class="panel-line saving-line"><span>历史上下文 token</span><strong>节省 {{ record_saving }}</strong></div>
              <div class="record-meter"><span>压缩前</span><div class="bar before" aria-hidden="true"><span :style="{ width: record_before * 100 / record_scale + '%' }"></span></div><strong>{{ count(record_before) }}</strong></div>
              <div class="record-meter"><span>压缩后</span><div class="bar" aria-hidden="true"><span :style="{ width: record_after * 100 / record_scale + '%' }"></span></div><strong>{{ count(record_after) }}</strong></div>
              <div v-if="record" class="record-actions">
                <select aria-label="选择压缩记录" :value="record.id" @change="record_id = Number($event.target.value)">
                  <option v-for="entry in records" :key="entry.id" :value="entry.id">{{ entry.label }}</option>
                </select>
                <button v-if="record_comparison" class="button compact" type="button" @click="selected_comparison = record_comparison">前后对比</button>
              </div>
              <p v-if="!record_comparison" class="panel-muted">这次压缩暂无完整上下文对照。</p>
            </template>
            <p v-else class="panel-muted">首次压缩成功后可查看前后用量及完整上下文。</p>
          </section>

          <section class="panel-section compression-card stages-card" aria-label="本轮压缩流程">
            <div class="panel-line"><h3>本轮流程</h3><span v-if="live" class="badge warning">进行中</span></div>
            <template v-if="show_stages">
              <details v-for="stage in history_stages" :key="stage.key" class="history-stage" :class="'stage-' + (stage.data?.status ?? 'waiting')">
                <summary>
                  <strong>{{ stage.label }}</strong>
                  <span class="panel-muted">{{ stage_status[stage.data?.status] ?? '等待' }}</span>
                  <small v-if="stage.data?.elapsed_ms != null" class="panel-muted mono">{{ duration(stage.data) }}</small>
                </summary>
                <p v-if="stage.key === 'history_check' && stage.data?.history_tokens != null" class="panel-muted">历史 {{ count(stage.data.history_tokens) }} / {{ count(stage.data.trigger_tokens) }} token，{{ stage.data.should_compress ? '触发压缩' : '阈值内' }}。</p>
                <p v-if="stage.key === 'history_split' && stage.data?.retained_turns != null" class="panel-muted">保留 {{ count(stage.data.retained_turns) }} 轮，移出 {{ count(stage.data.evicted_message_ids?.length) }} 条消息。</p>
                <p v-if="stage.key === 'history_compress' && stage.data?.summary_items_count != null" class="panel-muted">{{ count(stage.data.summary_items_count) }} 条记忆要点。</p>
                <p v-if="stage.key === 'history_assemble' && stage.data?.history_tokens != null" class="panel-muted">带入 {{ count(stage.data.history_tokens) }} 个历史 token{{ stage.data.has_summary ? '，包含记忆要点。' : '。' }}</p>
                <p v-if="stage.key === 'history_save' && stage.data?.history_tokens != null" class="panel-muted">保存后历史 {{ count(stage.data.history_tokens) }} token。</p>
                <p v-if="stage.data?.warning" class="panel-muted">{{ stage.data.warning }}</p>
              </details>
            </template>
            <p v-else class="panel-muted">{{ run ? '此轮未保存逐阶段记录。' : '发送消息后查看历史准备和保存进度。' }}</p>
          </section>

          <section class="panel-section compression-card">
            <h3>{{ method === 'mem0' ? '最近注入的记忆' : method === 'llmlingua' ? '保留的原话片段' : '当前摘要' }}</h3>
            <p class="panel-muted">覆盖范围 · {{ covered || '暂无' }}</p>
            <ul v-if="items?.length" class="memory-items">
              <li v-for="(item, index) in items" :key="item.text + ':' + index">
                <p class="memory-text">{{ item.text }}</p>
                <details v-if="item.source_message_ids.length" class="memory-source">
                  <summary>查看会话原话（{{ item.source_message_ids.length }}）</summary>
                  <ol class="memory-items">
                    <li v-for="id in item.source_message_ids" :key="id">
                      <template v-if="sources.has(id)">
                        <div class="panel-line">
                          <span>{{ sources.get(id).label }}</span>
                          <time v-if="timestamp(sources.get(id).created_at)" class="panel-muted" :datetime="sources.get(id).created_at">{{ timestamp(sources.get(id).created_at) }}</time>
                        </div>
                        <blockquote class="source-text">{{ sources.get(id).content }}</blockquote>
                        <button class="button compact" type="button" @click="emit('jump', id)">跳到原消息</button>
                      </template>
                      <p v-else class="panel-muted">原消息暂不可查看。</p>
                    </li>
                  </ol>
                </details>
                <p v-else class="panel-muted">暂无逐条出处。</p>
              </li>
            </ul>
            <template v-else-if="!Array.isArray(items) && memory?.summary">
              <blockquote class="source-text">{{ memory.summary }}</blockquote>
              <p class="panel-muted">这份摘要暂无逐条出处。</p>
            </template>
            <p v-else-if="method === 'mem0'" class="panel-muted">暂无已注入的 Mem0 记忆。</p>
            <p v-else-if="Array.isArray(items)" class="panel-muted">暂无需要保留的摘要要点。</p>
            <p v-else class="panel-muted">超过 {{ count(params.trigger_tokens) }} token 后，发送下一条问题时尝试生成摘要。</p>
          </section>
        </template>
      </template>

      <template v-else-if="panel === 'reports'">
        <div class="panel-line">
          <span class="panel-muted">{{ reports?.loaded ? count(reports.items.length) + ' 次压缩记录' : '会话压缩记录' }}</span>
          <button class="button compact" type="button" :disabled="reports?.loading" @click="emit('load-reports')">刷新报告</button>
        </div>
        <p v-if="reports?.error" class="error-text" role="alert">{{ reports.error }}</p>
        <p v-if="reports?.loading && !reports.items.length" class="panel-muted" role="status">正在加载压缩报告…</p>
        <p v-else-if="reports?.loaded && !reports.items.length" class="panel-muted">暂无压缩报告。执行立即压缩或等待会话触发自动压缩后，即可查看。</p>
        <ol v-if="report_items.length" class="report-list">
          <li v-for="report in report_items" :id="report.id === featuredReport ? 'current-compression-report' : undefined" :key="report.id" :tabindex="report.id === featuredReport ? -1 : undefined" class="panel-section compression-card report-card">
            <div class="panel-line">
              <h3>{{ report.id === featuredReport ? '本次压缩报告' : report_source(report) }}</h3>
              <span class="badge" :class="{ good: report.status === 'compressed', warning: report.status === 'fallback' }">{{ reportStatuses[report.status] ?? report.status }}</span>
            </div>
            <div class="panel-line panel-muted"><span>{{ method_name(report.method) }}</span><time :datetime="report.created_at">{{ timestamp(report.created_at) }}</time></div>
            <div class="record-meter"><span>压缩前</span><div class="bar before" aria-hidden="true"><span :style="{ width: report_width(report, report.before_tokens) }"></span></div><strong>{{ count(report.before_tokens) }}</strong></div>
            <div class="record-meter"><span>压缩后</span><div class="bar" aria-hidden="true"><span :style="{ width: report_width(report, report.after_tokens) }"></span></div><strong>{{ count(report.after_tokens) }}</strong></div>
            <p class="report-saving">节省 <strong>{{ count(report.saved_tokens) }}</strong> token<span v-if="Number.isFinite(report.savings_ratio)"> · {{ percentage.format(report.savings_ratio) }}</span></p>
            <details class="report-usage">
              <summary>模型用量 <span>{{ reported_tokens(report.usage?.total_tokens) }} token</span></summary>
              <dl class="token-list" aria-label="本次压缩模型用量">
                <dt>模型输入 token</dt><dd>{{ reported_tokens(report.usage?.input_tokens) }}</dd>
                <dt>模型输出 token</dt><dd>{{ reported_tokens(report.usage?.output_tokens) }}</dd>
                <dt>模型合计 token</dt><dd>{{ reported_tokens(report.usage?.total_tokens) }}</dd>
              </dl>
            </details>
            <p v-if="report.warning" class="panel-muted">{{ report.warning }}</p>
            <p v-if="report.llmlingua" class="panel-muted">本地分类器处理 {{ count(report.llmlingua.classifier_input_tokens) }} token · 保留 {{ count(report.llmlingua.retained_spans) }} 段 · 推理 {{ duration({ elapsed_ms: report.llmlingua.inference_ms }) }}</p>
            <div v-if="report.comparison || sources.get(report.message_id)?.run" class="record-actions">
              <button v-if="report.comparison" class="button compact" type="button" @click="open_report_comparison(report)">前后对比</button>
              <button v-if="sources.get(report.message_id)?.run" class="button quiet compact" type="button" @click="emit('report-trace', report.message_id)">查看本轮过程</button>
            </div>
            <p v-if="reportCompareError === report.id" class="error-text" role="alert">此记录的原话尚未加载完整。</p>
          </li>
        </ol>
      </template>

      <template v-else-if="panel === 'trace'">
        <p class="panel-muted">压缩方式 · {{ method_name(trace_method) }}</p>
        <p v-if="!run && !live" class="panel-muted">提交问题后可查看当轮过程。</p>
        <template v-else>
          <div class="panel-line trace-status">
            <span>{{ live ? '本轮进行中' : '本轮已完成' }}</span>
          </div>
          <dl v-if="first_delta != null || traceData?.total_ms != null || complete != null" class="token-list">
            <template v-if="first_delta != null">
              <dt>{{ live ? '首段正文（浏览器）' : '首段正文（服务端）' }}</dt><dd>{{ duration({ elapsed_ms: first_delta }) }}</dd>
            </template>
            <template v-if="traceData?.total_ms != null">
              <dt>保存前处理</dt><dd>{{ duration({ elapsed_ms: traceData.total_ms }) }}</dd>
            </template>
            <template v-if="complete != null">
              <dt>保存完成（服务端）</dt><dd>{{ duration({ elapsed_ms: complete }) }}</dd>
            </template>
          </dl>
          <div v-if="effectiveParams" class="run-params" aria-label="本轮生效参数">
            <span v-if="route !== 'chat'">top_k {{ effectiveParams.top_k }}</span>
            <span v-if="route !== 'chat'">改写 {{ effectiveParams.rewrite ? '开启' : '关闭' }}</span>
            <span>阈值 {{ count(effectiveParams.trigger_tokens) }}</span>
            <span>目标 {{ count(effectiveParams.target_tokens) }}</span>
            <span>保留 {{ effectiveParams.keep_turns }} 轮</span>
          </div>
          <details v-for="(block, index) in visibleBlocks" :key="block.key" class="trace-step" open>
            <summary><b aria-hidden="true">{{ index + 1 }}</b><span>{{ block.name }}</span><small>{{ duration(getStep(block.key)) }}</small></summary>
            <div class="trace-body">
              <template v-if="block.key === 'context'">
                <div v-if="context.before_tokens != null">
                  <p>历史 token · {{ count(context.before_tokens) }} → {{ count(context.after_tokens) }}</p>
                  <p>保留 {{ count(context.retained_turns) }} 轮完整问答</p>
                  <p v-if="compression_status === 'compressed'">已使用 {{ method_name(trace_method) }} 压缩历史</p>
                  <p v-if="compression_status === 'truncated'">已按近期窗口截断历史</p>
                  <p v-if="context.llmlingua" class="panel-muted">本地分类器处理 {{ count(context.llmlingua.classifier_input_tokens) }} token · 保留 {{ count(context.llmlingua.retained_spans) }} 段 · 推理 {{ duration({ elapsed_ms: context.llmlingua.inference_ms }) }}</p>
                  <p v-if="compression_status === 'fallback'">本轮使用压缩回退</p>
                  <p v-if="context.warning">{{ context.warning }}</p>
                  <p v-if="context.summary_truncated">摘要按预算裁剪了部分要点。</p>
                  <template v-if="trace_method === 'mem0' && context.mem0">
                    <p v-if="context.mem0.written != null">写入记忆 {{ count(context.mem0.written) }} 条<span v-if="context.mem0.write_ms != null"> · {{ duration({ elapsed_ms: context.mem0.write_ms }) }}</span></p>
                    <p v-if="context.mem0.recalled != null">召回记忆 {{ count(context.mem0.recalled) }} 条<span v-if="context.mem0.search_ms != null"> · {{ duration({ elapsed_ms: context.mem0.search_ms }) }}</span></p>
                    <p v-if="context.mem0.embedding_tokens_estimate != null">向量化估算 {{ count(context.mem0.embedding_tokens_estimate) }} token</p>
                  </template>
                </div>
                <p v-else>{{ live ? '正在准备会话历史。' : '本轮使用当时的会话历史。' }}</p>
              </template>
              <template v-else-if="block.key === 'route'">
                <p>{{ route ? routeName(route) : '正在判定问答路径。' }}</p>
                <p v-if="getStep('route').warning">{{ getStep('route').warning }}</p>
              </template>
              <template v-else-if="block.key === 'rewrite'">
                <p><strong>原问题</strong> {{ original || '—' }}</p>
                <p><strong>检索问题</strong> {{ rewritten || (live ? '等待改写' : original || '—') }}</p>
                <p v-if="getStep('rewrite').warning">{{ getStep('rewrite').warning }}</p>
              </template>
              <template v-else-if="block.key === 'retrieve'">
                <p v-if="live && !retrieved">等待检索结果。</p>
                <p v-else>召回 {{ count(retrieved?.length ?? 0) }} 条<span v-if="!live"> · 引用 {{ citations.length }} 条</span></p>
                <p v-if="getStep('retrieve').candidate_counts">
                  向量候选 {{ count(getStep('retrieve').candidate_counts.vector) }} 条 ·
                  BM25 候选 {{ count(getStep('retrieve').candidate_counts.bm25) }} 条 ·
                  去重后 {{ count(getStep('retrieve').candidate_counts.merged) }} 条
                  <span v-if="getStep('retrieve').rerank?.status === 'fallback'"> · 使用融合排序</span>
                </p>
                <p v-if="getStep('retrieve').embedding_input_tokens_estimate != null">向量检索输入估算 {{ count(getStep('retrieve').embedding_input_tokens_estimate) }} token</p>
                <button v-if="retrieved || (!live && route === 'knowledge')" class="button compact retrieval-link" type="button" @click="emit('panel', 'retrieval')">查看召回片段</button>
              </template>
              <template v-else>
                <p v-if="live">正在接收回答…</p>
                <p v-else-if="route === 'chat'">已生成普通回答。</p>
                <p v-else-if="!citations.length">本轮无文档引用。</p>
                <ul v-else class="trace-sources">
                  <li v-for="item in citations" :key="item.number">
                    <button class="button source-button" type="button" @click="emit('citation', item)">
                      <span>[{{ item.number }}] {{ documentName(item) }}<small v-if="location(item)">{{ location(item) }}</small></span>
                      <span v-if="citeStatus(item)" class="badge warning">{{ citeStatus(item) }}</span>
                    </button>
                  </li>
                </ul>
              </template>
            </div>
          </details>
          <section v-if="tokenRows.length" class="panel-section">
            <h3>模型用量</h3>
            <dl class="token-list"><template v-for="item in tokenRows" :key="item.name"><dt>{{ item.name }}</dt><dd>{{ item.value === null ? '未报告' : count(item.value) }}</dd></template></dl>
          </section>
        </template>
      </template>

      <template v-else-if="panel === 'retrieval'">
        <div class="panel-line">
          <span class="panel-muted">共 {{ count(source_items.length) }} 条<span v-if="!live"> · 回答引用 {{ count(citations.length) }} 条</span></span>
          <button v-if="run || live" class="button quiet compact" type="button" @click="emit('panel', 'trace')">本轮过程</button>
        </div>
        <p v-if="!source_items.length" class="panel-muted">{{ live && !retrieved ? '等待检索结果。' : '本轮暂无资料来源。' }}</p>
        <ol v-else class="retrieval-list">
          <li v-for="(item, index) in source_items" :key="item.chunk_id ?? index">
            <details class="retrieval-card" name="retrieved-chunks">
              <summary>
                <strong>{{ documentName(item) }}</strong><span class="badge" :class="{ good: !live && wasCited(item) }">{{ live ? '引用待确认' : wasCited(item) ? '已引用' : '已召回' }}</span>
                <span class="retrieval-meta panel-muted">
                  <span v-if="item.knowledge_base_name">{{ item.knowledge_base_name }}</span>
                  <span v-if="chunkLocation(item)">{{ chunkLocation(item) }}</span>
                  <span v-if="item.version_number != null">版本 {{ item.version_number }}</span>
                  <span v-if="citeStatus(item)" class="badge warning">{{ citeStatus(item) }}</span>
                </span>
                <span v-if="item.text || item.content" class="source-preview">{{ item.text || item.content }}</span>
              </summary>
              <div v-if="retrieved?.length" class="retrieval-meta panel-muted">
                <span>召回顺序 {{ index + 1 }}</span>
                <span v-if="Number.isFinite(item.score)">相似度 <b class="mono">{{ item.score.toFixed(3) }}</b></span>
              </div>
              <blockquote class="source-text">{{ item.text || item.content || '暂无保存的片段原文。' }}</blockquote>
            </details>
          </li>
        </ol>
      </template>

      <template v-else-if="panel === 'settings'">
        <p class="panel-muted">应用于本会话的后续提问</p>
        <form class="settings-form" @submit.prevent="submit" @input="settingsSaved = false; settingsError = ''">
          <fieldset :disabled="readonly">
            <legend>历史压缩 · {{ method_name(method) }}</legend>
            <div class="row preset-options">
              <button class="button compact" type="button" @click="reset">标准配置</button>
              <button class="button compact" type="button" @click="quick">快速触发</button>
            </div>
            <div class="budget" aria-hidden="true"><i :style="{ width: budgetFill + '%' }"></i><b :style="{ left: budgetTarget + '%' }"></b></div>
            <p class="panel-muted">当前历史 {{ count(memory?.history_tokens ?? 0) }} token</p>
            <div class="settings-grid">
              <label class="form-field">触发阈值 <span class="panel-muted">token</span><input v-model.number="settings.trigger_tokens" type="number" required min="200" max="50000"></label>
              <label class="form-field">压缩目标 <span class="panel-muted">token</span><input v-model.number="settings.target_tokens" type="number" required min="100" max="49999"></label>
            </div>
            <label class="form-field">优先保留最近问答 <span class="panel-muted">轮</span><input v-model.number="settings.keep_turns" type="number" required min="1" max="12"></label>
          </fieldset>
          <details v-if="knowledge_ids(conversation).length" class="compression-card settings-sources">
            <summary>资料检索</summary>
            <label class="form-field">召回片段上限 <span class="panel-muted">top_k</span><input v-model.number="settings.top_k" type="number" required min="1" max="20" :disabled="readonly"></label>
            <label class="check-field"><input v-model="settings.rewrite" type="checkbox" :disabled="readonly">启用追问改写</label>
          </details>
          <p v-if="settingsError" class="error-text" role="alert">{{ settingsError }}</p>
          <p v-if="settingsSaved" class="saved-text" role="status">已应用</p>
          <div class="settings-actions"><button class="button primary" type="submit" :disabled="readonly">应用参数</button></div>
        </form>
      </template>

      <template v-else-if="panel === 'citation' && citation">
        <section class="panel-section">
          <div class="panel-line">
            <h3>{{ citation.number != null ? '[' + citation.number + '] ' : '' }}{{ documentName(citation) }}</h3>
            <span v-if="citeStatus(citation)" class="badge warning">{{ citeStatus(citation) }}</span>
          </div>
          <p v-if="citation.knowledge_base_name || location(citation)" class="panel-muted">{{ [citation.knowledge_base_name, location(citation)].filter(Boolean).join(' · ') }}</p>
          <blockquote class="source-text">{{ citation.text || citation.content || '暂无原文片段。' }}</blockquote>
          <button v-if="citationBack" class="button" type="button" @click="emit('panel', citationBack)">返回{{ titles[citationBack] }}</button>
        </section>
      </template>

      <template v-else-if="panel === 'document'">
        <div v-if="preview.error" role="alert"><p class="error-text">{{ preview.error }}</p><button class="button" type="button" @click="emit('retry-preview')">重新加载</button></div>
        <p v-if="preview.loading" class="panel-muted" role="status">正在加载文档…</p>
        <template v-if="selectedDocument">
          <section class="panel-section">
            <div class="panel-line"><h3>{{ documentName(selectedDocument) }}</h3><span v-if="currentVersion" class="badge good">当前版本 v{{ currentVersion.number }}</span></div>
            <p v-if="latestVersion" class="panel-muted">最新 v{{ latestVersion.number }} · {{ latestVersion.status === 'failed' ? '处理失败' : stages[latestVersion.stage] }}</p>
            <p v-if="latestVersion?.error_message" class="error-text">{{ latestVersion.error_message }}</p>
            <blockquote v-if="selectedDocument.preview" class="source-text">{{ selectedDocument.preview }}</blockquote>
          </section>
          <section class="panel-section">
            <div class="panel-line"><h3>文档切片</h3><span class="badge">只读</span></div>
            <div class="metric-grid">
              <div><span>每片上限</span><strong>{{ count(selectedDocument.max_chunk_tokens ?? 512) }}</strong><small>token</small></div>
              <div><span>目标重叠</span><strong>{{ count(selectedDocument.chunk_overlap_tokens ?? 64) }}</strong><small>token</small></div>
              <div><span>片段数</span><strong>{{ count(selectedDocument.chunks?.length ?? 0) }}</strong><small>片</small></div>
            </div>
            <p v-if="!selectedDocument.chunks?.length" class="panel-muted">暂无可预览片段。</p>
            <details v-for="(chunk, index) in selectedDocument.chunks" :key="chunk.id ?? index" class="trace-step">
              <summary><b aria-hidden="true">{{ index + 1 }}</b><span>{{ location(chunk) || '片段 ' + (index + 1) }}</span><small>{{ count(chunk.token_count ?? chunk.tokens) }} token</small></summary>
              <blockquote class="source-text">{{ chunk.text || chunk.content }}</blockquote>
            </details>
          </section>
        </template>
      </template>

    </div>
    <comparison v-if="selected_comparison" :item="selected_comparison" @close="selected_comparison = null" @jump="emit('jump', $event)" />
  </aside>
</template>

<style scoped>
.inspector { background: #f7f9f8; border-color: #e1e9e4; }
.inspector-heading { min-height: 64px; padding: 12px 20px; border-color: #e7eeea; }
.inspector-heading h2 { color: #203d30; font-size: 16px; font-weight: 650; letter-spacing: .01em; }
.inspector-heading .button { min-width: 40px; min-height: 40px; border-radius: 8px; color: #6c8175; }
.inspector-tabs { padding: 0 20px; border-color: #e4ebe7; background: var(--header); }
.inspector-tabs button { min-height: 42px; font-size: 12px; }
.inspector-content { gap: 14px; padding: 18px 16px 28px; scrollbar-width: thin; scrollbar-color: #d1ddd5 transparent; }
.compression-card { gap: 12px; padding: 16px; border-color: #e0e9e3; border-radius: 12px; box-shadow: 0 2px 7px #1a403009; }
.compression-card h3 { color: #294537; font-size: 13px; font-weight: 650; }
.compression-card .badge { padding: 4px 8px; border-radius: 6px; font-size: 11px; font-weight: 600; }
.budget-card { gap: 14px; background: linear-gradient(160deg, #ffffff 55%, #f3f9f5 100%); }
.history-total { align-items: baseline; gap: 7px; }
.history-total strong { font-size: 30px; line-height: 1.15; letter-spacing: -.03em; }
.history-total .panel-muted { font-size: 12px; }
.budget-card .budget { height: 7px; background: #e7eee9; }
.budget-card .budget i { background: var(--accent); }
.budget-details { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; padding: 12px 0 0; border-top: 1px solid #eaf0ec; }
.usage-details { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.budget-details > div { display: grid; gap: 4px; min-width: 0; }
.budget-details span, .budget-footer { color: #71867a; font-size: 11px; }
.budget-details strong { color: #294537; font-size: 14px; font-weight: 650; font-variant-numeric: tabular-nums; }
.budget-details small { color: #71867a; font-size: 11px; font-weight: 400; }
.budget-footer { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.budget-footer .button { color: var(--accent); font-size: 11px; }
.memory-method { align-items: end; }
.memory-method label { flex: 1 1 115px; }
.memory-method select { width: 100%; }
.operation-card .memory-method select { min-height: 40px; margin-top: 0; border-color: #d9e5dd; border-radius: 8px; font-size: 13px; }
.operation-card .memory-method > .button { min-height: 40px; padding-inline: 10px; }
.operation-actions { padding-top: 4px; }
.operation-actions .button { min-height: 38px; padding-inline: 12px; font-size: 12px; }
.operation-card .panel-muted, .record-card .panel-muted { color: #71867a; font-size: 12px; line-height: 1.6; }
.saving-line { color: #71867a; font-size: 12px; }
.saving-line strong { color: var(--accent); font-variant-numeric: tabular-nums; }
.record-meter { grid-template-columns: 48px minmax(0, 1fr) minmax(5ch, auto); gap: 9px; color: #71867a; }
.record-meter .bar { height: 7px; border-radius: 5px; background: #edf2ee; }
.record-meter .bar span { border-radius: inherit; }
.record-meter .bar.before span { background: #9eb2a6; }
.record-actions select { min-height: 38px; border-color: #dce7df; font-size: 12px; }
.record-actions .button { border-radius: 8px; }
.stages-card { gap: 0; }
.stages-card > .panel-line { margin-bottom: 10px; }
.history-stage { position: relative; padding: 0 0 0 18px; border-left: 1px solid #dfebe3; margin-left: 5px; }
.history-stage::before { content: ''; position: absolute; top: 13px; left: -4px; width: 7px; height: 7px; border-radius: 50%; background: #bdcbc2; }
.history-stage.stage-done::before { background: #438b69; }
.history-stage.stage-running::before { background: #d39542; box-shadow: 0 0 0 3px #f8ebd9; }
.history-stage.stage-fallback::before, .history-stage.stage-error::before { background: #c77b48; }
.history-stage summary { min-height: 34px; align-items: center; gap: 6px; font-size: 12px; }
.history-stage summary::before { content: none; }
.history-stage summary strong { flex: 1 1 105px; color: #3d5748; font-weight: 550; }
.history-stage summary > span, .history-stage summary > small { color: #84958a; font-size: 11px; }
.history-stage summary::after { content: '⌄'; color: #8b9d91; font-size: 15px; }
.history-stage[open] summary::after { transform: rotate(180deg); }
.history-stage p { margin: 0 0 9px; color: #71867a; font-size: 12px; line-height: 1.6; }
.history-stage:last-of-type { border-left-color: transparent; }
.report-list { display: grid; gap: 12px; margin: 0; padding: 0; list-style: none; }
.report-card { gap: 10px; }
.report-card .panel-line.panel-muted { font-size: 11px; color: #819187; }
.report-saving { padding-top: 2px; color: var(--accent); font-size: 12px; font-variant-numeric: tabular-nums; }
.report-saving strong { font-size: 15px; }
.report-usage { padding: 9px 10px; border: 1px solid #e8efea; border-radius: 8px; background: #f8faf8; }
.report-usage summary { display: flex; align-items: center; justify-content: space-between; gap: 8px; cursor: pointer; list-style: none; color: #5d7366; font-size: 12px; }
.report-usage summary::-webkit-details-marker { display: none; }
.report-usage summary span { margin-left: auto; color: #71867a; font-variant-numeric: tabular-nums; }
.report-usage summary::after { content: '⌄'; color: #8b9d91; font-size: 15px; }
.report-usage[open] summary::after { transform: rotate(180deg); }
.report-usage .token-list { margin-top: 10px; padding-top: 10px; border-top: 1px solid #e5eee8; font-size: 12px; }
.report-card .record-actions .button { min-height: 38px; }
@media (max-width: 700px) { .inspector-heading { min-height: 56px; padding-inline: 16px; } .inspector-content { padding: 14px 14px 24px; } }
</style>
