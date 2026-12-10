import { useState } from 'react';
import Button from './Button';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconDeleteStroked, IconLockStroked } from '@douyinfe/semi-icons';
import { AppDialogFrame } from './AppDialogFrame';
import { cleanupTalentSource } from './talentImportApi';
import type { TalentCleanupResponse, TalentSourceCleanupCandidate } from './talentApiTypes';
import { isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import { stableMutationErrorMessage, stableMutationFailureOutcome, useLatestRequest, type StableMutationOutcome } from './useLatestRequest';

function blockerText(value: TalentSourceCleanupCandidate['blockers'][number]) {
  if (typeof value === 'string') return value;
  return value.detail || value.label || value.type || '存在下游依赖';
}

export function TalentSourceCleanupDialog({ candidates, requestScope, onClose, onCleaned }: {
  candidates: TalentSourceCleanupCandidate[];
  requestScope: WorkspaceRequestScope | undefined;
  onClose: () => void;
  onCleaned: (response: TalentCleanupResponse) => void;
}) {
  const [busyKey, setBusyKey] = useState('');
  const cleanupRequest = useLatestRequest();
  const close = () => { cleanupRequest.cancel(); setBusyKey(''); onClose(); };
  async function remove(candidate: TalentSourceCleanupCandidate) {
    if (!candidate.allowed || !candidate.disposable || !requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
    const lease = cleanupRequest.beginMutation(
      'talent-source-cleanup',
      `module:${candidate.moduleKey}:plan:${candidate.planDigest}`, requestScope,
    );
    let outcome: StableMutationOutcome = 'unknown';
    setBusyKey(candidate.moduleKey);
    try {
      const response = await cleanupTalentSource(candidate, { signal: lease.controller.signal, operationKey: lease.operationKey, requestScope });
      if (!cleanupRequest.isCurrent(lease)) return;
      outcome = 'succeeded';
      if (!isCurrentWorkspaceRequestScope(requestScope)) return;
      onCleaned(response);
      const recoveryReceipt = response.recoverySnapshot?.status === 'ready'
        ? `；已创建恢复点“${response.recoverySnapshot.label}”`
        : '';
      Toast.success(`已删除同步来源表“${candidate.name}”${recoveryReceipt}`);
    } catch (error) {
      if (cleanupRequest.isCurrent(lease)) {
        outcome = stableMutationFailureOutcome(error);
        if (!isCurrentWorkspaceRequestScope(requestScope)) return;
        Toast.error(outcome === 'unknown'
          ? stableMutationErrorMessage(error, '删除同步来源表')
          : error instanceof Error ? error.message : '删除同步来源表失败');
      }
    } finally {
      if (cleanupRequest.isCurrent(lease)) setBusyKey('');
      cleanupRequest.finishMutation(lease, outcome);
    }
  }
  if (!candidates.length) return null;
  return (
    <AppDialogFrame ariaLabel="同步来源表安全清理" eyebrow="同步后清理" title="同步已完成，建议删除来源表" busy={Boolean(busyKey)} onClose={close} actions={<Button disabled={Boolean(busyKey)} onClick={close}>稍后处理</Button>}>
      <div className="app-modal-note">达人数据已经写入系统引用表。这里只删除本次同步使用的临时来源表；删除前服务端会再次核对依赖和清理计划。</div>
      <div className="talent-cleanup-list">
        {candidates.map((candidate) => {
          const allowed = candidate.allowed && candidate.disposable;
          return <article key={`${candidate.moduleKey}-${candidate.planDigest}`} className={allowed ? 'allowed' : 'blocked'}>
            <div><strong>{candidate.name}</strong><span>{candidate.tableKey}</span></div>
            <em>{allowed ? '可安全删除；本次达人同步关系会一并移除。' : '暂不可删除；请先处理下游依赖。'}</em>
            {candidate.blockers.length > 0 && <ul>{candidate.blockers.map((item, index) => <li key={`${blockerText(item)}-${index}`}>{blockerText(item)}</li>)}</ul>}
            <Button type={allowed ? 'danger' : 'tertiary'} theme={allowed ? 'solid' : 'borderless'} icon={allowed ? <IconDeleteStroked /> : <IconLockStroked />} loading={busyKey === candidate.moduleKey} disabled={Boolean(busyKey) || !allowed} onClick={() => void remove(candidate)}>{allowed ? '确认删除来源表' : '存在依赖，禁止删除'}</Button>
          </article>;
        })}
      </div>
    </AppDialogFrame>
  );
}
