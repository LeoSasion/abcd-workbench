import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent, MouseEvent as ReactMouseEvent } from 'react';
import * as echarts from 'echarts/core';
import type { EChartsOption } from 'echarts';
import { install as BarChart } from 'echarts/lib/chart/bar/install.js';
import { install as LineChart } from 'echarts/lib/chart/line/install.js';
import { install as PieChart } from 'echarts/lib/chart/pie/install.js';
import { install as GridComponent } from 'echarts/lib/component/grid/install.js';
import { install as LegendComponent } from 'echarts/lib/component/legend/install.js';
import { install as TooltipComponent } from 'echarts/lib/component/tooltip/install.js';
import { install as CanvasRenderer } from 'echarts/lib/renderer/installCanvasRenderer.js';
import { hexToRgb, hexToRgba, rgbToHex } from './colorUtils';
import { formatWidgetValue } from './dashboardModel';
import type { DashboardWidget } from './types';

echarts.use([
  BarChart,
  CanvasRenderer,
  GridComponent,
  LegendComponent,
  LineChart,
  PieChart,
  TooltipComponent,
]);

function optionNeedsAdvancedCharts(option: EChartsOption): boolean {
  const series = Array.isArray(option.series) ? option.series : option.series ? [option.series] : [];
  return series.some((item) => {
    const type = item && typeof item === 'object' ? String((item as { type?: unknown }).type ?? '') : '';
    return ['heatmap', 'scatter', 'treemap'].includes(type);
  });
}

export type ChartDatum = {
  name: string;
  value: number;
  series?: string;
  x?: number;
  y?: number;
  parent?: string;
  filterName?: string;
  rangeStart?: number;
  rangeEnd?: number;
};

function groupChartRows(rows: ChartDatum[], field: 'series' | 'parent', fallback = ''): Map<string, ChartDatum[]> {
  const groups = new Map<string, ChartDatum[]>();
  for (const row of rows) {
    const name = row[field] || fallback;
    const group = groups.get(name);
    if (group) group.push(row);
    else groups.set(name, [row]);
  }
  return groups;
}

const FALLBACK_UI_FONT_FAMILY = 'Inter, "Segoe UI", "Microsoft YaHei", Arial, sans-serif';

function readCssToken(name: string, fallback: string): string {
  if (typeof window === 'undefined' || typeof document === 'undefined') return fallback;
  const value = window.getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value || fallback;
}

function chartFontFamily(): string {
  return readCssToken('--bi-font-sans', FALLBACK_UI_FONT_FAMILY);
}

function chartLabelStyle() {
  return {
    color: readCssToken('--bi-muted', '#5F6B74'),
    fontFamily: chartFontFamily(),
    fontSize: 11,
    fontWeight: 600,
  };
}

function mixHex(left: string, right: string, weight = 0.5): string {
  const a = hexToRgb(left);
  const b = hexToRgb(right);
  if (!a || !b) return left;
  return rgbToHex({
    r: a.r * (1 - weight) + b.r * weight,
    g: a.g * (1 - weight) + b.g * weight,
    b: a.b * (1 - weight) + b.b * weight,
  });
}

function getThemeChartPalette(): string[] {
  const primary = readCssToken('--bi-accent', '#0D7C68');
  const strong = readCssToken('--bi-accent-strong', '#0E6355');
  const text = readCssToken('--bi-text', '#172033');
  const muted = readCssToken('--bi-muted', '#5F6B74');
  const surface = readCssToken('--bi-surface', '#FFFFFF');
  const softAccent = mixHex(primary, surface, 0.45);
  const paleAccent = mixHex(primary, surface, 0.72);
  return [primary, strong, mixHex(primary, text, 0.28), softAccent, paleAccent, muted];
}

function chartLegend(showLegend: boolean): EChartsOption['legend'] {
  return showLegend
    ? {
        top: 0,
        right: 0,
        itemWidth: 9,
        itemHeight: 9,
        icon: 'roundRect',
        textStyle: chartLabelStyle(),
      }
    : undefined;
}

