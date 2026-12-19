import { useMemo } from 'react';
import Button from '../Button';
import { IconArrowRight, IconFilter, IconSaveStroked, IconSearch } from '@douyinfe/semi-icons';
import { fieldSemanticRoleLabel, sourceRole } from '../fieldSemantics';
import { getFieldConfigMap, getFieldLabel } from '../tableFieldModel';
import { dashboardDataRevision } from '../dashboardMetricValue';
import { useTableQueryResult } from '../useTableQueryResult';
import { OperationFeedback } from '../OperationFeedback';
import type { DashboardDataPayload, NavigationModule } from '../types';
import { emptyPreview, pageSize, sourcePreviewRequest, sourcePreviewView, type SourcePreview } from './sourcePreview';
import SourcePreviewExport from './SourcePreviewExport';
import './sourcePreview.css';

export default function StudioSource({ payload, module, readOnly, preview, setPreview, onSaveView }: {
  preview: SourcePreview; setPreview: (next: SourcePreview) => void;
  onSaveView: (module: NavigationModule, config: Record<string, unknown>, summary: string) => void;
  payload: DashboardDataPayload; module: NavigationModule; readOnly: boolean;
}) {
  const { tableKey } = module;
  const { selected, input, search, gap, page, sort } = preview;
  function change(patch: Partial<SourcePreview>) { setPreview({ ...preview, ...patch }); }
  const columns = payload.tableColumns[tableKey] ?? [];
  const config = useMemo(() => getFieldConfigMap(payload, tableKey), [payload, tableKey]);
  const label = (key: string) => getFieldLabel(config, key);
  const active = columns.includes(selected) ? selected : columns[0];
  const semantic = payload.config.fieldSemantics?.find(item => item.tableKey === tableKey && item.field === active);
  const revision = useMemo(() => dashboardDataRevision(payload), [payload]);
  const request = sourcePreviewRequest(tableKey, columns, preview);
  const query = useTableQueryResult(payload, request, revision);
  const result = !request || query.hasPreviousResult || query.loading || query.status !== 'succeeded' ? null : query.result;
  const pages = Math.max(1, Math.ceil((result?.filteredRows ?? 0) / pageSize));
  const pending = input.trim() !== search;
  const confirmed = pending ? null : result;
  const hasCriteria = Boolean(input || search || gap || sort);
  function toggleGap(field: string) {
    change({ page: 0, gap: gap === field ? '' : field });
  }
  function changeField(name: string) {
    change({ selected: name });
  }
  function savePreview() {
    if (!request || !confirmed || readOnly) return;
    const { config, summary } = sourcePreviewView(request, confirmed);
    onSaveView(module, config, summary);
  }
  return <div className="studio-source">
    <div className="su-split">
      <section className="su-records" aria-label="原始数据预览">
        <div className="su-tools">
          <form onSubmit={e => { e.preventDefault(); change({ search: input.trim(), page: 0 }); }}>
            <label className="su-search" title="搜索全表可查询字段，含附加字段">
              <IconSearch aria-hidden="true" />
              <input type="search" value={input} aria-label="搜索原始数据" placeholder="全表搜索，回车查询"
                onChange={e => change(e.target.value ? { input: e.target.value } : { input: '', search: '', page: 0 })} />
            </label>
            <button type="submit" className="su-button">查询</button>
          </form>
          <select aria-label="按所选字段排序" title={sort ? label(sort.field) : '按选中列排序'}
            value={sort && sort.field !== active ? 'other' : sort?.direction ?? ''} onChange={e => {
              const direction = e.target.value;
              change({ sort: direction === 'asc' || direction === 'desc' ? { field: active, direction } : undefined, page: 0 });
            }}>
            <option value="">默认顺序</option>
            {sort && sort.field !== active && <option disabled value="other">{label(sort.field)} · {sort.direction === 'asc' ? '升序' : '降序'}</option>}
            <option value="asc">{label(active)} · 升序</option><option value="desc">{label(active)} · 降序</option>
          </select>
          <div className="su-source-actions">
            <SourcePreviewExport key={JSON.stringify([revision, search, gap, page, sort, pending])}
              name={module.name} request={request} result={confirmed} onChanged={query.retry} />
            {!readOnly && <Button icon={<IconSaveStroked aria-hidden="true" />} theme="solid"
              onClick={savePreview} disabled={!confirmed}>保存为视图</Button>}
          </div>
        </div>
        {hasCriteria && <div className="su-criteria">
          <strong>{result ? '匹配 ' + result.filteredRows.toLocaleString() + ' 行' : '筛选条件'}</strong>
          {gap && <button type="button" className="su-chip" onClick={() => toggleGap(gap)} title={label(gap)}
            aria-label={'清除' + label(gap) + '为空'}>{label(gap)}为空 ×</button>}
          {search && <button type="button" className="su-chip" title={search} aria-label="清除已应用的搜索"
            onClick={() => change({ input: pending ? input : '', search: '', page: 0 })}>搜索「{search}」 ×</button>}
          {pending && <span role="status">搜索词尚未应用，请回车查询</span>}
          {!request && <span role="alert">字段已变化，请清空条件后重新选择</span>}
          <button type="button" className="su-button" onClick={() => setPreview({ ...emptyPreview, selected, tab: 'rows' })}>重置</button>
        </div>}
        <OperationFeedback status={query.status} receipt={query.operation} elapsedMs={query.elapsedMs} error={query.error}
          hasPreviousResult={false} onCancel={query.cancel} onRetry={query.retry} />
        <div className="su-table" tabIndex={0} role="region" aria-label="数据明细" key={JSON.stringify([page, gap, sort, search])}>
          <table><thead><tr><th scope="col">序号</th>{columns.map(key =>
            <th key={key} data-active={key === active} aria-sort={sort?.field === key ? sort.direction === 'asc' ? 'ascending' : 'descending' : undefined}>
              <button type="button" title={key} aria-pressed={key === active} onClick={() => changeField(key)}>{label(key)}{sort?.field === key ? sort.direction === 'asc' ? ' ↑' : ' ↓' : ''}</button>
            </th>)}</tr></thead>
            <tbody>{result?.rows.map((record, i) => <tr key={i}>
              <th scope="row">{page * pageSize + i + 1}</th>
              {columns.map(key => {
                const value = String(record[key] ?? '');
                return <td key={key} title={value} data-active={key === active}>{value.trim() || <button type="button" className="su-empty" onClick={() => changeField(key)}>空值</button>}</td>;
              })}
            </tr>)}</tbody></table>
          {result && !result.rows.length && <p className="su-no-rows">{result.filteredRows ? '这一页已无记录' : '没有符合条件的记录'}</p>}
        </div>
        <div className="su-pages"><span role="status">
          {result ? result.rows.length
            ? (page * pageSize + 1).toLocaleString() + '–' + (page * pageSize + result.rows.length).toLocaleString() + ' / ' + result.filteredRows.toLocaleString() + ' 行'
            : '当前页无记录' : query.loading ? '正在查询…' : '暂无结果'}
        </span>
          {page > 0 && <Button disabled={query.loading} onClick={() => change({ page: 0 })}>首页</Button>}
          <Button disabled={!page || query.loading} onClick={() => change({ page: page - 1 })}>上一页</Button>
          {result && page >= pages ? '页码已变化' : (page + 1) + ' / ' + (result ? pages : '—')}<Button disabled={!result || page + 1 >= pages} onClick={() => change({ page: page + 1 })}>下一页</Button>
        </div>
      </section>
      <aside className="su-profile">
        <div>
          <h3 title={active}>{label(active)}</h3>
          <p>{fieldSemanticRoleLabel(sourceRole(semantic, active))} · 原始字段{label(active) !== active && ' · ' + active}</p>
          <div className="su-actions">
            <Button aria-label={gap === active ? '取消空值筛选' : '只看当前列空值'} icon={<IconFilter aria-hidden="true" />}
              onClick={() => toggleGap(active)}>{gap === active ? '取消空值筛选' : '只看当前列空值'}</Button>
            <Button onClick={() => change({ tab: 'fields', selected: active })}>检查此字段 <IconArrowRight aria-hidden="true" /></Button>
          </div>
          <p>抽查条件只作用于原表预览。需要日常反复核对时，可以保存为明细视图。</p>
        </div>
      </aside>
    </div>
  </div>;
}
