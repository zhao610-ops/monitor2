<template>
  <div class="demo-controls">
    <div class="controls-row main">
      <button class="ctrl-btn" :disabled="currentRound <= 1" @click="$emit('prev')">
        <span class="icon">⏮</span>{{ $t('demo.prevRound') }}
      </button>

      <button v-if="!playing" class="ctrl-btn primary" @click="$emit('play')">
        <span class="icon">▶</span>{{ finished ? $t('demo.replay') : $t('demo.play') }}
      </button>
      <button v-else class="ctrl-btn primary" @click="$emit('pause')">
        <span class="icon">⏸</span>{{ $t('demo.pause') }}
      </button>

      <button class="ctrl-btn" :disabled="currentRound >= totalRounds" @click="$emit('next')">
        {{ $t('demo.nextRound') }}<span class="icon">⏭</span>
      </button>
    </div>

    <div class="controls-row sub">
      <span class="round-display">{{ $t('demo.roundProgress', { current: currentRound, total: totalRounds }) }}</span>
      <span class="speed-group">
        <span class="speed-label">{{ $t('demo.speed') }}</span>
        <button
          v-for="s in [1, 2, 4]"
          :key="s"
          class="speed-btn"
          :class="{ active: speed === s }"
          @click="$emit('speed-change', s)"
        >
          {{ s }}x
        </button>
      </span>
      <button class="replay-btn" @click="$emit('replay')">↻ {{ $t('demo.replay') }}</button>
    </div>

    <div class="round-jump">
      <input
        type="range"
        :min="1"
        :max="totalRounds"
        :value="currentRound"
        class="round-slider"
        @input="$emit('jump', Number($event.target.value))"
      />
      <div class="round-labels">
        <span
          v-for="r in totalRounds"
          :key="r"
          class="round-label"
          :class="{ active: r === currentRound }"
          @click="$emit('jump', r)"
        >
          {{ r }}
        </span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n'

useI18n()

defineProps({
  playing: { type: Boolean, default: false },
  speed: { type: Number, default: 1 },
  currentRound: { type: Number, default: 1 },
  totalRounds: { type: Number, default: 10 },
  finished: { type: Boolean, default: false }
})

defineEmits(['play', 'pause', 'prev', 'next', 'jump', 'speed-change', 'replay'])
</script>

<style scoped>
.demo-controls {
  border: 1px solid #eaeaea;
  border-radius: 8px;
  padding: 14px 16px;
  background: #fff;
}

.controls-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.controls-row.main {
  margin-bottom: 10px;
}

.controls-row.sub {
  margin-bottom: 12px;
  justify-content: space-between;
}

.ctrl-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid #e0e0e0;
  background: #fafafa;
  color: #333;
  padding: 7px 14px;
  font-size: 13px;
  font-weight: 600;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.2s;
}

.ctrl-btn:hover:not(:disabled) {
  border-color: #333;
  color: #000;
}

.ctrl-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.ctrl-btn.primary {
  background: #000;
  border-color: #000;
  color: #fff;
  min-width: 120px;
  justify-content: center;
}

.ctrl-btn.primary:hover {
  background: #333;
}

.icon {
  font-size: 12px;
}

.round-display {
  font-family: 'JetBrains Mono', monospace;
  font-size: 13px;
  font-weight: 700;
  color: #000;
}

.speed-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.speed-label {
  font-size: 12px;
  color: #666;
}

.speed-btn {
  border: 1px solid #e0e0e0;
  background: #fff;
  color: #666;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 600;
  border-radius: 4px;
  cursor: pointer;
  transition: all 0.2s;
}

.speed-btn.active {
  background: #000;
  border-color: #000;
  color: #fff;
}

.replay-btn {
  border: 1px solid #e0e0e0;
  background: #fff;
  color: #666;
  padding: 5px 12px;
  font-size: 12px;
  font-weight: 600;
  border-radius: 6px;
  cursor: pointer;
  transition: all 0.2s;
}

.replay-btn:hover {
  border-color: #333;
  color: #000;
}

.round-slider {
  width: 100%;
  accent-color: #000;
}

.round-labels {
  display: flex;
  justify-content: space-between;
  margin-top: 6px;
}

.round-label {
  font-family: 'JetBrains Mono', monospace;
  font-size: 11px;
  color: #bbb;
  cursor: pointer;
  padding: 2px 4px;
  border-radius: 3px;
  transition: all 0.2s;
}

.round-label.active {
  color: #fff;
  background: #000;
  font-weight: 700;
}
</style>
