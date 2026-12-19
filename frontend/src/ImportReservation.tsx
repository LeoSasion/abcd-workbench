import { useEffect, useState } from 'react';
import Button from './Button';
import { cancelFirstImportBatch, readReservation } from './importApi';
import { useLatestRequest } from './useLatestRequest';

export default function ImportReservation() {
  const [batch, show] = useState<Awaited<ReturnType<typeof readReservation>>['batch']>(null);
  const [confirm, ask] = useState(false);
  const [failed, fail] = useState(false);
  const { begin, isCurrent } = useLatestRequest(true);
  async function check(release = false) {
    const lease = begin();
    const { signal } = lease.controller;
    show(null);
    ask(false);
    fail(false);
    if (release && confirm && batch?.revision && batch.activeJobs === 0) {
      try {
        const { batch: result } = await cancelFirstImportBatch(batch.batchKey, { signal }, batch.revision);
        if (result.batchKey === batch.batchKey && ['completed', 'canceled'].includes(result.status)) return;
      } catch { /* Only refresh after an uncertain release. */ }
      if (!isCurrent(lease)) return;
    }
    try {
      const result = await readReservation({ signal });
      if (isCurrent(lease)) {
        show(result.batch);
        fail(release && !!result.batch);
      }
    } catch {
      if (isCurrent(lease)) fail(true);
    }
  }
  useEffect(() => { void check(); }, []);
  if (!batch && !failed) return null;
  return <div className="batch-import-copy-status" role="status">
    {batch ? <>
      {failed && <span>释放未确认，请重新核对。</span>}
      <strong>上次导入 · {batch.createdAt} · 已写入 {batch.succeededFiles} 个文件</strong>
      <span>请先核对其他标签页。释放预留会保留已写入的数据，原批次将无法继续。</span>
      {batch.activeJobs === 0 && batch.revision
        ? confirm ? <div className="batch-import-head-actions">
          <Button onClick={() => ask(false)}>取消</Button>
          <Button type="danger" onClick={() => void check(true)}>确认释放此批次</Button>
        </div>
          : <Button onClick={() => ask(true)}>释放上次导入预留</Button>
        : <span>{batch.activeJobs} 个任务正在运行</span>}
    </> : '未能核实预留状态'}
    <Button onClick={() => void check()}>刷新状态</Button>
  </div>;
}
