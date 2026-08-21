<template>
  <span v-if="showBadge" class="content-language-badge">
    {{ $t('main.contentLanguage', { language: languageLabel }) }}
  </span>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  contentLocale: { type: String, default: '' }
})

const { locale, t } = useI18n()
const showBadge = computed(() => {
  return ['zh', 'en'].includes(props.contentLocale) && props.contentLocale !== locale.value
})
const languageLabel = computed(() => {
  return props.contentLocale === 'en' ? t('main.languageEn') : t('main.languageZh')
})
</script>

<style scoped>
.content-language-badge {
  padding: 4px 8px;
  border: 1px solid #d8c7a6;
  background: #fffaf0;
  color: #765f34;
  font-size: 0.72rem;
  white-space: nowrap;
}
</style>
