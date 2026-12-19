import { buildBusinessDashboardDraft } from './dashboardCreateModel';
import { createRollingFilter, supportsDayRange, type RollingDays } from './dashboardRollingDates';
import { isDateLikeColumn, isIdentifierColumn } from './dashboardModel';
import {
  buildBusinessAnalysisTemplates, buildRecommendationMeasureCandidates, type WidgetPreset, type WidgetRecommendation,
} from './dashboardRecommendations';
import { getMetricColumns } from './tableFieldModel';
import type { DashboardDataPayload, DashboardWidget, NavigationModule } from './types';

export const BUSINESS_TEMPLATES = {
  overview: { title: '综合分析', field: '', hint: '自动选择指标、图表和明细，附分析结论。每张表最多 6 项，共最多 24 项数据组件。' },
  trend: { title: '销售趋势', field: '日期字段', hint: '对照指标合计和记录数的变化。两张折线图均按时间升序显示前 500 个时段。' },
  product: { title: '商品排行', field: '商品字段', hint: '分别按指标合计和记录数排列前 10 名，找出贡献高、出现频繁的商品。' },
  channel: { title: '渠道对比', field: '渠道字段', hint: '按渠道名升序显示前 20 项，逐项比较指标合计和单条平均值。' },
};
export type BusinessTemplate = keyof typeof BUSINESS_TEMPLATES;
export type TemplateSelection = {
  template: BusinessTemplate;
  tableKey: string;
  measure?: string;
  dimension?: string;
  grain?: 'day' | 'month';
  rollingDays?: RollingDays;
};
export type BusinessDashboardContext = {
  payload: DashboardDataPayload;
  tableKey: string;
  dashboardKey: string;
  signature: string;
  workspaceKey: string;
  userKey: string;
};

const amountField = /(?:销售|成交|支付|实收|实付|营业)(?:金额|额)|营收|收入|^(?:金额|实收|实付)$|^(?:(?:net|gross|total|sales?|paid|payment)_?)?(?:gmv|revenue|sales|amount|paid)$/i;
const saleDate = /支付|付款|下单|订单|成交|销售|交易|业务日期|paid|payment|ordered|order.?date|sales?.?date/i;
const productField = /商品|产品|品类|款号|货号|sku|spu|product|category|item(?:_|$)/i;
const channelField = /(?:渠道|店铺|平台|来源|门店)(?:编号|名称|编码|类型|号|id)?$|(?:^|_)(?:channel|store|platform|shop|source)(?:_?(?:id|name|code|type|key))?$/i;

