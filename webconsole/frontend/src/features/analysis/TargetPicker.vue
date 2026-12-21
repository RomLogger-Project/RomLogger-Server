<script setup lang="ts">
// Picks up to MAX_TARGETS comparison targets: runs (recent list) and calendar days.
import { computed, onMounted, ref } from 'vue'
import { store } from '@/shared/store'
import { isDate } from '@/shared/datetime'
import { fmtDateTime, fmtTime } from '@/shared/time'
import { MAX_TARGETS, TARGET_COLORS, dayToken, parseToken, runToken, type TargetToken } from './targets'
import { runTitle, useRuns } from './useRuns'

const props = withDefaults(defineProps<{ modelValue: TargetToken[]; max?: number }>(), { max: MAX_TARGETS })
const emit = defineEmits<{ 'update:modelValue': [TargetToken[]] }>()

const { runs, loading, error, load } = useRuns()
onMounted(() => load())

const full = computed(() => props.modelValue.length >= props.max)
const runItems = computed(() => runs.value
  .filter((r) => !props.modelValue.some((t) => t.token === runToken(r.run_id)))
  .map((r) => ({ title: runTitle(r, store.displayTz), value: r.run_id })))

function add(token: string) {
  const t = parseToken(token)
  if (!t || full.value || props.modelValue.some((x) => x.token === t.token)) return
  emit('update:modelValue', [...props.modelValue, t])
}
function remove(token: string) { emit('update:modelValue', props.modelValue.filter((t) => t.token !== token)) }

const pickedRun = ref<string | null>(null)
function onRun(id: string | null) { if (id) add(runToken(id)); pickedRun.value = null }
const day = ref('')
function addDay() { if (isDate(day.value)) { add(dayToken(day.value)); day.value = '' } }

function label(t: TargetToken): string {
  if (t.kind === 'run') {
    const r = runs.value.find((x) => x.run_id === t.value)
    return r ? `run ${runTitle(r, store.displayTz)}` : `run ${t.value.slice(0, 8)}…`
  }
  if (t.kind === 'day') return `${t.value}（終日・${store.displayTz}）`
  const [a, b] = t.value.split('/')
  return `${fmtDateTime(a, store.displayTz)} – ${fmtTime(b, store.displayTz)}`
}
defineExpose({ label })
</script>

<template>
  <div class="d-flex flex-column ga-2" data-test="target-picker">
    <div class="d-flex flex-wrap align-center ga-2">
      <span class="text-subtitle-2">比較する対象</span>
      <span class="text-caption text-medium-emphasis">最大 {{ max }} 件（run または日）。各対象は別々に集計し、合算しません。</span>
    </div>
    <div class="d-flex flex-wrap ga-2" data-test="target-chips">
      <v-chip v-for="(t, i) in modelValue" :key="t.token" closable label size="small" :data-test="'target-' + t.kind"
              :style="{ borderLeft: `4px solid ${TARGET_COLORS[i % TARGET_COLORS.length]}` }" @click:close="remove(t.token)">
        {{ i + 1 }}. {{ label(t) }}
      </v-chip>
      <span v-if="!modelValue.length" class="text-body-2 text-medium-emphasis">対象が選ばれていません</span>
    </div>
    <v-row density="compact">
      <v-col cols="12" md="7">
        <v-autocomplete v-model="pickedRun" :items="runItems" :loading="loading" :disabled="full" label="run を追加"
                        :error-messages="error ?? undefined" no-data-text="run がありません" density="compact" variant="outlined"
                        hide-details="auto" data-test="target-run" @update:model-value="onRun" />
      </v-col>
      <v-col cols="8" md="3">
        <v-text-field v-model="day" type="date" label="日を追加" density="compact" variant="outlined" hide-details :disabled="full" data-test="target-day" />
      </v-col>
      <v-col cols="4" md="2">
        <v-btn block :disabled="full || !day" data-test="target-day-add" @click="addDay">日を追加</v-btn>
      </v-col>
    </v-row>
  </div>
</template>
