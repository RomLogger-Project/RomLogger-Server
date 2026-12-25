<script setup lang="ts">
// Recent pairing codes of a vehicle. Code values are never returned by the API.
import type { CodeStatus } from '../api'
import { CODE_STATE, DEVICE_STATE, shortId } from '../rules'
import { fmtDateTime } from '@/shared/time'
import { store } from '@/shared/store'

defineProps<{ codes: CodeStatus[] }>()
const when = (c: CodeStatus) => c.consumed_at ?? c.revoked_at ?? (c.state === 'expired' ? c.expires_at : null)
</script>

<template>
  <v-table density="compact" data-test="codes-table">
    <thead class="text-no-wrap"><tr><th>発行</th><th>有効期限</th><th>状態</th><th>使用・取消の日時</th><th>登録された端末</th></tr></thead>
    <tbody>
      <tr v-for="c in codes" :key="c.enrollment_id" :data-test="'code-row-' + c.enrollment_id" :data-state="c.state">
        <td class="text-no-wrap">{{ fmtDateTime(c.created_at, store.displayTz) }}</td>
        <td class="text-no-wrap">{{ fmtDateTime(c.expires_at, store.displayTz) }}</td>
        <td><v-chip size="small" label variant="tonal" :color="CODE_STATE[c.state].color" :title="CODE_STATE[c.state].note">{{ CODE_STATE[c.state].label }}</v-chip></td>
        <td class="text-no-wrap">{{ fmtDateTime(when(c), store.displayTz) }}</td>
        <td>
          <template v-if="c.device_id">
            <span class="mono" :title="c.device_id">{{ shortId(c.device_id) }}</span>
            <v-chip v-if="c.device_state" size="x-small" label variant="tonal" class="ml-1" :color="DEVICE_STATE[c.device_state].color">{{ DEVICE_STATE[c.device_state].label }}</v-chip>
          </template>
          <span v-else class="text-medium-emphasis">—</span>
        </td>
      </tr>
    </tbody>
  </v-table>
</template>
