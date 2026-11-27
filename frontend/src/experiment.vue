<script setup>
import { computed, nextTick, onUnmounted, reactive, ref, watch } from 'vue'
import { api } from './api.js'
import { count, defaults } from './formats.js'

const props = defineProps({ conversation: Object })

const demo_question = '这个活动的代号和当前预算是什么？请分行写「代号」和「预算」。'
const methods = {
  full: '完整历史',
  recent: '仅近期',
  rolling: '滚动摘要',
  mem0: 'Mem0',
  llmlingua: 'LLMLingua-2',
}
const statuses = { done: '完成', failed: '失败', unavailable: '不可用' }
const compression = { compressed: '已压缩', skipped: '未触发压缩', fallback: '压缩回退' }
const roles = { system: '系统', user: '用户', assistant: '助手', tool: '工具' }
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 })
const form = reactive({
  source: 'demo',
  question: demo_question,
  methods: Object.keys(methods),
  trigger_tokens: defaults.trigger_tokens,
  target_tokens: defaults.target_tokens,
  keep_turns: defaults.keep_turns,
})

const copied = computed(() => Boolean(props.conversation?.messages?.length))
const busy = ref(false)
const error = ref('')
const validation = ref('')
const outcome = ref(null)
const last = ref(null)
const selected = ref(null)
const dialog = ref(null)
const context_pane = ref(null)
const context_view = ref('input')
const incomplete = computed(() => outcome.value?.results.some(item => item.status !== 'done'))
const history = computed(() => outcome.value?.history_messages ?? [])
const origins = computed(() => {
  let round = 0
  return new Map(history.value.map((message, index) => {
    if (message.role === 'user') round++
    const role = roles[message.role] ?? message.role
    const label = [role, round && `第 ${round} 轮`, `第 ${index + 1} 条原消息`].filter(Boolean).join(' · ')
    return [message.id, { message, label }]
  }))
})
const summary_items = computed(() => {
  const points_by_id = new Map()
  return (selected.value?.summary_items ?? []).map(item => {
    const ids = item.source_message_ids ?? []
    const sources = ids.map(id => {
      const origin = origins.value.get(id)
      const can_highlight = origin && ids.length === 1 && selected.value.method === 'llmlingua'
      let parts = null
      if (can_highlight) {
        if (!points_by_id.has(id)) points_by_id.set(id, Array.from(origin.message.content))
        parts = source_parts(points_by_id.get(id), item)
      }
      return { id, origin, parts }
    })
    return { text: item.text, sources }
  })
})
const context_messages = computed(() => context_view.value === 'history' ? history.value : selected.value?.messages ?? [])
let controller

watch(() => form.source, source => {
  if (source === 'conversation' && form.question === demo_question) form.question = ''
  if (source === 'demo' && !form.question.trim()) form.question = demo_question
  validation.value = ''
})
watch(context_view, () => nextTick(() => context_pane.value?.scrollTo(0, 0)))

function source_parts(points, item) {
  const { source_start: start, source_end: end } = item
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start || end > points.length) return null
  const highlight = points.slice(start, end).join('')
  if (highlight !== item.text) return null
  return { before: points.slice(0, start).join(''), highlight, after: points.slice(end).join('') }
}

function milliseconds(value) {
  if (!Number.isFinite(value)) return '—'
  return value < 1000 ? count(Math.round(value)) + ' ms' : (value / 1000).toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + ' 秒'
}

function tokens(value) {
  return value == null ? '未报告' : count(value)
}

function history_use(value) {
  const original = outcome.value.history_tokens
  if (!Number.isFinite(value) || !original) return ''
  const delta = original - value
  if (!delta) return '与原历史相同'
  return `${delta > 0 ? '节省' : '增加'} ${percent.format(Math.abs(delta) / original)}`
}

function bar(value) {
  return Math.max(0, Math.min(100, value * 100 / Math.max(outcome.value.history_tokens, 1))) + '%'
}

async function run(snapshot) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  validation.value = ''
  outcome.value = null
  last.value = snapshot
  controller = new AbortController()
  const signal = controller.signal
  try {
    const data = await api.runExperiment(snapshot.payload, signal)
    if (!Array.isArray(data?.results)) throw new Error('服务未返回有效的实验结果。')
    outcome.value = data
  } catch (issue) {
    if (!signal.aborted) error.value = issue.message
  } finally {
    busy.value = false
    controller = null
  }
}

