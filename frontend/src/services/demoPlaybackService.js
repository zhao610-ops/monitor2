import { reactive } from 'vue'

/**
 * 消费者市场静态动态演示 - 播放服务
 *
 * 职责：加载静态 JSON、维护当前轮次、播放速度与播放状态。
 * 页面仅订阅 state 并展示，不在此处做任何 UI 渲染。
 *
 * 安全约束：
 * - 只读取 frontend/public/demo/consumer-market/ 下的静态文件。
 * - 不调用任何后端模拟接口、不调用 LLM、不写数据库。
 * - 播放结果是确定性的（数据全部来自静态 JSON，无 Math.random）。
 */

const BASE_URL = `${import.meta.env.BASE_URL}demo/consumer-market/`

const DATA_FILES = [
  'manifest.json',
  'project.json',
  'profiles.json',
  'graph.json',
  'timeline.json',
  'analytics.json',
  'report.json'
]

// 1 倍速下每轮停留的基准时长（毫秒）
const BASE_INTERVAL_MS = 3000

export class DemoPlaybackService {
  constructor() {
    this.state = reactive({
      loading: true,
      error: null,
      manifest: null,
      project: null,
      profiles: [],
      graph: { nodes: [], edges: [] },
      timeline: [],
      analytics: null,
      report: null,
      // 0-based 当前轮次索引
      currentRoundIndex: 0,
      playing: false,
      speed: 1,
      finished: false
    })
    this._timer = null
  }

  get currentRound() {
    return this.state.timeline[this.state.currentRoundIndex] || null
  }

  get totalRounds() {
    return this.state.timeline.length
  }

  async load() {
    this.state.loading = true
    this.state.error = null
    try {
      const results = await Promise.all(
        DATA_FILES.map((file) =>
          fetch(BASE_URL + file).then((res) => {
            if (!res.ok) {
              throw new Error(`${file}: HTTP ${res.status}`)
            }
            return res.json()
          })
        )
      )

      const [manifest, project, profiles, graph, timeline, analytics, report] = results

      this.state.manifest = manifest
      this.state.project = project
      this.state.profiles = Array.isArray(profiles) ? profiles : []
      this.state.graph = graph || { nodes: [], edges: [] }
      this.state.timeline = Array.isArray(timeline) ? timeline : timeline?.rounds || []
      this.state.analytics = analytics
      this.state.report = report

      this.state.currentRoundIndex = 0
      this.state.playing = false
      this.state.finished = false
    } catch (err) {
      this.state.error = err?.message || String(err)
    } finally {
      this.state.loading = false
    }
  }

  start() {
    if (!this.totalRounds) return
    if (this.state.finished) {
      this.state.currentRoundIndex = 0
      this.state.finished = false
    }
    this.state.playing = true
    this._applyTimer()
  }

  pause() {
    this.state.playing = false
    this._clearTimer()
  }

  next() {
    this.pause()
    if (this.state.currentRoundIndex < this.totalRounds - 1) {
      this.state.currentRoundIndex += 1
    } else {
      this.state.finished = true
    }
  }

  prev() {
    this.pause()
    if (this.state.currentRoundIndex > 0) {
      this.state.currentRoundIndex -= 1
    }
  }

  goTo(index) {
    this.pause()
    if (!this.totalRounds) return
    const clamped = Math.max(0, Math.min(this.totalRounds - 1, Number(index) || 0))
    this.state.currentRoundIndex = clamped
    if (clamped === this.totalRounds - 1) {
      this.state.finished = false
    }
  }

  setSpeed(speed) {
    const s = Number(speed) || 1
    this.state.speed = s
    if (this.state.playing) {
      this._applyTimer()
    }
  }

  replay() {
    this.state.currentRoundIndex = 0
    this.state.finished = false
    this.state.playing = true
    this._applyTimer()
  }

  _applyTimer() {
    this._clearTimer()
    if (!this.state.playing) return
    const ms = BASE_INTERVAL_MS / this.state.speed
    this._timer = setInterval(() => this._tick(), ms)
  }

  _clearTimer() {
    if (this._timer) {
      clearInterval(this._timer)
      this._timer = null
    }
  }

  _tick() {
    if (this.state.currentRoundIndex < this.totalRounds - 1) {
      this.state.currentRoundIndex += 1
    } else {
      this.pause()
      this.state.finished = true
    }
  }

  destroy() {
    this._clearTimer()
    this.state.playing = false
  }
}

export function createDemoPlaybackService() {
  return new DemoPlaybackService()
}
