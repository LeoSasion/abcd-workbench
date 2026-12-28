import { useEffect, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import { readImportReceipt, type ImportReceipt } from './importUpdateApi';
import { checkImportJobReceipt } from './importJobStatus';
import { formatJobTime, jobActionLabel, jobStatusMeta } from './importJobModel';
import type { DashboardDataPayload } from './types';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope } from './workspaceClient';
import './styles-daily-workbench.css';

export type Lookup = { table: string; job?: string };

function OriginalJob({ payload, table, job }: Lookup & { payload: DashboardDataPayload }) {
  const [receipt, set] = useState<ImportReceipt>();
  const [failed, fail] = useState(false);
  const [attempt, refresh] = useState(0);
  useEffect(() => {
    const scope = getPayloadRequestScope(payload);
    const controller = new AbortController();
    const { signal } = controller;
    set(undefined); fail(false);
    if (!scope || !job || !table || !isCurrentWorkspaceRequestScope(scope)) { fail(true); return; }
    readImportReceipt(scope, job, signal)
      .then(result => {
        if (signal.aborted) return;
        checkImportJobReceipt(result, scope, job);
        if (result.tableKey !== table || !isCurrentWorkspaceRequestScope(scope)) { fail(true); return; }
        set(result);
      }).catch(() => { if (!signal.aborted) fail(true); });
    return () => controller.abort();
  }, [payload, table, job, attempt]);
  return <>
    <p>任务号　{job}</p>
    {failed ? <p role="alert">未能核对原任务。请确认工作区、原操作者和权限，勿用同名文件替代。</p>
      : !receipt ? <p role="status">正在按原号读取…</p> : <>
        <strong>{jobActionLabel(receipt.action)} · {jobStatusMeta(receipt.status).label}</strong>
        <p>{receipt.message} · {formatJobTime(receipt.updatedAt)}</p>
        <p>{receipt.status === 'succeeded' ? '该表已写入。请返回重新计算后再判断。'
          : '本次查看不会提交或重试。需要继续时，在多表更新或任务页按原任务号核对。'}</p>
      </>}
    {(failed || receipt) && <Button size="small" onClick={() => refresh(n => n + 1)}>按原号刷新</Button>}
  </>;
}

export default function ReviewLookup({ payload, lookup, close, inReview, returnLabel }: {
  payload: DashboardDataPayload; lookup: Lookup; close: () => void; inReview?: boolean; returnLabel?: string;
}) {
  const { table, job } = lookup;
  const name = payload.config.navigation.find(t => t.type === 'table' && t.tableKey === table)?.name;
  const columns = name ? payload.tableColumns[table] : undefined;
  return <AppDialogFrame title={job ? '核对原导入任务' : '核对原表字段'} ariaLabel={job ? '核对原导入任务' : '核对原表字段'}
    eyebrow={'只读 · ' + (payload.workspace?.name ?? '')} compact onClose={close}
    actions={<Button theme="solid" onClick={close}>{returnLabel ?? (inReview ? '返回原复盘' : '返回经营工作台')}</Button>}>
    <div className="review-lookup">
      <strong>{name || '表已不可用'} · {table}</strong>
      {job ? <OriginalJob payload={payload} {...lookup} /> : columns?.length ? <>
        <p>原表共 {columns.length} 列，按导入顺序列出。修改显示名称不会改变复盘依据。</p>
        <ol>{columns.map(column => <li key={column}>{column}</li>)}</ol>
        <p>先核实列含义。若确实对应，请在文件副本中更正表头，保留原件，返回复盘后导入并核对选表和两期日期。</p>
      </> : <p role="alert">当前来源不可用，请返回复盘重新选表。</p>}
    </div>
  </AppDialogFrame>;
}
