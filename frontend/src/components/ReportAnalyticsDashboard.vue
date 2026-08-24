<template>
  <section class="analytics-dashboard">
    <div class="analytics-heading">
      <div>
        <span class="eyebrow">{{ $t('step4.resultOverview') }}</span>
        <h2>{{ $t('step4.dataDashboard') }}</h2>
        <p>{{ $t('step4.analyticsSourceNote') }}</p>
      </div>
      <div class="export-actions">
        <button
          v-for="format in exportFormats"
          :key="format.key"
          type="button"
          class="export-button"
          :disabled="Boolean(exporting)"
          @click="$emit('export', format.key)"
        >
          {{ exporting === format.key ? $t('step4.exporting') : format.label }}
        </button>
      </div>
    </div>

    <div v-if="loading" class="analytics-state">{{ $t('step4.analyticsLoading') }}</div>
    <div v-else-if="error" class="analytics-state analytics-error">{{ error }}</div>

    <template v-else-if="analytics">
      <div class="metric-grid">
        <article v-for="metric in metrics" :key="metric.label" class="metric-card">
          <span>{{ metric.label }}</span>
          <strong>{{ metric.value }}</strong>
        </article>
      </div>

      <div class="chart-grid">
        <article class="chart-card chart-wide">
          <h3>{{ $t('step4.roundTrend') }}</h3>
          <svg class="line-chart" viewBox="0 0 640 240" role="img">
            <line v-for="tick in 5" :key="tick" x1="48" x2="620" :y1="200 - (tick - 1) * 42" :y2="200 - (tick - 1) * 42" class="grid-line" />
            <polyline :points="linePoints('twitter_actions')" class="trend-line plaza-line" />
            <polyline :points="linePoints('reddit_actions')" class="trend-line community-line" />
            <text v-for="(item, index) in timelineLabels" :key="item.round_num" :x="timelineX(item.index)" y="222" class="axis-label">R{{ item.round_num }}</text>
          </svg>
          <div class="legend"><span class="plaza-dot"></span>Plaza <span class="community-dot"></span>Community</div>
        </article>

        <article class="chart-card">
          <h3>{{ $t('step4.platformShare') }}</h3>
          <div class="donut-wrap">
            <div class="donut" :style="donutStyle"><span>{{ overview.total_actions || 0 }}</span></div>
            <div class="donut-legend">
              <div v-for="item in analytics.platform_distribution" :key="item.key">
                <span :class="`${item.key}-dot`"></span>{{ item.label }}
                <strong>{{ item.value }} · {{ percent(item.value, overview.total_actions) }}%</strong>
              </div>
            </div>
          </div>
        </article>

        <article class="chart-card">
          <h3>{{ $t('step4.actionDistribution') }}</h3>
          <div class="bar-list">
            <div v-for="item in analytics.action_distribution" :key="item.key" class="bar-row">
              <span>{{ item.label }}</span>
              <i><b :style="{ width: barWidth(item.value, actionMax) }"></b></i>
              <strong>{{ item.value }}</strong>
            </div>
          </div>
        </article>

        <article class="chart-card">
          <h3>{{ $t('step4.agentActivity') }}</h3>
          <div class="bar-list green-bars">
            <div v-for="item in analytics.top_agents" :key="item.agent_id" class="bar-row">
              <span :title="item.agent_name">{{ item.agent_name }}</span>
              <i><b :style="{ width: barWidth(item.total_actions, agentMax) }"></b></i>
              <strong>{{ item.total_actions }}</strong>
            </div>
          </div>
        </article>

        <article class="chart-card">
          <h3>{{ $t('step4.consumerBaseline') }}</h3>
          <svg class="radar-chart" viewBox="0 0 360 300" role="img">
            <polygon v-for="level in 5" :key="level" :points="radarGrid(level / 5)" class="radar-grid" />
            <line v-for="(_, index) in baselineMetrics" :key="index" x1="180" y1="145" :x2="radarPoint(index, 1).x" :y2="radarPoint(index, 1).y" class="radar-grid" />
            <polygon :points="radarValues" class="radar-value" />
            <text v-for="(item, index) in baselineMetrics" :key="item.key" :x="radarPoint(index, 1.28).x" :y="radarPoint(index, 1.28).y" class="radar-label">{{ item.label }} {{ item.value }}</text>
          </svg>
          <p class="chart-note">{{ $t('step4.consumerInitialNote') }}</p>
        </article>

        <article class="chart-card">
          <h3>{{ $t('step4.purchasePreference') }}</h3>
          <div class="bar-list purple-bars">
            <div v-for="item in decisionMetrics" :key="item.key" class="bar-row">
              <span>{{ item.label }}</span>
              <i><b :style="{ width: `${Math.min(100, item.value)}%` }"></b></i>
              <strong>{{ item.value }}</strong>
            </div>
          </div>
        </article>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  analytics: Object,
  loading: Boolean,
  error: String,
  exporting: String
})

