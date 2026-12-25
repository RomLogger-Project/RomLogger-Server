import 'vuetify/styles'
import { createVuetify } from 'vuetify'
import { aliases, mdi } from 'vuetify/iconsets/mdi-svg'
import { ja } from 'vuetify/locale'

export const vuetify = createVuetify({
  locale: { locale: 'ja', messages: { ja } },
  icons: { defaultSet: 'mdi', aliases, sets: { mdi } },
  theme: {
    defaultTheme: 'system',
    themes: {
      light: { colors: { background: '#f4f6f8', surface: '#ffffff', primary: '#1f6feb', secondary: '#5b6b7f', real: '#2e7d32', synthetic: '#8e24aa' } },
      dark: { dark: true, colors: { background: '#0d1117', surface: '#161b22', primary: '#58a6ff', secondary: '#8b9bb0', real: '#66bb6a', synthetic: '#ce93d8' } },
    },
  },
  defaults: { VCard: { variant: 'flat', border: true }, VBtn: { variant: 'tonal' } },
})
