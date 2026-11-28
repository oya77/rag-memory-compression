<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { answerRoute, count, knowledge_ids, method_name, reported_tokens, retrievedChunks, routeName, traceStep } from './formats.js'

const props = defineProps({
  conversation: Object,
  knowledgeLabel: String,
  knowledgeState: String,
  params: { type: Object, required: true },
  stream: Object,
  loading: Boolean,
  busy: Boolean,
  error: String,
  retryLabel: String,
  memoryOpen: Boolean,
})

const emit = defineEmits(['ask', 'memory', 'params', 'reports', 'trace', 'retrieval', 'citation', 'compare', 'create', 'refresh'])
const transcript = ref(null)
const draft = ref('')
const submitted = ref(null)
const highlighted = ref(null)

const phases = {
  started: '正在准备问答',
  context: '正在整理会话上下文',
  compress: '正在压缩会话历史',
  history_check: '正在检查历史预算',
  history_split: '正在整理近期原文',
  history_compress: '正在处理会话记忆',
  history_assemble: '正在组装历史上下文',
  history_save: '正在保存本轮问答',
  route: '正在判断是否需要检索资料',
  rewrite: '正在处理追问改写',
  retrieve: '正在检索文档',
  answer: '正在生成回答',
}

const stream = computed(() => {
  if (!props.conversation || props.conversation.id !== props.stream?.conversation_id) return null
  return props.stream
})
const archived = computed(() => props.knowledgeState === 'archived' || props.conversation?.archived)
const libraryUnavailable = computed(() => props.knowledgeState === 'unavailable')
const usage = computed(() => props.conversation?.token_usage)
const sending = computed(() => props.busy || Boolean(stream.value))
const phase = computed(() => phases[stream.value?.phase] || phases.started)
const currentRoute = computed(() => stream.value?.steps?.route?.route)
const liveRetrieved = computed(() => currentRoute.value === 'chat' ? null : retrievedChunks(stream.value?.steps))
const memory = computed(() => stream.value?.memory ?? props.conversation?.memory)
const tokens = computed(() => stream.value?.history_tokens ?? memory.value?.history_tokens ?? null)
const trigger = computed(() => props.params.trigger_tokens)
const compressions = computed(() => memory.value?.compressions ?? 0)
const pending = computed(() => !sending.value && !archived.value && !libraryUnavailable.value && tokens.value > trigger.value)
const compression = computed(() => {
  if (props.conversation?.compression_method === 'full') return '完整保留'
  if (props.conversation?.compression_method === 'recent') return '近期窗口'
  if (stream.value?.phase === 'compress' || (stream.value?.steps?.history_compress?.status === 'running' && stream.value?.steps?.history_check?.should_compress)) return '压缩中'
  if (stream.value?.steps?.context?.compression_status === 'compressed') return '本轮已压缩'
  if (stream.value?.steps?.context?.compression_status === 'fallback') return '本轮压缩回退'
  if (stream.value?.phase === 'context' && tokens.value > trigger.value) return '压缩中'
  if (pending.value) return '下一轮压缩'
  if (compressions.value) return `已压缩 ${count(compressions.value)} 次`
  return '尚未压缩'
})

const turns = computed(() => {
  const result = []
  for (const message of props.conversation?.messages ?? []) {
    if (message.role === 'user') {
      result.push({ id: message.id, question: message })
      continue
    }
    if (message.role !== 'assistant') continue
    const route = answerRoute(message.run)
    const chunks = route === 'chat' ? null : retrievedChunks(message.run?.trace)
    const context = traceStep(message.run?.trace, 'context')
    const compressed = ['compressed', 'truncated'].includes(context?.compression_status ?? context?.status) ? context : null
    const details = { answer: message, route, compressed, retrievedCount: chunks?.length ?? (route === 'knowledge' ? 0 : null) }
    const previous = result.at(-1)
    if (previous?.question && !previous.answer) {
      Object.assign(previous, details)
    } else {
      result.push({ id: message.id, ...details })
    }
  }
  return result
})