defineEmits(['export'])

const { t } = useI18n()
const overview = computed(() => props.analytics?.overview || {})
const baselineMetrics = computed(() => props.analytics?.consumer_baseline?.dynamic_state || [])
const decisionMetrics = computed(() => props.analytics?.consumer_baseline?.consumption_decision || [])
const actionMax = computed(() => Math.max(1, ...(props.analytics?.action_distribution || []).map(item => item.value)))
const agentMax = computed(() => Math.max(1, ...(props.analytics?.top_agents || []).map(item => item.total_actions)))

const exportFormats = computed(() => [
  { key: 'pdf', label: t('step4.exportPdf') },
  { key: 'md', label: t('step4.exportMarkdown') },
  { key: 'json', label: t('step4.exportJson') },
  { key: 'csv', label: t('step4.exportCsv') }
])

const metrics = computed(() => [
  { label: t('step4.totalActions'), value: overview.value.total_actions || 0 },
  { label: t('step4.activeAgents'), value: `${overview.value.active_agents || 0} / ${overview.value.total_agents || 0}` },
  { label: t('step4.activeRate'), value: `${overview.value.active_agent_rate || 0}%` },
  { label: t('step4.interactionRate'), value: `${overview.value.interaction_action_rate || 0}%` },
  { label: t('step4.peakRound'), value: overview.value.peak_round == null ? '-' : `R${overview.value.peak_round}` },
  { label: t('step4.graphScale'), value: `${props.analytics?.graph_statistics?.nodes || 0} / ${props.analytics?.graph_statistics?.edges || 0}` }
])

const percent = (value, total) => total ? (value / total * 100).toFixed(1) : '0.0'
const barWidth = (value, maximum) => `${Math.max(0, value) / maximum * 100}%`
const donutStyle = computed(() => {
  const twitter = props.analytics?.platform_distribution?.find(item => item.key === 'twitter')?.value || 0
  const ratio = overview.value.total_actions ? twitter / overview.value.total_actions * 100 : 0
  return { background: `conic-gradient(#2563eb 0 ${ratio}%, #10b981 ${ratio}% 100%)` }
})

const timelineMax = computed(() => Math.max(1, ...(props.analytics?.timeline || []).flatMap(item => [item.twitter_actions, item.reddit_actions])))
const timelineX = index => {
  const length = props.analytics?.timeline?.length || 1
  return 48 + index * 572 / Math.max(length - 1, 1)
}
const linePoints = key => (props.analytics?.timeline || []).map((item, index) => `${timelineX(index)},${200 - item[key] / timelineMax.value * 168}`).join(' ')
const timelineLabels = computed(() => {
  const timeline = props.analytics?.timeline || []
  if (timeline.length <= 6) return timeline.map((item, index) => ({ ...item, index }))
  const indexes = [...new Set([0, timeline.length - 1,  ...[1, 2, 3, 4].map(value => Math.round((timeline.length - 1) * value / 5))])]
  return indexes.map(index => ({ ...timeline[index], index }))
})

const radarPoint = (index, ratio) => {
  const count = Math.max(baselineMetrics.value.length, 1)
  const angle = -Math.PI / 2 + Math.PI * 2 * index / count
  return { x: 180 + 90 * ratio * Math.cos(angle), y: 145 + 90 * ratio * Math.sin(angle) }
}
const radarGrid = ratio => baselineMetrics.value.map((_, index) => {
  const point = radarPoint(index, ratio)
  return `${point.x},${point.y}`
}).join(' ')
const radarValues = computed(() => baselineMetrics.value.map((item, index) => {
  const point = radarPoint(index, Math.max(0, Math.min(100, item.value)) / 100)
  return `${point.x},${point.y}`
}).join(' '))
</script>

