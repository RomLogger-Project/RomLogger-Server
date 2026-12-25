// URL-query state shared by the comparison views (targets, parameters) and the
// vehicle parameter catalog. Everything that defines "what is shown" is in the URL.
import { tx } from '@/shared/i18n'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, type Parameter } from '@/shared/api'
import { store } from '@/shared/store'
import { joinTargets, parseTargets, type TargetToken } from './targets'

export const one = (v: unknown) => (typeof v === 'string' && v ? v : undefined)

export function useAnalysisQuery() {
  const route = useRoute()
  const router = useRouter()
  const targets = computed(() => parseTargets(route.query.targets))
  function patch(p: Record<string, string | undefined>) {
    const next: Record<string, string> = {}
    for (const [k, v] of Object.entries({ ...route.query, ...p })) if (typeof v === 'string' && v) next[k] = v
    void router.replace({ query: next })
  }
  const setTargets = (ts: TargetToken[]) => patch({ targets: joinTargets(ts) || undefined })
  return { route, targets, patch, setTargets }
}

/** Parameters declared for the vehicle (positions excluded: they belong to 走行履歴). */
export function useParameters() {
  const params = ref<Parameter[]>([])
  const loading = ref(false)
  const error = ref<string | null>(null)
  watch(() => store.vehicleId, async (vid) => {
    if (!vid) return
    loading.value = true; error.value = null
    try { params.value = (await api.parameters(vid)).items.filter((p) => !p.is_position) } catch (e) {
      error.value = (e as Error).message; params.value = []
    } finally { loading.value = false }
  }, { immediate: true })
  const items = computed(() => params.value.map((p) => ({
    value: p.parameter_id, title: `${p.parameter_id}  ${p.name ?? ''}`.trim(),
    sub: tx('common.joinUnitKind', { unit: p.unit_conflict ? p.units_seen.map((u) => u ?? tx('analysis.noUnit')).join(' / ') + tx('analysis.multipleUnits') : p.unit ?? tx('analysis.noUnit'), kind: p.sensor_kind }),
  })))
  const ids = computed(() => new Set(params.value.map((p) => p.parameter_id)))
  return { params, loading, error, items, ids }
}
