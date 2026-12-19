import { useState } from 'react';
import Button from './Button';
import { AppDialogFrame } from './AppDialogFrame';
import { dashboardDataRevision } from './dashboardMetricValue';
import { clampInteger, getAggregationLabel, getDashboardWidgetConfigurationIssue, getEffectiveWidgetSortBy,
  getEffectiveWidgetSortDirection, relationshipSourceColumns, relationshipTableName } from './dashboardModel';
import { getDashboardApplicableFilters, getRelationshipApplicableFilters } from './dashboardWidgetModel';
import { queryRelationship } from './relationshipApi';
import { useOperationRequest } from './useOperationRequest';
import type { DashboardDataPayload, DashboardFilterRule, DashboardWidget, DataRelationshipQueryField as Field,
  DataRelationshipQueryResult as Result, RelationshipAggregation as Aggregation } from './types';
import './styles-relationship-widget.css';

type Props = {
  widget: DashboardWidget; payload: DashboardDataPayload; filters: DashboardFilterRule[];
  onApply: (next: DashboardWidget) => void; invalid: boolean;
};
const aggregations: Aggregation[] = ['sum', 'count', 'count-distinct', 'avg', 'min', 'max', 'match-rate'];
const key = (field?: Field | null) => field ? JSON.stringify([field.side, field.field]) : '';
function display(value: unknown) {
  if (value === null || value === undefined || value === '') return '（空）';
  return typeof value === 'number' ? value.toLocaleString('zh-CN', { maximumFractionDigits: 6 }) : String(value);
}

export default function RelationshipWidgetSettings(props: Props) {
  const [open, setOpen] = useState(false);
  const { payload, widget, invalid, filters } = props;
  const relation = widget.relationship!;
  const label = invalid ? '修复分析口径' : '调整分析口径';
  return <>
    <div className="inspector-notice rw-entry">
      <span>{relationshipTableName(payload, relation, 'left')} ← {relationshipTableName(payload, relation, 'right')}</span>
      <Button size="small" onClick={() => setOpen(true)}>{label}</Button>
    </div>
    {open && <QueryDialog {...props} key={JSON.stringify([dashboardDataRevision(payload), relation, filters, widget.filters])}
      label={label} close={() => setOpen(false)} />}
  </>;
}

