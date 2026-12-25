import 'vuetify/styles'
import { createVuetify } from 'vuetify'
import { aliases, mdi } from 'vuetify/iconsets/mdi-svg'
import { en, ja } from 'vuetify/locale'
import { language } from '@/shared/i18n'

export const vuetify = createVuetify({
  locale: { locale: language(), messages: { ja, en } },
  icons: { defaultSet: 'mdi', aliases, sets: { mdi } },
  theme: {
    defaultTheme: 'system',
    themes: {
      light: {
        colors: {
          background: '#e3e3e6', surface: '#ffffff', 'surface-head': '#f1f1f3', bar: '#17171a', 'on-bar': '#f4f4f5',
          nav: '#0d0d0f', 'on-nav': '#d2d2d6', 'nav-active': '#ffffff', accent: '#e10a2b',
          primary: '#c4122f', 'on-primary': '#ffffff', secondary: '#5c5c64', real: '#3a3a42',
          warning: '#a85a00', info: '#2f5f95', success: '#2b7a3d', error: '#b3261e',
        },
        variables: { 'border-color': '#17171a', 'border-opacity': 0.2 },
      },
      dark: {
        dark: true,
        colors: {
          background: '#0a0a0b', surface: '#19191c', 'surface-head': '#242428', bar: '#111113', 'on-bar': '#f4f4f5',
          nav: '#000000', 'on-nav': '#c9c9ce', 'nav-active': '#ffffff', accent: '#f0263f',
          primary: '#f5474b', 'on-primary': '#ffffff', secondary: '#a1a1aa', real: '#a1a1aa',
          warning: '#f0ad4e', info: '#7fb2e5', success: '#6cc081', error: '#ff8a80',
        },
        variables: { 'border-color': '#f4f4f5', 'border-opacity': 0.17 },
      },
    },
  },
  defaults: { VCard: { variant: 'flat', border: true }, VBtn: { variant: 'tonal' } },
})
