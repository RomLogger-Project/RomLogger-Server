// SVG icons (@mdi/js, Apache-2.0) bundled locally: no icon font / CDN.
import {
  mdiViewDashboardOutline, mdiCalendarMonthOutline, mdiChartLine, mdiMapMarkerPath, mdiDownload,
  mdiInformationOutline, mdiThemeLightDark, mdiCarOutline, mdiChevronLeft, mdiChevronRight,
  mdiAlertCircleOutline, mdiCheckCircleOutline, mdiFlaskOutline, mdiDatabaseOutline, mdiRefresh,
  mdiMagnify, mdiClose, mdiMapOutline, mdiOpenInNew, mdiClockOutline, mdiHelpCircleOutline, mdiClipboardCheckOutline,
  mdiAccountCircleOutline, mdiLogout, mdiLogin, mdiKeyOutline, mdiShieldAccountOutline, mdiLinkVariant, mdiLinkVariantOff,
  mdiGauge,
} from '@mdi/js'

export const icons = {
  dashboard: mdiViewDashboardOutline, calendar: mdiCalendarMonthOutline, analysis: mdiChartLine,
  trips: mdiMapMarkerPath, export: mdiDownload, info: mdiInformationOutline, theme: mdiThemeLightDark,
  vehicle: mdiCarOutline, prev: mdiChevronLeft, next: mdiChevronRight, error: mdiAlertCircleOutline,
  ok: mdiCheckCircleOutline, synthetic: mdiFlaskOutline, real: mdiDatabaseOutline, refresh: mdiRefresh,
  search: mdiMagnify, close: mdiClose, map: mdiMapOutline, open: mdiOpenInNew, clock: mdiClockOutline,
  help: mdiHelpCircleOutline, plans: mdiClipboardCheckOutline, display: mdiGauge,
  account: mdiAccountCircleOutline, logout: mdiLogout, login: mdiLogin, key: mdiKeyOutline,
  access: mdiShieldAccountOutline, link: mdiLinkVariant, unlink: mdiLinkVariantOff,
}
export type IconName = keyof typeof icons
