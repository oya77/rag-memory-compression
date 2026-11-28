<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { answerRoute, count, knowledge_ids, method_name, reported_tokens, retrievedChunks, traceStep } from './formats.js'

const props = defineProps({
  conversation: Object,
  knowledgeLabel: String,
  knowledgeState: String,
  suggested: { type: Array, default: () => [] },
  params: { type: Object, required: true },
  stream: Object,
  loading: Boolean,
  busy: Boolean,
  error: String,
  retryLabel: String,
  panel: String,
  compressing: Boolean,
  compressionBusy: Boolean,
})

const emit = defineEmits(['ask', 'compress', 'panel', 'trace', 'retrieval', 'citation', 'compare', 'create', 'refresh'])
const actions = [
  { panel: 'memory', label: '历史压缩' },
  { panel: 'settings', label: '会话参数' },
  { panel: 'reports', label: '压缩报告' },
]
const transcript = ref(null)
const question_input = ref(null)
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
  citation_review: '正在核对资料引用',
}

const stream = computed(() => {
  if (!props.conversation || props.conversation.id !== props.stream?.conversation_id) return null
  return props.stream
})
const archived = computed(() => props.knowledgeState === 'archived' || props.conversation?.archived)
const libraryUnavailable = computed(() => props.knowledgeState === 'unavailable')
const sending = computed(() => props.busy || Boolean(stream.value))
const show_suggestions = computed(() => props.suggested.length > 0
  && !sending.value && !props.loading && !archived.value && !libraryUnavailable.value)
const phase = computed(() => phases[stream.value?.phase] || phases.started)
const currentRoute = computed(() => stream.value?.steps?.route?.route)
const liveRetrieved = computed(() => currentRoute.value === 'chat' ? null : retrievedChunks(stream.value?.steps))
const title = computed(() => props.conversation ? props.conversation.title || '新会话' : '会话')
const history_tokens = computed(() => stream.value?.history_tokens ?? props.conversation?.memory?.history_tokens ?? 0)
const threshold = computed(() => stream.value?.params?.trigger_tokens ?? props.params.trigger_tokens)
const total_usage = computed(() => props.conversation?.token_usage?.total_tokens)
const usage_label = computed(() => props.conversation?.token_usage?.unknown_runs
  ? '累计模型用量（部分问答未完整报告）'
  : '累计模型用量')
