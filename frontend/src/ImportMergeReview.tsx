import { useState } from 'react';
import Button from './Button';
import { fetchMergeReview, type ImportMergeSample, type PersistentImportJob } from './importApi';
import type { ImportShopCheck } from './types';
import { useLatestRequest } from './useLatestRequest';
import { isCurrentWorkspaceRequestScope } from './workspaceClient';

export function ImportShopAdvice({ check, disabled, onSelectKeys }: {
  check: ImportShopCheck;
  disabled?: boolean;
  onSelectKeys?: (fields: string[]) => void;
}) {
  const { suggestedFields: fields, blocked, shopField, identityFields: ids = [], platformOnly } = check;
  const missing = check.missingFileRows > 0 || check.missingTargetRows > 0;
  const labelOnly = !!ids.length && !check.conflictFields?.some(field => ids.includes(field));
  const uncertain = platformOnly || check.conflictingIds || labelOnly || missing;
  const pending = platformOnly ? '平台编号待核' : '店铺身份待核';
  const groupRisk = uncertain ? '的' + pending : '跨店重复';
  return <div className="import-warning danger import-shop-check">
    {blocked ? <strong role="alert">{uncertain ? pending : '跨店同号'}，已暂停合并。本次写入 0 行。{check.collisionGroups} 组键冲突，涉及文件 {check.affectedFileRows} 行、目标表 {check.affectedTargetRows} 行。</strong>
      : <strong>{uncertain ? pending : '跨店重复'}，请核对唯一键</strong>}
    {!!ids.length && <span>编号字段 {ids.join('、')}。{check.labelFields?.length
      ? `另有 ${check.labelFields.join('、')}，同名也可能是不同店铺。` : ''}</span>}
    {!!check.conflictFields?.length && <span>请核对 {check.conflictFields.join('、')}。
      {check.conflictingIds ? '同一行的同类编号不一致。' : labelOnly && '同店改名请确认编号，用编号和单号重新预演。'}</span>}
    {!!check.collisionRows && <span>去重后 {check.collisionRows} 行匹配到{uncertain ? '身份待核的记录' : '其他店铺'}。</span>}
    {check.fileCollisionGroups > 0 && <span>文件有 {check.fileCollisionGroups} 组键{groupRisk}。</span>}
    {check.targetCollisionGroups > 0 && <span>目标表有 {check.targetCollisionGroups} 组键{groupRisk}。</span>}
    {check.remainingTargetDuplicates > 0 && <span>按{ids.join('、') || shopField}区分后，目标表仍有 {check.remainingTargetDuplicates} 行重复，请补充键。</span>}
    {missing && <span>
      组合键缺值，文件 {check.missingFileRows} 行，目标表 {check.missingTargetRows} 行，请核对。
    </span>}
    {check.remainingDuplicateRows > 0 && <span>加入{shopField}后，文件仍有 {check.remainingDuplicateRows} 行{platformOnly ? '同平台' : '同店'}重复。</span>}
    {!!fields?.length && <div className="import-rule-preview-actions">
      <span>建议用 {fields.join(' ＋ ')}。选择后需重新预演。</span>
      {onSelectKeys && <Button size="small" disabled={disabled} onClick={() => onSelectKeys([...fields])}>采用组合键</Button>}
    </div>}
  </div>;
}

const labels = {
  insert: '新增', overwrite: '覆盖', fillEmpty: '补空', keepExisting: '保留原记录', unchanged: '无字段变化', abort: '整批不写入',
};

export function MergeSampleRows({ rows }: { rows: ImportMergeSample[] }) {
  return <div className="import-merge-samples">
    <span>按文件行号，左为原值，右为文件值。已隐藏识别出的敏感值和长文本。</span>
    {rows.map(row => <div key={row.rowNumber}>
      <strong>第 {row.rowNumber} 条 · {labels[row.action]}</strong>
      <span>{row.keys.map(k => k.field + ' ' + (k.value ?? '（空）')).join(' · ')}</span>
      {row.changes.map(change => <div key={change.field} className="import-merge-change">
        <span>{change.field}</span>
        <span>{row.action === 'insert' ? '无记录' : change.before ?? '（空）'}</span>
        <span>{row.action === 'abort' ? '｜' : '→'}</span>
        <b>{change.after ?? '（空）'}</b>
      </div>)}
      {row.moreChanges > 0 && <span>另有 {row.moreChanges} 个字段变化</span>}
    </div>)}
  </div>;
}

export default function ImportMergeReview({ job, count }: { job: PersistentImportJob; count: number }) {
  const [rows, setRows] = useState<ImportMergeSample[] | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const { begin, isCurrent, finish } = useLatestRequest(true);
  async function load() {
    if (!isCurrentWorkspaceRequestScope(job)) return;
    const lease = begin();
    setBusy(true);
    setError('');
    try {
      const sample = await fetchMergeReview(job.jobKey, job.planDigest, { signal: lease.controller.signal, requestScope: job });
      if (isCurrent(lease) && isCurrentWorkspaceRequestScope(job)) setRows(sample);
    } catch (reason) {
      if (isCurrent(lease) && isCurrentWorkspaceRequestScope(job)) {
        setError(reason instanceof Error ? reason.message : '请重新预演后查看差异。');
      }
    } finally {
      if (isCurrent(lease)) setBusy(false);
      finish(lease);
    }
  }
  return <div className="import-section">
    <div className="import-rule-preview-actions">
      <strong>记录差异 · 抽查 {count} 条</strong>
      <Button size="small" loading={busy} onClick={() => rows ? setRows(null) : void load()}>
        {rows ? '收起差异' : '查看记录差异'}
      </Button>
    </div>
    {error && <span className="import-warning danger" role="alert">{error}</span>}
    {rows && <MergeSampleRows rows={rows} />}
  </div>;
}
