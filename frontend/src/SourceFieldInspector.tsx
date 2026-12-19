import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { IconAlertTriangle, IconArrowRight, IconGridView, IconHistory, IconInfoCircle, IconLayers, IconStar, IconStarStroked, IconTick } from '@douyinfe/semi-icons';
import Button from './Button';
import { checkOptions, checkSample, suggestedChecks, type CheckChoice, type CheckName, type FieldCheckResult } from './fieldChecks';
import { fieldSemanticRoleLabel } from './fieldSemantics';
import { OperationFeedback } from './OperationFeedback';
import { checkSourceField } from './fieldCheckApi';
import type { SourceFieldProfileItem } from './SourceQualityWorkbench';
import { useOperationRequest } from './useOperationRequest';

const SourceCheckResults = lazy(() => import('./SourceCheckResults'));

export function SourceFieldInspector({
  item, tableKey, tableName, totalRows, sampleRows, sampledAt, readOnly,
  saved, temporary, onRemember, opened, onAnalyzeField, onRecord,
}: {
  item: SourceFieldProfileItem & { label: string; usage: string; role: string; suggestion: ReturnType<typeof suggestedChecks> };
  tableKey: string; tableName: string; totalRows: number; sampledAt: string; readOnly: boolean;
  sampleRows: Record<string, unknown>[];
  saved?: CheckChoice; temporary: boolean; onRemember: (column: string, choice?: CheckChoice) => void;
  opened?: FieldCheckResult | 'profile';
  onAnalyzeField: (field: string) => void;
  onRecord: (result: FieldCheckResult) => void;
}) {
  const { column, label, role, usage, calculated, index, cachedProfile } = item;
  const initial = opened && opened !== 'profile' ? opened : saved;
  const [purpose, setPurpose] = useState(initial?.purpose ?? role);
  const suggestion = purpose === role ? item.suggestion : suggestedChecks(purpose, label);
  const { options } = suggestion;
  const [checks, setChecks] = useState<CheckName[]>(initial?.checks ?? suggestion.initial);
  const [scope, setScope] = useState<'sample' | 'table'>('sample');
  const [confirming, setConfirming] = useState(false);
  const [result, setResult] = useState(opened);
  const previous = useRef(cachedProfile);
  useEffect(() => {
    if (cachedProfile?.analysis && previous.current !== cachedProfile) setResult('profile');
    previous.current = cachedProfile;
  }, [cachedProfile]);
  const [sampleError, setSampleError] = useState('');
  const body = useRef<HTMLDivElement>(null);
  const request = useOperationRequest('field-check');
  const busy = request.status === 'running' || request.status === 'canceling';
  const pinned = saved?.purpose === purpose && checks.length === saved.checks.length && checks.every(key => saved.checks.includes(key));
  const sampleSize = !calculated && sampleRows.length && Object.prototype.hasOwnProperty.call(sampleRows[0], column)
    ? sampleRows.length : 0;
  const available = checks.length > 0 && (scope === 'sample' ? sampleSize > 0 : !readOnly && totalRows > 0);
  const more = options.slice(3);
  useEffect(() => { body.current?.scrollTo(0, 0); }, [result, confirming]);

  function edit(nextScope: 'sample' | 'table') {
    if (busy) return;
    request.reset();
    setSampleError('');
    setConfirming(false);
    setResult(undefined);
    setScope(nextScope);
  }
  function runSample() {
    if (!available || scope !== 'sample') return;
    try {
      const stats = checkSample(sampleRows, column, checks);
      const entry: FieldCheckResult = { field: column, purpose, scope, stats, checks, checkedAt: new Date().toISOString(), sampledAt };
      setResult(entry);
      onRecord(entry);
    } catch (error) {
      setSampleError(error instanceof Error ? error.message : '无法检查样本');
    }
  }
  async function runTable() {
    if (!confirming || !available || scope !== 'table' || busy || readOnly) return;
    const lease = request.begin();
    try {
      const data = await checkSourceField(tableKey, column, checks, { signal: lease.controller.signal, operationKey: lease.operationKey });
      if (!request.isCurrent(lease)) return;
      request.complete(lease, data.operation);
      const entry: FieldCheckResult = { field: column, purpose, scope, stats: data.stats, checks, checkedAt: data.checkedAt, cacheHit: data.cacheHit };
      setConfirming(false);
      setResult(entry);
      onRecord(entry);
    } catch (error) {
      request.fail(lease, error, '全表检查未完成');
    }
  }
  function checkRow(name: CheckName) {
    return <label className="src-option" key={name}>
      <input type="checkbox" aria-label={checkOptions[name][0]} checked={checks.includes(name)}
        onChange={event => setChecks(options.filter(key => key === name ? event.target.checked : checks.includes(key)))} />
      <span><strong>{checkOptions[name][0]}</strong><small>{checkOptions[name][1]}</small></span>
    </label>;
  }
  return <article className="source-quality-detail" aria-label="字段检查">
    <div className="src-scroll" ref={body}>
      <header>
        <div><h2 title={label}>{label}</h2><span className={'source-role-tag role-' + role}>{usage}</span></div>
        <div className="src-inspector-meta">
          <p>{calculated ? '附加字段' : '原始字段'} · 第 {index + 1} 列{label !== column && ' · ' + column}
            {confirming && ' · 执行前核对'}{result === 'profile' && ' · 完整分析结果'}
            {(confirming || result && result !== 'profile') && purpose !== role && ' · 按' + fieldSemanticRoleLabel(purpose) + '检查'}</p>
          {!confirming && !result && <select aria-label="检查方式" value={purpose} title="只改变可选检查项，不修改字段用途"
            onChange={event => {
              const next = event.target.value;
              setPurpose(next);
              setChecks(saved?.purpose === next ? saved.checks : suggestedChecks(next, label).initial);
              edit('sample');
            }}>
            {['identifier', 'measure', 'time', 'dimension', 'status', 'text'].map(value =>
              <option key={value} value={value}>按{fieldSemanticRoleLabel(value)}检查{role === value ? '（推荐）' : ''}</option>)}
          </select>}
        </div>
      </header>
      {result ? <Suspense fallback={<p role="status">正在读取检查记录…</p>}>
        <SourceCheckResults result={result} cachedProfile={cachedProfile} totalRows={totalRows} />
      </Suspense> : confirming ? <>
        <div className="src-note warning"><IconAlertTriangle aria-hidden="true" />
          <span>{calculated ? '将计算附加字段及其依赖，可能读取其他关联表。' : '只检查当前列，不修改原表。'}大表检查可能需要较长时间。</span>
        </div>
        <section className="src-confirm"><h3>任务范围</h3>
          <dl>
            <div><dt>数据源</dt><dd>{tableName}</dd></div>
            <div><dt>所选字段</dt><dd>{column} · 1 列</dd></div>
            <div><dt>检查范围</dt><dd>全表 · {totalRows.toLocaleString()} 行</dd></div>
          </dl>
          <h3>只执行以下 {checks.length} 项</h3>
          <dl>{checks.map(key => <div key={key}><dt><IconTick aria-hidden="true" /> {checkOptions[key][0]}</dt><dd>{checkOptions[key][2]}</dd></div>)}</dl>
          <p>按执行时的数据统计。30 秒内相同条件的有效结果可以直接复用。</p>
          <OperationFeedback {...request} delayMs={0} onCancel={request.cancel} />
        </section>
      </> : <>
        <div className="src-note"><IconInfoCircle aria-hidden="true" /><span>{suggestion.note}</span></div>
        <div className="src-section-heading">
          <h3>检查什么</h3>
          <button type="button" className="src-inline" disabled={!checks.length} aria-pressed={Boolean(pinned)}
            title={pinned ? '移出常用检查' : '仅记住检查项，不会自动运行'}
            onClick={() => onRemember(column, pinned ? undefined : { purpose, checks })}>
            {pinned ? <IconStar aria-hidden="true" /> : <IconStarStroked aria-hidden="true" />}{pinned ? temporary ? '本次已记住' : '已记住' : saved ? '更新选项' : '记住选项'}
          </button>
        </div>
        {options.slice(0, 3).map(checkRow)}
        {more.length > 0 && <details className="src-more" open={more.some(name => checks.includes(name)) || undefined}>
          <summary>更多检查 · {more.map(name => checkOptions[name][0]).join('、')}</summary>
          {more.map(checkRow)}
        </details>}
        <section className="src-range">
          <h3>检查范围</h3>
          <div className="src-segments" role="group" aria-label="检查范围">
            <button type="button" aria-pressed={scope === 'sample'} onClick={() => edit('sample')}>
              <IconLayers aria-hidden="true" />已有样本 <span>{sampleSize} 行</span>
            </button>
            <button type="button" aria-pressed={scope === 'table'} disabled={readOnly || !totalRows} onClick={() => edit('table')}>
              <IconGridView aria-hidden="true" />全表 <span>{totalRows.toLocaleString()} 行</span>
            </button>
          </div>
          <p>{scope === 'table' ? '下一步先核对检查范围，确认后再执行。'
            : !totalRows ? '原表暂无记录。' : calculated ? '附加字段没有原表样本。全表检查还需要计算公式。'
            : !sampleSize ? '没有可用样本，请刷新数据源或选择全表。'
            : '只用已载入的前 ' + sampleSize + ' 行，不能据此判断其余记录。'}
            {readOnly && ' 当前权限可检查样本和查看历史，不能运行全表检查。'}</p>
        </section>
        <div className="src-history-actions">
          {cachedProfile && <button type="button" className="src-inline" onClick={() => setResult('profile')}><IconHistory aria-hidden="true" />查看上次结果</button>}
          {!readOnly && <button type="button" disabled={!totalRows} className="src-inline" onClick={() => onAnalyzeField(column)}>完整分析此字段</button>}
        </div>
        {sampleError && <p role="alert">{sampleError}</p>}
      </>}
    </div>
    <footer className="src-actions">
      {result ? <>
        <Button onClick={() => edit('sample')}>调整检查项</Button>
        {result !== 'profile' && result.scope === 'sample' && !readOnly && totalRows > 0 &&
          <Button onClick={() => edit('table')}>切换到全表范围</Button>}
      </> : confirming ? <>
        <Button disabled={busy} onClick={() => edit('table')}>返回调整</Button>
        <Button theme="solid" disabled={!available} loading={busy} onClick={() => void runTable()}>确认检查全表</Button>
      </> : <>
        <div><strong>{scope === 'sample' ? '本地样本 · 不查询原表' : '全表检查 · 需确认'}</strong>
          <small>{checks.length ? '已选 ' + checks.length + ' 项，只显示所选结果' : '请至少选择一项'}</small></div>
        <Button theme="solid" disabled={!available} icon={<IconArrowRight aria-hidden="true" />} iconPosition="right"
          onClick={() => scope === 'sample' ? runSample() : setConfirming(true)}>{scope === 'sample' ? '检查样本' : '核对范围'}</Button>
      </>}
    </footer>
  </article>;
}
