import { tx } from '@/shared/i18n'
import type { FeatureDef } from '@/app/feature'

// W6-D: the login page. Public (no session needed) and rendered without the main layout;
// the server still refuses every data API until login (web_auth_v1 §4).
export default {
  id: 'auth',
  public: true,
  routes: [{ path: '/login', component: () => import('./LoginPage.vue'), meta: { title: tx('auth.logIn') } }],
} satisfies FeatureDef
