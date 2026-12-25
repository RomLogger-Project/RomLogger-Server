// Analysis presets. A preset only NAMES candidates; it is resolved against the
// parameters that actually exist for the vehicle/run (profile revisions). Anything
// not found is shown as "未取得" and never synthesised.
//
// IDs: standard RomRaider SSM IDs (P8 = Engine Speed, ...). Extended parameters
// (IAM / FBKC / FLKC, "E..." IDs) differ per ECU definition, so they are matched by
// the parameter NAME the logger reported, with the ID list as a first choice.
import { tx } from '@/shared/i18n'
import type { Parameter } from '@/shared/api'

export interface PresetItem { label: string; ids?: string[]; names?: RegExp[]; sensor?: string }
export interface Preset { key: string; title: string; description: string; items: PresetItem[]; note?: string }

export const PRESETS: Preset[] = [
  {
    key: 'engine', title: tx('analysis.engine'), description: tx('analysis.engineSpeedBoostThrottleCoolant'),
    items: [
      { label: tx('analysis.engineSpeed'), ids: ['P8'], names: [/^engine speed/i] },
      { label: tx('analysis.boostManifoldRelativePressure'), ids: ['P25'], names: [/manifold relative pressure/i, /boost/i] },
      { label: tx('analysis.throttleOpening'), ids: ['P13'], names: [/throttle opening/i] },
      { label: tx('analysis.coolantTemperature'), ids: ['P2'], names: [/coolant temp/i] },
      { label: tx('analysis.intakeAirTemperature'), ids: ['P11'], names: [/intake air temp/i] },
    ],
  },
  {
    key: 'knock_fuel', title: tx('analysis.knockFueling'), description: tx('analysis.iamFbkcFlkcAirFuel'),
    items: [
      { label: 'IAM', names: [/^IAM\b/i, /ignition advance multiplier/i] },
      { label: 'FBKC', names: [/feedback knock correction/i] },
      { label: 'FLKC', names: [/fine learning knock correction/i] },
      { label: tx('analysis.airFuelRatioAF'), ids: ['P58'], names: [/^A\/F Sensor #1/i] },
      { label: tx('analysis.aFCorrection1'), ids: ['P3'], names: [/^A\/F Correction #1/i] },
      { label: tx('analysis.aFLearning1'), ids: ['P4'], names: [/^A\/F Learning #1/i] },
    ],
  },
  {
    key: 'driving', title: tx('common.trip'), description: tx('analysis.vehicleSpeedEcuGnssSpeed'),
    items: [
      { label: tx('analysis.vehicleSpeedEcu'), ids: ['P9'], names: [/^vehicle speed/i] },
      { label: tx('analysis.gnssSpeed'), ids: ['gnss.speed'] },
      { label: tx('analysis.engineSpeed'), ids: ['P8'], names: [/^engine speed/i] },
      { label: tx('analysis.throttleOpening'), ids: ['P13'], names: [/throttle opening/i] },
    ],
  },
  {
    key: 'motion', title: tx('analysis.phoneMotionImu'), description: tx('analysis.accelerationAndAngularVelocityOf'),
    items: [
      { label: tx('analysis.accelerationXDevice'), ids: ['imu.accel_x'] },
      { label: tx('analysis.accelerationYDevice'), ids: ['imu.accel_y'] },
      { label: tx('analysis.accelerationZDevice'), ids: ['imu.accel_z'] },
      { label: tx('analysis.angularVelocityZDevice'), ids: ['imu.gyro_z'] },
    ],
    note: tx('analysis.measuredRelativeToThePhone'),
  },
  {
    key: 'quality', title: tx('analysis.dataQuality'), description: tx('analysis.gnssAccuracyAndAltitude'),
    items: [
      { label: tx('analysis.gnssHorizontalAccuracy'), ids: ['gnss.horizontal_accuracy'] },
      { label: tx('analysis.gnssSpeedAccuracy'), ids: ['gnss.speed_accuracy'] },
      { label: tx('analysis.gnssAltitude'), ids: ['gnss.altitude'] },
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
