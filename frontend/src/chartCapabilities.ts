import type { ChartCapabilityRegistry, DashboardDataPayload, DashboardWidget } from './types';

export type ChartCapability = ChartCapabilityRegistry['capabilities'][number];

export const WIDGET_NAME: Record<DashboardWidget['type'], string> = {
  metric: '指标卡',
  bar: '柱状图',
  line: '折线图',
  pie: '饼图',
  table: '明细表',
  pivot: '透视表',
  slicer: '交互筛选器',
  text: '文本',
  'stacked-bar': '堆叠条形图',
  scatter: '散点图',
  heatmap: '热力图',
  waterfall: '瀑布图',
  treemap: '矩形树图',
  histogram: '直方图',
};

const knownWidgetTypes = new Set(Object.keys(WIDGET_NAME));

export function getWidgetTypeLabel(type: string): string {
  return knownWidgetTypes.has(type) ? WIDGET_NAME[type as DashboardWidget['type']] : type;
}

export function getChartCapability(payload: DashboardDataPayload, type: string): ChartCapability | undefined {
  return payload.chartCapabilities?.capabilities.find((item) => item.type === type);
}

export function getRegisteredWidgetTypes(payload: DashboardDataPayload): DashboardWidget['type'][] {
  const registered = payload.chartCapabilities?.capabilities
    .map((item) => item.type)
    .filter((type) => knownWidgetTypes.has(type)) as DashboardWidget['type'][] | undefined;
  return registered?.length ? registered : Object.keys(WIDGET_NAME) as DashboardWidget['type'][];
}

function roleRange(capability: ChartCapability | undefined, role: 'dimensions' | 'measures') {
  const value = capability?.roles?.[role];
  const record = value && typeof value === 'object' ? value as Record<string, unknown> : {};
  return { min: Number(record.min ?? 0), max: Number(record.max ?? Number.MAX_SAFE_INTEGER) };
}

export function validateWidgetCapability(payload: DashboardDataPayload, widget: DashboardWidget): string {
  const capability = getChartCapability(payload, widget.type);
  if (!capability) return `图表类型“${widget.type}”未在当前能力矩阵注册`;
  const pivotView = widget.type === 'pivot'
    ? payload.config.tableViews.find((view) => view.viewKey === widget.viewKey)
    : undefined;
  if (widget.type === 'pivot' && (!pivotView || pivotView.config.analysisType !== 'pivot')) {
    return '透视表需要绑定一个已保存的透视视图';
  }
  const pivotConfig = pivotView?.config.pivot && typeof pivotView.config.pivot === 'object'
    ? pivotView.config.pivot as Record<string, unknown>
    : undefined;
  const pivotDimensionCount = pivotConfig
    ? (Array.isArray(pivotConfig.rows) ? pivotConfig.rows.length : 0)
      + (Array.isArray(pivotConfig.columns) ? pivotConfig.columns.length : 0)
    : undefined;
  const pivotMeasureCount = pivotConfig && Array.isArray(pivotConfig.values) ? pivotConfig.values.length : undefined;
  const dimensionCount = pivotDimensionCount !== undefined
    ? pivotDimensionCount
    : widget.type === 'metric' || widget.type === 'histogram' || widget.type === 'text'
    ? 0
    : [widget.dimension, widget.secondaryDimension].filter(Boolean).length;
  const measureCount = pivotMeasureCount !== undefined
    ? pivotMeasureCount
    : widget.type === 'metric'
    ? 1
    : widget.type === 'histogram'
      ? (widget.measure ? 1 : 0)
    : [widget.metricKey || widget.metricFormulaText || widget.measure, widget.secondaryMeasure].filter(Boolean).length
      || (widget.type === 'slicer' || widget.type === 'text' || widget.type === 'table' ? 0 : 1);
  const dimensions = roleRange(capability, 'dimensions');
  const measures = roleRange(capability, 'measures');
  if (dimensionCount < dimensions.min || dimensionCount > dimensions.max) {
    return `${capability.label}需要 ${dimensions.min}${dimensions.max !== dimensions.min ? `-${dimensions.max}` : ''} 个维度`;
  }
  if (measureCount < measures.min || measureCount > measures.max) {
    return `${capability.label}需要 ${measures.min}${measures.max !== measures.min ? `-${measures.max}` : ''} 个指标`;
  }
  return '';
}

export function capabilityNumber(capability: ChartCapability | undefined, key: string, fallback: number): number {
  const value = Number(capability?.constraints?.[key]);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

export function capabilityBoolean(capability: ChartCapability | undefined, key: string, fallback: boolean): boolean {
  const value = capability?.constraints?.[key];
  return typeof value === 'boolean' ? value : fallback;
}

export function capabilityDefault<T>(capability: ChartCapability | undefined, key: string, fallback: T): T {
  return capability?.defaults && key in capability.defaults ? capability.defaults[key] as T : fallback;
}
