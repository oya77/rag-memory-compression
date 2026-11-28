<script setup>
import { onMounted, ref } from 'vue'
import { count } from './formats.js'

const props = defineProps({ item: { type: Object, required: true } })
const emit = defineEmits(['close', 'jump'])
const dialog = ref(null)
const visible = ref('before')

const { before, after } = props.item
const sides = [
  { id: 'before', name: '压缩前', snapshot: before },
  { id: 'after', name: '压缩后', snapshot: after },
].map(side => ({ ...side, items: side.snapshot.summary_items?.map(item => item.text).join('\n') === side.snapshot.summary ? side.snapshot.summary_items : null }))
const change = before.tokens - after.tokens
const scale = Math.max(before.tokens, after.tokens, 1)
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 })

onMounted(() => dialog.value?.showModal())

function jump(id) {
  dialog.value?.close()
  emit('jump', id)
}
</script>

<template>
  <dialog ref="dialog" class="comparison-dialog" :data-side="visible" aria-labelledby="comparison-title" aria-describedby="comparison-scope" @close="emit('close')" @keydown.esc.stop>
    <div class="dialog-heading">
      <h2 id="comparison-title">压缩前后对比</h2>
      <button class="button icon quiet" type="button" aria-label="关闭压缩对比" autofocus @click="dialog.close()">×</button>
    </div>
    <p class="panel-muted">{{ item.label }}</p>
    <div class="comparison-summary">
      <p id="comparison-scope" class="panel-muted">历史上下文包含摘要或记忆要点，以及会话原话。</p>
      <p><strong>{{ change < 0 ? '增加' : '减少' }} {{ count(Math.abs(change)) }} token<span v-if="before.tokens">（{{ percent.format(Math.abs(change) / before.tokens) }}）</span></strong></p>
    </div>
    <div class="comparison-switch" role="group" aria-label="切换压缩前后的上下文">
      <button v-for="side in sides" :key="side.id" class="button compact" type="button" :aria-pressed="visible === side.id" @click="visible = side.id">{{ side.name }}</button>
    </div>
    <div class="comparison-grid">
      <section v-for="side in sides" :key="side.id" :data-view="side.id" class="comparison-side">
        <div class="panel-line"><h3>{{ side.name }}</h3><strong>{{ count(side.snapshot.tokens) }} token</strong></div>
        <div class="comparison-bar" aria-hidden="true"><span :style="{ width: 100 * side.snapshot.tokens / scale + '%' }"></span></div>
        <div class="comparison-content" role="region" :aria-label="side.name + '的历史上下文'" tabindex="0">
          <h4>摘要或记忆要点</h4>
          <ol v-if="side.items?.length" class="comparison-messages" role="list">
            <li v-for="(point, index) in side.items" :key="index" class="comparison-point">
              <pre>{{ point.text }}</pre>
              <details v-if="point.sources.length" class="comparison-source">
                <summary>查看会话原话（{{ count(point.sources.length) }}）</summary>
                <div v-for="source in point.sources" :key="source.id">
                  <template v-if="source.message">
                    <p class="panel-muted">{{ source.message.label }}</p>
                    <pre>{{ source.message.content }}</pre>
                    <button class="button compact quiet" type="button" @click="jump(source.id)">跳到原消息</button>
                  </template>
                  <p v-else class="panel-muted">此条原消息暂不可查看。</p>
                </div>
              </details>
              <p v-else class="panel-muted">此要点暂无原话出处。</p>
            </li>
          </ol>
          <template v-else-if="side.snapshot.summary">
            <pre>{{ side.snapshot.summary }}</pre>
            <p class="panel-muted">此快照暂无逐条原话出处。</p>
          </template>
          <p v-else class="panel-muted">无摘要或记忆要点。</p>
          <h4>会话原话</h4>
          <ol v-if="side.snapshot.messages.length" class="comparison-messages" role="list">
            <li v-for="message in side.snapshot.messages" :key="message.id">
              <p class="panel-muted">{{ message.label }}</p>
              <pre>{{ message.content }}</pre>
            </li>
          </ol>
          <p v-else class="panel-muted">无会话原话。</p>
        </div>
      </section>
    </div>
  </dialog>
</template>

<style scoped>
.comparison-dialog {
  width: min(940px, calc(100% - 24px));
  max-width: none;
  max-height: calc(100dvh - 24px);
  padding: 22px;
  border: 1px solid #dce7df;
  border-radius: 16px;
  box-shadow: 0 18px 60px #183d2926;
  background: var(--header);
  color: var(--text);
  overflow: auto;
}

.comparison-dialog::backdrop { background: rgb(16 39 31 / 40%); }
.comparison-summary { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin: 16px 0; padding: 12px 14px; border: 1px solid #e2ece6; border-radius: 10px; background: #f5f9f6; }
.comparison-summary strong { color: var(--accent); }
.comparison-switch { display: none; }
.comparison-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.comparison-side { display: grid; align-content: start; gap: 11px; min-width: 0; padding: 15px; border: 1px solid #e0e9e3; border-radius: 12px; background: #fff; }
.comparison-bar { height: 7px; overflow: hidden; border-radius: 5px; background: #e5eee8; }
.comparison-bar span { display: block; height: 100%; background: var(--accent); }
.comparison-content { min-width: 0; max-height: min(54vh, 37rem); overflow: auto; display: grid; align-content: start; gap: 11px; padding: 14px; background: #f7faf8; border-radius: 9px; }
.comparison-content h4 { margin: 0; font-size: 13px; }
.comparison-content pre { margin: 0; font: inherit; white-space: pre-wrap; overflow-wrap: anywhere; }
.comparison-messages { display: grid; gap: 12px; margin: 0; padding: 0; list-style: none; }
.comparison-messages li + li { padding-top: 8px; border-top: 1px solid var(--border); }
.comparison-messages .comparison-point { padding: 12px; border: 1px solid #e3ede6; border-radius: 8px; background: #fff; }
.comparison-source summary { color: var(--accent); cursor: pointer; font-size: 13px; }
.comparison-source > div { margin-top: 7px; padding: 7px; border: 1px solid var(--border); border-radius: 5px; background: var(--surface); }

@media (max-width: 620px) {
  .comparison-switch { display: flex; gap: 6px; margin-bottom: 9px; }
  .comparison-switch button[aria-pressed='true'] { border-color: var(--accent); background: var(--surface-alt); color: var(--accent); }
  .comparison-grid { grid-template-columns: minmax(0, 1fr); }
  .comparison-dialog[data-side='before'] .comparison-side[data-view='after'],
  .comparison-dialog[data-side='after'] .comparison-side[data-view='before'] { display: none; }
  .comparison-content { max-height: 52vh; }
}
</style>
