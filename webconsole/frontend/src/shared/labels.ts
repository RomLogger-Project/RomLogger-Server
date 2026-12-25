// Japanese labels of codes sent by the logger. Unknown codes are shown as they are.
import { tx } from '@/shared/i18n'
const EVENT: Record<string, string> = {
  logging_start: tx('common.recordingStarted'), logger_started: tx('common.recordingStarted'), logging_stop: tx('common.recordingEnded'), logger_stopped: tx('common.recordingEnded'),
  segment_start: tx('common.segmentStarted'), source_state: tx('common.connectionChanged'), values_missing: tx('common.someValuesMissing'),
  spool_pressure: tx('common.deviceStorageLow'), queue_drop: tx('common.unprocessedDataDiscarded'), write_failure: tx('common.writingToTheDeviceFailed'),
  profile_fallback: tx('common.measurementChangeFailed'), ecu_gap: tx('common.ecuDataMissing'),
  gnss_unavailable: tx('common.noGnssFix'), gnss_fix_lost: tx('common.gnssFixLost'),
}
export const eventLabel = (code: string | null | undefined, fallback = '—') => (code ? EVENT[code] ?? code : fallback)

const LOGGER_STATE: Record<string, string> = {
  not_started: tx('common.notStarted'), starting: tx('common.starting'), logging: tx('common.recording2'), stopped: tx('common.stopped'), error: tx('common.error2'), unknown: tx('common.unknown'),
}
export const loggerStateLabel = (code: string) => LOGGER_STATE[code] ?? code