function QueryDialog({ payload, widget, filters, label, close, onApply }: Props & { label: string; close: () => void }) {
  const source = widget.relationship!;
  const needsGroups = !['table', 'metric'].includes(widget.type);
  const [groups, setGroups] = useState<(Field | null)[]>(source.groupFields?.length ? source.groupFields : needsGroups ? [null] : []);
  const [aggregation, setAggregation] = useState<Aggregation | ''>(aggregations.includes(source.aggregation) ? source.aggregation : '');
  const [measure, setMeasure] = useState(source.measure ?? null);
  const [threshold, setThreshold] = useState(String(source.minimumGroupCount ?? 0));
  const [sample, setSample] = useState<Result>();
  const task = useOperationRequest('relationship-query');
  const busy = task.status === 'running' || task.status === 'canceling';
  const needsMeasure = !!aggregation && aggregation !== 'count' && aggregation !== 'match-rate';
  const minimum = groups.length ? Number(threshold) : 0;
  const pre = source.preAggregation?.enabled ? source.preAggregation : null;
  const columns = (side: Field['side']) => relationshipSourceColumns(payload, side === 'left' ? source.leftTableKey : source.rightTableKey);
  const names = (side: Field['side']) => relationshipTableName(payload, source, side);
  const proposed = { ...source, groupFields: groups.filter((v): v is Field => !!v),
    aggregation: aggregation as Aggregation, measure: needsMeasure ? measure : null, minimumGroupCount: minimum };
  const appliedFilters = getRelationshipApplicableFilters(source, payload,
    [...getDashboardApplicableFilters(payload, widget, filters), ...(widget.filters ?? [])]);
  const issue = !aggregation || (needsMeasure && !measure) || groups.includes(null) ? '请选择完整的分组、聚合和指标。'
    : !Number.isInteger(minimum) || minimum < 0 || minimum > 1000000 ? '每组至少包含的记录数应为 0 至 1,000,000 的整数。'
    : new Set(groups.map(key)).size !== groups.length ? '同一个字段只能分组一次。'
    : getDashboardWidgetConfigurationIssue(payload, { ...widget, relationship: proposed })?.description;
  const reset = () => { setSample(undefined); task.reset(); };

  function picker(title: string, value: Field | null, change: (field: Field | null) => void, metric = false) {
    const options = (['left', 'right'] as const).map(side => {
      const fields = side === 'left' || !pre ? columns(side)
        : metric ? pre.measures.map(m => m.outputField) : [...pre.groupFields, ...pre.measures.map(m => m.outputField)];
      return { side, fields: [...new Set(fields)].map(field => ({ side, field })) };
    });
    const all = options.flatMap(o => o.fields);
    return <label>{title}<select aria-label={title} value={key(value)}
      onChange={e => { reset(); change(all.find(f => key(f) === e.target.value) ?? null); }}>
      <option value="">选择字段</option>
      {value && !all.some(f => key(f) === key(value)) && <option value={key(value)} disabled>{value.field} · 需核对</option>}
      {options.map(({ side, fields }) => <optgroup key={side} label={names(side)}>
        {fields.map(f => <option key={key(f)} value={key(f)}>{names(side)} · {f.field}</option>)}
      </optgroup>)}
    </select></label>;
  }

  async function run() {
    if (issue || busy) return;
    setSample(undefined);
    const lease = task.begin();
    try {
      const { relationshipQuery, operation } = await queryRelationship({
        ...proposed, filters: appliedFilters, sortBy: getEffectiveWidgetSortBy(widget),
        sortDirection: getEffectiveWidgetSortDirection(widget), limit: clampInteger(widget.topN, 12, 1, 500),
      }, { signal: lease.controller.signal, operationKey: lease.operationKey });
      if (task.complete(lease, operation)) setSample(relationshipQuery);
    } catch (e) {
      task.fail(lease, e, '预览失败');
    }
  }

  function apply() {
    if (issue || !sample || busy) return;
    onApply({ ...widget, relationship: proposed, dimension: sample.groups[0]?.outputName ?? '', measure: sample.metricName,
      aggregation: sample.aggregation === 'match-rate' ? 'avg' : sample.aggregation,
      valueFormat: sample.aggregation === 'match-rate' && source.aggregation !== 'match-rate' ? 'percent'
        : source.aggregation === 'match-rate' && sample.aggregation !== 'match-rate' && widget.valueFormat === 'percent'
          ? 'auto' : widget.valueFormat });
    close();
  }

  return <AppDialogFrame title={label} ariaLabel={label} eyebrow={widget.title} modalClassName="rw-dialog" onClose={close}
    actions={<>
      <Button onClick={close}>取消</Button>
      <Button disabled={!!issue} loading={busy} onClick={run}>{sample ? '重新预览' : '预览结果'}</Button>
      <Button theme="solid" disabled={!sample || !!issue || busy} onClick={apply}>应用到组件</Button>
    </>}>
    <section className="rw-model">
      <strong>{names('left')} ← {names('right')}</strong>
      <span>{source.fieldMappings?.map(m => m.leftField + ' ＝ ' + m.rightField).join('　且　')}</span>
      <small>沿用原关联和来源条件，已应用 {appliedFilters.length} 项看板及组件筛选。仅调整此组件。</small>
    </section>
    <div className="rw-form">
      {groups.map((field, i) => <div className="rw-group" key={i}>
        {picker('分组字段 ' + (i + 1), field, next => setGroups(groups.map((f, index) => i === index ? next : f)))}
        {groups.length > Number(needsGroups) && <Button aria-label={'移除分组 ' + (i + 1)} onClick={() => {
          reset(); setGroups(groups.filter((_, j) => i !== j));
        }}>移除</Button>}
      </div>)}
      {widget.type === 'table' && <Button onClick={() => { reset(); setGroups([...groups, null]); }}>添加分组</Button>}
      {!!groups.length && <label>每组最少记录数<input type="number" min={0} max={1000000} value={threshold}
        onChange={e => { reset(); setThreshold(e.target.value); }} /></label>}
      <label>聚合方式<select aria-label="聚合方式" value={aggregation}
        onChange={e => { reset(); setAggregation(e.target.value as Aggregation | ''); }}>
        <option value="">选择聚合方式</option>
        {aggregations.map(a => <option key={a} value={a} disabled={a === 'match-rate' && source.joinType !== 'left'}>{getAggregationLabel(a)}</option>)}
      </select></label>
      {needsMeasure && picker('指标字段', measure, setMeasure, true)}
    </div>
    {issue && <span className="rw-help" role="status">{issue}</span>}
    {busy && <span role="status">正在按当前口径计算…</span>}
    {task.error && <p className="app-modal-warning" role="alert">{task.error}</p>}
    {sample && <section className="rw-preview">
      <strong role="status">{sample.rows.length ? '预览前 ' + Math.min(6, sample.rows.length) + ' 行' : '当前筛选下没有结果'}</strong>
      {!!sample.rows.length && <div tabIndex={0} role="region" aria-label="口径预览结果"><table>
        <thead><tr>{sample.columns.map(c => <th key={c}>{c === sample.metricName
          ? getAggregationLabel(sample.aggregation) + (sample.measure ? ' · ' + sample.measure.field : '') : c}</th>)}</tr></thead>
        <tbody>{sample.rows.slice(0, 6).map((row, i) => <tr key={i}>{sample.columns.map(c =>
          <td key={c}>{display(row[c])}</td>)}</tr>)}</tbody>
      </table></div>}
      <small>应用后保留位置、大小、标题和样式。请核对标题、单位和显示格式是否符合新口径。</small>
    </section>}
  </AppDialogFrame>;
}
