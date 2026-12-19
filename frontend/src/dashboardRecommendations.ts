import { isWorkspaceTableModule } from './workspaceNavigation';
import { inferDimensionColumns, inferMeasureColumns, isDateLikeColumn, isIdentifierColumn } from './dashboardModel';
import type {
  DashboardDataPayload,
  DashboardWidget,
  NavigationModule,
} from './types';

export type WidgetPreset = Partial<Omit<DashboardWidget, 'id' | 'type'>>;

export type WidgetRecommendationEvidence = {
  sourceTableKey?: string;
  sourceName: string;
  dimension?: string;
  measure?: string;
  aggregation?: NonNullable<DashboardWidget['aggregation']>;
  confidence: 'high' | 'medium';
  basis: string[];
  warnings: string[];
};

export type WidgetRecommendation = {
  id: string;
  type: DashboardWidget['type'];
  title: string;
  reason: string;
  category?: string;
  preset: WidgetPreset;
  evidence: WidgetRecommendationEvidence;
};

export function createWidgetFromRecommendation(
  recommendation: WidgetRecommendation,
  index: number,
  seed = `${Date.now()}-${Math.random().toString(16).slice(2)}`,
): DashboardWidget {
  const preset = recommendation.preset;
  const isTextWidget = recommendation.type === 'text';
  return {
    id: `${recommendation.type}-auto-${seed}-${index + 1}`,
    type: recommendation.type,
    title: preset.title ?? recommendation.title,
    subtitle: preset.subtitle ?? '数据分析',
    textContent: isTextWidget ? preset.textContent ?? '' : undefined,
    tableKey: isTextWidget ? undefined : preset.tableKey,
    viewKey: preset.viewKey,
    dataMode: preset.dataMode ?? 'table',
    relationship: preset.relationship,
    dimension: preset.dimension,
    timeGrain: preset.timeGrain,
    measure: preset.measure,
    aggregation: preset.aggregation ?? (preset.measure ? 'sum' : 'count'),
    sortBy: preset.sortBy ?? 'metric',
    sortDirection: preset.sortDirection ?? (recommendation.type === 'line' ? 'asc' : 'desc'),
    topN: preset.topN ?? (recommendation.type === 'slicer' ? 8 : 12),
    valueFormat: preset.valueFormat ?? (recommendation.type === 'metric' && !preset.measure ? 'plain' : 'auto'),
    decimalPlaces: preset.decimalPlaces ?? (preset.measure ? 2 : 0),
    tableColumnLimit: preset.tableColumnLimit ?? 6,
    slicerDisplay: preset.slicerDisplay ?? 'list',
    slicerMultiSelect: preset.slicerMultiSelect ?? false,
    slicerSearchable: preset.slicerSearchable ?? true,
    filters: preset.filters ?? [],
    showLegend: preset.showLegend ?? true,
    showAxis: preset.showAxis ?? true,
    showDataLabel: preset.showDataLabel ?? false,
    rankingMode: preset.rankingMode ?? 'standard',
    xAxisTitle: preset.xAxisTitle ?? '',
    yAxisTitle: preset.yAxisTitle ?? '',
    legendTitle: preset.legendTitle ?? '',
    colorPalette: preset.colorPalette ?? 'default',
    barOrientation: preset.barOrientation ?? 'vertical',
    lineSmooth: preset.lineSmooth ?? true,
    areaFill: preset.areaFill ?? false,
    pieShape: preset.pieShape ?? 'donut',
    crossFilter: isTextWidget ? false : preset.crossFilter ?? true,
    drillDown: isTextWidget || recommendation.type === 'slicer' ? false : preset.drillDown ?? true,
    globalFilterTarget: preset.globalFilterTarget ?? false,
  };
}

function cappedDistinctCount(rows: Array<Record<string, unknown>>, field: string, cap = 31): number {
  const values = new Set<string>();
  for (const row of rows.slice(0, 600)) {
    const value = String(row[field] ?? '').trim();
    if (!value) continue;
    values.add(value);
    if (values.size >= cap) break;
  }
  return values.size;
}

