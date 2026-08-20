import { createI18n } from 'vue-i18n'
import languages from '../../../locales/languages.json'

const localeFiles = import.meta.glob('../../../locales/!(languages).json', { eager: true })

const messages = {}
const availableLocales = []
const supportedLocales = ['zh', 'en']

for (const path in localeFiles) {
  const key = path.match(/\/([^/]+)\.json$/)[1]
  if (languages[key] && supportedLocales.includes(key)) {
    messages[key] = localeFiles[path].default
    availableLocales.push({ key, label: languages[key].label })
  }
}

availableLocales.sort(
  (a, b) => supportedLocales.indexOf(a.key) - supportedLocales.indexOf(b.key)
)

const storedLocale = localStorage.getItem('locale')
const savedLocale = supportedLocales.includes(storedLocale) ? storedLocale : 'zh'

const i18n = createI18n({
  legacy: false,
  locale: savedLocale,
  fallbackLocale: 'zh',
  messages
})

export { availableLocales }
export default i18n
