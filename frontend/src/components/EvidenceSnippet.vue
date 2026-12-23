<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ snippet?: string | null; sourceType?: string }>()

type TextPart = { text: string; bold: boolean }
type ListItem = { parts: TextPart[]; children: TextPart[][] }
type Block = { kind: 'paragraph' | 'heading'; parts: TextPart[] } | { kind: 'list'; items: ListItem[] }

function inlineParts(text: string): TextPart[] {
  // Short evidence snapshots may end halfway through a Markdown bold marker.
  if (text.endsWith('*') && !text.endsWith('**')) text = text.slice(0, -1)
  return text.split('**').map((part, index) => ({ text: part, bold: index % 2 === 1 }))
    .filter(part => part.text.length > 0)
}

const blocks = computed<Block[]>(() => {
  const lines = (props.snippet ?? '').split(/\r?\n/)
  const result: Block[] = []
  for (const [index, raw] of lines.entries()) {
    const line = raw.trim()
    if (!line || /^\*{1,2}$/.test(line)) continue

    const bullet = raw.match(/^(\s*)[*+-]\s+(.+)$/)
    if (bullet) {
      const parts = inlineParts(bullet[2]!.trim())
      if (!parts.length) continue
      let list = result.at(-1)
      if (list?.kind !== 'list') {
        list = { kind: 'list', items: [] }
        result.push(list)
      }
      const parent = list.items.at(-1)
      if (bullet[1] && parent) parent.children.push(parts)
      else list.items.push({ parts, children: [] })
      continue
    }

    const heading = /^#{1,6}\s+/.test(line) || (index === 0 && lines.length > 1)
    const parts = inlineParts(line.replace(/^#{1,6}\s+/, ''))
    if (parts.length) result.push({ kind: heading ? 'heading' : 'paragraph', parts })
  }
  return result
})
</script>

<template>
  <div v-if="snippet && sourceType === 'guide'" class="evidence-snippet">
    <template v-for="(block, blockIndex) in blocks" :key="blockIndex">
      <ul v-if="block.kind === 'list'">
        <li v-for="(item, itemIndex) in block.items" :key="itemIndex">
          <component v-for="(part, index) in item.parts" :key="index" :is="part.bold ? 'strong' : 'span'">{{ part.text }}</component>
          <ul v-if="item.children.length">
            <li v-for="(child, childIndex) in item.children" :key="childIndex">
              <component v-for="(part, index) in child" :key="index" :is="part.bold ? 'strong' : 'span'">{{ part.text }}</component>
            </li>
          </ul>
        </li>
      </ul>
      <p v-else :class="{ 'evidence-topic': block.kind === 'heading' }">
        <component v-for="(part, index) in block.parts" :key="index" :is="part.bold ? 'strong' : 'span'">{{ part.text }}</component>
      </p>
    </template>
  </div>
  <p v-else-if="snippet" class="evidence-plain">{{ snippet }}</p>
</template>
