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
    confine: true,
    appendToBody: true,
    backgroundColor: readCssToken('--bi-surface', '#FFFFFF'),
    borderColor: readCssToken('--bi-border', '#D9E5E2'),
    borderWidth: 1,
    padding: [8, 10],
    textStyle: {
      color: readCssToken('--bi-text', '#172033'),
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
  const labelFormatter = (value: number) => formatWidgetValue(value, widget);
  const axisLabel = { ...labelStyle, color: chartAxis };
  const valueAxis = { type: 'value' as const, axisLabel: { ...axisLabel, formatter: labelFormatter }, splitLine: gridLine };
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
          filterName: category,
          value: values.get(category) ?? 0,
        })),
      };
    });
    const categoryAxis = {
      type: 'category' as const,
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
      xAxis: showAxis ? (horizontal ? linedValueAxis : categoryAxis) : undefined,
      yAxis: showAxis ? (horizontal ? categoryAxis : linedValueAxis) : undefined,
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
        confine: true,
        backgroundColor: readCssToken('--bi-surface', '#FFFFFF'),
        borderColor: chartGrid,
        textStyle: { color: chartText, fontFamily, fontSize: 12, fontWeight: 600 },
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
      xAxis: showAxis ? {
        ...valueAxis,
        ...axisName(xAxisTitle, 30),
      } : undefined,
      yAxis: showAxis ? {
        ...valueAxis,
        ...axisName(yAxisTitle, 44),
      } : undefined,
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
      type: 'category' as const,
      data,
      axisLabel: { ...axisLabel, formatter: (value: unknown) => truncateCategoryLabel(value, 12) },
      splitArea: { show: true },
    });
    return {
      backgroundColor: 'transparent',
      grid: { top: 18, right: 70, bottom: 48, left: 74, containLabel: true },
      tooltip: { ...chartTooltip(labelFormatter), trigger: 'item' },
      xAxis: showAxis ? heatmapAxis(xCategories) : undefined,
      yAxis: showAxis ? heatmapAxis(yCategories) : undefined,
      visualMap: showLegend ? {
        min: minimum,
        max: maximum === minimum ? minimum + 1 : maximum,
        calculable: true,
        orient: 'vertical',
        right: 0,
        top: 'middle',
        itemHeight: 100,
        inRange: { color: [mixHex(colors[0], readCssToken('--bi-surface', '#FFFFFF'), 0.84), colors[0]] },
        textStyle: labelStyle,
      } : undefined,
      series: [{
        name: legendName,
        type: 'heatmap',
        data: chartRows.map((item) => ({
          name: item.name,
          filterName: item.filterName || item.name,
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
      xAxis: showAxis ? {
        type: 'category',
        data: chartRows.map((item) => item.name),
        axisLabel: { ...axisLabel, formatter: (value: unknown) => truncateCategoryLabel(value, 14) },
        axisLine: gridLine,
      } : undefined,
      yAxis: showAxis ? valueAxis : undefined,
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
          children: rows.map((item) => ({ name: item.name, filterName: item.filterName || parent, value: Math.max(0, item.value) })),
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
      xAxis: showAxis ? {
        type: 'category',
        data: chartRows.map((item) => item.name),
        axisLabel: { ...axisLabel, interval: 'auto', rotate: chartRows.length > 8 ? 28 : 0 },
        axisLine: gridLine,
      } : undefined,
      yAxis: showAxis ? {
        type: 'value',
        minInterval: 1,
        axisLabel,
        splitLine: gridLine,
      } : undefined,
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
      xAxis: showAxis ? {
        ...valueAxis,
        ...axisName(xAxisTitle, 28),
        axisLine: gridLine,
        axisTick: gridLine,
      } : undefined,
      yAxis: showAxis ? {
        type: 'category',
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
      } : undefined,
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
    xAxis: showAxis ? {
      type: 'category',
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
    } : undefined,
    yAxis: showAxis ? {
      ...valueAxis,
        ...axisName(yAxisTitle, 42),
        axisLine: gridLine,
        axisTick: gridLine,
    } : undefined,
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

function getPrimaryCategoryAxis(option: EChartsOption): { axis: 'x' | 'y'; data: string[] } | null {
  const readAxisData = (axis: unknown): string[] => {
    const primaryAxis = Array.isArray(axis) ? axis[0] : axis;
    if (!primaryAxis || typeof primaryAxis !== 'object') return [];
    const data = (primaryAxis as { data?: unknown }).data;
    return Array.isArray(data) ? data.map((item) => String(item ?? '')) : [];
  };
  const xData = readAxisData((option as { xAxis?: unknown }).xAxis);
  if (xData.length) return { axis: 'x', data: xData };
  const yData = readAxisData((option as { yAxis?: unknown }).yAxis);
  if (yData.length) return { axis: 'y', data: yData };
  return null;
}

export function Chart({
  option,
  ariaLabel,
  interactive,
  onPointClick,
}: {
  option: EChartsOption;
  ariaLabel: string;
  interactive?: boolean;
  onPointClick?: (name: string) => void;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<ReturnType<typeof echarts.init> | null>(null);
  const lastPointClickRef = useRef<{ name: string; at: number } | null>(null);
  const onPointClickRef = useRef(onPointClick);
  onPointClickRef.current = onPointClick;
  const needsAdvancedRuntime = useMemo(() => optionNeedsAdvancedCharts(option), [option]);
  const [advancedRuntimeReady, setAdvancedRuntimeReady] = useState(false);
  const runtimeReady = !needsAdvancedRuntime || advancedRuntimeReady;
  const categoryAxis = useMemo(() => getPrimaryCategoryAxis(option), [option]);
  const [keyboardIndex, setKeyboardIndex] = useState(0);
  const keyed = interactive && !!categoryAxis?.data.length;
  const accessibleSummary = useMemo(() => {
    const categories = categoryAxis?.data ?? [];
    const samples = categories.slice(0, 5).map((value) => value || '空值').join('、');
    return `${ariaLabel}，${categories.length} 点${samples ? `：${samples}` : ''}。${keyed ? '方向键浏览，回车应用筛选；鼠标双击数据点应用筛选。' : ''}`;
  }, [ariaLabel, categoryAxis, keyed]);
  const emitPointClick = useCallback((name: string) => {
    if (!onPointClickRef.current || !name) return;
    const now = Date.now();
    const lastClick = lastPointClickRef.current;
    if (lastClick && lastClick.name === name && now - lastClick.at < 120) return;
    lastPointClickRef.current = { name, at: now };
    onPointClickRef.current(name);
  }, []);
  const emitCategoryAtChartPixel = useCallback((point: [number, number]) => {
    const chart = chartRef.current;
    if (!chart || !categoryAxis) return;
    try {
      const converted = chart.convertFromPixel({ gridIndex: 0 }, point);
      const categoryIndex = Array.isArray(converted)
        ? Math.round(Number(converted[categoryAxis.axis === 'x' ? 0 : 1]))
        : Number.NaN;
      emitPointClick(categoryAxis.data[categoryIndex] ?? '');
    } catch {
    }
  }, [categoryAxis, emitPointClick]);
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
    const categories = categoryAxis?.data ?? [];
    if (!chart || !categories.length) return;
    const nextIndex = Math.max(0, Math.min(categories.length - 1, index));
    chart.dispatchAction({ type: 'downplay', seriesIndex: 0 });
    chart.dispatchAction({ type: 'highlight', seriesIndex: 0, dataIndex: nextIndex });
    chart.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: nextIndex });
    setKeyboardIndex(nextIndex);
  }
  function handleChartKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (!interactive || !onPointClickRef.current || !categoryAxis?.data.length) return;
    if (['ArrowRight', 'ArrowDown', 'ArrowLeft', 'ArrowUp'].includes(event.key)) {
      event.preventDefault();
      const direction = event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : -1;
      showKeyboardCategory(keyboardIndex + direction);
      return;
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      emitPointClick(categoryAxis.data[keyboardIndex] ?? '');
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
    let resizeFrame = 0;
    const resize = () => {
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
    const chartDoubleClickHandler = (params: { name?: unknown; data?: unknown }) => {
      const data = params.data && typeof params.data === 'object' ? params.data as { filterName?: unknown } : undefined;
      const rawName = data?.filterName ?? params.name;
      const name = rawName === null || rawName === undefined ? '' : String(rawName);
      emitPointClick(name);
    };
    const zrDoubleClickHandler = categoryAxis
      ? (event: { offsetX?: unknown; offsetY?: unknown }) => {
          const offsetX = Number(event.offsetX);
          const offsetY = Number(event.offsetY);
          if (!Number.isFinite(offsetX) || !Number.isFinite(offsetY)) return;
          emitCategoryAtChartPixel([offsetX, offsetY]);
        }
      : undefined;
    const zrender = chart.getZr();
    chart.on('dblclick', chartDoubleClickHandler);
    if (zrDoubleClickHandler) zrender.on('dblclick', zrDoubleClickHandler);
    return () => {
      chart.off('dblclick', chartDoubleClickHandler);
      if (zrDoubleClickHandler) zrender.off('dblclick', zrDoubleClickHandler);
    };
  }, [categoryAxis, emitCategoryAtChartPixel, emitPointClick, onPointClick]);
  return (
    <div
      ref={ref}
      className={interactive ? 'chart-canvas interactive' : 'chart-canvas'}
      role={keyed ? 'group' : 'img'}
      aria-label={`${accessibleSummary}${keyed ? ` 当前数据点：${categoryAxis.data[keyboardIndex] || '空值'}。` : ''}`}
      tabIndex={keyed ? 0 : undefined}
      onDoubleClick={interactive ? handleChartDoubleClick : undefined}
      onKeyDown={keyed ? handleChartKeyDown : undefined}
      onFocus={() => { if (keyed) showKeyboardCategory(keyboardIndex); }}
    />
  );
}
