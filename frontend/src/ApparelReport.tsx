import { useEffect, useMemo, useRef, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import { OperationFeedback } from './OperationFeedback';
import { calculateApparelMetrics, describeApparelMetrics, fetchSnapshotDates, type Binding, type Role, type Report, type LastReport, type SnapshotDates } from './apparelApi';
import { matchReportSources, rememberedSelection, reportScope, shiftDay, snapshotMonths } from './apparelModel';
import { useOperationRequest } from './useOperationRequest';
import type { DashboardDataPayload } from './types';
import { display, reportFigures, reportCsv, visibleRows, type BreakdownRow, type ReportSource, type Sort } from './apparelResults';
import { downloadCsv } from './fileDownload';
import './styles-apparel.css';

function Breakdown({ title, heads, rows, units = [], interactive }: {
  title: string; heads: string[]; rows: BreakdownRow[]; units?: string[]; interactive?: boolean;
}) {
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState<Sort>();
  const [limit, setLimit] = useState(50);
  const body = useRef<HTMLDivElement>(null);
  const matches = useMemo(() => visibleRows(rows, query, sort), [rows, query, sort]);
  function changeSort(column: number) {
    setSort(sort?.column !== column ? { column, descending: true } : sort.descending ? { column, descending: false } : undefined);
    if (body.current) body.current.scrollTop = 0;
  }
  return <section>
    <div className="apparel-heading"><strong>{title}</strong>
      {interactive && rows.length > 5 && <label>
        <small>{matches.length} / {rows.length}　</small>
        <input type="search" placeholder={'查找' + heads[0]} aria-label={'查找' + heads[0]} value={query}
          onChange={e => { setQuery(e.target.value); setLimit(50); if (body.current) body.current.scrollTop = 0; }} />
      </label>}
    </div>
    <div ref={body} className="apparel-breakdown"><table aria-label={title}>
      <thead><tr>{heads.map((h, i) => <th scope="col" key={h}
        aria-sort={sort?.column === i ? sort.descending ? 'descending' : 'ascending' : undefined}>
        {interactive && rows.length > 1 && i > 0 ? <button type="button" onClick={() => changeSort(i)}
          title={`按${h}排序`}>{h}<span aria-hidden="true">{sort?.column !== i ? '↕' : sort.descending ? '↓' : '↑'}</span></button> : h}
      </th>)}</tr></thead>
      <tbody>{matches.slice(0, limit).map(([name, ...values]) => <tr key={name}><th scope="row">{name}</th>
        {values.map((v, i) => <td key={heads[i + 1]}>{typeof v === 'string' ? v : display(v, units[i])}</td>)}</tr>)}</tbody>
    </table>
      {!matches.length && <p role="status">{query ? '未找到匹配项' : '本期没有明细'}</p>}
      {matches.length > limit && <Button size="small" onClick={() => setLimit(limit + 50)}>显示更多（已显示 {limit} 条）</Button>}
    </div>
  </section>;
}

export function ApparelResults({ report, sources = [] }: { report: Report; sources?: ReportSource[] }) {
  const { kpis, tables, notes, currency, unit } = reportFigures(report);
  function exportReport() {
    const { filename, columns, rows } = reportCsv(report, sources);
    downloadCsv(filename, columns, rows);
  }
  return <>
    <div className="apparel-heading">
      <small>金额 {currency} · 数量 {unit} · CSV 包含全部汇总，无法计算的数值留空</small>
      <Button size="small" onClick={exportReport}>导出分析 CSV</Button>
    </div>
    {report.diagnostics.length > 0 && <div className="apparel-alert" role="status">
      {report.diagnostics.slice(0, 2).map(text => <p key={text}>{text}</p>)}
      {report.diagnostics.length > 2 && <details><summary>另有 {report.diagnostics.length - 2} 条数据提示</summary>
        {report.diagnostics.slice(2).map(text => <p key={text}>{text}</p>)}</details>}
    </div>}
    <dl className="apparel-summary">
      {kpis.map(([[label, value, units], [a, x], [b, y], op]) => <div key={label}>
        <dt>{label}{units === '次' && ' · 次'}</dt><dd>{display(value, units)}</dd>
        <small>{a} {display(x)} {op} {b} {display(y)}</small>
      </div>)}
    </dl>
    {tables.map((table, i) => <Breakdown key={table.title} {...table} interactive={i > 0} />)}
    <details><summary>口径与计算回执</summary>
      <Breakdown title="本次数据来源" heads={['角色', '数据表', '来源总行数']} rows={sources} />
      {notes.map(text => <p key={text}>{text}</p>)}<small>任务 {report.operation.operationKey}</small>
    </details>
  </>;
}

function SnapshotPicker({ data, start, end, onSelect }: {
  data: SnapshotDates; start: string; end: string; onSelect: (start: string, end: string) => void;
}) {
  const { dates, invalidRows, totalDays } = data;
  const months = snapshotMonths(dates);
  const opening = shiftDay(start, -1);
  return <section className="apparel-dates" aria-label="库存快照日期">
    <p role="status">{dates.length ? `找到 ${totalDays} 个快照日期` : '没有有效的库存快照日期'}
      {totalDays > dates.length && `，列出最近 ${dates.length} 个`}
      {invalidRows > 0 && `。另有 ${invalidRows} 行日期无效，请先核对库存表`}。</p>
    {dates.length > 0 && <>
      <div className="apparel-inputs">
        {months.length > 0 && <label>按整月填入
          <select value={months.find(m => m.start === start && m.end === end)?.end ?? ''}
            onChange={e => { const month = months.find(m => m.end === e.target.value); if (month) onSelect(month.start, month.end); }}>
            <option value="" disabled>选择两端有快照的月份</option>
            {months.map(m => <option key={m.end} value={m.end}>{m.end.slice(0, 7)}</option>)}
          </select>
        </label>}
        <label>期初快照（开始前一天）
          <select value={dates.includes(opening) ? opening : ''} onChange={e => onSelect(shiftDay(e.target.value, 1), end)}>
            <option value="" disabled>选择期初快照</option>
            {dates.map(d => <option value={d} key={d}>{d}</option>)}
          </select>
        </label>
        <label>期末快照（结束当天）
          <select value={dates.includes(end) ? end : ''} onChange={e => onSelect(start, e.target.value)}>
            <option value="" disabled>选择期末快照</option>
            {dates.map(d => <option value={d} key={d}>{d}</option>)}
          </select>
        </label>
      </div>
      <small>选择日期会更新统计期间。快照日期仅供选期，仓库和 SKU 覆盖在计算时核对。</small>
    </>}
  </section>;
}

export function ApparelSources({ match, busy, hint, onSelect, onImport }: {
  match: ReturnType<typeof matchReportSources>; busy: boolean; hint?: string;
  onSelect: (key: string, value: string) => void; onImport?: () => void;
}) {
  const { inputs, bindings, ready, count, duplicates } = match;
  const incomplete = inputs.some(i => !i.choices.length);
  return <>
    <div className="apparel-heading"><strong>数据表 · 已选 {count}/{inputs.length}</strong>
      <small>{hint ?? (inputs.some(i => !i.selected && i.choices.length) ? '请按原始字段核对选表' : '首次仅自动选择唯一符合要求的表')}</small></div>
    <div className="apparel-inputs">{inputs.map(({ key, name, fields, choices, closest, selected, stale }) =>
      <div key={key}>
        <label>{name}
          <select disabled={busy || !choices.length} value={bindings[key]} title={selected?.name}
            aria-invalid={stale || duplicates.has(bindings[key])}
            onChange={e => onSelect(key, e.target.value)}>
            <option value="">{choices.length ? '请选择数据表' : '缺少符合条件的表'}</option>
            {choices.map(t => <option key={t.key} value={t.key}>{t.name}
              {choices.some(other => other.key !== t.key && other.name === t.name) ? ' · ' + t.key : ''}</option>)}
          </select>
        </label>
        {stale && <small>上次选择的表已不可用，请重新核对。</small>}
        {duplicates.has(bindings[key]) && <small>该表重复使用，请改选。</small>}
        {!choices.length && <details><summary>{closest ? `最接近的表还缺 ${closest.missing.length} 列` : '查看所需字段'}</summary>
          {closest && <p>「{closest.name}」缺少 {closest.missing.join('、')}</p>}必需字段　{fields.join('、').replace('店铺标记','店铺编号或标记')}</details>}
      </div>)}
    </div>
    {!ready && <div className="apparel-alert" role="status">
      {duplicates.size ? '同一张表不能重复使用，请为重复的项目改选其他表。'
        : incomplete ? '缺少必需列。请核对原表，确认含义后补充或更正文件。'
          : inputs.some(i => i.stale) ? '原选择已失效，请按原表字段重新选表。'
            : '请核对表名和来源，手动选择要使用的表。'}
      {incomplete && (onImport
        ? <Button disabled={busy} size="small" onClick={onImport}>导入缺少的数据表</Button> : '缺表时请联系有编辑权限的成员。')}
    </div>}
  </>;
}

export default function ApparelReport({ payload, lastReport, onReport, onClose, onImport, readOnly }: {
  readOnly: boolean;
  onImport?: () => void;
  payload: DashboardDataPayload; lastReport?: LastReport; onReport: (input: LastReport) => void; onClose: () => void;
}) {
  const scope = reportScope(payload);
  const prior = rememberedSelection(scope, lastReport);
  const [roles, setRoles] = useState<Role[]>([]);
  const [binding, setBinding] = useState<Binding>(prior?.bindings ?? {});
  const [start, setStart] = useState(prior?.start ?? '');
  const [end, setEnd] = useState(prior?.end ?? '');
  const [report, setReport] = useState<Report>();
  const [dates, setDates] = useState<SnapshotDates>();
  const [readingDates, setReadingDates] = useState(false);
  const [error, setError] = useState('');
  const [attempt, retry] = useState(0);
  const heading = useRef<HTMLDivElement>(null);
  const request = useOperationRequest('apparel-metrics', { localCancelOnly: readOnly });
  const busy = request.active;
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    describeApparelMetrics({ signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setRoles(data.roles); })
      .catch(e => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [attempt]);
  useEffect(() => {
    if (heading.current && report) {
      heading.current.focus({ preventScroll: true });
      // Scrolling ancestors would shift the entire scaled workspace, even after closing the dialog.
      heading.current.closest('.app-modal-body')?.scrollTo(0, 0);
    }
  }, [report]);
  const match = useMemo(
    () => matchReportSources(payload, roles, binding), [payload, roles, binding]);
  const { inputs, bindings, ready } = match;
  const canRun = Boolean(scope && ready && start && end && start <= end);
  function selectPeriod(from: string, to: string) {
    setStart(from); setEnd(to); request.reset();
  }
  async function run(checkDates = false) {
    if (busy || !scope || (checkDates ? !bindings.inventorySnapshot : !canRun)) return;
    setReport(undefined);
    setReadingDates(checkDates);
    const lease = request.begin();
    const options = { signal: lease.controller.signal, operationKey: lease.operationKey };
    try {
      if (checkDates) {
        const result = await fetchSnapshotDates(bindings.inventorySnapshot, options);
        if (request.complete(lease, result.operation)) setDates(result);
      } else {
        const result = await calculateApparelMetrics({ bindings, start, end }, options);
        if (request.complete(lease, result.operation)) {
          setReport(result);
          onReport({ scope, bindings, start, end });
        }
      }
    } catch (e) { request.fail(lease, e, checkDates ? '读取快照日期失败' : '经营分析失败'); }
  }
  const feedback = <OperationFeedback {...request} onRetry={() => void run(readingDates)} />;
  return <AppDialogFrame title="服装经营分析" ariaLabel="服装经营分析" eyebrow={report ? '分析结果' : '统计设置'}
    modalClassName="apparel-report" busy={busy} onClose={onClose} actions={<>
      {busy ? <Button onClick={() => void request.cancel()}>{readOnly ? '停止等待' : readingDates ? '取消读取' : '取消计算'}</Button> : <Button onClick={onClose}>关闭</Button>}
      {report && <Button onClick={() => { setReport(undefined); request.reset(); }}>调整条件</Button>}
      <Button theme="solid" disabled={!canRun || busy} loading={busy && !readingDates} onClick={() => void run()}>
        {report ? '重新计算' : '计算经营指标'}
      </Button>
    </>}>
    {report ? <>
      <div className="apparel-heading" tabIndex={-1} ref={heading}>
        <strong>{report.analysisWindow.start} 至 {report.analysisWindow.end}</strong>
        <small>上海时间 · 含首尾两天</small>
      </div>
      <ApparelResults report={report} sources={inputs.map(i => [i.name, i.selected?.name ?? '', report.rowCounts[i.key]])} />
    </> : error ? <p role="alert">{error} <Button onClick={() => retry(attempt + 1)}>重试</Button></p> :
      !roles.length ? <p role="status">正在读取字段要求…</p> : <>
        <div className="apparel-heading"><strong>统计期间</strong><small>上海时间 · 含首尾两天</small></div>
        <div className="apparel-inputs">
          <label>开始日期<input type="date" disabled={busy} value={start} max={end} onChange={e => selectPeriod(e.target.value, end)} /></label>
          <label>结束日期<input type="date" disabled={busy} value={end} min={start} onChange={e => selectPeriod(start, e.target.value)} /></label>
          <Button disabled={busy || !bindings.inventorySnapshot} loading={busy && readingDates}
            onClick={() => dates ? setDates(undefined) : void run(true)}>{dates ? '收起快照日期' : '查看快照日期'}</Button>
        </div>
        {start && end && start > end && <p role="alert">开始日期须早于或等于结束日期。</p>}
        {dates && !busy && <SnapshotPicker data={dates} start={start} end={end} onSelect={selectPeriod} />}
        <small>期初快照 {shiftDay(start, -1) || '开始前一天'} · 期末快照 {end || '结束当天'} · 库销比销售期 {end ? `${shiftDay(end, -29)} 至 ${end}` : '截至结束日的 30 天'}</small>
        <ApparelSources match={match} busy={busy} onImport={onImport}
          hint={prior ? '已带入本页上次计算条件，请核对后复算' : undefined}
          onSelect={(key, value) => {
            if (key === 'inventorySnapshot') setDates(undefined);
            setBinding({ ...binding, [key]: value });
            request.reset();
          }} />
        {feedback}
      </>}
  </AppDialogFrame>;
}
