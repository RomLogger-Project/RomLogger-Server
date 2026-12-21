// Modular ECharts registration (only what the b/ charts use) to keep the bundle small.
import { use } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import {
  AxisPointerComponent, DataZoomComponent, GridComponent, LegendComponent, MarkLineComponent, TitleComponent, TooltipComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import VChart from 'vue-echarts'

use([LineChart, GridComponent, LegendComponent, TitleComponent, TooltipComponent, AxisPointerComponent, DataZoomComponent, MarkLineComponent, CanvasRenderer])

export { VChart }
