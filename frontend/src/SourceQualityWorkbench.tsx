import { useEffect, useMemo, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import {
  IconAlertCircle,
  IconFilter,
  IconSearch,
  IconSetting,
  IconTickCircle,
} from '@douyinfe/semi-icons';
import { formatCompactNumber, formatPlainNumber } from './dashboardModel';
import { formatLocalTimestamp } from './displayFormat';
import {
  fieldProfileTypeLabel,
  fieldSemanticRoleLabel,
  type FieldValueProfile,
} from './fieldSemantics';
import { getFieldLabel } from './tableFieldModel';
import type { FieldSemanticConfig, TableFieldConfig } from './types';

export type SourcePanelKind = 'tableImport' | 'tableFields' | 'tableFilter';

export type SourceFieldProfileItem = {
  column: string;
  profile?: FieldValueProfile;
  cachedProfile?: FieldValueProfile;
  semantic: FieldSemanticConfig | undefined;
  fieldConfig: TableFieldConfig | undefined;
  calculated: boolean;
};

type QualityState = 'healthy' | 'review' | 'pending' | 'unanalyzed';
type QualityFilter = 'all' | QualityState;

const QUALITY_META: Record<QualityState, { label: string; tone: string }> = {
  healthy: { label: '健康', tone: 'success' },
  review: { label: '建议复核', tone: 'warning' },
  pending: { label: '待补语义', tone: 'neutral' },
  unanalyzed: { label: '未查看', tone: 'neutral' },
};

function qualityStateForField({ profile, semantic }: SourceFieldProfileItem): QualityState {
  if (!profile) return 'unanalyzed';
  if (!semantic?.role) return 'pending';
  if (profile.emptyRate >= 0.05
    || (semantic.role === 'measure' && profile.numericRatio < 0.75)
    || (profile.rowCount > 0 && profile.nonEmptyCount === 0)) return 'review';
  return 'healthy';
}

function semanticRoleTone(item: SourceFieldProfileItem): string {
  const role = item.semantic?.role;
  if (role && fieldSemanticRoleLabel(role) !== '未识别') return role;
  return item.calculated ? 'added' : 'unknown';
}

function semanticRoleLabel(item: SourceFieldProfileItem): string {
  if (item.semantic?.role) return fieldSemanticRoleLabel(item.semantic.role);
  return item.calculated ? '附加' : '未识别';
}

function formatDetailedPercent(value: number): string {
  const normalized = Number.isFinite(value) ? Math.max(0, value) * 100 : 0;
  return `${formatPlainNumber(normalized, 2)}%`;
}

function formatCellValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return '-';
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value);
    } catch {
      return String(value);
    }
  }
  return String(value);
}

function distributionLabel(label: string, numeric: boolean): string {
  if (!numeric) return label;
  return label.replace(/-?\d+(?:\.\d+)?(?:e[+-]?\d+)?/gi, (value) =>
    Number(value).toLocaleString('zh-CN', { maximumSignificantDigits: 4 }));
}

