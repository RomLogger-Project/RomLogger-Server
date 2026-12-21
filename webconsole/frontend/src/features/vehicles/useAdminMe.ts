// /admin/v1/me, loaded once per page visit: tells whether pairing is enabled on the Server.
import { ref } from 'vue'
import { vehiclesApi, type AdminMe } from './api'

export function useAdminMe() {
  const me = ref<AdminMe | null>(null)
  const meError = ref<unknown>(null)
  async function loadMe() {
    try { me.value = await vehiclesApi.me(); meError.value = null } catch (e) { meError.value = e; me.value = null }
  }
  return { me, meError, loadMe }
}
