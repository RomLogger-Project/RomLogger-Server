import type { FeatureDef } from './feature'
import dashboard from '@/features/dashboard'
import logs from '@/features/logs'
import analysis from '@/features/analysis'
import trips from '@/features/trips'
import exportFeature from '@/features/export'
import vehicles from '@/features/vehicles'
import plans from '@/features/plans'
import display from '@/features/display'
import info from '@/features/info'
import access from '@/features/access'
import { ai, server } from '@/features/server'
import auth from '@/features/auth'

// Register feature modules here, one per line (menu order is nav.order, not this order).
export const FEATURES: FeatureDef[] = [
  dashboard,
  logs,
  analysis,
  trips,
  exportFeature,
  vehicles,
  plans,
  display,
  info,
  server,
  ai,
  access,
  auth,
]
