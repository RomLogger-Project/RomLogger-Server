// Who a vehicle is shared with (docs/interfaces/vehicle_access_v1.md).
import { tx } from '@/shared/i18n'
import type { Share } from '@/shared/api'
import { localInputToUtcIso } from '@/shared/datetime'

export type ShareRole = Share['role']
export const SHARE_ROLE: Record<ShareRole, string> = { viewer: tx('vehicles.shareViewer'), manager: tx('vehicles.shareManager') }

/** A manager is chosen by an owner; other managers can only add and change viewers. */
export const canEditShare = (role: ShareRole, owner: boolean) => owner || role === 'viewer'

/** The access ends when the chosen day (in the display time zone) is over. */
export const expiryOf = (day: string, tz: string): string | null => (day ? localInputToUtcIso(`${day}T23:59:59`, tz) : null)
