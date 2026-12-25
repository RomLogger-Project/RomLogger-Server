import { afterEach, describe, expect, it } from 'vitest'
import en from '@/locales/en'
import ja from '@/locales/ja'
import { detectLanguage, loadLanguage, tx, type MessageKey } from './i18n'
import { serverMessage } from './serverMessage'
import { fmtAge, fmtDateTime, fmtNum } from './time'

const flat = (o: object, p = ''): [string, string][] =>
  Object.entries(o).flatMap(([k, v]) => (typeof v === 'string' ? [[p + k, v] as [string, string]] : flat(v, `${p}${k}.`)))
const names = (s: string) => [...new Set([...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]))].sort()

afterEach(() => loadLanguage('ja'))

describe('language files', () => {
  it('use the same values in every language', () => {
    const other = Object.fromEntries(flat(en))
    for (const [k, v] of flat(ja)) expect(names(other[k]), k).toEqual(names(v))
  })
  it('have no Japanese left in English', () => {
    for (const [k, v] of flat(en)) expect(v, k).not.toMatch(/[ぁ-んァ-ヶ一-龠、。（）：]/)
  })
})

describe('every text', () => {
  it('can be shown (@ and | need {\'@\'} and {\'|\'})', async () => {
    for (const [l, texts] of [['ja', ja], ['en', en]] as const) {
      await loadLanguage(l)
      for (const [k, v] of flat(texts)) {
        expect(v.replace(/\{'[@|]'\}/g, ''), k).not.toContain('|')
        expect(() => tx(k as MessageKey), k).not.toThrow()
      }
    }
  })
})

describe('screens', () => {
  it('have no texts outside the language files', () => {
    const files = import.meta.glob(['/src/**/*.{ts,vue}', '!/src/locales/**', '!/src/**/*.test.ts', '!/src/**/mock/**', '!/src/shared/serverMessage.ts', '!/src/shared/i18n.ts'],
      { query: '?raw', import: 'default', eager: true }) as Record<string, string>
    expect(Object.keys(files).length).toBeGreaterThan(50)
    for (const [f, s] of Object.entries(files)) {
      const code = s.replace(/\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->|(^|\s)\/\/.*$/gm, '')
      expect(code.match(/.*[ぁ-んァ-ヶ一-龠].*/)?.[0], f).toBeUndefined()
    }
  })
})

describe('language of the page', () => {
  it('follows the browser, with English for languages without texts', () => {
    expect(detectLanguage(['ja-JP', 'en'])).toBe('ja')
    expect(detectLanguage(['de-DE', 'en-GB', 'ja'])).toBe('en')
    expect(detectLanguage(['fr'])).toBe('en')
    expect(detectLanguage([])).toBe('en')
  })
  it('changes texts, dates and numbers', async () => {
    const t = '2026-12-24T22:00:00Z'
    expect([tx('common.cancel'), fmtDateTime(t, 'Asia/Tokyo'), fmtAge(t, Date.parse(t) + 5000)]).toEqual(['キャンセル', '2026/12/25 07:00:00', '5秒前'])
    await loadLanguage('en')
    // The formatter cache is per language: a page never changes its language without a reload.
    expect([tx('common.cancel'), fmtAge(t, Date.parse(t) + 5000), fmtNum(1234.5)]).toEqual(['Cancel', '5 s ago', '1,234.5'])
  })
})

describe('server errors', () => {
  it('keep the server text in Japanese and use the code in English', async () => {
    expect(serverMessage('not_found', '車両が見つかりません', 404)).toBe('車両が見つかりません')
    await loadLanguage('en')
    expect(serverMessage('not_found', '車両が見つかりません', 404)).toBe('Not found')
    expect(serverMessage('brand_new', '新しいエラー', 500)).toBe('Error (brand_new)')
    expect(serverMessage('brand_new', 'plain text', 500)).toBe('plain text')
  })
})
