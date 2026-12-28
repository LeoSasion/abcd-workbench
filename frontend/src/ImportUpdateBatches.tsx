import { useEffect, useState } from 'react';
import Button from './Button';
import ImportUpdateCoverage from './ImportUpdateCoverage';
import ReviewLookup, { type Lookup } from './ReviewLookup';
import { fetchImportJob } from './importApi';
import { closeImportUpdate, readImportUpdates, type ImportUpdateBatch, type ImportUpdateItem } from './importUpdateApi';
import { jobStatusMeta, normalizeImportConflictRule, type ImportRetryPreset } from './importJobModel';
import type { ResumeUpdate } from './MultiUpdatePanel';
import { createOperationKey } from './operationApi';
import type { DashboardDataPayload, NavigationModule } from './types';
import { stableMutationFailureOutcome, useLatestRequest } from './useLatestRequest';
import { isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import './styles-multi-update.css';

type Closure = { batch: ImportUpdateBatch; requestKey: string };

function label(status: ImportUpdateItem['status']) {
  if (status === 'unplanned') return '未预演';
  if (status === 'unknown') return '原回执缺失，写入结果待核实';
  if (status === 'succeeded') return '已写入';
  if (status === 'preview-ready') return '待确认写入';
  return jobStatusMeta(status).label;
}

export default function ImportUpdateBatches({ payload, scope, tables, onResume, onReplace, onRefresh, isOwner }: {
  isOwner: boolean;
  payload: DashboardDataPayload;
  scope: WorkspaceRequestScope;
  tables: NavigationModule[];
  onResume: (preset: ImportRetryPreset) => void;
  onReplace: (file: File, resume: ResumeUpdate) => void;
  onRefresh: (scope: WorkspaceRequestScope) => Promise<void>;
}) {
  const [batches, show] = useState<ImportUpdateBatch[]>([]);
  const [confirmation, ask] = useState<Closure>();
  const [unknown, reconcile] = useState<Closure>();
  const [lookup, inspect] = useState<Lookup>();
  const [busy, wait] = useState(false);
  const [notice, report] = useState('');
  const [key, enter] = useState('');
  const { begin, isCurrent } = useLatestRequest(true);
  const name = (table: string) => tables.find(t => t.tableKey === table)?.name || table;
  const describe = (table: string) => {
    const title = name(table);
    return title === table ? table : title + ' · ' + table;
  };
  const active = () => isCurrentWorkspaceRequestScope(scope);

  async function check(original = '') {
    if (!active()) return;
    const lease = begin();
    wait(true); ask(undefined); report('');
    try {
      const result = await readImportUpdates(scope, original, lease.controller.signal);
      if (!isCurrent(lease) || !active()) return;
      show(result);
      if (unknown) {
        const row = result[0];
        if (row.closed && row.requestKey === unknown.requestKey && row.digest === unknown.batch.digest) {
          report('已核实结束回执。');
          void onRefresh(scope).catch(() => undefined);
        } else if (!row.closed && row.canClose && row.digest === unknown.batch.digest) {
          ask(unknown);
          report('本批未结束，可核对后按原请求再确认。');
        } else {
          report('批次有变化，结束未确认。请核对最新回执。');
        }
        reconcile(undefined);
      }
    } catch {
      if (isCurrent(lease)) {
        show([]);
        report('未能读取原批次，请核对工作区、权限和批次号。');
      }
    } finally {
      if (isCurrent(lease)) wait(false);
    }
  }
  useEffect(() => { void check(); }, []);

  async function finish({ batch, requestKey }: Closure) {
    if (busy || !active()) return;
    const lease = begin();
    wait(true); ask(undefined);
    try {
      const closed = await closeImportUpdate(scope, batch, requestKey, lease.controller.signal);
      if (!isCurrent(lease) || !active()) return;
      show(rows => rows.map(b => b.batchKey === closed.batchKey ? closed : b));
      report('本批已结束，保留现有数据。请重算复盘。');
      try { await onRefresh(scope); } catch {
        if (isCurrent(lease)) report('本批已结束，请稍后刷新，勿重复结束。');
      }
    } catch (error) {
      if (!isCurrent(lease)) return;
      if (stableMutationFailureOutcome(error) === 'unknown') {
        reconcile({ batch, requestKey });
        report('结束未确认。先查原批次，勿重复提交。');
      } else {
        report('结束未生效，请刷新核对目标表。');
      }
    } finally {
      if (isCurrent(lease)) wait(false);
    }
  }

  async function resume(batch: ImportUpdateBatch, item: ImportUpdateItem) {
    if (busy || !active()) return;
    const lease = begin();
    wait(true);
    try {
      const result = await fetchImportJob(item.jobKey, { signal: lease.controller.signal, requestScope: scope });
      if (!isCurrent(lease) || !active()) return;
      const { job } = result;
      if (job.status !== 'preview-ready' || !job.planDigest || job.execution !== 'preview' || job.action === 'create'
        || job.updateBatch?.batchKey !== batch.batchKey || job.tableKey !== item.tableKey) {
        report('原预演已变化，请刷新批次。');
        return;
      }
      onResume({ source: 'job', jobKey: job.jobKey, requestScope: scope, resumeSealedPreview: true,
        planDigest: job.planDigest, filename: result.preview?.filename || job.preview?.filename || '',
        tableKey: job.tableKey, tableName: name(job.tableKey), mode: job.action, uniqueFields: job.uniqueFields ?? [],
        conflictRule: normalizeImportConflictRule(job.conflictRule ?? '') });
    } catch {
      if (isCurrent(lease)) report('恢复失败，请核对原任务号和权限。');
    } finally {
      if (isCurrent(lease)) wait(false);
    }
  }

  if (!active()) return null;
  const disabled = busy || !!unknown;
  return <section className="update-batches" aria-label="核对多表更新">
    {isOwner && <ImportUpdateCoverage scope={scope} name={name} onRefresh={onRefresh} />}
    {notice && <p role="status">{notice}</p>}
    {unknown ? <Button disabled={busy} onClick={() => void check(unknown.batch.batchKey)}>按原批次号核实结束结果</Button>
      : <details>
        <summary>核对多表更新记录</summary>
        <div className="multi-update-actions">
          <Button size="small" disabled={busy} onClick={() => void check()}>刷新未完成批次</Button>
          <input placeholder="原批次号" aria-label="原批次号" value={key} onChange={e => enter(e.target.value)} />
          <Button size="small" disabled={busy || !key.trim()} onClick={() => void check(key.trim())}>查原批次</Button>
        </div>
      </details>}
    {batches.map(batch => {
      const closed = batch.closed || batch.covered || batch.completed === batch.items.length;
      const missing = batch.items.some(i => i.status === 'unknown');
      const stale = batch.staleTables;
      const items = (written: boolean) => batch.items.filter(i => (i.status === 'succeeded') === written)
        .map(i => describe(i.tableKey)).join('、') || '无';
      return <details className="batch-import-rule-summary" key={batch.batchKey} open={batch.started && !closed}>
        <summary><strong>{batch.covered ? '另批核对已覆盖' : batch.closed ? '已结束' : closed ? '全部完成' : batch.started ? '更新未齐' : '仅预演'}
          {' · 已写入 '}{batch.completed}/{batch.items.length} 张表</strong></summary>
        <div><span>批次号 {batch.batchKey}{batch.requestKey && ' · 结束请求号 ' + batch.requestKey}</span></div>
        {!closed && <div>{batch.started ? '依赖未完成表的复盘判断已暂停。' : '尚未确认写入，复盘不受影响。'}</div>}
        {!!stale?.length && <div role="alert" className="batch-import-copy-status">
          <strong>暂不能继续写入</strong>
          <div>{stale.map(describe).join('、')} 已变化或缺少版本依据。核对后可结束本批，再按现状重新预演，勿重复追加。</div>
        </div>}
        {batch.items.map(item => {
          const { tableKey, jobKey, status } = item;
          const available = !closed && !missing && !stale?.length && tables.some(t => t.tableKey === tableKey);
          return <div key={tableKey} className="multi-update-actions">
            <span>{describe(tableKey)} · {label(status)}{jobKey && ' · ' + jobKey}</span>
            {jobKey && <Button size="small" onClick={() => inspect({ table: tableKey, job: jobKey })}>核对原任务</Button>}
            {available && status === 'preview-ready' &&
              <Button size="small" disabled={disabled} onClick={() => void resume(batch, item)}>继续核对预演</Button>}
            {available && ['unplanned', 'preview-stale', 'canceled', 'failed', 'preview-ready'].includes(status)
              && <label className="update-reselect">换文件预演
                <input type="file" aria-label={'为' + name(tableKey) + '重新选文件预演'} disabled={disabled}
                  accept=".csv,.xls,.xlsx,.xlsm,.xlsb" onChange={event => {
                    const file = event.currentTarget.files?.[0];
                    event.currentTarget.value = '';
                    if (!file || disabled || !active()) return;
                    onReplace(file, { tableKey, intent: { batchKey: batch.batchKey,
                      tableKeys: batch.items.map(i => i.tableKey).sort(), ...(jobKey && { replacesJobKey: jobKey }) } });
                  }} />
              </label>}
          </div>;
        })}
        {!closed && (batch.canClose && !missing ? confirmation?.batch.digest === batch.digest
          ? <div className="batch-import-copy-status">
            <strong>{batch.started ? '确认结束本批并按当前数据恢复判断？' : '确认放弃本批未写入的预演？'}</strong>
            <span>保留已写入的表（{items(true)}）的当前数据。其余表（{items(false)}）不变，旧预演失效。其他批次仍需单独核对。</span>
            <div className="multi-update-actions">
              <Button onClick={() => ask(undefined)}>继续保留本批</Button>
              <Button type="danger" disabled={disabled} onClick={() => void finish(confirmation)}>确认结束此批次</Button>
            </div>
          </div>
          : <Button disabled={disabled} size="small" onClick={() =>
            ask({ batch, requestKey: createOperationKey('close-update') })}>结束本批并保留已写入数据</Button>
          : <span>处理中或结果未知，请核对原任务后刷新。</span>)}
      </details>;
    })}
    {lookup && <ReviewLookup payload={payload} lookup={lookup} close={() => inspect(undefined)} returnLabel="返回多表更新" />}
  </section>;
}