export function templateFields(payload: DashboardDataPayload, tableKey: string) {
  const sources = Array.from(new Map(payload.config.navigation
    .filter((item) => item.type === 'table' && item.tableKey).map((item) => [item.tableKey, item])).values());
  const source = sources.find((item) => item.tableKey === tableKey);
  const rows = source ? payload.tableData[tableKey] ?? [] : [];
  const raw = source ? payload.tableColumns[tableKey] ?? [] : [];
  const calculated = (payload.config.calculatedFields ?? []).filter((field) => field.tableKey === tableKey);
  const disabled = new Set(calculated.filter((field) => field.enabled === false).map((field) => field.name));
  const columns = raw.length ? getMetricColumns(payload, tableKey).filter((field) => !disabled.has(field)) : [];
  const semantics = new Map((payload.config.fieldSemantics ?? [])
    .filter((item) => item.tableKey === tableKey).map((item) => [item.field, item]));
  const profiles = new Map((payload.fieldProfiles?.[tableKey] ?? []).map((item) => [item.field, item]));
  const calculatedDates = new Set(calculated.filter((field) => field.valueType === 'date').map((field) => field.name));
  const candidates = raw.length ? buildRecommendationMeasureCandidates(payload, tableKey, rows, raw) : [];
  const numeric = new Set(candidates.map((item) => item.field));
  const dailyDates = new Map<string, 'day' | 'month'>();
  const dates = columns.filter((field) => {
    if (numeric.has(field) || isIdentifierColumn(field) || semantics.get(field)?.role === 'identifier') return false;
    const profile = profiles.get(field);
    const values = rows.slice(0, 60).map((row) => String(row[field] ?? '').trim()).filter(Boolean);
    if (!values.length) values.push(...(profile?.samples ?? []));
    // The query engine groups ISO year/month/day by fixed positions.
    if (supportsDayRange(values)) {
      const firstMonth = values[0].slice(0, 7);
      dailyDates.set(field, values.every((value) => value.startsWith(firstMonth)) ? 'day' : 'month');
      return true;
    }
    if (values.length) return values.every((value) => /^\d{4}[-/](?:0[1-9]|1[0-2])$/.test(value));
    return calculatedDates.has(field) || semantics.get(field)?.role === 'time' || (profile?.analysis?.kind ?? profile?.analysisKind) === 'time' || isDateLikeColumn(field);
  });
  const dimensions = columns.filter((field) => !dates.includes(field) && !numeric.has(field)
    && !semantics.get(field)?.tags?.includes('pii') && (semantics.get(field)?.role !== 'measure' || isIdentifierColumn(field)));
  const measures = candidates.filter((item) => item.aggregation === 'sum' && columns.includes(item.field) && !isIdentifierColumn(item.field));
  const preferred = measures.find(({ field }) => amountField.test(field) && !/退款|退货|成本|费用|优惠|税额|数量|次数|笔数|单价/.test(field));
  const rollingDates = dates.filter((field) => dailyDates.has(field)
    && (raw.includes(field) ? isDateLikeColumn(field) : calculatedDates.has(field)));
  return { sources, source, measures, dimensions, dates, dailyDates, rollingDates, preferred, raw };
}

type Fields = ReturnType<typeof templateFields>;

export function resolveTemplate(fields: Fields, selection: TemplateSelection) {
  const { template, tableKey } = selection;
  const { source, measures, preferred, dimensions, dates } = fields;
  const choices = template === 'trend' ? dates : dimensions;
  const measure = selection.measure === undefined ? preferred : measures.find((item) => item.field === selection.measure);
  const pattern = template === 'product' ? productField : channelField;
  const suggested = template === 'trend' ? dates.find((field) => saleDate.test(field)) ?? dates[0]
    : choices.find((field) => pattern.test(field));
  const dimension = selection.dimension === undefined ? suggested : choices.find((field) => field === selection.dimension);
  const missing: string[] = [];
  const canRoll = template === 'trend' && !!dimension && fields.rollingDates.includes(dimension);
  if (tableKey && source?.tableKey !== tableKey) missing.push('原数据表已失效，请重新选择');
  else if (tableKey && !fields.raw.length) missing.push('此表没有可用字段，请更换数据表');
  else if (template !== 'overview') {
    if (!tableKey) missing.push('请选择一张数据表');
    else {
      if (!measure) missing.push(measures.length ? '请选择求和指标' : '缺少可求和的数值字段');
      if (!dimension) missing.push(choices.length ? `请选择${BUSINESS_TEMPLATES[template].field}`
        : template === 'trend' ? '缺少日期字段，支持 YYYY-MM 和 YYYY-MM-DD' : '缺少可分组的分类或编号字段');
    }
  }
  if (selection.rollingDays && !canRoll) missing.push('请重新选择有效日期字段及滚动范围');
  const grain = selection.grain ?? (selection.rollingDays ? 'day' : fields.dailyDates.get(dimension ?? '')) ?? 'month';
  return { measure, dimension, choices, missing, canRoll, grain };
}

