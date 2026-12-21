import type { FeatureDef } from './feature'
import dashboard from '@/features/dashboard'
import logs from '@/features/logs'
import analysis from '@/features/analysis'
import trips from '@/features/trips'
import exportFeature from '@/features/export'
import info from '@/features/info'
import vehicles from '@/features/vehicles'

// Register feature modules here (one line each). Order in the menu is nav.order.
export const FEATURES: FeatureDef[] = [dashboard, logs, analysis, trips, exportFeature, vehicles, info]
