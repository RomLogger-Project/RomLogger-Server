// Recent runs of the selected vehicle, for target pickers.
import { ref } from 'vue'
import { api, type RunItem } from '@/shared/api'
import { runListData, store } from '@/shared/store'
import { addDays } from '@/shared/datetime'
import { fmtDateTime, fmtDuration, fmtTime, localDate } from '@/shared/time'

export const RUN_CLASS_LABEL: Record<string, string> = { real_only: '実測', synthetic_only: '試験のみ', mixed: '実測＋試験', no_observations: 'データなし' }

export function runTitle(r: RunItem, tz: string): string {
  return `${fmtDateTime(r.first_captured_at, tz, false)} – ${fmtTime(r.last_captured_at, tz).slice(0, 5)}（${fmtDuration(r.duration_s)}${store.testData || r.data_class === 'no_observations' ? '・' + RUN_CLASS_LABEL[r.data_class] : ''}）`
}

export function useRuns() {
  const runs = ref<RunItem[]>([])
  const loading = ref(false)
  const error = ref<string | null>(null)
  async function load(date?: string) {
    const vid = store.vehicleId
    if (!vid) return
    loading.value = true; error.value = null
    try {
      const today = localDate(Date.now(), store.displayTz)
      const days = store.status?.limits?.runs_max_days ?? 92
      const range = date ? { from_date: date, to_date: date } : { from_date: addDays(today, -(days - 1)), to_date: today }
      runs.value = (await api.runs(vid, { ...range, data: runListData(), limit: 200 })).items
    } catch (e) { error.value = (e as Error).message; runs.value = [] } finally { loading.value = false }
  }
  return { runs, loading, error, load }
}