type RecommendationFieldCandidate = {
  field: string;
  aggregation: 'sum' | 'avg';
  confidence: WidgetRecommendationEvidence['confidence'];
  basis: string[];
};

const NUMERIC_FIELD_TYPES = new Set(['number', 'numeric', 'currency', 'percent', 'integer', 'real', 'float', 'decimal']);
const AVERAGE_MEASURE_TYPES = new Set(['percent', 'percentage', 'rate', 'ratio', 'pct']);
const NON_NUMERIC_FIELD_TYPES = new Set(['text', 'string', 'date', 'datetime', 'time', 'boolean', 'bool']);
const NON_AGGREGATABLE_SEMANTIC_ROLES = new Set(['identifier', 'time', 'dimension', 'status', 'text']);

function normalizedFieldType(value: unknown): string {
  return String(value ?? '').trim().toLowerCase();
}

function fieldProfileNumericEvidence(numericRatio: number): string {
  return `数值样本 ${Math.round(Math.max(0, Math.min(1, numericRatio)) * 100)}%`;
}

function defaultMeasureAggregation(field: string, ...typeHints: unknown[]): 'sum' | 'avg' {
  if (typeHints.some((value) => AVERAGE_MEASURE_TYPES.has(normalizedFieldType(value)))) return 'avg';
  const normalized = field
    .trim()
    .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
    .toLowerCase();
  if (['百分比', '比例', '比率', '占比'].some((keyword) => normalized.includes(keyword)) || normalized.endsWith('率')) {
    return 'avg';
  }
  const tokens = normalized.split(/[^a-z0-9]+/).filter(Boolean);
  return tokens.some((token) => AVERAGE_MEASURE_TYPES.has(token) || /(?:rate|ratio|percent|percentage|pct)$/.test(token))
    ? 'avg'
    : 'sum';
}

