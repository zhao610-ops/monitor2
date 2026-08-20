/**
 * 临时存储待上传的文件和需求
 * 用于首页点击启动引擎后立即跳转，在Process页面再进行API调用
 */
import { reactive } from 'vue'

const state = reactive({
  files: [],
  simulationRequirement: '',
  consumerProfileRequirement: '',
  consumerAgentCount: 30,
  isPending: false
})

export function setPendingUpload(files, requirement, consumerProfileRequirement, consumerAgentCount) {
  state.files = files
  state.simulationRequirement = requirement
  state.consumerProfileRequirement = consumerProfileRequirement
  state.consumerAgentCount = consumerAgentCount
  state.isPending = true
}

export function getPendingUpload() {
  return {
    files: state.files,
    simulationRequirement: state.simulationRequirement,
    consumerProfileRequirement: state.consumerProfileRequirement,
    consumerAgentCount: state.consumerAgentCount,
    isPending: state.isPending
  }
}

export function clearPendingUpload() {
  state.files = []
  state.simulationRequirement = ''
  state.consumerProfileRequirement = ''
  state.consumerAgentCount = 30
  state.isPending = false
}

export default state
