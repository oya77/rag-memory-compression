<script setup>
import { onMounted, ref } from 'vue'
import { count } from './formats.js'

const props = defineProps({ item: { type: Object, required: true } })
const emit = defineEmits(['close'])
const dialog = ref(null)

const { before, after } = props.item
const sides = [
  { id: 'before', name: '压缩前', snapshot: before },
  { id: 'after', name: '压缩后', snapshot: after },
]
const change = before.tokens - after.tokens
const scale = Math.max(before.tokens, after.tokens, 1)
const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 })

onMounted(() => dialog.value?.showModal())
</script>

<template>
  <dialog ref="dialog" class="comparison-dialog" aria-labelledby="comparison-title" aria-describedby="comparison-scope" @close="emit('close')" @keydown.esc.stop>
    <div class="dialog-heading">
      <h2 id="comparison-title">压缩前后对比</h2>
      <button class="button icon quiet" type="button" aria-label="关闭压缩对比" autofocus @click="dialog.close()">×</button>
    </div>
    <p class="panel-muted">最近一次成功压缩 · {{ item.label }}</p>
    <div class="comparison-summary">
      <p id="comparison-scope" class="panel-muted">历史上下文包含摘要或记忆要点，以及会话原话。</p>
      <p><strong>{{ change < 0 ? '增加' : '减少' }} {{ count(Math.abs(change)) }} token<span v-if="before.tokens">（{{ percent.format(Math.abs(change) / before.tokens) }}）</span></strong></p>
    </div>
    <div class="comparison-grid">
      <section v-for="side in sides" :key="side.id" class="comparison-side">
        <div class="panel-line"><h3>{{ side.name }}</h3><strong>{{ count(side.snapshot.tokens) }} token</strong></div>
        <div class="comparison-bar" aria-hidden="true"><span :style="{ width: 100 * side.snapshot.tokens / scale + '%' }"></span></div>
        <div class="comparison-content" role="region" :aria-label="side.name + '的历史上下文'" tabindex="0">
          <h4>摘要或记忆要点</h4>
          <pre v-if="side.snapshot.summary">{{ side.snapshot.summary }}</pre>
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
  padding: 16px;
  border: 1px solid #48627f;
  border-radius: 10px;
  background: var(--header);
  color: var(--text);
  overflow: auto;
}

.comparison-dialog::backdrop { background: rgb(5 11 21 / 66%); }
.comparison-summary { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin: 12px 0; }
.comparison-summary strong { color: var(--accent); }
.comparison-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.comparison-side { display: grid; gap: 8px; min-width: 0; padding: 10px; border: 1px solid var(--border); border-radius: 7px; }
.comparison-bar { height: 5px; overflow: hidden; border-radius: 3px; background: var(--border); }
.comparison-bar span { display: block; height: 100%; background: var(--accent); }
.comparison-content { min-width: 0; max-height: min(48vh, 34rem); overflow: auto; display: grid; align-content: start; gap: 8px; padding: 10px; background: var(--surface); border-radius: 5px; }
.comparison-content h4 { margin: 0; font-size: 13px; }
.comparison-content pre { margin: 0; font: inherit; white-space: pre-wrap; overflow-wrap: anywhere; }
.comparison-messages { display: grid; gap: 12px; margin: 0; padding: 0; list-style: none; }
.comparison-messages li + li { padding-top: 8px; border-top: 1px solid var(--border); }

@media (max-width: 620px) {
  .comparison-grid { grid-template-columns: minmax(0, 1fr); }
  .comparison-content { max-height: 32vh; }
}
</style>
