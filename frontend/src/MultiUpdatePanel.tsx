import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { updateHistory, type UpdateRule } from './importHistory';
import type { ImportUpdateIntent } from './importApi';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Button from './Button';
import ImportMergePreview from './ImportMergePreview';
import { ImportSchemaChangeReport, ImportTaskReceipt } from './ImportTaskReceipt';
import { ImportTaskError, OperationFeedback } from './OperationFeedback';
import { jobActionLabel, type ImportTaskPhase } from './importJobModel';
import { IMPORT_CONFLICT_OPTIONS, IMPORT_MODE_OPTIONS } from './importOptions';
import { usePersistentImportTask } from './usePersistentImportTask';
import { getPayloadRequestScope, hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import type { DashboardDataPayload, NavigationModule, WorkspaceMemberRole } from './types';
import './styles-multi-update.css';

type Update = UpdateRule & {
  id: number;
  file: File;
  refreshed?: boolean;
  revision: number;
  phase: ImportTaskPhase;
  summary?: string;
};

type UpdateContext = {
  payload: DashboardDataPayload;
  tables: NavigationModule[];
  scope: WorkspaceRequestScope;
  memberRole: WorkspaceMemberRole;
  onRefreshDashboardData: (scope: WorkspaceRequestScope) => Promise<void>;
};

function issue(row: Update, rows: Update[], { tables, payload }: UpdateContext) {
  if (!row.tableKey) return '请选择目标表。';
  if (!tables.some(table => table.tableKey === row.tableKey)) return '目标表已不可用，请重新选择。';
  if (rows.some(other => other.id !== row.id && other.tableKey === row.tableKey)) {
    return '同一张表一次只能更新一份文件。请更换目标表或移除多余文件。';
  }
  if (row.action === 'merge' && (!row.uniqueFields.length
    || row.uniqueFields.some(field => !payload.tableColumns[row.tableKey]?.includes(field)))) {
    return '请为合并选择有效的唯一键。';
  }
  return '';
}

function currentScope({ payload, scope }: UpdateContext) {
  return hasSameScope(scope, getPayloadRequestScope(payload)) && isCurrentWorkspaceRequestScope(scope);
}

export type ResumeUpdate = { intent: ImportUpdateIntent; tableKey: string };

export default function MultiUpdatePanel({ files, resume, onActivityChange, onExit, renderAnalysis, ...context }: UpdateContext & {
  renderAnalysis: (keys: string[]) => ReactNode;
  files: File[];
  resume?: ResumeUpdate;
  onActivityChange: (blocked: boolean) => void;
  onExit: () => void;
}) {
  const [batch, setBatch] = useState<ImportUpdateIntent | undefined>(resume?.intent);
  const [rows, setRows] = useState<Update[]>(() => files.map((file, id) => {
    const policy = context.payload.config.tableImportPolicies.find(p => p.tableKey === resume?.tableKey);
    return { id, file, tableKey: resume?.tableKey ?? '', action: 'merge', uniqueFields: policy?.uniqueFields ?? [],
      conflictRule: policy?.conflictRule ?? 'abort', revision: 0, phase: 'idle' };
  }));
  const [queue, setQueue] = useState<number[]>([]);
  const [pending, setPending] = useState<number | null>(null);
  const [review, setReview] = useState<number | null>(null);
  const histories = useMemo(() => files.map(file => updateHistory(context.payload, context.tables, file.name)),
    [files, context.payload, context.tables]);
  // Never replace manual choices or suggest two writes to the same table.
  const suggested = new Map<number, UpdateRule>();
  const targets = rows.map(row => row.tableKey || (row.revision === 0 && histories[row.id].rule?.tableKey));
  rows.forEach((row, i) => {
    const rule = histories[row.id].rule;
    if (!row.tableKey && row.revision === 0 && rule && targets.indexOf(rule.tableKey) === i
      && targets.lastIndexOf(rule.tableKey) === i) suggested.set(row.id, rule);
  });
  const current = currentScope(context);
  const blocked = current && (queue.length > 0 || pending !== null);
  const editable = current && context.memberRole !== 'viewer';
  const problem = (row: Update) => batch && !batch.tableKeys.includes(row.tableKey)
    ? '未列入本批。请返回文件导入，另行预演此文件。' : issue(row, rows, context);
  const prepared = rows.filter(row => row.phase !== 'succeeded' && !problem(row));
  const done = rows.filter(row => row.phase === 'succeeded').length;
  const needsBatch = !batch && prepared.length >= 2;
  const ready = needsBatch ? 0 : prepared.filter(row => row.phase === 'preview-ready' && row.summary).length;
  const stopped = rows.filter(row => row.phase !== 'succeeded' && !queue.includes(row.id)
    && (problem(row) || (row.phase !== 'idle' && !row.summary))).length;

  useEffect(() => {
    onActivityChange(blocked);
    if (!blocked) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => { window.removeEventListener('beforeunload', warn); onActivityChange(false); };
  }, [blocked, onActivityChange]);

  function enqueue(ids: number[]) {
    if (!editable || blocked || !ids.length || !currentScope(context)) return;
    if (needsBatch) {
      const random = crypto.getRandomValues(new Uint8Array(16));
      const batchKey = 'update_' + Array.from(random, byte => byte.toString(16).padStart(2, '0')).join('');
      setBatch({ batchKey, tableKeys: prepared.map(row => row.tableKey).sort() });
      // Earlier standalone previews cannot confirm a newly selected group.
      setRows(all => all.map(row => row.phase === 'preview-ready' ? { ...row, phase: 'idle', summary: '' } : row));
    }
    setReview(null);
    setQueue(ids);
  }
  function update(id: number, patch: Partial<Update>) {
    setRows(all => all.map(row => row.id === id ? { ...row, ...patch } : row));
  }
  if (!current) return <div className="import-warning" role="alert">
    工作区已切换，请到原工作区核对任务。<Button onClick={onExit}>返回文件导入</Button>
  </div>;
  return (
    <section className="sheet-stack import-flow multi-update" aria-label="多文件更新预演">
      <div className="batch-import-rule-summary">
        <strong>更新已有表 · {rows.length} 份文件 · 已完成 {done} 份</strong>
        <span>为每份文件选择目标表和更新方式。预演只上传、核对数据。打开各表的核对结果，逐份确认后才会写入。</span>
        {batch && <>
          <strong>本批 {batch.tableKeys.length} 张表 · {batch.tableKeys.map(k => context.tables.find(t => t.tableKey === k)?.name || k).join('、')}</strong>
          <span>首份确认写入后，依赖未完成表的复盘判断将暂停。返回文件导入可按原号核对或结束本批，已写入数据会保留。</span>
          {resume?.intent.replacesJobKey && <span>重新预演会替换原任务 {resume.intent.replacesJobKey}，此前的预演将无法再确认。</span>}
          <small>批次号 {batch.batchKey}</small>
        </>}
      </div>
      <div className="multi-update-actions">
        <Button disabled={blocked} onClick={onExit}>返回文件导入</Button>
        {queue.length > 1 && <Button onClick={() => setQueue(ids => ids.slice(0, 1))}>停止后续预演</Button>}
        <Button theme="solid" disabled={!editable || blocked || !prepared.length} onClick={() => enqueue(prepared.map(row => row.id))}>
          {queue.length ? `正在预演，还剩 ${queue.length} 份` : `预演已配置的 ${prepared.length} 份（不写入）`}
        </Button>
      </div>
      {editable && suggested.size > 0 && <div className="batch-import-rule-summary">
        <strong>按历史回执推荐 · {suggested.size} 份</strong>
        <span>仅填写下方规则，未核对文件内容。请先预演，再逐份确认。</span>
        <Button disabled={blocked} onClick={() => {
          if (blocked || !currentScope(context)) return;
          setRows(all => all.map(row => row.revision === 0 && suggested.has(row.id)
            ? { ...row, ...suggested.get(row.id), revision: 1 } : row));
        }}>套用 {suggested.size} 份历史规则</Button>
      </div>}
      {done === rows.length && !blocked && rows.every(row => row.refreshed) && renderAnalysis(rows.map(row => row.tableKey))}
      {!editable && <div className="import-warning" role="alert">工作区或编辑权限已变化，请返回原工作区核对任务。</div>}
      {editable && !blocked && rows.some(row => row.phase !== 'idle') && <details className="multi-update-overview">
        <summary>按表核对 · 就绪 {ready} 份 · 需处理 {stopped} 份 · 已完成 {done} 份</summary>
        <div>{rows.map(row => (
          <button key={row.id} type="button" onClick={() => document.getElementById('update-' + row.id)?.focus()}>
            {row.id + 1}. {row.file.name} · {row.phase === 'succeeded' ? row.summary
              : problem(row) || (needsBatch && row.phase === 'preview-ready' && '需按批次重新预演') || row.summary || (row.phase === 'idle' ? '待预演' : '需核对规则或重新预演')}
          </button>
        ))}</div>
      </details>}
      {rows.map(row => (
        <UpdateRow key={row.id} row={row} context={context} blocked={blocked} queued={queue[0] === row.id}
          batch={batch?.tableKeys.includes(row.tableKey) ? batch : undefined} needsBatch={needsBatch}
          suggestion={suggested.get(row.id)} problem={problem(row)} reviewing={review === row.id}
          onReview={() => setReview(review === row.id ? null : row.id)}
          onRemove={rows.length > 1 && !batch?.tableKeys.includes(row.tableKey)
            ? () => setRows(all => all.filter(item => item.id !== row.id)) : undefined}
          onEdit={patch => {
            if (!editable || blocked || row.phase === 'succeeded'
              || (patch.tableKey && batch?.tableKeys.includes(row.tableKey) && patch.tableKey !== row.tableKey)) return;
            setReview(null);
            update(row.id, { ...patch, phase: 'idle', summary: '', revision: row.revision + 1 });
          }}
          onPreview={() => enqueue([row.id])} onCommit={() => setPending(row.id)}
          onSettled={(phase, summary, refreshed) => {
            update(row.id, { phase, summary, refreshed });
            setReview(null);
            setPending(phase === 'outcome-unknown' ? row.id : null);
            setQueue(ids => phase === 'outcome-unknown' || ids[0] !== row.id ? [] : ids.slice(1));
          }}
        />
      ))}
    </section>
  );
}

// One task per file keeps the upload, sealed plan and stable request key together, even for files with identical names.
function UpdateRow({ row, context, batch, needsBatch, suggestion, blocked, queued, problem, reviewing, onReview, onRemove, onEdit, onPreview, onCommit, onSettled }: {
  batch?: ImportUpdateIntent;
  needsBatch: boolean;
  suggestion?: UpdateRule;
  row: Update;
  context: UpdateContext;
  blocked: boolean;
  queued: boolean;
  problem: string;
  reviewing: boolean;
  onReview: () => void;
  onRemove?: () => void;
  onEdit: (patch: Partial<Update>) => void;
  onPreview: () => void;
  onCommit: () => void;
  onSettled: (phase: ImportTaskPhase, summary?: string, refreshed?: boolean) => void;
}) {
  const task = usePersistentImportTask();
  const [finished, setFinished] = useState(false);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const running = useRef(false);
  const { file, action, tableKey, uniqueFields, conflictRule } = row;
  const { payload, tables, scope, memberRole } = context;
  const target = tables.find(table => table.tableKey === tableKey);
  const name = target?.name || tableKey;
  const columns = payload.tableColumns[tableKey] ?? [];
  const spec = { action, tableKey, ...(batch ? { updateBatch: batch } : {}), ...(action === 'merge' ? { uniqueFields, conflictRule } : {}) };
  const signature = JSON.stringify([row.revision, spec]);
  const { envelope, phase } = task;
  const job = envelope?.job;
  const preview = envelope?.preview ?? job?.preview;
  const rule = preview?.customRulePreview;
  const plan = action === 'merge' ? rule?.mergePlan : rule;
  const schema = preview?.schemaChange;
  const unknown = phase === 'outcome-unknown';
  const done = phase === 'succeeded';
  const editable = currentScope(context) && memberRole !== 'viewer';
  const locked = blocked || !editable || done;
  const matches = phase === 'preview-ready' && task.previewSpecSignature === signature;
  const ready = matches && !needsBatch && !problem && editable && job?.status === 'preview-ready' && job.execution === 'preview' && job.planDigest
    && job.updateBatch?.batchKey === batch?.batchKey
    && (!batch || JSON.stringify(job.updateBatch?.tableKeys) === JSON.stringify(batch.tableKeys))
    && hasSameScope(scope, job) && job.action === action && job.tableKey === tableKey
    && job.uploadToken === task.upload?.uploadToken && rule?.tableKey === tableKey
    && (!schema || (action === 'replace' && schema.targetTableKey === tableKey))
    && (action !== 'merge' || (rule.conflictRule === conflictRule && rule.mergePlan?.canEstimate
      && JSON.stringify(rule.uniqueFields) === JSON.stringify(uniqueFields)))
    && typeof plan?.beforeRows === 'number' && typeof plan.afterRows === 'number'
    && typeof plan.insertedRows === 'number' && typeof plan.overwrittenRows === 'number' && typeof plan.skippedRows === 'number';

  async function run(previewOnly: boolean) {
    if (running.current) return;
    if (!currentScope(context) || (previewOnly && !editable) || (!unknown && (!editable || problem || done))) {
      if (queued) onSettled('idle');
      return;
    }
    if (unknown) {
      if (task.uncertainSpecSignature !== signature || previewOnly !== (task.intent === 'preview')) return;
    } else if (!previewOnly) {
      if (!reviewing || locked || !ready || rule?.mergePlan?.willAbort) return;
      onCommit();
    }
    running.current = true;
    try {
      // Never give direct() a file. Only the reviewed seal or the original unknown job may be used.
      const result = previewOnly ? await task.preview(file, spec, signature, scope)
        : await task.direct(null, spec, signature, scope);
      if (result?.job.status === 'succeeded' && hasSameScope(scope, result.job) && currentScope(context)) {
        if (result.importResult?.tableKey !== tableKey || result.job.action !== action) {
          setRefreshFailed(true);
        } else {
          try { await context.onRefreshDashboardData(scope); } catch { setRefreshFailed(true); }
        }
      }
    } finally {
      running.current = false;
      setFinished(true);
    }
  }
  useEffect(() => { if (queued) void run(true); }, [queued]);
  const label = `${jobActionLabel(action)}「${name}」`;
  useEffect(() => {
    if (!finished) return;
    setFinished(false);
    onSettled(phase, done ? `${label} · 已完成` : ready && plan && !rule?.mergePlan?.willAbort
      ? `${label} · ${plan.beforeRows} → ${plan.afterRows} 行${schema?.confirmationRequired ? ' · 字段变化' : ''}` : '', done && !refreshFailed);
  }, [finished]);

  return (
    <article className="multi-update-row" id={'update-' + row.id} tabIndex={-1} aria-label={file.name}>
      <div className="multi-update-actions">
        <strong>{row.id + 1}. {file.name}</strong>
        {onRemove && !done && <Button size="small" disabled={locked} onClick={onRemove}>移除</Button>}
      </div>
      {done && envelope ? <>
        <strong>已完成 · {label} · 导入后 {envelope.importResult?.afterRows} 行</strong>
        {refreshFailed && <div role="alert" className="import-warning">数据已更新，页面刷新失败。请稍后刷新，勿重复导入。</div>}
        <Button disabled={blocked} onClick={onReview}>{reviewing ? '收起回执' : '查看回执'}</Button>
        {reviewing && <ImportTaskReceipt envelope={envelope} upload={task.upload} onImportAnother={onReview} />}
      </> : <>
        {suggestion && <div className="multi-update-actions">
          <span>推荐{jobActionLabel(suggestion.action)}「{tables.find(t => t.tableKey === suggestion.tableKey)?.name}」
            {suggestion.action === 'merge' && <> · {suggestion.uniqueFields.join(' ＋ ')} · {IMPORT_CONFLICT_OPTIONS.find(item => item.value === suggestion.conflictRule)?.label}</>}
          </span>
          <Button size="small" disabled={locked} onClick={() => onEdit(suggestion)}>套用此规则</Button>
        </div>}
        <div className="multi-update-fields">
          <label>目标表<Select aria-label="目标表" placeholder="选择已有表" value={tableKey || undefined} disabled={locked || !!batch}
            filter optionList={tables.map(table => ({ label: `${table.name} · ${table.tableKey}`, value: table.tableKey }))}
            onSelect={value => {
              if (value === tableKey) return;
              const policy = payload.config.tableImportPolicies.find(item => item.tableKey === value);
              onEdit({ tableKey: String(value), uniqueFields: policy?.uniqueFields ?? [], conflictRule: policy?.conflictRule ?? 'abort' });
            }} /></label>
          <label>更新方式<Select aria-label="更新方式" value={action} disabled={locked}
            optionList={IMPORT_MODE_OPTIONS.filter(option => option.value !== 'create')}
            onSelect={value => onEdit({ action: value as Update['action'] })} /></label>
          {action === 'merge' && <>
            <label>唯一键（可多选）<Select aria-label="唯一键" multiple filter value={uniqueFields} disabled={locked || !target}
              placeholder="选择字段" optionList={columns.map(field => ({ label: field, value: field }))}
              onChange={value => onEdit({ uniqueFields: Array.isArray(value) ? value.map(String) : [] })} /></label>
            <label>重复时处理<Select aria-label="重复时处理" value={conflictRule} disabled={locked} optionList={IMPORT_CONFLICT_OPTIONS}
              onSelect={value => onEdit({ conflictRule: value as Update['conflictRule'] })} /></label>
          </>}
        </div>
        {problem && <span>{problem}</span>}
        {row.phase !== 'idle' && <ImportTaskError message={task.error} uncertain={unknown} />}
        {row.phase === 'failed' && phase === 'failed' && action === 'merge' && job?.error?.details?.code === 'IMPORT_TARGET_KEY_AMBIGUOUS' &&
          <ImportMergePreview job={job} currentRulePreview={undefined} uniqueFields={uniqueFields} conflictRule={conflictRule}
            targetTableKey={tableKey} disabled={locked} onSelectKeys={fields => onEdit({ uniqueFields: fields })} />}
        {task.active && <OperationFeedback status="running" elapsedMs={task.elapsedMs} receipt={envelope?.operation} />}
        {matches && !ready && !problem && <div className="import-warning">
          {needsBatch ? '已配置多张表，请按本批重新预演后再确认。' : '预演结果与当前计划不符，请重新预演。'}</div>}
        {ready && plan && <div className="batch-import-rule-summary" role="status">
          <strong>{label} · {plan.beforeRows} → {plan.afterRows} 行</strong>
          {rule?.mergePlan?.willAbort ? <span>{rule.mergePlan.review?.shopCheck?.blocked
            ? job.message || '店铺身份待核，已暂停合并。本次写入 0 行，请调整唯一键并重新预演。'
            : '发现重复，按所选规则将终止导入。请检查唯一键或冲突规则。'}</span> : (
            <span>新增 {plan.insertedRows} · {action === 'merge' && conflictRule === 'fillEmpty'
              ? `补齐 ${rule?.mergePlan?.updatedRows}` : `覆盖 ${plan.overwrittenRows}`} · 跳过 {plan.skippedRows}</span>
          )}
          {schema?.confirmationRequired && <span>字段变化 · 新增 {schema.addedFields.length} 个，移除 {schema.removedFields.length} 个。请查看影响报告。</span>}
        </div>}
        <div className="multi-update-actions">
          {unknown ? <Button disabled={!editable && task.intent === 'preview'} onClick={() => void run(task.intent === 'preview')}>
            {task.intent === 'preview' ? '按原请求重试预演' : '核对原任务'}
          </Button> : <>
            <Button disabled={locked || !!problem} loading={queued} onClick={onPreview}>{task.upload ? '重新预演' : '预演此文件'}</Button>
            {ready && <Button disabled={locked} onClick={onReview}>{reviewing ? '收起详情' : '核对更新'}</Button>}
          </>}
        </div>
        {ready && reviewing && <>
          <strong>{file.name} → {label} · {tableKey}</strong>
          {action === 'merge' && <>
            <span>唯一键 {uniqueFields.join(' ＋ ')} · {IMPORT_CONFLICT_OPTIONS.find(option => option.value === conflictRule)?.label}。确认后将保存为该表的默认导入策略。</span>
            <ImportMergePreview job={job} currentRulePreview={rule} uniqueFields={uniqueFields}
              conflictRule={conflictRule} targetTableKey={tableKey} disabled={locked}
              onSelectKeys={fields => onEdit({ uniqueFields: fields })} />
          </>}
          {action === 'append' && <div className="import-warning">追加不会判断重复，文件里的所有行都会写入目标表。</div>}
          {action === 'replace' && <div className="import-warning danger">将先创建恢复点，再清空整张目标表并写入此文件。</div>}
          {schema?.confirmationRequired && <ImportSchemaChangeReport change={schema} targetName={name} />}
          <Button theme="solid" type={action === 'replace' ? 'danger' : 'primary'}
            aria-describedby={schema?.confirmationRequired ? 'import-schema-change-impact' : undefined}
            disabled={locked || !!rule?.mergePlan?.willAbort} onClick={() => void run(false)}>确认{label}</Button>
        </>}
      </>}
    </article>
  );
}
