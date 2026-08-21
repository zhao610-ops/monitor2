/**
 * 临时存储待上传的文件和需求
 * 用于首页点击启动引擎后立即跳转，在Process页面再进行API调用
 */
import { reactive } from 'vue'

const state = reactive({
  files: [],
  simulationRequirement: '',
  consumerAgentCount: 30,
  contentLocale: 'zh',
  isPending: false
})

export function setPendingUpload(files, requirement, consumerAgentCount, contentLocale) {
  state.files = files
  state.simulationRequirement = requirement
  state.consumerAgentCount = consumerAgentCount
  state.contentLocale = contentLocale
  state.isPending = true
}

export function getPendingUpload() {
  return {
    files: state.files,
    simulationRequirement: state.simulationRequirement,
    consumerAgentCount: state.consumerAgentCount,
    contentLocale: state.contentLocale,
    isPending: state.isPending
  }
}

export function clearPendingUpload() {
  state.files = []
  state.simulationRequirement = ''
  state.consumerAgentCount = 30
  state.contentLocale = 'zh'
  state.isPending = false
}

export default state