function scenarioWidgets(
  source: NavigationModule, selection: TemplateSelection, measure: Fields['measures'][number], dimension: string,
) {
  const { template, tableKey, grain = 'month' } = selection;
  const field = measure.field;
  const result: WidgetRecommendation[] = [];
  function add(type: DashboardWidget['type'], title: string, preset: WidgetPreset) {
    const measured = preset.measure === field;
    result.push({
      id: `${tableKey}-${template}-${result.length}`,
      type, title, reason: BUSINESS_TEMPLATES[template].hint,
      preset: { title, tableKey, subtitle: source.name, ...preset },
      evidence: {
        sourceTableKey: tableKey, sourceName: source.name,
        dimension: preset.dimension, measure: preset.measure, aggregation: preset.aggregation,
        confidence: measured ? measure.confidence : 'high', basis: measured ? measure.basis : [], warnings: [],
      },
    });
  }
  const sum = { aggregation: 'sum', measure: field } as const;
  const average = { aggregation: 'avg', measure: field } as const;
  const count = { aggregation: 'count', valueFormat: 'plain' } as const;
  add('metric', `${field}合计`, sum);
  add('metric', '记录数', count);
  add('metric', `单条平均${field}`, average);
  if (template === 'trend') {
    add('metric', `单条最高${field}`, { measure: field, aggregation: 'max' });
    const time = { dimension, timeGrain: grain, sortBy: 'dimension', sortDirection: 'asc', lineSmooth: false, topN: 500 } as const;
    const label = grain === 'day' ? '日' : '月';
    add('line', `按${label}统计${field}合计`, { ...time, ...sum });
    add('line', `按${label}统计记录数`, { ...time, ...count });
  } else {
    add('metric', `${dimension}去重数`, { measure: dimension, aggregation: 'count-distinct', valueFormat: 'plain', decimalPlaces: 0 });
    if (template === 'product') {
      const ranked = { dimension, topN: 10, barOrientation: 'horizontal', rankingMode: 'ranked' } as const;
      add('bar', `${dimension} · ${field}合计前 10 名`, { ...ranked, ...sum });
      add('bar', `${dimension} · 记录数前 10 名`, { ...ranked, ...count });
    } else {
      const compare = { dimension, topN: 20, sortBy: 'dimension', sortDirection: 'asc' } as const;
      add('bar', `各${dimension}的${field}合计`, { ...compare, ...sum });
      add('bar', `各${dimension}的单条平均${field}`, { ...compare, ...average });
    }
  }
  add('table', `${source.name}明细`, { topN: 100, tableColumnLimit: 12 });
  return result;
}

export function buildTemplatePreview(payload: DashboardDataPayload, fields: Fields, selection: TemplateSelection) {
  const { source, sources } = fields;
  const mapping = resolveTemplate(fields, selection);
  const { measure, dimension, missing } = mapping;
  let items: WidgetRecommendation[] = [];
  if (!missing.length) {
    if (selection.template === 'overview') items = buildBusinessAnalysisTemplates(payload, selection.tableKey && source ? [source] : sources);
    else if (source && measure && dimension) items = scenarioWidgets(source, { ...selection, grain: mapping.grain }, measure, dimension);
    if (!items.length) missing.push('当前数据源暂无可用组件');
  }
  const draft = buildBusinessDashboardDraft(payload, items);
  const filters = !missing.length && dimension && selection.rollingDays
    ? [createRollingFilter(selection.tableKey, dimension, selection.rollingDays)] : [];
  const title = selection.template === 'overview' ? '经营分析看板' : BUSINESS_TEMPLATES[selection.template].title;
  const base = `${title} ${new Date().toLocaleDateString('sv-SE')}`;
  const names = new Set(payload.config.dashboards.map((item) => item.name));
  let name = base;
  for (let index = 2; names.has(name); index += 1) name = `${base} ${index}`;
  const usedKeys = new Set(draft.widgets.map((widget) => widget.tableKey));
  const usedSources = sources.filter((item) => usedKeys.has(item.tableKey)).map(({ id, moduleKey, tableKey, name, formulaRevision }) =>
    ({ id, moduleKey, tableKey, name, formulaRevision, columns: [...payload.tableColumns[tableKey]] }));
  return { ...mapping, ...draft, name, sources: usedSources, filters };
}

export type BusinessDashboardPreview = ReturnType<typeof buildTemplatePreview>;
