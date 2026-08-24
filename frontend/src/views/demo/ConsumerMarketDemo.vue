<template>
  <div class="main-view">
    <header class="app-header">
      <div class="brand" @click="router.push('/')">敏哲咨询</div>
      <div class="view-switcher"><button v-for="mode in ['graph','split','workbench']" :key="mode" :class="{ active:viewMode===mode }" @click="viewMode=mode">{{ { graph:$t('main.layoutGraph'), split:$t('main.layoutSplit'), workbench:$t('main.layoutWorkbench') }[mode] }}</button></div>
      <div class="header-right"><span class="demo-badge">静态回放 · SIM_80BD07</span><LanguageSwitcher /><ContentLanguageBadge :content-locale="demo.state.project?.content_locale" /><span class="workflow-step">{{ $t('main.stepProgress',{current:currentStep}) }} {{ $tm('main.stepNames')[currentStep-1] }}</span><span class="status" :class="currentStatus">● {{ statusText }}</span></div>
    </header>
    <main v-if="demo.state.loading" class="page-state">{{ $t('demo.loading') }}</main>
    <main v-else-if="demo.state.error" class="page-state">{{ $t('demo.loadError') }}：{{ demo.state.error }}</main>
    <main v-else class="content-area">
      <div class="panel left" :style="leftPanelStyle"><GraphPanel :graph-data="zepGraphData" :loading="false" :current-phase="currentStep" :is-simulating="currentStatus==='processing'" @refresh="refreshGraph" @toggle-maximize="toggleMaximize('graph')" /></div>
      <div class="panel right" :style="rightPanelStyle">
        <Step1GraphBuild v-if="currentStep===1" demo-mode :current-phase="step1Phase" :project-data="demo.state.project" :ontology-progress="ontologyProgress" :build-progress="buildProgress" :graph-data="zepGraphData" :system-logs="systemLogs" @next-step="goStep(2)" />
        <Step2EnvSetup v-else-if="currentStep===2" simulation-id="SIM_80BD07" demo-mode :project-data="demo.state.project" :graph-data="zepGraphData" :system-logs="systemLogs" :demo-profiles="preparedProfiles" :demo-config="demoConfig" @go-back="goStep(1)" @next-step="goStep(3)" @add-log="addDemoLog" @update-status="updateDemoStatus" />
        <Step3Simulation v-else-if="currentStep===3" simulation-id="SIM_80BD07" demo-mode :demo-playback="demo" :max-rounds="demo.totalRounds" :minutes-per-round="30" :project-data="demo.state.project" :graph-data="zepGraphData" :system-logs="systemLogs" @go-back="goStep(2)" @next-step="goStep(4)" @add-log="addDemoLog" @update-status="updateDemoStatus" />
        <Step4Report v-else-if="currentStep===4" report-id="DEMO-REPORT-SIM_80BD07" simulation-id="SIM_80BD07" demo-mode :demo-report="demo.state.report" :demo-analytics="demo.state.analytics" :system-logs="systemLogs" @next-step="goStep(5)" @add-log="addDemoLog" @update-status="updateDemoStatus" />
        <Step5Interaction v-else demo-mode report-id="DEMO-REPORT-SIM_80BD07" simulation-id="SIM_80BD07" :demo-report="demo.state.report" :demo-profiles="preparedProfiles" @add-log="addDemoLog" @update-status="updateDemoStatus" />
      </div>
    </main>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { createDemoPlaybackService } from '../../services/demoPlaybackService'
import GraphPanel from '../../components/GraphPanel.vue'
import Step1GraphBuild from '../../components/Step1GraphBuild.vue'
import Step2EnvSetup from '../../components/Step2EnvSetup.vue'
import Step3Simulation from '../../components/Step3Simulation.vue'
import Step4Report from '../../components/Step4Report.vue'
import Step5Interaction from '../../components/Step5Interaction.vue'
import LanguageSwitcher from '../../components/LanguageSwitcher.vue'
import ContentLanguageBadge from '../../components/ContentLanguageBadge.vue'