function answerParts(message) {
  const citations = new Map((message.citations ?? []).map(source => [Number(source.number), source]))
  const markers = /(\[\d+\]|【\d+】|［\d+］)/g
  return (message.content ?? '').split(/(\*\*[^*\n]+\*\*)/g).flatMap((part, index) => {
    const bold = index % 2 === 1
    const content = bold ? part.slice(2, -2) : part
    return content.split(markers).map((text, index) => ({
      text,
      bold,
      citation: index % 2 === 1 ? citations.get(Number(text.slice(1, -1))) : undefined,
    }))
  })
}

function send() {
  const question = draft.value.trim()
  if (!question || archived.value || libraryUnavailable.value || sending.value || props.loading || !props.conversation) return
  submitted.value = { id: props.conversation.id, question }
  draft.value = ''
  emit('ask', question)
}

function handleEnter(event) {
  if (event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  send()
}

function jump(id) {
  const target = transcript.value?.querySelector(`[data-message-id="${id}"]`)
  if (!target) return
  highlighted.value = id
  target.focus({ preventScroll: true })
  target.scrollIntoView({ block: 'center', inline: 'nearest' })
}

defineExpose({ jump })

watch(() => props.conversation?.id, () => {
  draft.value = ''
  submitted.value = null
  highlighted.value = null
})

watch(() => props.error, error => {
  if (error && !draft.value && submitted.value && submitted.value.id === props.conversation?.id) {
    draft.value = submitted.value.question
    submitted.value = null
  }
})

watch(
  [() => props.conversation?.id, () => turns.value.length, () => stream.value?.text, () => Boolean(stream.value)],
  ([id, , , active], [previousId, , , previousActive], onCleanup) => {
    const view = transcript.value
    if (!view) return
    const nearBottom = view.scrollHeight - view.scrollTop - view.clientHeight < 100
    if (id !== previousId || (active && !previousActive) || nearBottom) {
      const frame = requestAnimationFrame(() => { view.scrollTop = view.scrollHeight })
      onCleanup(() => cancelAnimationFrame(frame))
    }
    if (previousActive && !active && !props.error) submitted.value = null
  },
)

onMounted(() => {
  const view = transcript.value
  if (view) view.scrollTop = view.scrollHeight
})
</script>

<template>
  <section class="chat" aria-label="会话">
    <header v-if="conversation" class="conversation-heading">
      <div class="conversation-title">
        <h1>{{ conversation.title || '新会话' }}</h1>
        <div class="conversation-meta">
          {{ knowledge_ids(conversation).length ? '知识库 · ' + knowledgeLabel : '普通会话' }} · {{ method_name(conversation.compression_method) }}
        </div>
      </div>
      <div class="chat-controls">
        <button class="history" type="button" :aria-expanded="memoryOpen" :aria-label="`历史压缩，历史 ${count(tokens)} token，触发阈值 ${count(trigger)} token，${compression}`" @click="emit('memory')">
          <span class="history-label">历史压缩</span>
          <span class="history-tokens">
            <strong>{{ count(tokens) }}</strong>
            <span> / {{ count(trigger) }} token</span>
          </span>
          <span class="compression" :class="{ compressed: compressions, pending }">{{ compression }}</span>
        </button>
        <button v-if="!memoryOpen" type="button" class="button settings" @click="emit('params')">
          <span class="sliders" aria-hidden="true"></span>参数
        </button>
        <button type="button" class="button settings" @click="emit('reports')">压缩报告</button>
      </div>
      <section class="usage-summary" aria-label="累计模型用量">
        <strong>累计模型用量 <span class="panel-muted">token</span></strong>
        <dl>
          <div><dt>输入</dt><dd>{{ reported_tokens(usage?.input_tokens) }}</dd></div>
          <div><dt>输出</dt><dd>{{ reported_tokens(usage?.output_tokens) }}</dd></div>
          <div><dt>合计</dt><dd>{{ reported_tokens(usage?.total_tokens) }}</dd></div>
        </dl>
        <small v-if="usage?.unknown_runs > 0" class="panel-muted">{{ count(usage.unknown_runs) }} 次用量未完整报告，以上为已知用量。</small>
      </section>
    </header>

    <div ref="transcript" class="transcript" :aria-busy="loading">
      <div class="transcript-content">
        <div v-if="error" class="chat-error" role="alert">
          <span>{{ error }}</span>
          <button type="button" class="button" :disabled="loading || sending" @click="emit('refresh')">{{ retryLabel }}</button>
        </div>

        <p v-if="loading && !conversation" class="empty" role="status">正在加载会话…</p>
        <div v-else-if="!conversation && !error" class="empty welcome">
          <h1>开始会话</h1>
          <p>先新建会话并选择要查询的知识库。</p>
          <button type="button" class="button" :disabled="sending" @click="emit('create')">＋ 新建会话</button>
        </div>

        <template v-if="conversation">
          <p v-if="loading" class="empty" role="status">正在加载会话…</p>
          <div v-else-if="!turns.length && !stream && !error" class="empty welcome-actions">
            <p v-if="archived">此会话暂无问答记录。</p>
            <p v-else>输入消息开始对话。历史超出阈值后，下一轮提问会触发压缩。</p>
          </div>

          <article v-for="turn in turns" :key="turn.id" class="turn">
            <div v-if="turn.question" class="user-line">
              <div class="user-bubble" :class="{ 'message-highlight': highlighted === turn.question.id }" :data-message-id="turn.question.id" tabindex="-1">{{ turn.question.content }}</div>
            </div>
            <div v-if="turn.answer" class="answer" :class="{ 'message-highlight': highlighted === turn.answer.id }" :data-message-id="turn.answer.id" tabindex="-1">
              <span class="assistant-mark" aria-hidden="true">✦</span>
              <span class="answer-label">{{ routeName(turn.route) }}</span>
              <div class="answer-text"><template v-for="(part, index) in answerParts(turn.answer)" :key="index"><button
                    v-if="part.citation"
                    type="button"
                    class="source-marker"
                    :aria-label="`查看引用 ${part.citation.number}`"
                    @click="emit('citation', part.citation, turn.answer.id)"
                  >{{ part.citation.number }}</button><strong v-else-if="part.bold">{{ part.text }}</strong><template v-else>{{ part.text }}</template></template></div>
              <div v-if="turn.answer.run || turn.answer.citations?.length" class="answer-tools">
                <button
                  v-if="turn.retrievedCount != null || turn.answer.citations?.length"
                  type="button"
                  class="button compact retrieval-button"
                  @click="emit('retrieval', { message: turn.answer, question: turn.question?.content ?? '' })"
                >资料来源（{{ turn.retrievedCount ?? turn.answer.citations.length }}）</button>
                <button
                  v-if="turn.answer.run"
                  type="button"
                  class="trace-button"
                  @click="emit('trace', { message: turn.answer, question: turn.question?.content ?? '' })"
                >本轮过程</button>
              </div>
              <div v-if="turn.compressed" class="turn-compression">
                <span class="badge good">{{ turn.compressed.status === 'truncated' ? '已应用近期窗口' : '已完成历史压缩' }}</span>
                <button v-if="turn.compressed.comparison" class="button compact quiet" type="button" @click="emit('compare', turn.answer.id)">查看前后对比</button>
              </div>
            </div>
          </article>

          <article v-if="stream" class="turn">
            <div class="user-line"><div class="user-bubble">{{ stream.question }}</div></div>
            <div class="answer">
              <span class="assistant-mark" aria-hidden="true">✦</span>
              <span class="answer-label">{{ routeName(currentRoute) }}</span>
              <div v-if="stream.text" class="answer-text">{{ stream.text }}<span class="stream-caret" aria-hidden="true"></span></div>
              <p v-else class="stream-stage">{{ phase }}…</p>
              <div class="answer-tools">
                <button v-if="liveRetrieved" type="button" class="button compact retrieval-button" @click="emit('retrieval', null)">资料来源（{{ liveRetrieved.length }}）</button>
                <button type="button" class="trace-button" @click="emit('trace', null)">本轮过程</button>
              </div>
            </div>
          </article>
        </template>
      </div>
    </div>

    <form v-if="conversation" class="composer" @submit.prevent="send">
      <div class="composer-frame">
        <textarea
          v-model="draft"
          aria-label="输入问题"
          rows="2"
          maxlength="24000"
          :placeholder="archived ? '恢复后可继续提问' : libraryUnavailable ? '正在检查知识库状态' : '输入你的问题…'"
          :disabled="archived || libraryUnavailable || loading"
          @keydown.enter="handleEnter"
        ></textarea>
        <div class="composer-actions">
          <span class="composer-hint" role="status">{{ stream ? `${phase}…` : sending ? '正在处理问答…' : archived ? '归档期间可回看历史问答' : libraryUnavailable ? '知识库未就绪' : 'Enter 发送 · Shift + Enter 换行' }}</span>
          <button class="button primary send" type="submit" :disabled="!draft.trim() || archived || libraryUnavailable || sending || loading">
            {{ stream ? '回答中' : '发送' }} <span v-if="!stream" aria-hidden="true">↑</span>
          </button>
        </div>
      </div>
    </form>
  </section>
</template>

<style scoped>
.chat {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  min-width: 0;
  --chat-inline: clamp(20px, 3vw, 48px);
}

.chat-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 7px;
}