function chartTooltip(valueFormatter: (value: number) => string): EChartsOption['tooltip'] {
  return {
    // Stay in the chart's scaled coordinate space, including on narrow viewports.
    confine: true,
    backgroundColor: 'var(--bi-surface)',
    borderColor: 'var(--bi-border)',
    borderWidth: 1,
    padding: [8, 10],
    textStyle: {
      color: 'var(--bi-text)',
      fontFamily: chartFontFamily(),
      fontSize: 12,
      fontWeight: 600,
    },
    valueFormatter: (value) => valueFormatter(Number(value)),
  };
}

export function buildChartOption(widget: DashboardWidget, chartRows: ChartDatum[], seriesName: string): EChartsOption {
  const colors = getThemeChartPalette();
  const labelStyle = chartLabelStyle();
  const { color: chartText, fontFamily } = labelStyle;
  const axisNameStyle = { ...labelStyle, fontWeight: 700 };
  const chartAxis = mixHex(chartText, readCssToken('--bi-surface', '#FFFFFF'), 0.18);
  const chartGrid = readCssToken('--bi-border', '#D9E5E2');
  const gridLine = { lineStyle: { color: chartGrid } };
  const showLegend = widget.showLegend !== false;
  const showAxis = widget.showAxis !== false;
  const showLabel = widget.showDataLabel === true;
  const isPie = widget.type === 'pie';
  const isHorizontalBar = widget.type === 'bar' && widget.barOrientation === 'horizontal';
  const countInterval = widget.aggregation === 'count' || widget.aggregation === 'count-distinct' ? 1 : undefined;
  const labelFormatter = (value: number) => Number.isFinite(value) ? formatWidgetValue(value, widget) : '—';
  const axisLabel = { ...labelStyle, color: chartAxis };
  const valueAxis = { show: showAxis, type: 'value' as const, axisLabel: { ...axisLabel, formatter: labelFormatter }, splitLine: gridLine };
  const axisName = (name: string | undefined, nameGap: number) => ({
    name: name || undefined, nameLocation: 'middle' as const, nameGap, nameTextStyle: axisNameStyle,
  });
  const dataLabel = {
    ...axisNameStyle,
    show: showLabel,
    formatter: (params: { value?: unknown }) => labelFormatter(Number(params.value)),
  };
  const legendName = widget.legendTitle?.trim() || seriesName;
  const xAxisTitle = widget.xAxisTitle?.trim();
  const yAxisTitle = widget.yAxisTitle?.trim();
  const rankLabelMap = new Map(widget.rankingMode === 'ranked' ? chartRows.map((item, index) => [item.name, `${index + 1}. ${item.name}`]) : []);
  const categoryLabelFormatter = (value: unknown) => {
    const label = String(value ?? '');
    return widget.rankingMode === 'ranked' ? rankLabelMap.get(label) ?? label : label;
  };
  const truncateCategoryLabel = (value: unknown, limit: number) => {
    const label = categoryLabelFormatter(value);
    return label.length > limit ? `${label.slice(0, Math.max(1, limit - 1))}…` : label;
  };
  const longestCategoryLength = chartRows.reduce((max, item) => Math.max(max, String(item.name ?? '').length), 0);
  if (widget.type === 'stacked-bar') {
    const categories = Array.from(new Set(chartRows.map((item) => item.name)));
    const groupedRows = groupChartRows(chartRows, 'series', seriesName);
    const horizontal = widget.barOrientation === 'horizontal';
    const series = Array.from(groupedRows, ([name, rows]) => {
      const values = new Map(rows.map((item) => [item.name, item.value]));
      return {
        name,
        type: 'bar' as const,
        stack: 'total',
        barMaxWidth: 32,
        emphasis: { focus: 'series' as const },
        data: categories.map((category) => ({
          name: category,
          secondary: name,
          value: values.get(category) ?? '-',
        })),
      };
    });
    const categoryAxis = {
      show: showAxis, type: 'category' as const,
      data: categories,
      axisLabel: { ...axisLabel, formatter: (value: unknown) => truncateCategoryLabel(value, 16) },
      axisLine: gridLine,
      axisTick: gridLine,
    };
    const linedValueAxis = { ...valueAxis, axisLine: gridLine };
    return {
      backgroundColor: 'transparent',
      color: colors,
      legend: chartLegend(showLegend),
      grid: { top: showLegend ? 38 : 18, right: 20, bottom: 42, left: horizontal ? 110 : 54, containLabel: true },
      tooltip: { ...chartTooltip(labelFormatter), trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: horizontal ? linedValueAxis : categoryAxis,
      yAxis: horizontal ? categoryAxis : linedValueAxis,
      series,
    };
  }
  if (widget.type === 'scatter') {
    const groupedRows = groupChartRows(chartRows, 'series', seriesName);
    return {
      backgroundColor: 'transparent',
      color: colors,
      legend: chartLegend(showLegend && groupedRows.size > 1),
      grid: { top: showLegend && groupedRows.size > 1 ? 38 : 18, right: 20, bottom: 44, left: 58, containLabel: true },
      tooltip: {
        trigger: 'item',
        ...chartTooltip(labelFormatter),
        formatter: (rawParams: unknown) => {
          const candidate = Array.isArray(rawParams) ? rawParams[0] : rawParams;
          const params = candidate && typeof candidate === 'object'
            ? candidate as { name?: unknown; seriesName?: unknown; value?: unknown }
            : {};
          const pair = Array.isArray(params.value) ? params.value : [];
          const label = String(params.name ?? params.seriesName ?? '数据点');
          return `${label}<br/>X: ${labelFormatter(Number(pair[0] ?? 0))}<br/>Y: ${labelFormatter(Number(pair[1] ?? 0))}`;
        },
      },
      xAxis: {
        ...valueAxis,
        ...axisName(xAxisTitle, 30),
      },
      yAxis: {
        ...valueAxis,
        ...axisName(yAxisTitle, 44),
      },
      series: Array.from(groupedRows, ([name, rows]) => ({
        name,
        type: 'scatter',
        symbolSize: 10,
        emphasis: { focus: 'series', scale: 1.35 },
        data: rows.map((item) => ({
          name: item.name,
          filterName: item.filterName || item.name,
          value: [item.x ?? 0, item.y ?? item.value],
        })),
      })),
    };
  }
  if (widget.type === 'heatmap') {
    const xCategories = Array.from(new Set(chartRows.map((item) => item.name)));
    const yCategories = Array.from(new Set(chartRows.map((item) => item.series || '未分类')));
    const xIndexes = new Map(xCategories.map((name, index) => [name, index]));
    const yIndexes = new Map(yCategories.map((name, index) => [name, index]));
    const minimum = chartRows.reduce((min, item) => Math.min(min, item.value), 0);
    const maximum = chartRows.reduce((max, item) => Math.max(max, item.value), 0);
    const heatmapAxis = (data: string[]) => ({
      show: showAxis, type: 'category' as const,
      data,
      axisLabel: { ...axisLabel, formatter: (value: unknown) => truncateCategoryLabel(value, 12) },
      splitArea: { show: true },
    });
    return {
      backgroundColor: 'transparent',
      grid: { top: 18, right: 70, bottom: 48, left: 74, containLabel: true },
      tooltip: { ...chartTooltip(labelFormatter), trigger: 'item' },
      xAxis: heatmapAxis(xCategories),
      yAxis: heatmapAxis(yCategories),
      visualMap: {
        show: showLegend,
        min: minimum,
        max: maximum === minimum ? minimum + 1 : maximum,
        calculable: true,
        orient: 'vertical',
        right: 0,
        top: 'middle',
        itemHeight: 100,
        inRange: { color: [mixHex(colors[0], readCssToken('--bi-surface', '#FFFFFF'), 0.84), colors[0]] },
        textStyle: labelStyle,
      },
      series: [{
        name: legendName,
        type: 'heatmap',
        data: chartRows.map((item) => ({
          name: item.name,
          secondary: item.series,
          value: [xIndexes.get(item.name), yIndexes.get(item.series || '未分类'), item.value],
        })),
        label: { show: showLabel, color: chartText, fontFamily, fontSize: 10 },
        emphasis: { itemStyle: { shadowBlur: 8, shadowColor: hexToRgba(chartText, 0.18) } },
      }],
    };
  }
  if (widget.type === 'waterfall') {
    let cumulative = 0;
    const baseline: number[] = [];
    const increase: Array<number | string> = [];
    const decrease: Array<number | string> = [];
    chartRows.forEach((item) => {
      if (item.value >= 0) {
        baseline.push(cumulative);
        increase.push(item.value);
        decrease.push('-');
      } else {
        baseline.push(cumulative + item.value);
        increase.push('-');
        decrease.push(Math.abs(item.value));
      }
      cumulative += item.value;
    });
    return {
      backgroundColor: 'transparent',
      color: colors,
      legend: showLegend ? { ...chartLegend(true), data: ['增加', '减少'] } : undefined,
      grid: { top: showLegend ? 38 : 18, right: 18, bottom: 44, left: 58, containLabel: true },
      tooltip: { ...chartTooltip(labelFormatter), trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: {
        show: showAxis, type: 'category',
        data: chartRows.map((item) => item.name),
        axisLabel: { ...axisLabel, formatter: (value: unknown) => truncateCategoryLabel(value, 14) },
        axisLine: gridLine,
      },
      yAxis: valueAxis,
      series: [
        { type: 'bar', stack: 'bridge', silent: true, itemStyle: { color: 'transparent' }, emphasis: { itemStyle: { color: 'transparent' } }, data: baseline },
        {
          name: '增加', type: 'bar', stack: 'bridge', data: increase,
          itemStyle: { color: readCssToken('--bi-success', '#15803d'), borderRadius: [4, 4, 0, 0] },
          label: { show: showLabel, position: 'top', formatter: (params: { value?: unknown }) => labelFormatter(Number(params.value ?? 0)) },
        },
        {
          name: '减少', type: 'bar', stack: 'bridge', data: decrease,
          itemStyle: { color: readCssToken('--bi-danger', '#dc2626'), borderRadius: [0, 0, 4, 4] },
          label: { show: showLabel, position: 'bottom', formatter: (params: { value?: unknown }) => `-${labelFormatter(Number(params.value ?? 0))}` },
        },
      ],
    };
  }
  if (widget.type === 'treemap') {
    const parents = groupChartRows(chartRows, 'parent');
    parents.delete('');
    const data = parents.size
      ? Array.from(parents, ([parent, rows]) => ({
          name: parent,
          filterName: parent,
          children: rows.map(item => ({ name: item.name, secondary: item.name, filterName: item.filterName || parent, value: Math.max(0, item.value) })),
        }))
      : chartRows.map((item) => ({ name: item.name, filterName: item.filterName || item.name, value: Math.max(0, item.value) }));
    return {
      backgroundColor: 'transparent',
      color: colors,
      tooltip: { ...chartTooltip(labelFormatter), trigger: 'item' },
      series: [{
        name: legendName,
        type: 'treemap',
        roam: false,
        nodeClick: false,
        breadcrumb: { show: parents.size > 0, height: 20, itemStyle: { color: readCssToken('--bi-panel', '#FAFBFA'), borderColor: chartGrid }, emphasis: { itemStyle: { color: readCssToken('--bi-accent-soft', '#F0FCF8') } } },
        label: { show: true, color: chartText, fontFamily, fontSize: 11, fontWeight: 700, overflow: 'truncate' },
        upperLabel: { show: parents.size > 0, height: 22, color: chartText, fontWeight: 700 },
        itemStyle: { borderColor: readCssToken('--bi-surface', '#FFFFFF'), borderWidth: 2, gapWidth: 2 },
        data,
      }],
    };
  }
  if (widget.type === 'histogram') {
    return {
      backgroundColor: 'transparent',
      color: colors,
      grid: { top: 18, right: 16, bottom: 50, left: 54, containLabel: true },
      tooltip: { ...chartTooltip(labelFormatter), trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: {
        show: showAxis, type: 'category',
        data: chartRows.map((item) => item.name),
        axisLabel: { ...axisLabel, interval: 'auto', rotate: chartRows.length > 8 ? 28 : 0 },
        axisLine: gridLine,
      },
      yAxis: {
        show: showAxis, type: 'value',
        minInterval: 1,
        axisLabel,
        splitLine: gridLine,
      },
      series: [{
        name: legendName,
        type: 'bar',
        barGap: '0%',
        barCategoryGap: '2%',
        data: chartRows.map((item) => ({ name: item.name, filterName: item.filterName || item.name, value: item.value })),
        itemStyle: { borderColor: readCssToken('--bi-surface', '#FFFFFF'), borderWidth: 0.5 },
        label: { show: showLabel, position: 'top', color: chartText, fontFamily, fontSize: 10 },
      }],
    };
  }
  if (isPie) {
    const radius = widget.pieShape === 'pie' ? ['0%', '72%'] : ['48%', '72%'];
    return {
      backgroundColor: 'transparent',
      color: colors,
      legend: chartLegend(showLegend),
      tooltip: {
        ...chartTooltip(labelFormatter),
        trigger: 'item',
      },
      series: [{
        name: legendName,
        type: 'pie',
        radius,
        center: ['50%', showLegend ? '56%' : '50%'],
        data: chartRows,
        label: {
          show: showLabel,
          formatter: '{b}',
          color: chartText,
          fontFamily,
          fontSize: 11,
          fontWeight: 600,
        },
        itemStyle: { borderColor: readCssToken('--bi-surface', '#FFFFFF'), borderWidth: 2 },
        emphasis: { scale: true, scaleSize: 6 },
      }],
    };
  }
  if (isHorizontalBar) {
    const categoryAxisWidth = Math.min(190, Math.max(88, longestCategoryLength * 7 + 28));
    return {
      backgroundColor: 'transparent',
      color: colors,
      legend: chartLegend(showLegend),
      grid: { top: showLegend ? 34 : 18, right: 22, bottom: 24, left: showAxis ? categoryAxisWidth : 18, containLabel: true },
      tooltip: {
        ...chartTooltip(labelFormatter),
        trigger: 'axis',
      },
      xAxis: {
        ...valueAxis,
        ...axisName(xAxisTitle, 28),
        minInterval: countInterval,
        axisLine: gridLine,
        axisTick: gridLine,
      },
      yAxis: {
        show: showAxis, type: 'category',
        inverse: true,
        name: yAxisTitle || undefined,
        nameTextStyle: axisNameStyle,
        data: chartRows.map((item) => item.name),
        axisLabel: {
          ...axisLabel,
          width: Math.max(64, categoryAxisWidth - 22),
          overflow: 'truncate',
          formatter: (value: unknown) => truncateCategoryLabel(value, 28),
        },
        axisLine: gridLine,
        axisTick: gridLine,
      },
      series: [{
        name: legendName,
        type: 'bar',
        data: chartRows,
        barMaxWidth: 28,
        barMinWidth: 4,
        itemStyle: { borderRadius: [0, 4, 4, 0] },
        label: { ...dataLabel, position: 'right' },
      }],
    };
  }
  const isLine = widget.type === 'line';
  const rotateCategoryLabels = chartRows.length > 5 && longestCategoryLength > 7;
  return {
    backgroundColor: 'transparent',
    color: colors,
    legend: chartLegend(showLegend),
    grid: { top: showLegend ? 34 : 18, right: 16, bottom: showAxis ? (rotateCategoryLabels ? 58 : 42) : 18, left: showAxis ? 50 : 18, containLabel: true },
    tooltip: {
      ...chartTooltip(labelFormatter),
      trigger: 'axis',
    },
    xAxis: {
      show: showAxis, type: 'category',
      ...axisName(xAxisTitle, 36),
      data: chartRows.map((item) => item.name),
      axisLabel: {
        ...axisLabel,
        interval: chartRows.length > 10 ? 'auto' : 0,
        rotate: rotateCategoryLabels ? 28 : 0,
        formatter: (value: unknown) => truncateCategoryLabel(value, 14),
      },
      axisLine: gridLine,
      axisTick: gridLine,
    },
    yAxis: {
      ...valueAxis,
      ...axisName(yAxisTitle, 42),
      minInterval: countInterval,
      axisLine: gridLine,
      axisTick: gridLine,
    },
    series: [{
      name: legendName,
      type: isLine ? 'line' : 'bar',
      data: chartRows,
      smooth: isLine ? widget.lineSmooth !== false : undefined,
      symbol: isLine ? 'circle' : undefined,
      symbolSize: isLine ? 5 : undefined,
      lineStyle: isLine ? { width: 2 } : undefined,
      areaStyle: isLine && widget.areaFill ? { opacity: 0.14 } : undefined,
      barMaxWidth: isLine ? undefined : 30,
      barMinHeight: isLine ? undefined : 4,
      itemStyle: isLine ? undefined : { borderRadius: [4, 4, 0, 0] },
      label: { ...dataLabel, position: 'top' },
    }],
  };
}

type ChartPoint = { name: string; secondary?: string; seriesIndex: number; dataIndex: number };

function chartNavigation(option: EChartsOption) {
  const series = option.series as { data?: (ChartPoint & { value: unknown })[] }[];
  if (series?.[0]?.data?.[0]?.secondary != null) {
    const points: ChartPoint[] = [];
    series.forEach(({ data }, seriesIndex) => data?.forEach(({ name, secondary, value }, dataIndex) => {
      if (value !== '-') points.push({ name, secondary, seriesIndex, dataIndex });
    }));
    return { points };
  }
  const data = (axis: unknown): string[] => (Array.isArray(axis) ? axis[0] : axis)?.data ?? [];
  const x = data(option.xAxis);
  return { axis: x.length ? 0 : 1, points: (x.length ? x : data(option.yAxis))
    .map((name, dataIndex): ChartPoint => ({ name, seriesIndex: 0, dataIndex })) };
}

function smallChartOption(source: EChartsOption): EChartsOption {
  if (!source.grid || Array.isArray(source.grid) || Array.isArray(source.xAxis) || Array.isArray(source.yAxis)) return source;
  const series = Array.isArray(source.series) ? source.series : [source.series];
  const legend = series.length > 1 ? source.legend : undefined;
  const labels = { hideOverlap: true, rotate: 0, fontSize: 11 };
  return {
    ...source, legend,
    grid: { ...source.grid, top: legend ? 29 : 10, bottom: 5, left: 8, right: source.visualMap ? 65 : 12 },
    xAxis: source.xAxis && { ...source.xAxis, name: '', splitNumber: 3,
      axisLabel: { ...source.xAxis.axisLabel, ...labels, interval: 'auto' } },
    yAxis: source.yAxis && { ...source.yAxis, name: '', splitNumber: 2,
      axisLabel: { ...source.yAxis.axisLabel, ...labels, interval: 'auto' } },
  } as EChartsOption;
}

export function Chart({
  option: supplied,
  ariaLabel,
  interactive,
  onPointClick,
}: {
  option: EChartsOption;
  ariaLabel: string;
  interactive?: boolean;
  onPointClick?: (name: string, secondary?: string) => void;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<ReturnType<typeof echarts.init> | null>(null);
  const [compact, setCompact] = useState(false);
  const option = useMemo(() => compact ? smallChartOption(supplied) : supplied, [compact, supplied]);
  const lastPointClickRef = useRef<{ name: string; at: number } | null>(null);
  const needsAdvancedRuntime = useMemo(() => optionNeedsAdvancedCharts(option), [option]);
  const [advancedRuntimeReady, setAdvancedRuntimeReady] = useState(false);
  const runtimeReady = !needsAdvancedRuntime || advancedRuntimeReady;
  const { axis, points } = useMemo(() => chartNavigation(option), [option]);
  const [keyboardIndex, setKeyboardIndex] = useState(0);
  const keyed = interactive && points.length > 0;
  const describe = (p?: ChartPoint) => p?.secondary ? p.name + ' / ' + p.secondary : p?.name || '空值';
  const accessibleSummary = useMemo(() => {
    const samples = points.slice(0, 5).map(describe).join('、');
    return `${ariaLabel}，${points.length} 点${samples ? `：${samples}` : ''}。${keyed ? '方向键浏览，回车或鼠标双击选择数据点。' : ''}`;
  }, [ariaLabel, points, keyed]);
  const emitPointClick = useCallback((name: string, secondary?: string) => {
    if (!onPointClick || !name) return;
    const now = Date.now();
    const lastClick = lastPointClickRef.current;
    if (!secondary && lastClick?.name === name && now - lastClick.at < 120) return;
    lastPointClickRef.current = { name, at: now };
    chartRef.current?.dispatchAction({ type: 'hideTip' });
    onPointClick(name, secondary);
  }, [onPointClick]);
  const emitCategoryAtChartPixel = useCallback((point: [number, number]) => {
    const chart = chartRef.current;
    if (!chart || axis == null) return;
    try {
      const converted = chart.convertFromPixel({ gridIndex: 0 }, point);
      if (Array.isArray(converted)) emitPointClick(points[Math.round(converted[axis])]?.name);
    } catch {
    }
  }, [axis, points, emitPointClick]);
  function handleChartDoubleClick(event: ReactMouseEvent<HTMLDivElement>) {
    const chart = chartRef.current;
    const physicalRect = event.currentTarget.getBoundingClientRect();
    if (!chart || physicalRect.width <= 0 || physicalRect.height <= 0) return;
    emitCategoryAtChartPixel([
      (event.clientX - physicalRect.left) * (chart.getWidth() / physicalRect.width),
      (event.clientY - physicalRect.top) * (chart.getHeight() / physicalRect.height),
    ]);
  }
  function showKeyboardCategory(index: number) {
    const chart = chartRef.current;
    if (!chart || !points.length) return;
    const nextIndex = Math.max(0, Math.min(points.length - 1, index));
    const { seriesIndex, dataIndex } = points[nextIndex];
    chart.dispatchAction({ type: 'downplay' });
    chart.dispatchAction({ type: 'highlight', seriesIndex, dataIndex });
    chart.dispatchAction({ type: 'showTip', seriesIndex, dataIndex });
    setKeyboardIndex(nextIndex);
  }
  function handleChartKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (!keyed || !onPointClick) return;
    if (['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp'].includes(event.key)) {
      event.preventDefault();
      const direction = event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : -1;
      showKeyboardCategory(keyboardIndex + direction);
      return;
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      const point = points[keyboardIndex];
      if (point) emitPointClick(point.name, point.secondary);
    }
  }
  useEffect(() => {
    if (!needsAdvancedRuntime) return;
    let cancelled = false;
    void import('./echartsAdvanced').then(() => {
      if (!cancelled) setAdvancedRuntimeReady(true);
    });
    return () => { cancelled = true; };
  }, [needsAdvancedRuntime]);
  useEffect(() => {
    if (!runtimeReady || !ref.current) return;
    const chart = echarts.init(ref.current, undefined, { renderer: 'canvas' });
    chartRef.current = chart;
    setCompact(chart.getHeight() < 178);
    let resizeFrame = 0;
    const resize = () => {
      setCompact((ref.current?.clientHeight ?? 0) < 178);
      window.cancelAnimationFrame(resizeFrame);
      resizeFrame = window.requestAnimationFrame(() => chart.resize());
    };
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(resize);
    if (observer) observer.observe(ref.current);
    else window.addEventListener('resize', resize);
    return () => {
      window.cancelAnimationFrame(resizeFrame);
      observer?.disconnect();
      if (!observer) window.removeEventListener('resize', resize);
      chart.dispose();
      chartRef.current = null;
    };
  }, [runtimeReady]);
  useEffect(() => {
    if (!runtimeReady) return;
    chartRef.current?.setOption(option, true);
    setKeyboardIndex(0);
  }, [option, runtimeReady]);
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart || !onPointClick) return;
    const chartDoubleClickHandler = ({ name, data }: { name?: string; data?: unknown }) => {
      const point = data as { filterName?: string; secondary?: string } | null;
      emitPointClick(point?.filterName ?? name ?? '', point?.secondary);
    };
    const zrDoubleClickHandler = ({ offsetX, offsetY }: { offsetX: number; offsetY: number }) =>
      emitCategoryAtChartPixel([offsetX, offsetY]);
    const zrender = chart.getZr();
    chart.on('dblclick', chartDoubleClickHandler);
    if (axis != null) zrender.on('dblclick', zrDoubleClickHandler);
    return () => {
      chart.off('dblclick', chartDoubleClickHandler);
      if (axis != null) zrender.off('dblclick', zrDoubleClickHandler);
    };
  }, [runtimeReady, axis, emitCategoryAtChartPixel, emitPointClick, onPointClick]);
  return (
    <div
      ref={ref}
      className={interactive ? 'chart-canvas interactive' : 'chart-canvas'}
      role={keyed ? 'group' : 'img'}
      aria-label={`${accessibleSummary}${keyed ? ` 当前数据点：${describe(points[keyboardIndex])}。` : ''}`}
      tabIndex={keyed ? 0 : undefined}
      onDoubleClick={interactive && axis != null ? handleChartDoubleClick : undefined}
      onKeyDown={keyed ? handleChartKeyDown : undefined}
      onFocus={() => { if (keyed) showKeyboardCategory(keyboardIndex); }}
      onBlur={() => chartRef.current?.dispatchAction({ type: 'hideTip' })}
    />
  );
}
