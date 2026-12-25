/**
 * Languages of the screens. Texts live in src/locales/<language>.ts and are read with
 * tx('feature.key', { name: value }).
 *
 * The language is fixed while the page is open: main.ts loads its texts before any other
 * module runs, so tx() also works in module-level tables (menu titles, labels). Changing the
 * language reloads the page.
 *
 * To add a language: add src/locales/<language>.ts and one entry to LANGUAGES.
 */
import { createI18n } from 'vue-i18n'
import type ja from '@/locales/ja'

type Texts<T> = { [K in keyof T]: T[K] extends string ? string : Texts<T[K]> }
/** Shape of a language file: the same keys as Japanese. */
export type Messages = Texts<typeof ja>
type Keys<T> = { [K in keyof T & string]: T[K] extends string ? K : `${K}.${Keys<T[K]>}` }[keyof T & string]
export type MessageKey = Keys<typeof ja>

export const LANGUAGES = {
  ja: { label: '日本語', number: 'ja-JP', date: 'ja-JP', load: () => import('@/locales/ja') },
  // sv-SE writes dates as 2026-12-25, which reads the same everywhere.
  en: { label: 'English', number: 'en-US', date: 'sv-SE', load: () => import('@/locales/en') },
} as const
export type Language = keyof typeof LANGUAGES

const KEY = 'romlogger-web:language'
const isLanguage = (v: unknown): v is Language => typeof v === 'string' && v in LANGUAGES

/** The language chosen in the settings; null = follow the browser. */
export function chosenLanguage(): Language | null {
  try { const v = localStorage.getItem(KEY); return isLanguage(v) ? v : null } catch { return null }
}

/** First language of the browser that has texts; English when there is none. */
export function detectLanguage(preferred: readonly string[]): Language {
  for (const p of preferred) { const l = p.toLowerCase().split('-')[0]; if (isLanguage(l)) return l }
  return 'en'
}

export function chooseLanguage(l: Language | null): void {
  try { if (l) localStorage.setItem(KEY, l); else localStorage.removeItem(KEY) } catch { /* private mode */ }
  window.location.reload()
}

let current: Language = 'ja'
export const language = (): Language => current

const i18n = createI18n({ legacy: false, locale: 'ja', fallbackLocale: false, messages: {} as Record<string, Messages> })

export async function loadLanguage(l: Language): Promise<void> {
  i18n.global.setLocaleMessage(l, (await LANGUAGES[l].load()).default)
  i18n.global.locale.value = l
  current = l
}

/** Text of a key in the current language. */
export function tx(key: MessageKey, values: Record<string, unknown> = {}): string {
  return i18n.global.t(key, values)
}
