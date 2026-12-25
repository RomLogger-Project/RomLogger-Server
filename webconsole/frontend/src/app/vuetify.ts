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
      light: {
        colors: {
          background: '#dfe7e9', surface: '#ffffff', 'surface-head': '#edf3f4', bar: '#ffffff',
          nav: '#17323a', 'on-nav': '#d5e2e5', 'nav-active': '#ffffff', accent: '#f2a33a',
          primary: '#0b7285', secondary: '#536a72', real: '#0b7285', warning: '#b45f06', info: '#2563a8', success: '#2b7a3d', error: '#c0322b',
        },
        variables: { 'border-color': '#17323a', 'border-opacity': 0.2 },
      },
      dark: {
        dark: true,
        colors: {
          background: '#0c1417', surface: '#1a272c', 'surface-head': '#22333a', bar: '#142025',
          nav: '#08262e', 'on-nav': '#c3d3d7', 'nav-active': '#ffffff', accent: '#f2a33a',
          primary: '#56bccd', secondary: '#93a9b0', real: '#56bccd', warning: '#f0ad4e', info: '#6cb0ee', success: '#6cc081', error: '#f0776c',
        },
        variables: { 'border-color': '#cfe3e8', 'border-opacity': 0.18 },
      },
    },
  },
  defaults: { VCard: { variant: 'flat', border: true }, VBtn: { variant: 'tonal' } },
})
