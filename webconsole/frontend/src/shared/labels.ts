// Japanese labels of codes sent by the logger. Unknown codes are shown as they are.
const EVENT: Record<string, string> = {
  logging_start: '記録開始', logger_started: '記録開始', logging_stop: '記録終了', logger_stopped: '記録終了',
  segment_start: '区間の開始', source_state: '接続状態の変化', values_missing: '一部の値が欠測',
  spool_pressure: '端末の空き容量不足', queue_drop: '処理待ちのデータを破棄', write_failure: '端末への書き込み失敗',
  profile_fallback: '計測の変更に失敗', ecu_gap: 'ECU の欠測',
  gnss_unavailable: 'GNSS の測位なし', gnss_fix_lost: 'GNSS の測位が途切れた',
}
export const eventLabel = (code: string | null | undefined, fallback = '—') => (code ? EVENT[code] ?? code : fallback)

const LOGGER_STATE: Record<string, string> = {
  not_started: '未開始', starting: '開始処理中', logging: '記録中', stopped: '停止中', error: 'エラー', unknown: '不明',
}
export const loggerStateLabel = (code: string) => LOGGER_STATE[code] ?? code