export function buildRecommendationMeasureCandidates(
  payload: DashboardDataPayload,
  tableKey: string,
  rows: Array<Record<string, unknown>>,
  columns: string[],
): RecommendationFieldCandidate[] {
  const profiles = new Map((payload.fieldProfiles?.[tableKey] ?? []).map((profile) => [profile.field, profile]));
  const semantics = new Map(
    (payload.config.fieldSemantics ?? [])
      .filter((semantic) => semantic.tableKey === tableKey)
      .map((semantic) => [semantic.field, semantic]),
  );
  const fieldConfigs = new Map(
    payload.config.tableFields
      .filter((field) => field.tableKey === tableKey)
      .map((field) => [field.name, field]),
  );
  const calculatedConfigs = (payload.config.calculatedFields ?? [])
    .filter((field) => field.tableKey === tableKey && field.enabled !== false);
  const calculatedConfigMap = new Map(calculatedConfigs.map((field) => [field.name, field]));
  const calculatedNames = [...new Set([
    ...(payload.calculatedFields?.[tableKey] ?? []),
    ...calculatedConfigs.map((field) => field.name),
  ])];
  const candidates: RecommendationFieldCandidate[] = [];

  for (const field of calculatedNames) {
    const config = calculatedConfigMap.get(field);
    const profile = profiles.get(field);
    const semantic = semantics.get(field);
    const valueType = normalizedFieldType(config?.valueType);
    if (semantic && (
      NON_AGGREGATABLE_SEMANTIC_ROLES.has(normalizedFieldType(semantic.role))
      || semantic.usage?.aggregatable === false
    )) continue;
    const observedNumeric = Boolean(profile?.nonEmptyCount)
      && NUMERIC_FIELD_TYPES.has(normalizedFieldType(profile?.valueType))
      && Number(profile?.numericRatio ?? 0) >= 0.75;
    if (valueType && !NUMERIC_FIELD_TYPES.has(valueType)) continue;
    if (!valueType && !observedNumeric) continue;
    if (profile?.nonEmptyCount && !observedNumeric) continue;
    const basis = valueType
      ? ['附加字段声明为数值']
      : ['旧版附加字段未声明类型，按可靠数值画像兼容'];
    const aggregation = defaultMeasureAggregation(
      field,
      valueType,
      profile?.valueType,
      config?.format?.type,
    );
    if (observedNumeric && profile) basis.push(fieldProfileNumericEvidence(profile.numericRatio));
    else basis.push('暂无非空数值样本，按字段声明保守推荐');
    if (aggregation === 'avg') basis.push('比例类指标默认按平均值聚合');
    candidates.push({
      field,
      aggregation,
      confidence: valueType && observedNumeric && Number(profile?.numericRatio ?? 0) >= 0.92 ? 'high' : 'medium',
      basis,
    });
  }

  const inferredMeasures = inferMeasureColumns(rows, columns);
  const inferredMeasureSet = new Set(inferredMeasures);
  const rawCandidateFields = [
    ...inferredMeasures,
    ...columns.filter((field) => !inferredMeasureSet.has(field)),
  ];
  for (const field of rawCandidateFields) {
    if (calculatedNames.includes(field) || isIdentifierColumn(field)) continue;
    const profile = profiles.get(field);
    const semantic = semantics.get(field);
    const configuredType = normalizedFieldType(fieldConfigs.get(field)?.type);
    const semanticRole = normalizedFieldType(semantic?.role);
    if (semantic && (
      NON_AGGREGATABLE_SEMANTIC_ROLES.has(semanticRole)
      || semantic.usage?.aggregatable === false
    )) continue;
    if (configuredType && NON_NUMERIC_FIELD_TYPES.has(configuredType)) continue;
    const profileHasValues = Number(profile?.nonEmptyCount ?? 0) > 0;
    const profileNumericType = Boolean(profile)
      && NUMERIC_FIELD_TYPES.has(normalizedFieldType(profile?.valueType));
    const profileNumeric = profileNumericType
      && (!profileHasValues || Number(profile?.numericRatio ?? 0) >= 0.75);
    if (profileHasValues && !profileNumeric) continue;
    const inferredNumeric = inferredMeasureSet.has(field);
    const configuredNumeric = NUMERIC_FIELD_TYPES.has(configuredType);
    const semanticNumeric = semanticRole === 'measure';
    if (!inferredNumeric && !profileNumeric && !configuredNumeric && !semanticNumeric) continue;
    const basis: string[] = [];
    if (semanticRole === 'measure') basis.push('字段用途为数值');
    if (configuredNumeric) basis.push(`字段类型：${configuredType}`);
    if (profileNumeric && profileHasValues && profile) basis.push(fieldProfileNumericEvidence(profile.numericRatio));
    else if (profileNumericType) basis.push('字段画像声明为数值');
    if (inferredNumeric && !profileNumeric) basis.push('当前样本符合数值指标');
    const hasObservedNumericValues = inferredNumeric || (profileHasValues && profileNumeric);
    if (!hasObservedNumericValues) basis.push('暂无非空数值样本，按字段配置或语义保守推荐');
    const aggregation = defaultMeasureAggregation(field, configuredType, profile?.valueType);
    if (aggregation === 'avg') basis.push('比例类指标默认按平均值聚合');
    candidates.push({
      field,
      aggregation,
      confidence: (
        semanticRole === 'measure'
        && Number(semantic?.confidence ?? 0) >= 0.8
        && hasObservedNumericValues
        && Number(profile?.numericRatio ?? (inferredNumeric ? 1 : 0)) >= 0.92
      ) ? 'high' : 'medium',
      basis,
    });
  }
  return candidates;
}

export function getRecommendationColumns(payload: DashboardDataPayload, tableKey: string): string[] | undefined {
  return tableKey ? payload.tableColumns[tableKey] : undefined;
}

