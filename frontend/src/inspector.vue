<script setup>
import { computed, reactive, ref } from 'vue'
import { count, defaults, documentName, location } from './formats.js'

const props = defineProps({
  panel: { type: String, required: true },
  conversation: Object,
  trace: Object,
  stream: Object,
  citation: Object,
  citationBack: String,
  preview: Object,
  params: { type: Object, required: true },
  documents: { type: Array, required: true },
  documentsLoaded: Boolean,
})
const emit = defineEmits(['close', 'panel', 'apply-params', 'citation', 'retry-preview'])

const settings = reactive({ ...props.params })
const settingsError = ref('')
const settingsSaved = ref(false)

const titles = {
  memory: '记忆压缩',
  trace: 'RAG 过程',
  settings: '会话参数',
  citation: '引用原文',
  document: '文档详情',
  mem0: 'Mem0 策略预留',
}
const blocks = [
  { key: 'context', name: '会话上下文与压缩' },
  { key: 'rewrite', name: '追问改写' },
  { key: 'retrieve', name: '文档检索' },
  { key: 'answer', name: '生成回答' },
]
const stages = { queued: '等待处理', parsing: '解析与切片', embedding: '生成向量', indexing: '写入索引', complete: '索引就绪' }
const memory = computed(() => props.stream?.memory ?? props.conversation?.memory)
const covered = computed(() => {
  if (memory.value?.covered_message_id == null) return null
  const index = props.conversation?.messages?.findIndex(item => item.id === memory.value.covered_message_id) ?? -1
  return index < 0 ? '截至消息 #' + memory.value.covered_message_id : '第 1–' + (index + 1) + ' 条消息'
})
const run = computed(() => props.trace?.message?.run)
const live = computed(() => Boolean(props.stream && !run.value))
const traceData = computed(() => live.value ? props.stream.steps : run.value?.trace)
const effectiveParams = computed(() => live.value ? props.stream.params : run.value?.params)

function getStep(key) {
  if (Array.isArray(traceData.value)) return traceData.value.find(item => [item.step, item.stage, item.name, item.phase].includes(key)) || {}
  return traceData.value?.[key] || {}
}

const retrieved = computed(() => {
  const step = getStep('retrieve')
  const items = step.retrieved ?? step.results ?? step.hits ?? step.chunks ?? traceData.value?.retrieved
  return Array.isArray(items) ? items : []
})
const citations = computed(() => props.trace?.message?.citations ?? [])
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
  summary: '摘要', compression: '记忆压缩', rewrite: '改写', answer: '回答', total: '整轮合计',
}
const tokenRows = computed(() => {
  const explicit = run.value?.tokens || {}
  return Object.entries(explicit).flatMap(([key, value]) => {
    if (typeof value === 'number') return [{ name: tokenNames[key] || key, value }]
    if (!value || typeof value !== 'object') return []
    return Object.entries(value)
      .filter(([, amount]) => typeof amount === 'number')
      .map(([field, amount]) => ({ name: (tokenNames[key] || key) + ' ' + (tokenNames[field] || field), value: amount }))
  })
})

function duration(step) {
  const value = step.duration_ms ?? step.elapsed_ms ?? step.ms
  return value == null ? '—' : count(Math.round(value)) + ' ms'
}

function citeStatus(citation) {
  const status = citation.status
  if (['removed', 'deleted'].includes(status)) return '已移出'
  const document = props.documents.find(item => item.id === citation.document_id)
  if (props.documentsLoaded && citation.document_id != null && !document) return '已移出'
  const current = document?.current_version
  if (current && citation.version_id != null && citation.version_id !== current.id) return '旧版'
  if (['old', 'outdated', 'superseded', 'previous'].includes(status)) return '旧版'
  return ''
}

