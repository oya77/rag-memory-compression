<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { answerRoute, count, documentName, location, method_name, retrievedChunks, routeName } from './formats.js'

const props = defineProps({
  conversation: Object,
  knowledgeBase: Object,
  readyCount: Number,
  documentsLoading: Boolean,
  documentsError: String,
  params: { type: Object, required: true },
  stream: Object,
  loading: Boolean,
  busy: Boolean,
  error: String,
  retryLabel: String,
})

const emit = defineEmits(['ask', 'memory', 'params', 'trace', 'retrieval', 'citation', 'create', 'documents', 'refresh'])
const transcript = ref(null)
const draft = ref('')
const submitted = ref(null)
const highlighted = ref(null)

const phases = {
  started: '正在准备问答',
  context: '正在整理会话上下文',
  compress: '正在压缩会话历史',
  route: '正在判断是否需要检索资料',
  rewrite: '正在处理追问改写',
  retrieve: '正在检索文档',
  answer: '正在生成回答',
}

const stream = computed(() => {
  if (!props.conversation || props.conversation.id !== props.stream?.conversation_id) return null
  return props.stream
})
const archived = computed(() => props.knowledgeBase?.archived || props.conversation?.archived)
const sending = computed(() => props.busy || Boolean(stream.value))
const phase = computed(() => phases[stream.value?.phase] || phases.started)
const currentRoute = computed(() => stream.value?.steps?.route?.route)
const liveRetrieved = computed(() => currentRoute.value === 'chat' ? null : retrievedChunks(stream.value?.steps))
const memory = computed(() => stream.value?.memory ?? props.conversation?.memory)
const tokens = computed(() => stream.value?.history_tokens ?? memory.value?.history_tokens ?? null)
const trigger = computed(() => props.params.trigger_tokens)
const compressions = computed(() => memory.value?.compressions ?? 0)
const pending = computed(() => !sending.value && !archived.value && tokens.value > trigger.value)
const compression = computed(() => {
  if (stream.value?.phase === 'compress') return '压缩中'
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
    const details = { answer: message, route, retrievedCount: chunks?.length ?? (route === 'knowledge' ? 0 : null) }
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
  if (!question || archived.value || sending.value || props.loading || !props.conversation) return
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
  if (error && !draft.value && submitted.value?.id === props.conversation?.id) {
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
  <section class="chat" aria-label="AI 对话">
    <div v-if="conversation" class="chat-controls">
      <button class="history" type="button" :aria-label="`查看压缩详情，历史 ${count(tokens)} token，触发阈值 ${count(trigger)} token，${compression}`" @click="emit('memory')">
        <span class="history-label">历史</span>
        <span class="history-tokens">
          <strong>{{ count(tokens) }}</strong>
          <span> / {{ count(trigger) }} token</span>
        </span>
        <progress v-if="tokens != null" class="history-progress" :value="tokens" :max="trigger" aria-hidden="true"></progress>
        <span class="compression" :class="{ compressed: compressions, pending }">{{ compression }}</span>
      </button>
      <button type="button" class="button settings" @click="emit('params')">
        <span class="sliders" aria-hidden="true"></span>参数设置
      </button>
    </div>

    <div ref="transcript" class="transcript" :aria-busy="loading">
      <div class="transcript-content">
        <header v-if="conversation" class="conversation-heading">
          <div class="conversation-meta">{{ knowledgeBase?.name }} · {{ method_name(conversation.compression_method) }}</div>
          <h1>{{ conversation.title || '新会话' }}</h1>
        </header>

        <div v-if="error" class="chat-error" role="alert">
          <span>{{ error }}</span>
          <button type="button" class="button" :disabled="loading || sending" @click="emit('refresh')">{{ retryLabel }}</button>
        </div>

        <p v-if="loading && !conversation" class="empty" role="status">正在加载会话…</p>
        <div v-else-if="!conversation && !error" class="empty welcome">
          <h1>{{ knowledgeBase ? '开始对话' : 'AI 对话' }}</h1>
          <template v-if="!knowledgeBase">
            <p>先创建知识库，再新建会话。可以直接提问，也可以上传资料后查看回答引用。</p>
            <button type="button" class="button primary" @click="emit('create')">＋ 新建知识库</button>
          </template>
          <p v-else-if="knowledgeBase.archived">此知识库已归档，可以回看已有会话。</p>
          <template v-else>
            <p>在当前知识库里新建会话后，可以直接提问，也可以围绕已入库的资料问答。</p>
            <div class="welcome-actions">
              <button type="button" class="button primary" @click="emit('create')">＋ 新建会话</button>
              <button type="button" class="button" @click="emit('documents')">查看文档</button>
            </div>
          </template>
        </div>

        <template v-if="conversation">
          <p v-if="loading" class="empty" role="status">正在加载会话…</p>
          <div v-else-if="!turns.length && !stream && !error" class="empty welcome-actions">
            <p v-if="archived">此会话暂无问答记录。</p>
            <p v-else-if="readyCount">输入问题开始对话。需要查资料时，系统会检索当前知识库。</p>
            <p v-else-if="documentsLoading">正在检查文档状态。你可以先直接提问。</p>
            <template v-else>
              <p>{{ documentsError ? '暂时无法读取文档状态。你可以直接提问，或到文档页刷新。' : '你可以直接提问。需要引用资料时，请先上传文档并等待索引就绪。' }}</p>
              <button type="button" class="button" @click="emit('documents')">前往文档</button>
            </template>
          </div>

          <article v-for="turn in turns" :key="turn.id" class="turn">
            <div v-if="turn.question" class="user-line">
              <div class="user-bubble" :class="{ 'message-highlight': highlighted === turn.question.id }" :data-message-id="turn.question.id" tabindex="-1">{{ turn.question.content }}</div>
            </div>
            <div v-if="turn.answer" class="answer" :class="{ 'message-highlight': highlighted === turn.answer.id }" :data-message-id="turn.answer.id" tabindex="-1">
              <span class="assistant-mark" aria-hidden="true">R</span>
              <span class="answer-label">{{ routeName(turn.route) }}</span>
              <div class="answer-text"><template v-for="(part, index) in answerParts(turn.answer)" :key="index"><button
                    v-if="part.citation"
                    type="button"
                    class="source-marker"
                    :aria-label="`查看引用 ${part.citation.number}`"
                    @click="emit('citation', part.citation)"
                  >{{ part.citation.number }}</button><strong v-else-if="part.bold">{{ part.text }}</strong><template v-else>{{ part.text }}</template></template></div>
              <div v-if="turn.answer.citations?.length" class="source-list" aria-label="回答引用">
                <span class="source-list-label">回答引用</span>
                <button
                  v-for="source in turn.answer.citations"
                  :key="source.number"
                  class="source-chip"
                  type="button"
                  @click="emit('citation', source)"
                >
                  <b>{{ source.number }}</b>
                  <span><strong>{{ documentName(source) }}</strong><small v-if="location(source)">{{ location(source) }}</small></span>
                </button>
              </div>
              <div v-if="turn.answer.run" class="answer-tools">
                <button
                  v-if="turn.retrievedCount != null"
                  type="button"
                  class="button compact retrieval-button"
                  @click="emit('retrieval', { message: turn.answer, question: turn.question?.content ?? '' })"
                >召回片段（{{ turn.retrievedCount }}）</button>
                <button
                  type="button"
                  class="trace-button"
                  @click="emit('trace', { message: turn.answer, question: turn.question?.content ?? '' })"
                ><span aria-hidden="true">↳</span> {{ turn.route === 'chat' ? '查看回答过程' : '查看 RAG 过程' }}</button>
              </div>
            </div>
          </article>

          <article v-if="stream" class="turn">
            <div class="user-line"><div class="user-bubble">{{ stream.question }}</div></div>
            <div class="answer">
              <span class="assistant-mark" aria-hidden="true">R</span>
              <span class="answer-label">{{ routeName(currentRoute) }}</span>
              <div v-if="stream.text" class="answer-text">{{ stream.text }}<span class="stream-caret" aria-hidden="true"></span></div>
              <p v-else class="stream-stage">{{ phase }}…</p>
              <div class="answer-tools">
                <button v-if="liveRetrieved" type="button" class="button compact retrieval-button" @click="emit('retrieval', null)">召回片段（{{ liveRetrieved.length }}）</button>
                <button type="button" class="trace-button" @click="emit('trace', null)">
                  <span aria-hidden="true">↳</span> {{ currentRoute === 'knowledge' ? '查看 RAG 过程' : '查看回答过程' }}
                </button>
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
          :placeholder="archived ? '恢复后可继续提问' : '输入你的问题…'"
          :disabled="archived || loading"
          @keydown.enter="handleEnter"
        ></textarea>
        <div class="composer-actions">
          <span class="composer-hint" role="status">{{ stream ? `${phase}…` : sending ? '正在处理问答…' : archived ? '归档期间可回看历史问答' : 'Enter 发送 · Shift + Enter 换行' }}</span>
          <button class="button primary send" type="submit" :disabled="!draft.trim() || archived || sending || loading">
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
  min-height: 50px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding: 6px var(--chat-inline);
  border-bottom: 1px solid var(--border);
  background: var(--surface);
}

.history, .settings {
  min-height: 33px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.history {
  flex-wrap: wrap;
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
  color: var(--muted);
  background: var(--surface-alt);
}

.history:hover { border-color: var(--accent); }
.history-tokens { font-variant-numeric: tabular-nums; }
.history-tokens strong { color: var(--text); }
.history-progress { appearance: none; width: 40px; height: 4px; overflow: hidden; border: none; border-radius: 3px; background: var(--border); accent-color: var(--accent); }
.history-progress::-webkit-progress-bar { background: var(--border); }
.history-progress::-webkit-progress-value { background: var(--accent); }
.history-progress::-moz-progress-bar { background: var(--accent); }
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

.transcript { flex: 1 1 auto; overflow-y: auto; min-height: 0; scrollbar-gutter: stable; padding: 23px var(--chat-inline) 10px; }
.transcript-content, .composer-frame { max-width: 750px; margin: 0 auto; }
.message-highlight { outline: 2px solid var(--accent); outline-offset: 3px; border-radius: 6px; }
.conversation-heading { margin: 0 0 19px; }
.conversation-meta { color: var(--muted); font-size: 12px; }
.conversation-heading h1, .welcome h1 { margin: 4px 0 0; font-size: clamp(21px, 2.1vw, 28px); overflow-wrap: anywhere; line-height: 1.25; }
.empty { color: var(--muted); border-top: 1px solid var(--border); padding-top: 14px; }
.welcome { margin-top: clamp(18px, 9vh, 120px); border-top: 0; }
.welcome h1 { color: var(--text); }
.welcome p { margin-block: 10px 16px; }
.welcome-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.chat-error { display: flex; align-items: center; gap: 10px; justify-content: space-between; flex-wrap: wrap; padding: 10px 12px; margin-bottom: 16px; color: var(--danger); border: 1px solid var(--border); border-radius: 6px; background: var(--surface); overflow-wrap: anywhere; }

.turn { margin-bottom: 20px; }
.turn + .turn { border-top: 1px solid var(--border); padding-top: 16px; }
.user-line { display: flex; justify-content: flex-end; margin-bottom: 14px; }
.user-bubble { max-width: min(94%, 560px); padding: 8px 13px; border: 1px solid color-mix(in srgb, var(--accent) 24%, var(--border)); border-radius: 9px 9px 3px 9px; background: color-mix(in srgb, var(--accent) 12%, var(--surface)); white-space: pre-wrap; overflow-wrap: anywhere; }
.answer { position: relative; padding-left: 34px; min-width: 0; overflow-wrap: anywhere; }
.assistant-mark { position: absolute; top: 0; left: 0; display: grid; place-items: center; width: 24px; height: 24px; color: var(--accent); border: 1px solid color-mix(in srgb, var(--accent) 30%, var(--border)); border-radius: 6px; background: var(--surface-alt); font: 700 12px / 1 ui-monospace, monospace; }
.answer-label { color: var(--muted); font-size: 12px; font-weight: 650; display: block; margin-bottom: 6px; }
.answer-text { max-width: 76ch; font-size: 14px; line-height: 1.75; white-space: pre-wrap; }
.trace-button, .source-marker, .source-chip { color: var(--accent); }
.source-marker, .source-chip { background: color-mix(in srgb, var(--accent) 10%, var(--surface)); border: 1px solid color-mix(in srgb, var(--accent) 24%, var(--border)); }
.source-marker { display: inline-grid; place-items: center; min-width: 22px; min-height: 22px; padding: 0 4px; margin: 0 2px; vertical-align: baseline; border-radius: 4px; font: 700 11px / 1 ui-monospace, monospace; }
.source-list, .answer-tools { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 10px; }
.source-list-label { color: var(--muted); font-size: 12px; }
.retrieval-button { color: var(--accent); }
.source-chip { display: flex; align-items: center; gap: 7px; max-width: 100%; min-height: 36px; padding: 5px 8px; text-align: left; border-radius: 6px; }
.source-chip b { padding: 3px 5px; border-radius: 3px; background: color-mix(in srgb, var(--accent) 16%, var(--surface)); font: 650 11px / 1.25 ui-monospace, monospace; }
.source-chip span { display: grid; gap: 2px; min-width: 0; }
.source-chip strong { font-size: 12px; font-weight: 650; }
.source-chip small { color: var(--muted); font-size: 11px; }
.source-marker:hover, .source-chip:hover { border-color: var(--accent); }
.trace-button { display: inline-flex; align-items: center; gap: 5px; min-height: 30px; padding: 2px 6px; border: 1px solid transparent; border-radius: 5px; background: transparent; font-size: 12px; }
.trace-button:hover { background: var(--surface-alt); border-color: var(--border); }
.stream-stage { margin: 6px 0; color: var(--muted); font-size: 13px; }
.stream-caret { display: inline-block; width: 7px; height: 1em; margin-left: 4px; vertical-align: text-bottom; border-radius: 2px; background: var(--accent); opacity: .8; }

.composer { padding: 4px var(--chat-inline) 12px; }
.composer-frame { padding: 7px 9px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface-alt); }
.composer-frame:focus-within { border-color: var(--accent); }
.composer textarea { display: block; width: 100%; box-sizing: border-box; min-height: 48px; max-height: 140px; padding: 4px 5px; resize: vertical; border: 0; outline: 0; background: transparent; color: var(--text); font: inherit; }
.composer textarea::placeholder { color: var(--muted); }
.composer-actions { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 3px 0 0 5px; }
.composer-hint { color: var(--muted); font-size: 11px; }
.send { flex-shrink: 0; }

@media (max-width: 650px) {
  .chat { --chat-inline: 12px; }
  .chat-controls { justify-content: space-between; gap: 5px; }
  .history-progress { display: none; }
  .transcript { padding-top: 16px; }
  .source-marker { min-height: 24px; min-width: 24px; }
}

@media (max-width: 365px) {
  .history-label { display: none; }
  .history, .settings { gap: 5px; }
}
</style>
