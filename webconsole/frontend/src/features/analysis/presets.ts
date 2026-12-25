// Analysis presets. A preset only NAMES candidates; it is resolved against the
// parameters that actually exist for the vehicle/run (profile revisions). Anything
// not found is shown as "未取得" and never synthesised.
//
// IDs: standard RomRaider SSM IDs (P8 = Engine Speed, ...). Extended parameters
// (IAM / FBKC / FLKC, "E..." IDs) differ per ECU definition, so they are matched by
// the parameter NAME the logger reported, with the ID list as a first choice.
import type { Parameter } from '@/shared/api'

export interface PresetItem { label: string; ids?: string[]; names?: RegExp[]; sensor?: string }
export interface Preset { key: string; title: string; description: string; items: PresetItem[]; note?: string }

export const PRESETS: Preset[] = [
  {
    key: 'engine', title: 'エンジン', description: '回転数・ブースト・スロットル・水温・吸気温',
    items: [
      { label: '回転数', ids: ['P8'], names: [/^engine speed/i] },
      { label: 'ブースト（吸気管相対圧）', ids: ['P25'], names: [/manifold relative pressure/i, /boost/i] },
      { label: 'スロットル開度', ids: ['P13'], names: [/throttle opening/i] },
      { label: '水温', ids: ['P2'], names: [/coolant temp/i] },
      { label: '吸気温', ids: ['P11'], names: [/intake air temp/i] },
    ],
  },
  {
    key: 'knock_fuel', title: 'ノック／燃調', description: 'IAM・FBKC・FLKC・空燃比・A/F補正/学習',
    items: [
      { label: 'IAM', names: [/^IAM\b/i, /ignition advance multiplier/i] },
      { label: 'FBKC', names: [/feedback knock correction/i] },
      { label: 'FLKC', names: [/fine learning knock correction/i] },
      { label: '空燃比 (A/F #1)', ids: ['P58'], names: [/^A\/F Sensor #1/i] },
      { label: 'A/F補正 #1', ids: ['P3'], names: [/^A\/F Correction #1/i] },
      { label: 'A/F学習 #1', ids: ['P4'], names: [/^A\/F Learning #1/i] },
    ],
  },
  {
    key: 'driving', title: '走行', description: '車速（ECU）・GNSS速度・回転数・スロットル',
    items: [
      { label: '車速（ECU）', ids: ['P9'], names: [/^vehicle speed/i] },
      { label: 'GNSS速度', ids: ['gnss.speed'] },
      { label: '回転数', ids: ['P8'], names: [/^engine speed/i] },
      { label: 'スロットル開度', ids: ['P13'], names: [/throttle opening/i] },
    ],
  },
  {
    key: 'motion', title: 'スマホの動き（IMU）', description: 'スマホの加速度・角速度',
    items: [
      { label: '加速度 X（端末）', ids: ['imu.accel_x'] },
      { label: '加速度 Y（端末）', ids: ['imu.accel_y'] },
      { label: '加速度 Z（端末）', ids: ['imu.accel_z'] },
      { label: '角速度 Z（端末）', ids: ['imu.gyro_z'] },
    ],
    note: 'スマホの向きを基準にした値で、重力を含みます。車両の前後G・横Gとは一致しません。',
  },
  {
    key: 'quality', title: 'データ品質', description: 'GNSSの精度・高度',
    items: [
      { label: 'GNSS水平精度', ids: ['gnss.horizontal_accuracy'] },
      { label: 'GNSS速度精度', ids: ['gnss.speed_accuracy'] },
      { label: 'GNSS高度', ids: ['gnss.altitude'] },
    ],
  },
]

export interface ResolvedItem { label: string; parameter: Parameter | null }

export function resolvePreset(preset: Preset, params: Parameter[]): ResolvedItem[] {
  const usable = params.filter((p) => !p.is_position)
  return preset.items.map((item) => {
    let hit = item.ids?.map((id) => usable.find((p) => p.parameter_id === id)).find(Boolean) ?? null
    if (!hit && item.names) hit = usable.find((p) => item.names!.some((re) => re.test(p.name ?? ''))) ?? null
    return { label: item.label, parameter: hit }
  })
}