export function SourceQualityWorkbench({
  moduleKey,
  columns,
  fieldProfileItems,
  fieldConfigMap,
  sampleRows,
  totalRows,
  openPanel,
  onAnalyzeField,
  onShowCachedField,
  analysisBusy = false,
  readOnly = false,
}: {
  moduleKey: string;
  columns: string[];
  fieldProfileItems: SourceFieldProfileItem[];
  fieldConfigMap: Map<string, TableFieldConfig>;
  sampleRows: Array<Record<string, unknown>>;
  totalRows: number;
  openPanel: (kind: SourcePanelKind) => void;
  onAnalyzeField?: (field: string) => void;
  onShowCachedField?: (field: string) => void;
  analysisBusy?: boolean;
  readOnly?: boolean;
}) {
  const columnSignature = columns.join('\u0001');
  const defaultFieldName = fieldProfileItems.find((item) => item.semantic?.role === 'measure')?.column
    ?? fieldProfileItems.find((item) => !item.semantic?.role && (item.profile?.valueType === 'number' || (item.profile?.numericRatio ?? 0) >= 0.75))?.column
    ?? columns[0]
    ?? '';
  const [selectedFieldName, setSelectedFieldName] = useState(() => defaultFieldName);
  const [fieldSearch, setFieldSearch] = useState('');
  const [qualityFilter, setQualityFilter] = useState<QualityFilter>('all');

  useEffect(() => {
    setSelectedFieldName((current) => (current && columns.includes(current) ? current : defaultFieldName));
    setFieldSearch('');
    setQualityFilter('all');
  }, [columnSignature, defaultFieldName, moduleKey]);

  const [qualityStateMap, qualityCounts] = useMemo(() => {
    const states = new Map(fieldProfileItems.map((item) => [item.column, qualityStateForField(item)]));
    const counts = { healthy: 0, review: 0, pending: 0, unanalyzed: 0 };
    states.forEach((state) => counts[state]++);
    return [states, counts] as const;
  }, [fieldProfileItems]);
  const analyzedFieldItems = fieldProfileItems.filter((item) => item.profile);
  const completenessScore = analyzedFieldItems.length
    ? analyzedFieldItems.reduce((total, item) => total + Math.max(0, Math.min(1, 1 - (item.profile?.emptyRate ?? 0))), 0) / analyzedFieldItems.length
    : 0;
  const semanticCoverage = analyzedFieldItems.length
    ? (analyzedFieldItems.length - qualityCounts.pending) / analyzedFieldItems.length
    : 0;
  const overallScore = Math.round((completenessScore * 0.8 + semanticCoverage * 0.2) * 1000) / 10;
  const hasResults = analyzedFieldItems.length > 0;
  const fullCoverage = hasResults && analyzedFieldItems.length === columns.length;
  const changedRowCounts = analyzedFieldItems.some((item) => item.profile?.rowCount !== totalRows);
  const readyForAnalysis = fullCoverage && !changedRowCounts && overallScore >= 80 && !qualityCounts.review && !qualityCounts.pending;

  const filteredFieldItems = useMemo(() => {
    const keyword = fieldSearch.trim().toLocaleLowerCase('zh-CN');
    return fieldProfileItems.filter((item) => {
      if (qualityFilter !== 'all' && qualityStateMap.get(item.column) !== qualityFilter) return false;
      if (!keyword) return true;
      const label = getFieldLabel(fieldConfigMap, item.column);
      return `${label} ${item.column} ${semanticRoleLabel(item)}`.toLocaleLowerCase('zh-CN').includes(keyword);
    });
  }, [fieldConfigMap, fieldProfileItems, fieldSearch, qualityFilter, qualityStateMap]);

  const selectedFieldItem = filteredFieldItems.find((item) => item.column === selectedFieldName)
    ?? filteredFieldItems[0];
  const selectedFieldLabel = selectedFieldItem ? getFieldLabel(fieldConfigMap, selectedFieldItem.column) : '';
  const selectedProfile = selectedFieldItem?.profile;
  const selectedQualityState = selectedFieldItem ? qualityStateForField(selectedFieldItem) : 'unanalyzed';
  const analysis = selectedProfile?.analysis;
  const bases = analysis ? [...new Set([...analysis.stats.map(({ hint }) => hint), analysis.distribution.basis, analysis.details.basis])] : [];
  const analysisBasis = bases.filter((basis) => basis && basis !== '全表' && !bases.some((other) => other !== basis && other.startsWith(basis))).join('；');
  const distributionItems = analysis?.distribution.items ?? [];
  const maximumDistributionCount = Math.max(1, ...distributionItems.map((item) => item.count));
  const sampleColumns = selectedFieldItem
    ? [...columns.filter((column) => column !== selectedFieldItem.column).slice(0, 3), selectedFieldItem.column]
    : columns.slice(0, 4);
  const fieldFilterOptions: Array<{ key: QualityFilter; label: string; count: number }> = [
    { key: 'all', label: '全部', count: columns.length },
    ...Object.entries(QUALITY_META).map(([key, { label }]) => ({ key: key as QualityState, label, count: qualityCounts[key as QualityState] })),
  ];


  return (
    <div className="source-quality-shell">
      <section className="source-quality-summary" aria-label="数据源质量总览">
        <div className="source-quality-metric score">
          <span>已查看字段评分</span>
          <strong>{hasResults ? overallScore.toFixed(1) : '未评估'}</strong>{hasResults && <em>/100</em>}
        </div>
        {(['healthy', 'review', 'pending'] as const).map((state) => (
          <div key={state} className={`source-quality-metric ${state}`}>
            <span>{state === 'healthy' ? '健康字段' : QUALITY_META[state].label}</span>
            <strong>{hasResults ? qualityCounts[state] : '—'}</strong>
            <em>{state === 'healthy' ? `覆盖 ${analyzedFieldItems.length}/${columns.length}` : state === 'review' ? '已查看结果' : '角色未识别'}</em>
          </div>
        ))}
        <div className={`source-quality-verdict ${readyForAnalysis ? 'ready' : hasResults ? 'attention' : 'neutral'}`}>
          {readyForAnalysis ? <IconTickCircle /> : <IconAlertCircle />}
          <div>
            <strong>{!hasResults ? '尚未查看分析结果' : changedRowCounts ? '记录数已变化，结果需要更新' : !fullCoverage ? `当前仅覆盖 ${analyzedFieldItems.length}/${columns.length} 个字段` : readyForAnalysis ? '已查看结果未发现需复核项' : '已查看结果中有待处理项'}</strong>
            <span>{!hasResults
              ? '可查看上次结果；点击“分析”才会计算。'
              : `评分仅反映已查看字段的完整性与语义覆盖，不代表整表业务质量。当前表 ${formatCompactNumber(totalRows)} 行。`}</span>
          </div>
        </div>
      </section>

      <section className="source-quality-workbench" aria-label="字段质量剖面">
        <aside className="source-quality-catalog">
          <header className="source-quality-catalog-head">
            <Input
              size="small"
              value={fieldSearch}
              onChange={setFieldSearch}
              showClear
              prefix={<IconSearch />}
              aria-label="搜索字段"
              placeholder="搜索字段名或语义角色"
            />
            <div className="source-quality-filters" role="group" aria-label="字段质量筛选">
              {fieldFilterOptions.map((option) => (
                <button
                  key={option.key}
                  type="button"
                  className={`source-quality-filter${qualityFilter === option.key ? ' active' : ''}`}
                  aria-pressed={qualityFilter === option.key}
                  onClick={() => setQualityFilter(option.key)}
                >
                  {option.label}<em>{option.count}</em>
                </button>
              ))}
            </div>
          </header>
          <div className="source-quality-columns" aria-hidden="true">
            <span>字段名称</span><span>语义角色</span><span>完整性</span><span>唯一值</span><span>状态</span>
          </div>
          <nav className="source-quality-field-list" aria-label="字段列表">
            {filteredFieldItems.map((item) => {
              const label = getFieldLabel(fieldConfigMap, item.column);
              const state = qualityStateMap.get(item.column) ?? 'pending';
              const qualityMeta = QUALITY_META[state];
              const completeness = item.profile ? Math.max(0, Math.min(100, Math.round((1 - item.profile.emptyRate) * 100))) : null;
              const uniqueCount = item.profile
                ? item.profile.truncated ? `>${Math.max(0, item.profile.distinctCount - 1)}` : formatCompactNumber(item.profile.distinctCount)
                : '—';
              return (
                <button
                  key={item.column}
                  type="button"
                  className={`source-quality-field-row${selectedFieldItem?.column === item.column ? ' active' : ''}`}
                  aria-current={selectedFieldItem?.column === item.column ? 'true' : undefined}
                  onClick={() => setSelectedFieldName(item.column)}
                >
                  <span className="source-quality-field-name">
                    <strong title={label}>{label}</strong>
                    {item.calculated && <em title="由附加字段生成">附加</em>}
                  </span>
                  <span className={`source-role-tag role-${semanticRoleTone(item)}`} title={item.profile ? fieldProfileTypeLabel(item.profile, item.semantic) : '尚未分析'}>
                    {semanticRoleLabel(item)}
                  </span>
                  <span className="source-quality-completeness">
                    <em>{completeness === null ? '—' : `${completeness}%`}</em>
                    <span role={completeness === null ? undefined : 'progressbar'} aria-label={completeness === null ? undefined : `${label}完整性`} aria-valuemin={completeness === null ? undefined : 0} aria-valuemax={completeness === null ? undefined : 100} aria-valuenow={completeness ?? undefined}>
                      <i style={{ width: `${completeness ?? 0}%` }} />
                    </span>
                  </span>
                  <span className="source-quality-unique">{uniqueCount}</span>
                  <span className={`source-quality-status ${qualityMeta.tone}`}>{qualityMeta.label}</span>
                </button>
              );
            })}
            {!filteredFieldItems.length && (
              <div className="source-quality-empty">
                <strong>没有匹配字段</strong>
                <span>调整关键词或质量状态。</span>
              </div>
            )}
          </nav>
        </aside>

        <article className="source-quality-detail">
          {selectedFieldItem && selectedProfile && analysis ? (
            <>
              <header className="source-quality-detail-head">
                <div>
                  <div className="source-quality-title-line">
                    <h2 title={selectedFieldLabel}>{selectedFieldLabel}</h2>
                    <span className={`source-role-tag role-${semanticRoleTone(selectedFieldItem)}`}>{semanticRoleLabel(selectedFieldItem)}</span>
                    {selectedFieldItem.calculated && <span className="source-origin-chip added">附加字段</span>}
                  </div>
                  <p>{fieldProfileTypeLabel(selectedProfile, selectedFieldItem.semantic)} · {QUALITY_META[selectedQualityState].label}</p>
                </div>
                <div className="source-quality-detail-actions">
                  {!readOnly && onAnalyzeField && <Button size="small" loading={analysisBusy} disabled={analysisBusy} onClick={() => onAnalyzeField(selectedFieldItem.column)}>重新分析</Button>}
                  {!readOnly && <Button size="small" icon={<IconSetting />} onClick={() => openPanel('tableFields')}>字段设置</Button>}
                  <Button size="small" icon={<IconFilter />} onClick={() => openPanel('tableFilter')}>加入预览</Button>
                </div>
              </header>

              <div className="source-quality-analysis-basis">
                <span>分析时间：{selectedProfile.updatedAt ? formatLocalTimestamp(selectedProfile.updatedAt) : '未记录'}</span>
                <span>{selectedProfile.rowCount !== totalRows ? '记录数已变化，结果需更新' : '未重新核验数据变化'} · {analysisBasis}；“全表”指分析时全量记录。</span>
              </div>

              <div className="source-quality-stat-strip">
                {analysis.stats.map(({label, value, hint}) => (
                  <div key={label} title={hint}><span>{label}</span><strong>{value}</strong><em>{hint.includes('非随机样本') ? '样本' : hint}</em></div>
                ))}
              </div>

              <div className="source-quality-analysis-grid">
                <section className="source-quality-panel distribution-panel">
                  <header><strong>{analysis.distribution.title}</strong></header>
                  {distributionItems.length ? (
                    <div className="source-distribution-chart" role="img" aria-label={`${selectedFieldLabel}分布，共 ${distributionItems.length} 个区间`}>
                      {distributionItems.map((item, index) => (
                        <div key={index} className="source-distribution-bar" title={`${item.label}：${item.count}`}>
                          <span className="source-distribution-count">{item.count}</span>
                          <span className="source-distribution-track"><i style={{ height: `${item.count > 0 ? Math.max(1, (item.count / maximumDistributionCount) * 100) : 0}%` }} /></span>
                          <em>{distributionLabel(item.label, analysis.kind === 'number')}</em>
                        </div>
                      ))}
                    </div>
                  ) : <div className="source-quality-panel-empty">当前范围内没有符合条件的记录</div>}
                </section>
                <section className="source-quality-panel percentile-panel">
                  <header><strong>{analysis.details.title}</strong></header>
                  <dl>
                    {analysis.details.items.map(({ label, value }) => (
                      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>
                    ))}
                  </dl>
                </section>
              </div>

              <div className="source-quality-lower-grid">
                <section className="source-quality-panel common-values-panel">
                  <header><strong>常见值</strong><span>前 {Math.min(10, selectedProfile.values.length)} 项</span></header>
                  <div className="source-quality-table-scroll">
                    <table>
                      <thead><tr><th>值</th><th>出现次数</th><th>占比</th></tr></thead>
                      <tbody>
                        {selectedProfile.values.slice(0, 10).map((item) => (
                          <tr key={`${item.value}-${item.count}`}>
                            <td title={item.value}>{item.value || '空值'}</td>
                            <td>{formatCompactNumber(item.count)}</td>
                            <td>{formatDetailedPercent(item.count / Math.max(1, selectedProfile.nonEmptyCount))}</td>
                          </tr>
                        ))}
                        {!selectedProfile.values.length && <tr><td colSpan={3}>暂无常见值</td></tr>}
                      </tbody>
                    </table>
                  </div>
                </section>
                <section className="source-quality-panel sample-records-panel">
                  <header><strong>样本记录</strong><span>前 {Math.min(10, sampleRows.length)} 条</span></header>
                  <div className="source-quality-table-scroll">
                    <table>
                      <thead><tr>{sampleColumns.map((column) => <th key={column}>{getFieldLabel(fieldConfigMap, column)}</th>)}</tr></thead>
                      <tbody>
                        {sampleRows.slice(0, 10).map((row, rowIndex) => (
                          <tr key={rowIndex}>{sampleColumns.map((column) => {
                            const value = formatCellValue(row[column]);
                            return <td key={column} title={value}>{value}</td>;
                          })}</tr>
                        ))}
                        {!sampleRows.length && <tr><td colSpan={Math.max(1, sampleColumns.length)}>暂无样本记录</td></tr>}
                      </tbody>
                    </table>
                  </div>
                </section>
              </div>

              <footer className={`source-quality-recommendation ${QUALITY_META[selectedQualityState].tone}`}>
                {selectedQualityState === 'healthy' ? <IconTickCircle /> : <IconAlertCircle />}
                <span>{analysis.advice.join('；')}</span>
              </footer>
            </>
          ) : selectedFieldItem ? (
            <div className="source-quality-detail-empty">
              <strong>{selectedFieldLabel} {selectedProfile ? '历史统计' : selectedFieldItem.cachedProfile ? '已有历史结果' : '尚未分析'}</strong>
              {selectedProfile && <p>非空 {formatCompactNumber(selectedProfile.nonEmptyCount)} 行 · 空值率 {formatDetailedPercent(selectedProfile.emptyRate)} · 唯一值 {formatCompactNumber(selectedProfile.distinctCount)}<br />分析时间：{selectedProfile.updatedAt ? formatLocalTimestamp(selectedProfile.updatedAt) : '未记录'}。此历史结果未包含分类型分析；未重新核验数据变化。</p>}
              <span>{readOnly ? '可查看已有结果；更新分析请联系有编辑权限的成员。' : selectedFieldItem.cachedProfile ? '查看上次结果不会重新计算。需要更新时，再点击分析。' : '点击后按字段类型计算完整性、唯一值和适用的分布。'}</span>
              {!selectedProfile && selectedFieldItem.cachedProfile && onShowCachedField && <Button onClick={() => onShowCachedField(selectedFieldItem.column)}>查看上次结果</Button>}
              {!readOnly && onAnalyzeField && (
                <Button theme="solid" loading={analysisBusy} disabled={analysisBusy} onClick={() => onAnalyzeField(selectedFieldItem.column)}>
                  分析此字段
                </Button>
              )}
            </div>
          ) : <div className="source-quality-detail-empty">选择一个字段查看质量详情</div>}
        </article>
      </section>
    </div>
  );
}