function submit() {
  if (form.source === 'conversation' && !copied.value) {
    validation.value = '请选择一段已有消息的会话。'
    return
  }
  if (!form.question.trim()) {
    validation.value = '请输入共同问题。'
    return
  }
  if (form.target_tokens >= form.trigger_tokens) {
    validation.value = '目标 token 必须小于触发阈值。'
    return
  }
  if (!form.methods.length) {
    validation.value = '至少选择一种方法。'
    return
  }
  const payload = { ...form, question: form.question.trim(), methods: [...form.methods] }
  if (form.source === 'conversation') payload.conversation_id = props.conversation.id
  const title = form.source === 'demo' ? '蓝杉预算更正' : (props.conversation.title || '当前会话')
  return run({ payload, title })
}

async function open(record) {
  selected.value = record
  context_view.value = 'input'
  await nextTick()
  dialog.value?.showModal()
}

onUnmounted(() => controller?.abort())
</script>

<template>
  <section class="experiment" aria-labelledby="experiment-title">
    <header class="experiment-heading">
      <h1 id="experiment-title">压缩实验</h1>
      <p>用同一份历史和问题，对比各方法的回答、上下文用量和耗时。</p>
    </header>

    <div class="experiment-grid">
      <form class="experiment-panel experiment-form" @submit.prevent="submit" @input="validation = ''">
        <h2>共同输入</h2>
        <fieldset class="common-fields" :disabled="busy">
          <label class="form-field">历史来源
            <select v-model="form.source">
              <option value="demo">黄金样例 · 蓝杉预算更正</option>
              <option value="conversation" :disabled="!copied">复制当前会话</option>
            </select>
          </label>
          <p v-if="form.source === 'conversation'" class="panel-muted">{{ copied ? `${conversation.title || '当前会话'} · ${count(conversation.messages.length)} 条消息。提交时读取该会话的原话。` : '请先选择一段已有消息的会话。' }}</p>
          <label class="form-field">共同问题
            <textarea v-model="form.question" rows="3" maxlength="24000" placeholder="输入每种方法都要回答的问题" required></textarea>
          </label>
          <div class="experiment-budgets">
            <label class="form-field">触发阈值<input v-model.number="form.trigger_tokens" type="number" min="200" max="50000" required></label>
            <label class="form-field">目标 token<input v-model.number="form.target_tokens" type="number" min="100" max="49999" required></label>
            <label class="form-field">保留轮数<input v-model.number="form.keep_turns" type="number" min="1" max="12" required></label>
          </div>
        </fieldset>

        <fieldset class="experiment-methods" :disabled="busy">
          <legend>对照方法</legend>
          <div>
            <label v-for="(label, key) in methods" :key="key" class="check-field">
              <input v-model="form.methods" type="checkbox" :value="key">{{ label }}
            </label>
          </div>
        </fieldset>
        <p v-if="validation" class="error-text" role="alert">{{ validation }}</p>
        <button type="submit" class="button primary" :disabled="busy">{{ busy ? '实验运行中…' : '运行实验' }}</button>
      </form>

      <section class="experiment-panel results-panel" aria-labelledby="experiment-results">
        <div class="panel-line"><h2 id="experiment-results">对照结果</h2><span v-if="outcome" class="panel-muted" role="status">{{ count(outcome.results.length) }} 种方法</span></div>

        <div v-if="busy" class="experiment-empty" role="status">
          <progress aria-label="实验运行中"></progress>
          <p>正在运行 {{ count(last.payload.methods.length) }} 种方法，请稍候。</p>
        </div>
        <div v-else-if="error" class="experiment-empty">
          <p class="error-text" role="alert">{{ error }}</p>
          <button class="button" type="button" @click="run(last)">重试</button>
        </div>
        <p v-else-if="!outcome" class="experiment-empty panel-muted">填写共同输入并运行实验，结果将显示在这里。</p>
        <template v-else>
          <div class="experiment-snapshot">
            <strong>{{ last.title }}</strong>
            <p class="experiment-question">{{ outcome.question }}</p>
            <p class="panel-muted">{{ count(outcome.history_message_count) }} 条原消息 · 历史 {{ count(outcome.history_tokens) }} token<span v-if="typeof outcome.should_compress === 'boolean'"> · {{ outcome.should_compress ? '超过阈值' : '阈值内' }}</span></p>
            <p class="panel-muted">阈值 {{ count(outcome.trigger_tokens ?? last.payload.trigger_tokens) }} · 目标 {{ count(outcome.target_tokens) }} token · 优先保留 {{ count(outcome.keep_turns) }} 轮</p>
            <details v-if="outcome.chat_model || outcome.snapshot_id" class="experiment-run-meta panel-muted">
              <summary>模型与样例标识</summary>
              <p v-if="outcome.chat_model">回答模型 {{ outcome.chat_model }}</p>
              <p v-if="outcome.auxiliary_model">辅助模型 {{ outcome.auxiliary_model }}</p>
              <p v-if="outcome.snapshot_id">样例标识 {{ outcome.snapshot_id }}</p>
            </details>
          </div>

          <ul v-if="outcome.results.length" class="experiment-list" role="list" aria-label="各方法的实验结果">
            <li v-for="result in outcome.results" :key="result.method" class="experiment-result">
              <div class="panel-line">
                <h3>{{ methods[result.method] ?? result.method }}</h3>
                <span v-if="result.check?.status === 'pass' || result.check?.status === 'fail'" class="badge" :class="result.check.status === 'pass' ? 'good' : 'warning'">{{ result.check.status === 'pass' ? '金标通过' : '金标未通过' }}</span>
                <span class="badge" :class="result.status === 'done' ? 'good' : 'warning'">{{ statuses[result.status] ?? result.status }}</span>
              </div>

              <template v-if="result.status === 'done'">
                <dl class="experiment-metrics">
                  <div>
                    <dt>历史上下文</dt><dd>{{ count(result.history_tokens) }} token</dd>
                    <div v-if="result.history_tokens != null" class="experiment-bar" aria-hidden="true"><span :style="{ width: bar(result.history_tokens) }"></span></div>
                    <small v-if="history_use(result.history_tokens)">{{ history_use(result.history_tokens) }}</small>
                  </div>
                  <div><dt>模型输入 token</dt><dd>{{ tokens(result.usage?.input_tokens) }}</dd><small>含压缩与回答</small></div>
                  <div><dt>首段 / 总耗时</dt><dd>{{ milliseconds(result.timing?.first_delta_ms) }} / {{ milliseconds(result.timing?.total_ms) }}</dd></div>
                </dl>
                <p v-if="!['full', 'recent'].includes(result.method) && compression[result.compression_status]" class="panel-muted">{{ compression[result.compression_status] }}</p>
                <p v-if="result.answer" class="experiment-answer">{{ result.answer }}</p>
                <button class="button compact" type="button" @click="open(result)">查看回答与上下文</button>
              </template>
              <template v-else>
                <p class="panel-muted">{{ result.error || '本方法没有可用的结果。' }}</p>
                <button v-if="result.messages?.length || result.timing || result.usage" class="button compact" type="button" @click="open(result)">查看本次运行详情</button>
              </template>
            </li>
          </ul>
          <p v-else class="experiment-empty panel-muted">本次没有返回方法结果。</p>
          <button v-if="incomplete || !outcome.results.length" class="button experiment-retry" type="button" @click="run(last)">重试</button>
        </template>
      </section>
    </div>

    <dialog ref="dialog" class="experiment-dialog" aria-labelledby="experiment-detail-title" @close="selected = null" @keydown.esc.stop>
      <template v-if="selected">
        <div class="dialog-heading">
          <h2 id="experiment-detail-title">{{ methods[selected.method] ?? selected.method }} · 回答与上下文</h2>
          <button type="button" class="button icon quiet" aria-label="关闭实验详情" autofocus @click="dialog.close()">×</button>
        </div>
        <div class="experiment-detail-grid">
          <section aria-label="实际回答" class="experiment-detail-pane" tabindex="0">
            <h3>实际回答</h3>
            <p v-if="selected.error" class="error-text">{{ selected.error }}</p>
            <pre v-if="selected.answer">{{ selected.answer }}</pre>
            <p v-else class="panel-muted">暂无回答。</p>
            <dl class="token-list experiment-detail-metrics">
              <dt>历史上下文 token</dt><dd>{{ count(selected.history_tokens) }}</dd>
              <dt>压缩大模型输入 / 输出 token</dt><dd>{{ tokens(selected.usage?.compression?.input_tokens) }} / {{ tokens(selected.usage?.compression?.output_tokens) }}</dd>
              <dt>回答输入 / 输出 token</dt><dd>{{ tokens(selected.usage?.answer?.input_tokens) }} / {{ tokens(selected.usage?.answer?.output_tokens) }}</dd>
              <dt>大模型合计 token</dt><dd>{{ tokens(selected.usage?.total_tokens) }}</dd>
              <template v-if="selected.compression_metrics?.model"><dt>本地压缩模型</dt><dd>{{ selected.compression_metrics.model }}</dd></template>
              <template v-if="selected.compression_metrics?.revision"><dt>本地分类器版本</dt><dd :title="selected.compression_metrics.revision">{{ selected.compression_metrics.revision.slice(0, 12) }}</dd></template>
              <template v-if="selected.compression_metrics?.classifier_input_tokens != null"><dt>分类器输入 token</dt><dd>{{ count(selected.compression_metrics.classifier_input_tokens) }}</dd></template>
              <template v-if="selected.compression_metrics?.inference_ms != null"><dt>分类器推理耗时</dt><dd>{{ selected.compression_metrics.inference_ms.toLocaleString('zh-CN') }} ms</dd></template>
              <template v-if="selected.compression_metrics?.recalled != null"><dt>记忆召回</dt><dd>{{ count(selected.compression_metrics.recalled) }} 条</dd></template>
              <dt>准备上下文</dt><dd>{{ milliseconds(selected.timing?.prepare_ms) }}</dd>
              <dt>方法开始到首段</dt><dd>{{ milliseconds(selected.timing?.first_delta_ms) }}</dd>
              <dt>请求回答模型到首段</dt><dd>{{ milliseconds(selected.timing?.answer_first_delta_ms) }}</dd>
              <dt>方法总耗时</dt><dd>{{ milliseconds(selected.timing?.total_ms) }}</dd>
            </dl>
            <div v-if="selected.check?.items?.length" class="experiment-check">
              <h3>金标核对</h3>
              <ul><li v-for="entry in selected.check.items" :key="entry.field">{{ entry.field }} · 期望 {{ entry.expected.join(' 或 ') }} · {{ entry.passed ? '通过' : '未通过' }}</li></ul>
            </div>
            <p v-else-if="selected.check?.status === 'not_applicable'" class="panel-muted">金标核对 · 不适用</p>
          </section>
          <section ref="context_pane" aria-label="实验上下文" class="experiment-detail-pane" tabindex="0">
            <div class="experiment-context-tabs" role="group" aria-label="上下文视图">
              <button class="button compact" type="button" :aria-pressed="context_view === 'input'" @click="context_view = 'input'">实际模型输入</button>
              <button v-if="history.length" class="button compact" type="button" :aria-pressed="context_view === 'history'" @click="context_view = 'history'">原始历史</button>
              <button v-if="selected.summary" class="button compact" type="button" :aria-pressed="context_view === 'summary'" @click="context_view = 'summary'">压缩要点</button>
            </div>
            <template v-if="context_view === 'summary'">
              <ol v-if="summary_items.length" class="experiment-messages">
                <li v-for="(item, index) in summary_items" :key="index">
                  <pre>{{ item.text }}</pre>
                  <details v-if="item.sources.length" class="experiment-run-meta">
                    <summary>查看会话原话（{{ count(item.sources.length) }}）</summary>
                    <div v-for="source in item.sources" :key="source.id" class="experiment-origin">
                      <template v-if="source.origin">
                        <p class="panel-muted">{{ source.origin.label }}</p>
                        <pre v-if="source.parts">{{ source.parts.before }}<mark>{{ source.parts.highlight }}</mark>{{ source.parts.after }}</pre>
                        <pre v-else>{{ source.origin.message.content }}</pre>
                      </template>
                      <p v-else class="panel-muted">这条原话暂无可用记录。</p>
                    </div>
                  </details>
                </li>
              </ol>
              <pre v-else>{{ selected.summary }}</pre>
            </template>
            <template v-else>
              <ol v-if="context_messages.length" class="experiment-messages">
                <li v-for="(message, index) in context_messages" :key="message.id ?? index">
                  <p class="panel-muted">{{ context_view === 'history' ? origins.get(message.id)?.label : `${index + 1} · ${roles[message.role] ?? message.role}` }}</p>
                  <pre>{{ message.content }}</pre>
                </li>
              </ol>
              <p v-else class="panel-muted">此结果未提供模型输入。</p>
            </template>
          </section>
        </div>
      </template>
    </dialog>
  </section>