export function buildWidgetRecommendations(
  payload: DashboardDataPayload,
  tableKey: string,
  tableName = '',
  maxRecommendations = 8,
): WidgetRecommendation[] {
  const columns = getRecommendationColumns(payload, tableKey);
  if (!columns?.length) return [];
  const rows = payload.tableData[tableKey] ?? [];
  const sourceName = tableName
    || payload.config.navigation.find((module) => module.tableKey === tableKey)?.name
    || tableKey;
  const measureCandidates = buildRecommendationMeasureCandidates(payload, tableKey, rows, columns);
  const measureByField = new Map(measureCandidates.map((candidate) => [candidate.field, candidate]));
  const semantics = new Map(
    (payload.config.fieldSemantics ?? [])
      .filter((semantic) => semantic.tableKey === tableKey)
      .map((semantic) => [semantic.field, semantic]),
  );
  const semanticDimensions = columns.filter((column) => {
    const role = normalizedFieldType(semantics.get(column)?.role);
    return role === 'dimension' || role === 'status';
  });
  const dimensions = [...new Set([...semanticDimensions, ...inferDimensionColumns(columns)])];
  const dateDimensions = columns.filter((column) => (
    normalizedFieldType(semantics.get(column)?.role) === 'time' || isDateLikeColumn(column)
  ));
  const dimensionCandidates = dimensions
    .filter((column) => !dateDimensions.includes(column) && !isIdentifierColumn(column))
    .map((column) => ({ column, distinctCount: cappedDistinctCount(rows, column) }))
    .filter((item) => item.distinctCount > 1)
    .sort((left, right) => left.distinctCount - right.distinctCount)
    .map((item) => item.column);
  const lowCardinalityDimensions = dimensionCandidates.filter((column) => cappedDistinctCount(rows, column) <= 30);
  const primaryMeasure = measureCandidates[0]?.field ?? '';
  const recommendations: WidgetRecommendation[] = [];
  function pushRecommendation(
    type: DashboardWidget['type'],
    title: string,
    reason: string,
    preset: WidgetPreset,
    evidence: Partial<Pick<WidgetRecommendationEvidence, 'confidence' | 'basis' | 'warnings'>> = {},
  ) {
    if (recommendations.length >= maxRecommendations) return;
    const aggregation = preset.aggregation ?? (preset.measure ? 'sum' : 'count');
    recommendations.push({
      id: `${tableKey}-${type}-${title}-${recommendations.length}`,
      type,
      title,
      reason,
      preset: {
        title,
        tableKey,
        subtitle: sourceName,
        ...preset,
      },
      evidence: {
        sourceTableKey: tableKey,
        sourceName,
        dimension: preset.dimension,
        measure: preset.measure,
        aggregation,
        confidence: evidence.confidence ?? 'high',
        basis: evidence.basis ?? [],
        warnings: evidence.warnings ?? [],
      },
    });
  }
  pushRecommendation('metric', '记录数', '先看当前筛选范围里有多少条明细。', {
    aggregation: 'count',
    valueFormat: 'plain',
    topN: undefined,
  }, { basis: ['记录数不依赖数值字段'] });
  measureCandidates.slice(0, 2).forEach(({ field: measure, aggregation, confidence, basis }) => {
    const averageMeasure = aggregation === 'avg';
    pushRecommendation(
      'metric',
      averageMeasure ? `${measure} 平均值` : `${measure} 汇总`,
      averageMeasure ? '比例、比率和百分比字段适合查看平均水平。' : '金额、数量等数值字段适合做总额或总量指标。',
      {
      measure,
      aggregation,
      valueFormat: 'auto',
      topN: undefined,
      },
      { confidence, basis },
    );
  });
  if (primaryMeasure && dateDimensions[0]) {
    const candidate = measureByField.get(primaryMeasure);
    const averageMeasure = candidate?.aggregation === 'avg';
    pushRecommendation('line', averageMeasure
      ? `${dateDimensions[0]} ${primaryMeasure}平均值趋势`
      : `${dateDimensions[0]} ${primaryMeasure}趋势`, averageMeasure
      ? '时间字段加比例类指标适合观察平均水平变化。'
      : '时间字段加数值指标适合观察走势。', {
      dimension: dateDimensions[0],
      timeGrain: 'month',
      measure: primaryMeasure,
      aggregation: candidate?.aggregation ?? 'sum',
      sortDirection: 'asc',
      topN: 24,
    }, candidate ? { confidence: candidate.confidence, basis: candidate.basis } : {});
  }
  if (primaryMeasure) {
    const candidate = measureByField.get(primaryMeasure);
    const averageMeasure = candidate?.aggregation === 'avg';
    dimensionCandidates.slice(0, 2).forEach((dimension) => {
      pushRecommendation('bar', averageMeasure
        ? `${dimension} ${primaryMeasure}平均值对比`
        : `${dimension} ${primaryMeasure}排行`, averageMeasure
        ? '分类字段加比例类指标适合比较各类别平均水平。'
        : '分类字段加数值指标适合找贡献最高的类别。', {
        dimension,
        measure: primaryMeasure,
        aggregation: candidate?.aggregation ?? 'sum',
        topN: 12,
      }, candidate ? { confidence: candidate.confidence, basis: candidate.basis } : {});
    });
    if (!averageMeasure) {
      lowCardinalityDimensions.slice(0, 1).forEach((dimension) => {
        pushRecommendation('pie', `${dimension} ${primaryMeasure}构成`, '类别数量不多时适合看占比。', {
          dimension,
          measure: primaryMeasure,
          aggregation: candidate?.aggregation ?? 'sum',
          topN: 10,
        }, candidate ? { confidence: candidate.confidence, basis: candidate.basis } : {});
      });
    }
  } else {
    dimensionCandidates.slice(0, 3).forEach((dimension) => {
      pushRecommendation('bar', `${dimension} 记录数排行`, '没有明显数值指标时，先按分类统计记录数。', {
        dimension,
        aggregation: 'count',
        valueFormat: 'plain',
        topN: 12,
      });
    });
  }
  lowCardinalityDimensions.slice(0, 1).forEach((dimension) => {
    pushRecommendation('slicer', `${dimension} 交互筛选器`, '常用分类字段适合作为交互筛选器，点击后联动其他兼容图表。', {
      dimension,
      aggregation: 'count',
      valueFormat: 'plain',
      topN: 8,
      slicerDisplay: 'list',
      slicerMultiSelect: false,
      slicerSearchable: true,
      drillDown: false,
    });
  });
  pushRecommendation('table', `${sourceName} 明细`, '明细表方便从汇总结果回到原始记录。', {
    aggregation: 'count',
    topN: 100,
    tableColumnLimit: Math.max(1, Math.min(8, columns.length)),
  }, { basis: ['明细表保留原始字段，不执行数值聚合'] });
  return recommendations;
}
export function buildBusinessAnalysisTemplates(payload: DashboardDataPayload, tableModules: NavigationModule[]): WidgetRecommendation[] {
  const templates: WidgetRecommendation[] = [];
  for (const source of tableModules.filter(isWorkspaceTableModule)) {
    const recommendations = buildWidgetRecommendations(
      payload,
      source.tableKey,
      source.name,
      6,
    );
    for (const recommendation of recommendations) {
      if (templates.length >= 24) break;
      templates.push({
        ...recommendation,
        id: `workspace-${recommendation.id}`,
        category: source.name,
        reason: `${source.name}：${recommendation.reason}`,
        preset: { ...recommendation.preset, subtitle: source.name },
      });
    }
    if (templates.length >= 24) break;
  }
  if (!templates.length) return [];
  templates.push({
    id: 'workspace-text-analysis-notes',
    type: 'text',
    title: '分析结论',
    reason: '把本页的指标口径、发现和后续动作记录在看板中。',
    category: '说明',
    preset: {
      title: '分析结论',
      subtitle: '记录口径、发现和后续动作',
      textContent: '在这里记录本页采用的统计口径、关键发现、异常说明和后续动作。',
      dataMode: 'table',
      crossFilter: false,
      drillDown: false,
    },
    evidence: {
      sourceName: '说明',
      confidence: 'high',
      basis: ['文本说明组件不参与数据聚合'],
      warnings: [],
    },
  });
  return templates;
}