const context = computed(() => {
  if (!props.conversation) return ''
  const label = knowledge_ids(props.conversation).length ? '知识库 · ' + props.knowledgeLabel : '普通会话'
  return label + ' · ' + method_name(props.conversation.compression_method)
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
    const details = { answer: message, compressed, retrievedCount: chunks?.length ?? (route === 'knowledge' ? 0 : null) }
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

function choose_question(question) {
  if (!show_suggestions.value) return
  draft.value = question
  question_input.value?.focus()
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
  [() => props.conversation?.id, () => turns.value.length, () => stream.value?.text, () => Boolean(stream.value), show_suggestions],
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
    <header class="conversation-heading">
      <div class="conversation-title">
        <h1 :title="title">{{ title }}</h1>
        <div v-if="conversation" class="conversation-meta">
          <span class="history-usage" :title="`当前历史 ${count(history_tokens)} token，压缩阈值 ${count(threshold)} token`">
            历史 <strong>{{ count(history_tokens) }}</strong><span class="usage-limit"> / {{ count(threshold) }}</span> token
          </span>
          <span class="total-usage" :title="usage_label">累计 {{ reported_tokens(total_usage) }}<template v-if="total_usage != null"> token</template></span>
          <span class="context-label" :title="context">{{ context }}</span>
        </div>
      </div>
      <div v-if="conversation" class="chat-controls" role="group" aria-label="会话工具">
        <button class="button primary" type="button" aria-haspopup="dialog" :disabled="sending || compressionBusy || loading || archived || libraryUnavailable" @click="emit('compress')">
          {{ compressing ? '压缩中…' : '一键压缩' }}
        </button>
        <button
          v-for="action in actions"
          :key="action.panel"
          class="button"
          type="button"
          :aria-expanded="panel === action.panel"
          @click="emit('panel', action.panel)"
        >{{ action.label }}</button>
      </div>
    </header>

    <div ref="transcript" class="transcript" :aria-busy="loading">
      <div class="transcript-content">
        <div v-if="error" class="chat-error" role="alert">
          <span>{{ error }}</span>
          <button type="button" class="button" :disabled="loading || sending" @click="emit('refresh')">{{ retryLabel }}</button>
        </div>

        <p v-if="loading && !conversation" class="empty" role="status">正在加载会话…</p>
        <div v-else-if="!conversation && !error" class="empty welcome">
          <h2>开始会话</h2>
          <p>先新建会话并选择要查询的知识库。</p>
          <button type="button" class="button" :disabled="sending" @click="emit('create')">＋ 新建会话</button>
        </div>

        <template v-if="conversation">
          <p v-if="loading" class="empty" role="status">正在加载会话…</p>
          <template v-else-if="!turns.length && !sending && !error">
            <p v-if="archived || libraryUnavailable" class="empty">此会话暂无问答记录。</p>
            <div v-else class="welcome new-welcome">
              <h2>你好，今天想聊点什么？</h2>
            </div>
          </template>

          <article v-for="turn in turns" :key="turn.id" class="turn">
            <div v-if="turn.question" class="user-line">
              <div class="user-bubble" :class="{ 'message-highlight': highlighted === turn.question.id }" :data-message-id="turn.question.id" tabindex="-1">{{ turn.question.content }}</div>
            </div>
            <div v-if="turn.answer" class="answer" :class="{ 'message-highlight': highlighted === turn.answer.id }" :data-message-id="turn.answer.id" tabindex="-1">
              <span class="assistant-mark" aria-hidden="true"><i class="assistant-robot"></i></span>
              <span class="answer-label">助手</span>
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
              <span class="assistant-mark" aria-hidden="true"><i class="assistant-robot"></i></span>
              <span class="answer-label">助手</span>
              <div v-if="stream.text" class="answer-text">
                <template v-for="(part, index) in answerParts({ content: stream.text })" :key="index"><strong v-if="part.bold">{{ part.text }}</strong><template v-else>{{ part.text }}</template></template><span v-if="stream.phase === 'answer'" class="stream-caret" aria-hidden="true"></span>
              </div>
              <p v-if="!stream.text || ['citation_review', 'history_save'].includes(stream.phase)" class="stream-stage">{{ phase }}…</p>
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
      <div v-if="show_suggestions" class="question-suggestions" role="group" aria-label="推荐提问">
        <button v-for="question in suggested" :key="question" class="button" type="button" :aria-pressed="draft === question" @click="choose_question(question)">{{ question }}</button>
      </div>
      <div class="composer-frame">
        <textarea
          ref="question_input"
          v-model="draft"
          aria-label="输入问题"
          rows="1"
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

.chat-controls { display: flex; flex-shrink: 0; gap: 6px; }
.chat-controls .button { min-height: 34px; padding: 4px 9px; font-size: 12px; white-space: nowrap; }
.chat-controls .button:not(.primary) { color: var(--accent); }
.chat-controls .button[aria-expanded="true"] { background: var(--surface-alt); border-color: #a9c3b8; }

.transcript { flex: 1 1 auto; overflow-y: auto; min-height: 0; scrollbar-gutter: stable both-edges; padding: 28px var(--chat-inline) 18px; background: #fbfcfb; scrollbar-width: thin; scrollbar-color: #d1ddd5 transparent; }
.transcript-content, .composer-frame, .question-suggestions { max-width: 800px; margin: 0 auto; }
.message-highlight { outline: 2px solid var(--accent); outline-offset: 3px; border-radius: 6px; }
.conversation-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: var(--chat-heading-height);
  gap: 10px;
  padding: 5px var(--chat-inline);
  border-bottom: 1px solid #e7eeea;
  background: var(--header);
}
.conversation-title { min-width: 0; flex: 1; }
.conversation-heading h1, .context-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conversation-heading h1 { margin: 0; font-size: 16px; line-height: 1.3; }
.conversation-meta { display: flex; gap: 8px; margin-top: 2px; color: var(--muted); font-size: 11px; line-height: 1.4; }
.history-usage, .total-usage { flex-shrink: 0; white-space: nowrap; font-variant-numeric: tabular-nums; }
.history-usage strong { color: var(--accent); }
.conversation-meta > span + span { padding-inline-start: 8px; border-inline-start: 1px solid var(--border); }
.empty { color: var(--muted); border-top: 1px solid var(--border); padding-top: 14px; }
.welcome { margin-top: clamp(18px, 9vh, 120px); border-top: 0; }
.welcome h2 { margin: 0; color: var(--text); font-size: clamp(20px, 2.2vw, 28px); line-height: 1.35; }
.welcome p { margin-block: 10px 16px; }
.new-welcome { margin-top: clamp(24px, 17vh, 150px); text-align: center; }
.chat-error { display: flex; align-items: center; gap: 10px; justify-content: space-between; flex-wrap: wrap; padding: 10px 12px; margin-bottom: 16px; color: var(--danger); border: 1px solid var(--border); border-radius: 6px; background: var(--surface); overflow-wrap: anywhere; }

.turn { margin-bottom: 32px; }
.turn + .turn { padding-top: 0; }
.user-line { display: flex; justify-content: flex-end; margin-bottom: 20px; }
.user-bubble { max-width: min(88%, 610px); padding: 11px 16px; border: 1px solid #d9e8df; border-radius: 14px 14px 4px 14px; background: #edf5f0; color: #243d30; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.answer { position: relative; padding-left: 42px; min-width: 0; overflow-wrap: anywhere; }
.assistant-mark { position: absolute; top: 0; left: 0; display: grid; place-items: center; width: 29px; height: 29px; color: var(--accent); border: 1px solid #d8e9df; border-radius: 9px; background: #edf5f0; }
.assistant-robot { position: relative; display: block; width: 15px; height: 12px; margin-top: 3px; border: 1.5px solid currentColor; border-radius: 4px; }
.assistant-robot::before { content: ''; position: absolute; width: 2px; height: 4px; bottom: 100%; left: 50%; transform: translateX(-50%); border-radius: 1px; background: currentColor; }
.assistant-robot::after { content: ''; position: absolute; width: 2px; height: 2px; top: 50%; left: calc(50% - 3.5px); transform: translateY(-50%); border-radius: 50%; background: currentColor; box-shadow: 5px 0 currentColor; }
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
.question-suggestions { display: flex; gap: 6px; overflow-x: auto; padding: 3px; margin-bottom: 5px; scrollbar-width: thin; }
.question-suggestions .button { flex: 0 0 auto; max-width: min(85%, 280px); min-height: 32px; padding: 4px 9px; color: var(--accent); text-align: left; font-size: 12px; overflow-wrap: anywhere; }
.question-suggestions .button[aria-pressed="true"] { border-color: #a9c3b8; background: var(--surface-alt); }
.question-suggestions .button:focus-visible { outline-offset: -2px; }
.composer-frame { padding: 11px 12px 9px; border: 1px solid #dce7df; border-radius: 14px; background: var(--surface); box-shadow: 0 4px 18px #244f3010; transition: border-color 140ms ease, box-shadow 140ms ease; }
.composer-frame:focus-within { border-color: #8ebaa2; box-shadow: 0 0 0 3px #1366530d, 0 5px 20px #244f3012; }
.composer textarea { display: block; width: 100%; box-sizing: border-box; min-height: 32px; max-height: 140px; padding: 4px 5px; resize: vertical; border: 0; outline: 0; background: transparent; color: var(--text); font: inherit; }
@supports (field-sizing: content) {
  .composer textarea { field-sizing: content; resize: none; }
}
.composer textarea::placeholder { color: var(--muted); }
.composer-actions { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 3px 0 0 5px; }
.composer-hint { color: var(--muted); font-size: 11px; }
.send { flex-shrink: 0; min-height: 36px; padding-inline: 13px; border-radius: 8px; }

@media (max-width: 650px) {
  .chat { --chat-inline: 12px; }
  .chat-controls { gap: 4px; }
  .chat-controls .button { padding-inline: 6px; }
  .transcript { padding-top: 16px; }
  .turn { margin-bottom: 24px; }
  .answer { padding-left: 36px; }
  .user-bubble { max-width: 95%; }
  .composer { padding-bottom: 12px; }
  .source-marker { min-height: 24px; min-width: 24px; }
}

@media (max-width: 480px) {
  .conversation-heading { display: grid; align-content: center; gap: 4px; }
  .usage-limit, .total-usage, .context-label { display: none; }
}

@media (prefers-reduced-motion: reduce) {
  .composer-frame { transition: none; }
}

@media (max-width: 365px) {
  .history, .settings { gap: 3px; padding-inline: 5px; }
}
</style>
