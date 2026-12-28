import { useEffect, useRef, useState } from 'react';
import Button from './Button';
import { ApiResponseError } from './apiClient';
import { batchFileRelativePath } from './batchImportModel';
import type { useBatchImportTask } from './useBatchImportTask';
import { createOperationKey, fetchOperationReceipt, requestOperationCancel } from './operationApi';
import type { WorkspaceRequestScope } from './workspaceClient';
import { submitFileGroups, runGroupPreview, type BatchReceipt, type GroupPlan, type Manifest } from './groupedImportApi';
import './styles-grouped-import.css';

export default function GroupedImportPanel({ task: { items, groupUpload, requestScope: scope, canPublish }, exit, serial, refresh, block, analysis }: {
  task: ReturnType<typeof useBatchImportTask>;
  exit: () => void;
  serial: () => void;
  refresh: (scope: WorkspaceRequestScope) => Promise<void>;
  block: (busy: boolean) => void;
  analysis: (tables: string[]) => React.ReactNode;
}) {
  const [batchKey] = useState(() => createOperationKey('group'));
  const [review, setReview] = useState<{ intent: Manifest; seal: GroupPlan }>();
  const [receipt, setReceipt] = useState<BatchReceipt>();
  const [message, setMessage] = useState('确认前不会写入数据源。');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [progress, setProgress] = useState(0);
  const opKey = useRef('');
  const uploads = useRef<AbortController | null>(null);
  const locked = busy || uncertain;
  useEffect(() => { block(locked); return () => block(false); }, [block, locked]);

  async function run(renew = false) {
    if (busy) return;
    if (!scope || !canPublish()) return setError('工作区已切换，请重新选择文件。');
    setBusy(true); setError(''); setProgress(0);
    const key = createOperationKey('grouped-import');
    let polling = false;
    const watch = window.setInterval(() => {
      if (polling || opKey.current !== key) return;
      polling = true;
      void fetchOperationReceipt(key, scope).then(r => {
        if (opKey.current === key && canPublish()) { setMessage(r.message); setProgress(r.progress ?? 0); }
      }).catch(() => undefined).finally(() => { polling = false; });
    }, 900);
    try {
      if (!review || renew) {
        setReview(undefined);
        const controller = new AbortController();
        uploads.current = controller;
        const intent: Manifest = review?.intent ?? { batchKey, files: [] };
        for (const [i, { file }] of items.entries()) {
          if (intent.files[i]) continue;
          setMessage('上传 ' + (i + 1) + ' / ' + items.length + ' · ' + file.name);
          setProgress(100 * i / items.length);
          const upload = await groupUpload(i, controller.signal);
          const path = batchFileRelativePath(file).split('/');
          intent.files.push({ uploadToken: upload.uploadToken, folder: path.length > 1 ? path[path.length - 2] : '' });
        }
        uploads.current = null;
        opKey.current = key;
        setMessage('正在核对文件和表头'); setProgress(0);
        const seal = await runGroupPreview(intent, key, scope);
        if (!canPublish()) return;
        setReview({ intent, seal });
        setMessage('将新建 ' + seal.plan.length + ' 张表，按列名对齐并保留重复行。');
      } else {
        opKey.current = key;
        setMessage(uncertain ? '正在核对回执' : '正在写入，全部成功后一起提交');
        const result = await submitFileGroups(review.intent, review.seal, key, scope, uncertain);
        if (!canPublish()) return;
        if (!result.committed || result.files.length !== items.length) throw new Error('请重新核对批次回执');
        opKey.current = '';
        setReceipt(result); setUncertain(false);
        setMessage('全部导入完成，共 ' + result.files.reduce((n, f) => n + f.result.importedRows, 0).toLocaleString() + ' 行');
        try { await refresh(scope); } catch { if (canPublish()) setError('已保存，请刷新查看数据源。'); }
      }
    } catch (e) {
      if (!canPublish()) return;
      const refused = e instanceof ApiResponseError && (e.committed === false || (!uncertain && e.operation?.status === 'canceled'));
      setUncertain(!!review && !renew && !refused);
      setMessage('操作未完成');
      setError(e instanceof Error ? e.message : '请核对任务状态');
    } finally {
      window.clearInterval(watch);
      opKey.current = ''; uploads.current = null; setBusy(false);
    }
  }
  function stop() {
    const key = opKey.current;
    if (uploads.current) uploads.current.abort();
    else if (key && scope) void requestOperationCancel(key, scope).catch(() => {
      if (opKey.current === key) setError('停止请求未确认，请等待结果。');
    });
  }
  return <section className="batch-import-flow gi-panel" aria-label="整批首次导入">
    <header className="batch-import-head">
      <div><span>新工作区 · 整批导入</span><strong>{items.length} 个文件 · {(items.reduce((s, i) => s + i.file.size, 0) / 1048576).toFixed(1)} MB</strong></div>
      <div className="batch-import-head-actions">
        {!receipt && !locked && <Button onClick={serial}>改用逐个导入</Button>}
        <Button disabled={locked} onClick={exit}>{receipt ? '完成' : '返回'}</Button>
      </div>
    </header>
    <div className="gi-status" role="status">
      <strong>{message}</strong>
      {receipt && busy && <span>正在刷新数据源</span>}
      {!receipt && (busy ? <progress max={100} value={progress}/> : <span>写入失败或提交前停止，整批回滚。</span>)}
      {error && <div role="alert">{error} {uncertain && '结果未确认，请用原批次核对。'}</div>}
    </div>
    {!receipt && <div className="batch-import-actions">
      {busy ? <Button type="danger" onClick={stop}>停止整批导入</Button> : <>
        {review && !uncertain && <Button onClick={() => void run(true)}>重新预演</Button>}
        <Button theme="solid" onClick={() => void run()}>{uncertain ? '核对原批次' : review ? '确认导入全部文件' : '上传并核对分组'}</Button>
      </>}
    </div>}
    {review ? <div className="gi-groups">{review.seal.plan.map(g =>
      <details key={g.name} open={review.seal.plan.length <= 4}>
        <summary>{g.name} · {g.headers.length} 列 · {g.indexes.length} 个文件
          {receipt && ' · ' + g.indexes.reduce((n, j) => n + receipt.files[j].result.importedRows, 0).toLocaleString() + ' 行'}</summary>
        <p>{g.headers.join('、')}</p>
        {g.repeated && <strong>有重复文件，导入时保留所有行。</strong>}
        {g.indexes.map(j => <div key={j}>{batchFileRelativePath(items[j].file)}
          {receipt && <b>{receipt.files[j].result.importedRows.toLocaleString()} 行</b>}</div>)}
      </details>)}</div> :
      <div className="gi-files">{items.map(i => <span key={i.id}>{batchFileRelativePath(i.file)}</span>)}</div>}
    {receipt && analysis([...new Set(receipt.files.map(f => f.result.tableKey))])}
  </section>;
}
