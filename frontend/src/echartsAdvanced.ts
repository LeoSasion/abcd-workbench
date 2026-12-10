import * as echarts from 'echarts/core';
import { install as HeatmapChart } from 'echarts/lib/chart/heatmap/install.js';
import { install as ScatterChart } from 'echarts/lib/chart/scatter/install.js';
import { install as TreemapChart } from 'echarts/lib/chart/treemap/install.js';
import { install as VisualMapComponent } from 'echarts/lib/component/visualMap/install.js';

echarts.use([HeatmapChart, ScatterChart, TreemapChart, VisualMapComponent]);
