// Server settings and AI access (docs/interfaces/admin_api_v1.md §8).
import { adminGet, adminPost } from '@/shared/adminClient'

export type AiClient = 'chatgpt' | 'claude' | 'local_apps'
export interface ServerValues {
  public_url: string; plan_delivery: boolean; announce_gzip: boolean; ai_enabled: boolean; ai_clients: AiClient[]
}
/** `locked`: fixed by the environment variables of the server. */
export interface ServerSettings { values: ServerValues; locked: (keyof ServerValues)[] }

export type AiRole = 'reader' | 'planner'
export interface AiAccess { subject: string; label: string | null; disabled: boolean; roles: string[]; vehicle_ids: string[] }
export interface AiAccessList { local_issuer: string; access: AiAccess[] }

export const serverApi = {
  settings: () => adminGet<ServerSettings>('settings'),
  save: (changes: Partial<ServerValues>) => adminPost<ServerSettings>('settings', changes),
  access: () => adminGet<AiAccessList>('ai-access'),
  setAccess: (a: { subject: string; label?: string; roles: AiRole[]; vehicle_ids: string[] }) => adminPost<AiAccessList>('ai-access', a),
}