.history, .settings {
  min-height: 38px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.history {
  flex-wrap: wrap;
  padding: 7px 11px;
  border: 1px solid #d8e9df;
  border-radius: 8px;
  color: var(--muted);
  background: #eff6f2;
  transition: border-color 140ms ease, background-color 140ms ease;
}

.history:hover { border-color: #b3d1bf; background: #e8f2eb; }
.settings { border-color: #e2eae5; border-radius: 8px; padding-inline: 12px; color: #526a5d; }
.history-label { color: var(--accent); font-weight: 650; }
.history-tokens { font-variant-numeric: tabular-nums; }
.history-tokens strong { color: var(--text); }
.compression { color: var(--muted); }
.compression.compressed { color: var(--good); }
.compression.pending { color: var(--warning); }
.sliders {
  width: 13px;
  height: 12px;
  background:
    radial-gradient(circle, currentcolor 2px, transparent 2.4px) 1px -2px / 7px 8px no-repeat,
    radial-gradient(circle, currentcolor 2px, transparent 2.4px) 6px 4px / 7px 8px no-repeat,
    linear-gradient(currentcolor, currentcolor) 0 2px / 13px 1px no-repeat,
    linear-gradient(currentcolor, currentcolor) 0 8px / 13px 1px no-repeat;
}

.transcript { flex: 1 1 auto; overflow-y: auto; min-height: 0; scrollbar-gutter: stable; padding: 28px var(--chat-inline) 18px; background: #fbfcfb; scrollbar-width: thin; scrollbar-color: #d1ddd5 transparent; }
.transcript-content, .composer-frame { max-width: 800px; margin: 0 auto; }
.message-highlight { outline: 2px solid var(--accent); outline-offset: 3px; border-radius: 6px; }
.conversation-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 18px;
  padding: 18px var(--chat-inline) 15px;
  border-bottom: 1px solid #e7eeea;
  background: var(--header);
}
.conversation-title { min-width: 0; flex: 1 1 210px; }
.conversation-meta { color: #728579; font-size: 12px; overflow-wrap: anywhere; }
.usage-summary { display: flex; flex: 1 1 100%; align-items: center; flex-wrap: wrap; gap: 6px 16px; color: #718479; font-size: 11px; }
.usage-summary strong { color: #62766a; font-weight: 600; }
.usage-summary dd { color: #354e40; }
.usage-summary dl { display: flex; flex-wrap: wrap; gap: 4px 14px; margin: 0; }
.usage-summary dl div { display: flex; align-items: baseline; gap: 4px; }
.usage-summary dd { margin: 0; font-variant-numeric: tabular-nums; }
.usage-summary small { font-size: 11px; }
.conversation-heading h1, .welcome h1 { margin: 0 0 5px; font-size: clamp(19px, 1.5vw, 23px); letter-spacing: -.02em; overflow-wrap: anywhere; line-height: 1.3; }
.empty { color: var(--muted); border-top: 1px solid var(--border); padding-top: 14px; }
.welcome { margin-top: clamp(18px, 9vh, 120px); border-top: 0; }
.welcome h1 { color: var(--text); }
.welcome p { margin-block: 10px 16px; }
.welcome-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.chat-error { display: flex; align-items: center; gap: 10px; justify-content: space-between; flex-wrap: wrap; padding: 10px 12px; margin-bottom: 16px; color: var(--danger); border: 1px solid var(--border); border-radius: 6px; background: var(--surface); overflow-wrap: anywhere; }

.turn { margin-bottom: 32px; }
.turn + .turn { padding-top: 0; }
.user-line { display: flex; justify-content: flex-end; margin-bottom: 20px; }
.user-bubble { max-width: min(88%, 610px); padding: 11px 16px; border: 1px solid #d9e8df; border-radius: 14px 14px 4px 14px; background: #edf5f0; color: #243d30; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.answer { position: relative; padding-left: 42px; min-width: 0; overflow-wrap: anywhere; }
.assistant-mark { position: absolute; top: 0; left: 0; display: grid; place-items: center; width: 29px; height: 29px; color: var(--accent); border: 1px solid #d8e9df; border-radius: 9px; background: #edf5f0; font: 700 13px / 1 ui-monospace, monospace; }
.answer-label { color: #637a6d; font-size: 12px; font-weight: 600; display: block; margin-bottom: 9px; padding-top: 4px; }
.answer-text { max-width: 76ch; color: #243b2e; font-size: 14px; line-height: 1.85; white-space: pre-wrap; }
.trace-button, .source-marker { color: var(--accent); }
.source-marker { background: var(--surface-alt); border: 1px solid var(--border); }
.source-marker { display: inline-grid; place-items: center; min-width: 22px; min-height: 22px; padding: 0 4px; margin: 0 2px; vertical-align: baseline; border-radius: 4px; font: 700 11px / 1 ui-monospace, monospace; }
.answer-tools, .turn-compression { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; margin-top: 10px; }
.turn-compression { margin-left: 0; }
.retrieval-button { color: #5d7868; border-color: #e1eae4; background: #fff; }
.source-marker:hover { border-color: var(--accent); }
.trace-button { display: inline-flex; align-items: center; gap: 5px; min-height: 30px; padding: 2px 6px; border: 1px solid transparent; border-radius: 5px; background: transparent; font-size: 12px; }
.trace-button:hover { background: var(--surface-alt); border-color: var(--border); }
.stream-stage { margin: 6px 0; color: var(--muted); font-size: 13px; }
.stream-caret { display: inline-block; width: 7px; height: 1em; margin-left: 4px; vertical-align: text-bottom; border-radius: 2px; background: var(--accent); opacity: .8; }

.composer { padding: 8px var(--chat-inline) 18px; background: #fbfcfb; }
.composer-frame { padding: 11px 12px 9px; border: 1px solid #dce7df; border-radius: 14px; background: var(--surface); box-shadow: 0 4px 18px #244f3010; transition: border-color 140ms ease, box-shadow 140ms ease; }
.composer-frame:focus-within { border-color: #8ebaa2; box-shadow: 0 0 0 3px #1366530d, 0 5px 20px #244f3012; }
.composer textarea { display: block; width: 100%; box-sizing: border-box; min-height: 52px; max-height: 140px; padding: 4px 5px; resize: vertical; border: 0; outline: 0; background: transparent; color: var(--text); font: inherit; }
.composer textarea::placeholder { color: var(--muted); }
.composer-actions { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 3px 0 0 5px; }
.composer-hint { color: var(--muted); font-size: 11px; }
.send { flex-shrink: 0; min-height: 36px; padding-inline: 13px; border-radius: 8px; }

@media (max-width: 650px) {
  .chat { --chat-inline: 12px; }
  .conversation-heading { padding-block: 9px; gap: 8px; }
  .chat-controls { display: flex; justify-content: stretch; width: 100%; gap: 5px; }
  .history { flex: 1; }
  .history { justify-content: space-between; gap: 4px; }
  .transcript { padding-top: 16px; }
  .turn { margin-bottom: 24px; }
  .answer { padding-left: 36px; }
  .user-bubble { max-width: 95%; }
  .composer { padding-bottom: 12px; }
  .source-marker { min-height: 24px; min-width: 24px; }
}

@media (prefers-reduced-motion: reduce) {
  .history, .composer-frame { transition: none; }
}

@media (max-width: 365px) {
  .history, .settings { gap: 3px; padding-inline: 5px; }
}
</style>