</template>

<style scoped>
.experiment { height: 100%; overflow: auto; padding: clamp(14px, 3vw, 36px); }
.experiment-heading, .experiment-grid { max-width: 1140px; margin-inline: auto; }
.experiment-heading { margin-bottom: 18px; }
.experiment-heading h1 { font-size: clamp(22px, 2.5vw, 34px); line-height: 1.25; }
.experiment-heading p { margin-top: 6px; color: var(--muted); }
.experiment-grid { display: grid; grid-template-columns: minmax(248px, 330px) minmax(0, 1fr); align-items: start; gap: 14px; }
.experiment-panel { display: grid; gap: 13px; min-width: 0; padding: clamp(12px, 1.65vw, 20px); border: 1px solid var(--border); border-radius: 13px; background: var(--surface); }
.experiment-form fieldset { min-width: 0; margin: 0; padding: 0; border: 0; }
.common-fields { display: grid; gap: 11px; }
.common-fields textarea { width: 100%; min-height: 80px; margin-top: 4px; padding: 8px 10px; border: 1px solid var(--border); border-radius: 7px; background: var(--surface); resize: vertical; }
.experiment-budgets { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 7px; }
.experiment-budgets input { padding-inline: 6px; }
.experiment-methods legend { margin-bottom: 6px; font-weight: 650; }
.experiment-methods > div { display: flex; flex-wrap: wrap; gap: 6px; }
.experiment-methods label { min-height: 32px; padding: 4px 8px; border: 1px solid var(--border); border-radius: 7px; background: var(--canvas); }
.experiment-methods label:has(input:checked) { border-color: #b8d7ca; background: var(--surface-alt); }
.experiment-methods input { margin: 0; }
.experiment-empty { display: grid; justify-items: start; align-content: start; gap: 12px; min-height: 110px; padding: 14px; border: 1px dashed var(--border); border-radius: 9px; }
.experiment-empty progress { width: min(160px, 100%); accent-color: var(--accent); }
.experiment-snapshot { display: grid; gap: 3px; min-width: 0; padding: 9px 11px; border: 1px solid var(--border); border-radius: 8px; background: var(--canvas); overflow-wrap: anywhere; }
.experiment-run-meta summary { color: var(--accent); cursor: pointer; }
.experiment-question { white-space: pre-wrap; }
.experiment-list { display: grid; gap: 8px; margin: 0; padding: 0; list-style: none; }
.experiment-result { display: grid; justify-items: start; gap: 8px; min-width: 0; padding: 10px; border: 1px solid var(--border); border-radius: 9px; overflow-wrap: anywhere; }
.experiment-result > .panel-line { width: 100%; }
.experiment-metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; width: 100%; margin: 0; }
.experiment-metrics dt, .experiment-metrics small { color: var(--muted); font-size: 12px; }
.experiment-metrics dd { margin: 0; font-weight: 650; font-variant-numeric: tabular-nums; }
.experiment-bar { height: 4px; margin-block: 4px; overflow: hidden; border-radius: 2px; background: var(--surface-alt); }
.experiment-bar span { display: block; height: 100%; background: var(--accent); }
.experiment-answer { display: -webkit-box; overflow: hidden; -webkit-box-orient: vertical; -webkit-line-clamp: 2; white-space: pre-wrap; }
.experiment-retry { justify-self: start; }
.experiment-dialog { width: min(960px, calc(100% - 24px)); max-width: none; max-height: calc(100dvh - 24px); padding: 16px; border: 1px solid var(--border); border-radius: 11px; background: var(--header); color: var(--text); overflow: auto; }
.experiment-dialog::backdrop { background: rgb(16 39 31 / 40%); }
.experiment-detail-grid { display: grid; grid-template-columns: minmax(0, .8fr) minmax(0, 1.2fr); align-items: start; gap: 10px; margin-top: 8px; }
.experiment-detail-pane { display: grid; align-content: start; gap: 8px; min-width: 0; max-height: min(68vh, 40rem); overflow: auto; padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
.experiment-detail-pane pre { margin: 0; font: inherit; white-space: pre-wrap; overflow-wrap: anywhere; }
.experiment-context-tabs { position: sticky; top: -10px; z-index: 1; display: flex; flex-wrap: wrap; gap: 5px; padding-block: 4px; background: var(--surface); }
.experiment-context-tabs button[aria-pressed='true'] { border-color: var(--accent); background: var(--surface-alt); color: var(--accent); }
.experiment-detail-metrics dd { text-align: right; overflow-wrap: anywhere; }
.experiment-check ul { margin: 5px 0 0; padding-left: 1.3em; }
.experiment-messages { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; }
.experiment-messages li { padding: 7px; border: 1px solid var(--border); border-radius: 6px; background: var(--canvas); }
.experiment-origin { margin-top: 5px; padding: 6px 8px; border-left: 2px solid var(--border); background: var(--surface); }
.experiment-origin mark { background: #f5e5a3; color: #29240e; }

@media (max-width: 1000px) {
  .experiment-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 620px) {
  .experiment-detail-grid { grid-template-columns: minmax(0, 1fr); }
  .experiment-detail-pane { max-height: 44vh; }
  .experiment-metrics { gap: 6px; }
  .experiment-metrics dt, .experiment-metrics small { font-size: 11px; }
  .experiment-metrics dd { font-size: 13px; }
}
</style>