<style scoped>
.analytics-dashboard { margin: 0 0 36px; padding: 24px; border: 1px solid #dbe3ee; border-radius: 14px; background: #f8fafc; font-family: 'Microsoft YaHei', '微软雅黑', sans-serif; }
.analytics-heading { display: flex; justify-content: space-between; gap: 20px; align-items: flex-start; margin-bottom: 20px; }
.eyebrow { color: #2563eb; font-size: 11px; font-weight: 700; letter-spacing: .08em; }
.analytics-heading h2 { margin: 5px 0 7px; color: #243b53; font-size: 22px; }
.analytics-heading p, .chart-note { margin: 0; color: #64748b; font-size: 12px; line-height: 1.6; }
.export-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 7px; }
.export-button { border: 1px solid #cbd5e1; border-radius: 7px; padding: 7px 10px; background: white; color: #334155; font: inherit; font-size: 11px; cursor: pointer; }
.export-button:first-child { border-color: #2563eb; background: #2563eb; color: white; }
.export-button:disabled { cursor: wait; opacity: .58; }
.analytics-state { padding: 26px; text-align: center; color: #64748b; }
.analytics-error { color: #b91c1c; }
.metric-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 12px; }
.metric-card { padding: 14px; border: 1px solid #e2e8f0; border-radius: 9px; background: white; }
.metric-card span { display: block; color: #64748b; font-size: 11px; }
.metric-card strong { display: block; margin-top: 6px; color: #243b53; font-size: 21px; }
.chart-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.chart-card { min-width: 0; padding: 16px; border: 1px solid #e2e8f0; border-radius: 10px; background: white; }
.chart-wide { grid-column: 1 / -1; }
.chart-card h3 { margin: 0 0 13px; color: #334155; font-size: 14px; }
.line-chart { width: 100%; height: auto; overflow: visible; }
.grid-line, .radar-grid { stroke: #dbe3ee; stroke-width: 1; fill: none; }
.trend-line { fill: none; stroke-width: 3; stroke-linejoin: round; stroke-linecap: round; }
.plaza-line { stroke: #2563eb; }
.community-line { stroke: #10b981; }
.axis-label, .radar-label { fill: #64748b; font: 10px 'Microsoft YaHei', '微软雅黑', sans-serif; text-anchor: middle; }
.legend { display: flex; justify-content: center; align-items: center; gap: 6px; color: #64748b; font-size: 11px; }
.plaza-dot, .twitter-dot, .community-dot, .reddit-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #2563eb; }
.community-dot, .reddit-dot { background: #10b981; }
.donut-wrap { display: flex; align-items: center; justify-content: space-around; gap: 18px; min-height: 180px; }
.donut { display: grid; width: 126px; height: 126px; flex: 0 0 auto; border-radius: 50%; place-items: center; }
.donut::before { content: ''; grid-area: 1 / 1; width: 78px; height: 78px; border-radius: 50%; background: white; }
.donut span { z-index: 1; grid-area: 1 / 1; color: #243b53; font-size: 20px; font-weight: 700; }
.donut-legend { display: grid; gap: 14px; color: #475569; font-size: 11px; }
.donut-legend div { display: grid; grid-template-columns: 10px 1fr; column-gap: 7px; }
.donut-legend strong { grid-column: 2; margin-top: 3px; color: #243b53; }
.bar-list { display: grid; gap: 8px; }
.bar-row { display: grid; grid-template-columns: minmax(72px, 1fr) 2fr 30px; align-items: center; gap: 7px; min-width: 0; font-size: 10px; }
.bar-row > span { overflow: hidden; color: #475569; text-overflow: ellipsis; white-space: nowrap; }
.bar-row i { height: 7px; overflow: hidden; border-radius: 3px; background: #edf2f7; }
.bar-row b { display: block; height: 100%; background: #2563eb; }
.bar-row strong { color: #64748b; font-weight: 600; text-align: right; }
.green-bars .bar-row b { background: #10b981; }
.purple-bars .bar-row b { background: #8b5cf6; }
.radar-chart { display: block; width: 100%; max-height: 255px; }
.radar-value { fill: rgba(37, 99, 235, .2); stroke: #2563eb; stroke-width: 3; }
@media (max-width: 900px) { .analytics-heading { flex-direction: column; } .export-actions { justify-content: flex-start; } .metric-grid, .chart-grid { grid-template-columns: 1fr; } .chart-wide { grid-column: auto; } }
</style>