function submit() {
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
</script>

<template>
  <aside class="inspector" :aria-label="titles[panel]">
    <div class="inspector-heading">
      <h2>{{ titles[panel] }}</h2>
      <button class="button icon quiet" type="button" aria-label="关闭详情" @click="emit('close')">×</button>
    </div>

    <nav v-if="panel === 'memory' || panel === 'trace'" class="inspector-tabs" aria-label="问答详情">
      <button type="button" :aria-pressed="panel === 'memory'" @click="emit('panel', 'memory')">压缩详情</button>
      <button type="button" :aria-pressed="panel === 'trace'" @click="emit('panel', 'trace')">RAG 过程</button>
    </nav>

    <div class="inspector-content">
      <template v-if="panel === 'memory'">
        <p v-if="!conversation" class="panel-muted">选择会话后查看记忆。</p>
        <template v-else>
          <div class="panel-line">
            <span>当前历史 <b>{{ count(stream?.history_tokens ?? memory?.history_tokens ?? 0) }}</b> token</span>
            <span class="badge" :class="{ good: memory?.compressions }">{{ memory?.compressions ? '已压缩 ' + memory.compressions + ' 次' : '尚未压缩' }}</span>
          </div>
          <section class="panel-section">
            <h3>最近一次压缩</h3>
            <div class="metric-grid">
              <div><span>压缩前</span><strong>{{ count(memory?.compressions ? memory.before_tokens : null) }}</strong><small>token</small></div>
              <div><span>压缩后</span><strong>{{ count(memory?.compressions ? memory.after_tokens : null) }}</strong><small>token</small></div>
              <div><span>保留问答</span><strong>{{ count(memory?.compressions ? memory.retained_turns : null) }}</strong><small>轮</small></div>
            </div>
          </section>
          <section class="panel-section">
            <div class="panel-line"><h3>当前摘要</h3><span class="badge">只读</span></div>
            <p class="panel-muted">覆盖范围 · {{ covered || '暂无' }}</p>
            <blockquote v-if="memory?.summary" class="source-text">{{ memory.summary }}</blockquote>
            <p v-else class="panel-muted">超过 {{ count(params.trigger_tokens) }} token 后，发送下一条问题时尝试生成摘要。</p>
          </section>
        </template>
      </template>

      <template v-else-if="panel === 'trace'">
        <div class="panel-line"><span class="panel-muted">记忆策略 · 滚动摘要</span><button class="button quiet compact" type="button" @click="emit('panel', 'mem0')">Mem0 流程</button></div>
        <p v-if="!run && !live" class="panel-muted">提交问题后可查看当轮过程。</p>
        <template v-else>
          <div class="panel-line trace-status">
            <span>{{ live ? '本轮进行中' : '本轮已完成' }}</span>
            <small v-if="traceData?.total_ms != null" class="mono">总耗时 {{ duration({ elapsed_ms: traceData.total_ms }) }}</small>
          </div>
          <div v-if="effectiveParams" class="run-params" aria-label="本轮生效参数">
            <span>top_k {{ effectiveParams.top_k }}</span>
            <span>改写 {{ effectiveParams.rewrite ? '开启' : '关闭' }}</span>
            <span>阈值 {{ count(effectiveParams.trigger_tokens) }}</span>
            <span>目标 {{ count(effectiveParams.target_tokens) }}</span>
            <span>保留 {{ effectiveParams.keep_turns }} 轮</span>
          </div>
          <details v-for="(block, index) in blocks" :key="block.key" class="trace-step" open>
            <summary><b aria-hidden="true">{{ index + 1 }}</b><span>{{ block.name }}</span><small>{{ duration(getStep(block.key)) }}</small></summary>
            <div class="trace-body">
              <template v-if="block.key === 'context'">
                <div v-if="getStep('context').before_tokens != null">
                  <p>历史 token · {{ count(getStep('context').before_tokens) }} → {{ count(getStep('context').after_tokens) }}</p>
                  <p>保留 {{ count(getStep('context').retained_turns) }} 轮完整问答</p>
                  <p v-if="['compressed', 'fallback'].includes(getStep('context').compression_status ?? getStep('context').status)">{{ (getStep('context').compression_status ?? getStep('context').status) === 'compressed' ? '已生成新摘要' : '本轮使用压缩回退' }}</p>
                </div>
                <p v-else>{{ live ? '正在准备会话历史。' : '本轮使用当时的会话历史。' }}</p>
              </template>
              <template v-else-if="block.key === 'rewrite'">
                <p><strong>原问题</strong> {{ original || '—' }}</p>
                <p><strong>检索问题</strong> {{ rewritten || (live ? '等待改写' : original || '—') }}</p>
                <p v-if="getStep('rewrite').warning">{{ getStep('rewrite').warning }}</p>
              </template>
              <template v-else-if="block.key === 'retrieve'">
                <p>召回 {{ count(getStep('retrieve').count ?? retrieved.length) }} 条 · 引用 {{ citations.length }} 条</p>
                <ul v-if="retrieved.length" class="trace-sources">
                  <li v-for="(item, position) in retrieved" :key="position">
                    <button class="button source-button" type="button" @click="emit('citation', item)">
                      <span>{{ documentName(item) }}<small v-if="location(item)">{{ location(item) }}</small></span>
                      <span v-if="item.cited" class="badge good">已引用</span>
                      <span v-else-if="typeof item.score === 'number'" class="mono">{{ item.score.toFixed(3) }}</span>
                    </button>
                  </li>
                </ul>
              </template>
              <template v-else>
                <p v-if="live">正在接收回答…</p>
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
            <dl class="token-list"><template v-for="item in tokenRows" :key="item.name"><dt>{{ item.name }}</dt><dd>{{ count(item.value) }}</dd></template></dl>
          </section>
        </template>
      </template>

      <template v-else-if="panel === 'settings'">
        <div class="panel-line"><span class="panel-muted">应用于本会话的后续提问</span><button class="button compact" type="button" @click="emit('panel', 'mem0')">Mem0 预留</button></div>
        <form class="settings-form" @submit.prevent="submit" @input="settingsSaved = false; settingsError = ''">
          <fieldset>
            <legend>知识检索</legend>
            <label class="form-field">召回片段上限 <span class="panel-muted">top_k</span><input v-model.number="settings.top_k" type="number" required min="1" max="20"></label>
            <label class="check-field"><input v-model="settings.rewrite" type="checkbox">启用追问改写</label>
          </fieldset>
          <fieldset>
            <legend>滚动摘要</legend>
            <div class="budget" aria-hidden="true"><i :style="{ width: budgetFill + '%' }"></i><b :style="{ left: budgetTarget + '%' }"></b></div>
            <p class="panel-muted">当前历史 {{ count(memory?.history_tokens ?? 0) }} token</p>
            <div class="settings-grid">
              <label class="form-field">触发阈值 <span class="panel-muted">token</span><input v-model.number="settings.trigger_tokens" type="number" required min="200" max="50000"></label>
              <label class="form-field">压缩目标 <span class="panel-muted">token</span><input v-model.number="settings.target_tokens" type="number" required min="100" max="49999"></label>
            </div>
            <label class="form-field">优先保留最近问答 <span class="panel-muted">轮</span><input v-model.number="settings.keep_turns" type="number" required min="1" max="12"></label>
          </fieldset>
          <p v-if="settingsError" class="error-text" role="alert">{{ settingsError }}</p>
          <p v-if="settingsSaved" class="saved-text" role="status">已应用</p>
          <div class="settings-actions"><button class="button" type="button" @click="reset">恢复默认</button><button class="button primary" type="submit">应用参数</button></div>
        </form>
      </template>

      <template v-else-if="panel === 'citation' && citation">
        <section class="panel-section">
          <div class="panel-line">
            <h3>{{ citation.number != null ? '[' + citation.number + '] ' : '' }}{{ documentName(citation) }}</h3>
            <span v-if="citeStatus(citation)" class="badge warning">{{ citeStatus(citation) }}</span>
          </div>
          <p v-if="location(citation)" class="panel-muted">{{ location(citation) }}</p>
          <blockquote class="source-text">{{ citation.text || citation.content || '暂无原文片段。' }}</blockquote>
          <button v-if="citationBack" class="button" type="button" @click="emit('panel', citationBack)">返回 RAG 过程</button>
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

      <template v-else-if="panel === 'mem0'">
        <section class="panel-section">
          <div class="panel-line"><h3>会话记忆对照</h3><span class="badge warning">未接入</span></div>
          <p class="panel-muted">当前问答使用滚动摘要。</p>
          <ol class="mem0-flow">
            <li><strong>召回会话记忆</strong><small>未执行</small></li>
            <li><strong>筛选并注入有效条件</strong><small>未执行</small></li>
            <li><strong>改写问题与检索文档</strong><small>未执行</small></li>
          </ol>
          <div class="settings-actions"><button class="button" type="button" @click="emit('panel', 'trace')">查看 RAG 过程</button><button class="button" type="button" @click="emit('panel', 'settings')">返回会话参数</button></div>
        </section>
      </template>
    </div>
  </aside>
</template>