const { t } = useI18n(); const router = useRouter(); const demo = createDemoPlaybackService()
const viewMode = ref('split'); const currentStep = ref(1); const currentStatus = ref('processing'); const systemLogs = ref([]); const step1Phase = ref(0)
let step1Timers = []
const preparedProfiles = computed(() => demo.state.profiles.map((p,i) => ({ ...p, name:p.id || `agent_${i}`, username:p.name || `消费者${String(i+1).padStart(3,'0')}`, profession:p.role || '消费者', bio:p.summary || '', agent_role:'consumer', interested_topics:p.interests || p.cognition?.cognitive_style || [] })))
const demoConfig = computed(() => ({ time_config:{ total_simulation_hours:5, minutes_per_round:30, agents_per_hour_min:4, agents_per_hour_max:8, peak_hours:[12,20,21], work_hours:[9,10,11,14,15,16,17], morning_hours:[7,8], peak_activity_multiplier:1.5, work_activity_multiplier:1.1, morning_activity_multiplier:.8 }, platforms:['twitter','reddit'] }))
const ontologyProgress = computed(() => ({ message:step1Phase.value===0 ? '正在分析已导入的市场资料与预测目标…' : '本体定义已生成' })); const buildProgress = computed(() => ({ progress:step1Phase.value===1 ? 68 : 100 }))
const leftPanelStyle = computed(() => viewMode.value==='graph'?{width:'100%',opacity:1,transform:'translateX(0)'}:viewMode.value==='workbench'?{width:'0%',opacity:0,transform:'translateX(-20px)'}:{width:'50%',opacity:1,transform:'translateX(0)'})
const rightPanelStyle = computed(() => viewMode.value==='workbench'?{width:'100%',opacity:1,transform:'translateX(0)'}:viewMode.value==='graph'?{width:'0%',opacity:0,transform:'translateX(20px)'}:{width:'50%',opacity:1,transform:'translateX(0)'})
const statusText = computed(() => currentStatus.value==='completed'?t('common.completed'):currentStatus.value==='error'?t('common.error'):t('common.running'))
const zepGraphData = computed(() => {
  const visibleRound = currentStep.value < 3 ? 0 : Math.max(1, demo.state.currentRoundIndex + 1)
  const graph = demo.state.graph || { nodes: [], edges: [] }
  return {
    // 完整 Zep 快照没有 round 字段，应该始终完整展示；旧格式仍按轮次兼容。
    nodes: (graph.nodes || []).filter(n => n.round == null || n.round <= visibleRound).map(n => ({
      uuid: n.uuid || `demo-${n.id}`,
      name: n.name || n.label || '',
      labels: n.labels?.length ? n.labels : ['Entity', typeName(n.type)],
      attributes: n.attributes || { 演示轮次: n.round ?? 0, 类型: typeName(n.type) },
      summary: n.summary || (n.type === 'event' ? `${n.label}：${demo.currentRound?.summary || ''}` : '')
    })),
    edges: (graph.edges || []).filter(e => e.round == null || e.round <= visibleRound).map((e, i) => ({
      uuid: e.uuid || `demo-edge-${i}-${e.source}-${e.target}`,
      source_node_uuid: e.source_node_uuid || `demo-${e.source}`,
      target_node_uuid: e.target_node_uuid || `demo-${e.target}`,
      name: e.name || e.relation || '',
      fact_type: e.fact_type || '市场关系',
      fact: e.fact || `${e.relation || ''}（第 ${e.round ?? 0} 轮）`
    }))
  }
})
function typeName(type) { return ({brand:'品牌',product:'产品',consumer:'消费者',event:'市场事件'})[type] || '实体' }
function addDemoLog(msg) { const now=new Date(); systemLogs.value.push({time:now.toLocaleTimeString('en-US',{hour12:false})+`.${String(now.getMilliseconds()).padStart(3,'0')}`,msg}); if(systemLogs.value.length>100) systemLogs.value.shift() }
function updateDemoStatus(status) { currentStatus.value=status }
function refreshGraph() { if(currentStep.value===3) demo.goTo(demo.state.currentRoundIndex) }
function toggleMaximize(target) { viewMode.value=viewMode.value===target?'split':target }
function startStep1() { step1Timers.forEach(window.clearTimeout); currentStatus.value='processing'; step1Phase.value=0; addDemoLog('正在从预置市场资料生成消费者市场本体。'); step1Timers=[window.setTimeout(()=>{step1Phase.value=1;addDemoLog('本体生成完成，开始构建市场知识图谱。')},1500),window.setTimeout(()=>{step1Phase.value=2;currentStatus.value='completed';addDemoLog('市场知识图谱构建完成。')},3000)] }
function goStep(step) { currentStep.value=step; currentStatus.value=step===5?'completed':'processing'; if(step===1) startStep1(); if(step===3){demo.replay();addDemoLog('已进入预置市场模拟回放：SIM_80BD07。')} if(step===4)addDemoLog('正在逐章回放预置预测报告。'); if(step===5)addDemoLog('已进入预置结果的深度互动界面。') }
onMounted(async()=>{await demo.load();if(!demo.state.error)startStep1()}); onUnmounted(()=>{step1Timers.forEach(window.clearTimeout);demo.destroy()})
</script>

<style scoped>
.main-view{height:100vh;display:flex;flex-direction:column;overflow:hidden;background:#fff;font-family:'Microsoft YaHei',微软雅黑,sans-serif}.app-header{height:60px;position:relative;z-index:10;display:flex;align-items:center;justify-content:space-between;padding:0 24px;border-bottom:1px solid #eaeaea;background:#fff}.brand{cursor:pointer;font-weight:800;font-size:18px;letter-spacing:1px}.view-switcher{position:absolute;left:50%;transform:translateX(-50%);display:flex;gap:4px;padding:4px;border-radius:6px;background:#f5f5f5}.view-switcher button{border:0;border-radius:4px;padding:6px 16px;background:transparent;color:#666;cursor:pointer;font-size:12px;font-weight:600}.view-switcher button.active{background:#fff;color:#000;box-shadow:0 2px 4px rgba(0,0,0,.05)}.header-right{display:flex;align-items:center;gap:12px}.demo-badge{padding:3px 7px;border:1px solid #e2cdf0;border-radius:4px;background:#f5ecfa;color:#7b2d8e;font-size:10px;font-weight:700}.workflow-step{font-size:14px;font-weight:700}.status{font-size:12px;color:#666}.status.processing{color:#e95b28}.status.completed{color:#39934b}.content-area{flex:1;display:flex;overflow:hidden}.panel{height:100%;overflow:hidden;transition:width .4s,opacity .3s,transform .3s}.panel.left{border-right:1px solid #eaeaea}.panel :deep(.graph-panel),.panel :deep(.workbench-panel),.panel :deep(.env-setup-panel),.panel :deep(.simulation-panel),.panel :deep(.report-panel),.panel :deep(.interaction-panel){height:100%}.page-state{display:grid;flex:1;place-items:center;color:#999}@media(max-width:980px){.app-header{height:auto;min-height:60px;padding:10px 16px;flex-wrap:wrap}.view-switcher{order:3;position:static;width:100%;transform:none}.content-area{overflow:auto;flex-direction:column}.panel,.panel.left{width:100%!important;min-height:520px;border-right:0;border-bottom:1px solid #eaeaea;transform:none!important;opacity:1!important}.demo-badge,.workflow-step{display:none}}
</style>
