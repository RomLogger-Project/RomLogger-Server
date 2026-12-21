// Extra ECharts modules of the analysis feature (bar for histograms, scatter for pairs).
// echarts `use` is global and idempotent; registering here keeps shared/ unchanged.
import { use } from 'echarts/core'
import { BarChart, ScatterChart } from 'echarts/charts'
import { VChart } from '@/shared/charts/echarts'

use([BarChart, ScatterChart])
export { VChart }
