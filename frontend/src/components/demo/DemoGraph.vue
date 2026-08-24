<template>
  <div class="demo-graph">
    <div class="graph-legend">
      <span class="legend-item"><i class="dot" :style="{ background: colors.brand }"></i>{{ $t('demo.brand') }}</span>
      <span class="legend-item"><i class="dot" :style="{ background: colors.product }"></i>{{ $t('demo.product') }}</span>
      <span class="legend-item"><i class="dot" :style="{ background: colors.consumer }"></i>{{ $t('demo.consumer') }}</span>
      <span class="legend-item"><i class="dot" :style="{ background: colors.event }"></i>{{ $t('demo.event') }}</span>
    </div>

    <svg :viewBox="viewBox" class="graph-svg" preserveAspectRatio="xMidYMid meet" role="img">
      <g v-for="edge in visibleEdges" :key="edge.key">
        <line
          :x1="edge.x1"
          :y1="edge.y1"
          :x2="edge.x2"
          :y2="edge.y2"
          class="edge"
          :class="{ active: edge.active }"
        />
        <text
          v-if="edge.active"
          :x="(edge.x1 + edge.x2) / 2"
          :y="(edge.y1 + edge.y2) / 2 - 4"
          class="edge-label"
        >
          {{ edge.relation }}
        </text>
      </g>

      <g v-for="node in positionedNodes" :key="node.id" class="node" :class="{ revealed: isRevealed(node), active: isActive(node) }">
        <circle
          :cx="node.x"
          :cy="node.y"
          :r="nodeRadius(node)"
          :fill="colors[node.type] || '#999'"
          class="node-circle"
        />
        <text :x="node.x" :y="node.y + nodeRadius(node) + 13" class="node-label" text-anchor="middle">
          {{ node.label }}
        </text>
      </g>
    </svg>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

useI18n()

const props = defineProps({
  graph: { type: Object, default: () => ({ nodes: [], edges: [] }) },
  currentRound: { type: Number, default: 1 }
})

const colors = {
  brand: '#111111',
  product: '#7b2d8e',
  consumer: '#2e7d32',
  event: '#e65100'
}

const viewBox = '0 0 820 520'

const positionedNodes = computed(() => {
  const nodes = props.graph?.nodes || []
  const pos = {}

  const brand = nodes.find((n) => n.type === 'brand')
  const product = nodes.find((n) => n.type === 'product')
  const events = nodes.filter((n) => n.type === 'event')
  const consumers = nodes.filter((n) => n.type === 'consumer')

  if (brand) pos[brand.id] = { x: 410, y: 58 }
  if (product) pos[product.id] = { x: 410, y: 148 }

  const eventCols = 2
  events.forEach((n, i) => {
    const col = i % eventCols
    const row = Math.floor(i / eventCols)
    pos[n.id] = { x: 92 + col * 118, y: 102 + row * 78 }
  })

  const consumerCols = 2
  consumers.forEach((n, i) => {
    const col = i % consumerCols
    const row = Math.floor(i / consumerCols)
    pos[n.id] = { x: 622 + col * 100, y: 102 + row * 78 }
  })

  return nodes.map((n) => ({ ...n, x: pos[n.id]?.x ?? 410, y: pos[n.id]?.y ?? 260 }))
})

const nodeById = computed(() => {
  const map = {}
  positionedNodes.value.forEach((n) => {
    map[n.id] = n
  })
  return map
})

const visibleEdges = computed(() => {
  const edges = props.graph?.edges || []
  return edges
    .filter((e) => (e.round ?? 0) <= props.currentRound)
    .map((e, idx) => {
      const s = nodeById.value[e.source]
      const tg = nodeById.value[e.target]
      if (!s || !tg) return null
      return {
        ...e,
        key: idx,
        x1: s.x,
        y1: s.y,
        x2: tg.x,
        y2: tg.y,
        active: (e.round ?? 0) === props.currentRound
      }
    })
    .filter(Boolean)
})

function isRevealed(node) {
  return (node.round ?? 0) <= props.currentRound
}

function isActive(node) {
  return node.round === props.currentRound
}

function nodeRadius(node) {
  return node.type === 'brand' || node.type === 'product' ? 18 : 11
}
</script>

<style scoped>
.demo-graph {
  border: 1px solid #eaeaea;
  border-radius: 8px;
  background: #fcfcfc;
  padding: 10px;
}

.graph-legend {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 6px;
  padding: 0 4px;
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: #666;
}

.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  display: inline-block;
}

.graph-svg {
  width: 100%;
  height: auto;
  min-height: 320px;
  display: block;
}

.edge {
  stroke: #d5d5d5;
  stroke-width: 1.2;
}

.edge.active {
  stroke: #7b2d8e;
  stroke-width: 2.2;
}

.edge-label {
  fill: #7b2d8e;
  font-size: 9px;
  text-anchor: middle;
}

.node-circle {
  opacity: 0.18;
  stroke: #fff;
  stroke-width: 1.5;
  transition: opacity 0.3s;
}

.node.revealed .node-circle {
  opacity: 1;
}

.node.active .node-circle {
  stroke: #000;
  stroke-width: 3;
  filter: drop-shadow(0 0 5px rgba(0, 0, 0, 0.45));
}

.node-label {
  fill: #555;
  font-size: 11px;
  opacity: 0.25;
  transition: opacity 0.3s;
}

.node.revealed .node-label {
  opacity: 1;
}

.node.active .node-label {
  fill: #000;
  font-weight: 700;
}
</style>
