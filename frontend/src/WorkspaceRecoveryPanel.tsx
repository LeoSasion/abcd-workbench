import { useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { AppDialogFrame } from './AppDialogFrame';
import { formatLocalTimestamp } from './displayFormat';
import { useDelayedLoading } from './useDelayedLoading';
import './styles-workspace-recovery.css';
import { reloadInWorkspace } from './workspaceClient';
import { useWorkspaceSnapshotList } from './useWorkspaceSnapshotList';
import {
  createWorkspaceSnapshot,
  restoreWorkspaceSnapshot,
  verifyWorkspaceSnapshot,
  type WorkspaceSnapshotActor,
  type WorkspaceSnapshotInfo,
} from './workspaceSnapshotApi';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import type { ScopedRequestOptions, WorkspaceInfo, WorkspaceMemberRole } from './types';
import type { WorkspaceScopeGuard, WorkspaceNavigationRegistry } from './workspaceNavigationTypes';

export type WorkspaceRecoveryPanelProps = WorkspaceScopeGuard
  & Pick<WorkspaceNavigationRegistry, 'workspaces' | 'setWorkspaces' | 'requestDiscardDashboardChanges'> & {
  currentWorkspaceName: string;
  memberRole: WorkspaceMemberRole;
  onClose: () => void;
};

const REASON_LABELS: Record<string, string> = {
  manual: '手动创建',
  'before-import-replace': '覆盖导入前',
  'before-import-merge': '合并修改前',
  'before-connector-merge': '连接器合并修改前',
  'before-source-delete': '删除数据源前',
  'before-talent-source-cleanup': '清理达人来源表前',
  'before-config-apply': '应用配置前',
  'before-connector-replace': '连接器替换整表前',
  'before-workspace-delete': '彻底删除沙盒前',
};

function formatBytes(value: number) {
  if (!Number.isFinite(value) || value <= 0) return '大小未知';
  if (value < 1024 * 1024) return `${Math.max(1, Math.round(value / 1024))} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`;
  return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function createdByLabel(value: string | WorkspaceSnapshotActor) {
  if (typeof value === 'string') return value || '系统';
  return value.actor || value.source || '系统';
}

function hasWorkspaceName(workspaces: WorkspaceInfo[], name: string) {
  const key = name.toLocaleLowerCase();
  return workspaces.some((item) => item.name.trim().toLocaleLowerCase() === key);
}

function defaultRestoreName(snapshot: WorkspaceSnapshotInfo, workspaces: WorkspaceInfo[]) {
  const base = `${snapshot.sourceWorkspaceName || '工作区'} 恢复副本`;
  if (!hasWorkspaceName(workspaces, base)) return base;
  const date = new Date();
  const suffix = `${date.getMonth() + 1}${String(date.getDate()).padStart(2, '0')}-${String(date.getHours()).padStart(2, '0')}${String(date.getMinutes()).padStart(2, '0')}`;
  return `${base} ${suffix}`.slice(0, 80);
}

export function WorkspaceRecoveryPanel({
  requestScope,
  scopeIsCurrent,
  currentWorkspaceName,
  memberRole,
  workspaces,
  setWorkspaces,
  requestDiscardDashboardChanges,
  onClose,
}: WorkspaceRecoveryPanelProps) {
  const [label, setLabel] = useState('');
  const [busyAction, setBusyAction] = useState('');
  const [error, setError] = useState('');
  // PanelBody remounts this owner whenever the displayed pair changes.
  const owner = useRef({ requestScope, scopeIsCurrent }).current;
  const { snapshots, loading, loadSnapshots, includeCreatedSnapshot, includeVerifiedSnapshot } = useWorkspaceSnapshotList(owner.requestScope, owner.scopeIsCurrent, setError);
  const busy = Boolean(busyAction);
  const showProgress = useDelayedLoading(busyAction || loading);
  const [restoreTarget, setRestoreTarget] = useState<WorkspaceSnapshotInfo | null>(null);
  const [restoreName, setRestoreName] = useState('');
  const [inventory, setInventory] = useState('');
  const reportError = (message: string) => {
    setError(message);
    Toast.error(message);
  };
  const createRequest = useMetadataActionChannel(undefined, owner.scopeIsCurrent, reportError);
  const restoreRequest = useMetadataActionChannel(undefined, owner.scopeIsCurrent, reportError);
  const verifyRequest = useMetadataActionChannel(undefined, owner.scopeIsCurrent, (message) => {
    reportError(message);
    return loadSnapshots(false);
  });
  const canManage = memberRole !== 'viewer';
  const canRestore = memberRole === 'owner';
  const workspaceByKey = useMemo(() => new Map(workspaces.map((item) => [item.key, item])), [workspaces]);
  const name = restoreName.trim();
  const duplicateRestoreName = Boolean(name) && hasWorkspaceName(workspaces, name);

  function runSnapshotAction<T>(
    request: typeof createRequest,
    busyKey: string,
    errorMessage: string,
    execute: (options: ScopedRequestOptions) => Promise<T>,
    apply: (result: T) => void,
    operationKind?: string,
    mutationIntent?: string,
  ) {
    return request.run(owner.requestScope, (options) => {
      setError('');
      return execute(options);
    }, apply, errorMessage, (active) => setBusyAction(active ? busyKey : ''), false, operationKind, mutationIntent);
  }

  function createManualSnapshot() {
    if (!canManage || busyAction) return;
    const normalizedLabel = label.trim();
    return runSnapshotAction(createRequest, 'create', '创建恢复点失败',
      (options) => createWorkspaceSnapshot({ label: normalizedLabel || undefined, requestKey: options.operationKey }, options),
      (snapshot) => {
        includeCreatedSnapshot(snapshot);
        setLabel('');
        Toast.success('已创建并校验恢复点');
      },
      'workspace-snapshot-manual', `label:${normalizedLabel}`,
    );
  }

  function verifySnapshot(snapshot: WorkspaceSnapshotInfo) {
    if (!canManage || busyAction || !snapshot.snapshotKey || !snapshot.sourceWorkspaceKey) return;
    return runSnapshotAction(verifyRequest, `verify:${snapshot.snapshotKey}`, '校验恢复点失败',
      (options) => verifyWorkspaceSnapshot(snapshot.snapshotKey, { sourceWorkspaceKey: snapshot.sourceWorkspaceKey }, options),
      (verified) => {
        includeVerifiedSnapshot(verified);
        Toast.success('恢复点校验通过');
      },
    );
  }

  function beginRestore(snapshot: WorkspaceSnapshotInfo) {
    setInventory('');
    setRestoreTarget(snapshot);
    setRestoreName(defaultRestoreName(snapshot, workspaces));
  }

  function previewCounts(snapshot: WorkspaceSnapshotInfo) {
    if (!canRestore || busyAction || !snapshot.manifestSha256) return;
    return runSnapshotAction(verifyRequest, 'inventory', '核对恢复内容失败',
      options => verifyWorkspaceSnapshot(snapshot.snapshotKey, {
        sourceWorkspaceKey: snapshot.sourceWorkspaceKey, reviewCounts: true,
      }, options), verified => {
        if (verified.snapshotKey !== snapshot.snapshotKey || verified.sourceWorkspaceKey !== snapshot.sourceWorkspaceKey
          || verified.manifestSha256 !== snapshot.manifestSha256 || verified.status !== 'ready') {
          setRestoreTarget(null);
          throw Error('恢复点已变化，请重新选择。');
        }
        const n = verified.reviewCounts;
        setInventory(n ? '登记原表 ' + n.tables + ' 张 · 只读版本 ' + n.versions + ' 个 · 未结待办 ' + n.pending
          + ' 项 · 结案 ' + n.closed + ' 项 · 经验样本 ' + n.samples + ' 条' : '此恢复点不提供分类计数。');
      });
  }

  function requestRestore() {
    if (!restoreTarget || !canRestore || busyAction || !name || duplicateRestoreName || !owner.requestScope || !owner.scopeIsCurrent(owner.requestScope)) return;
    const target = restoreTarget;
    requestDiscardDashboardChanges('恢复到新沙盒', () => {
      void performRestore(target, name);
    });
  }

  function performRestore(snapshot: WorkspaceSnapshotInfo, name: string) {
    return runSnapshotAction(restoreRequest, `restore:${snapshot.snapshotKey}`, '恢复工作区失败',
      (options) => restoreWorkspaceSnapshot(snapshot.snapshotKey, {
        sourceWorkspaceKey: snapshot.sourceWorkspaceKey,
        name,
        expectedManifestSha256: snapshot.manifestSha256 || undefined,
        requestKey: options.operationKey,
      }, options),
      (response) => {
        setWorkspaces(response.workspaces);
        setRestoreTarget(null);
        Toast.success(`已恢复为新沙盒“${response.workspace.name}”`);
        // Finish the panel's history change before reload pins the restored sandbox.
        flushSync(onClose);
        reloadInWorkspace(response.workspace.key);
      },
      'workspace-snapshot-restore', `${snapshot.sourceWorkspaceKey}:${snapshot.snapshotKey}:${snapshot.manifestSha256}:${name}`,
    );
  }

  const restoring = busyAction === `restore:${restoreTarget?.snapshotKey}`;

  return (
    <section className="workspace-recovery-panel" aria-label="工作区恢复点">
      <div className="workspace-recovery-banner">
        <span className="workspace-recovery-mark" aria-hidden="true">↶</span>
        <div>
          <strong>恢复点独立保存在沙盒之外</strong>
          <span>恢复只会创建同一用户工作区下的新沙盒，不覆盖当前或原始沙盒。已删除来源的有效恢复点也会保留在列表中。</span>
        </div>
      </div>

      {canManage ? (
        <div className="workspace-recovery-create">
          <div>
            <strong>为当前沙盒创建恢复点</strong>
            <span>{currentWorkspaceName} · {requestScope?.workspaceKey}</span>
          </div>
          <input
            value={label}
            onChange={(event) => setLabel(event.currentTarget.value)}
            maxLength={80}
            placeholder="恢复点名称（可选）"
            aria-label="恢复点名称"
            disabled={busy}
            onKeyDown={(event) => { if (event.key === 'Enter') void createManualSnapshot(); }}
          />
          <button type="button" className="workspace-recovery-primary" aria-busy={busyAction === 'create'} disabled={busy} onClick={() => void createManualSnapshot()}>{showProgress && busyAction === 'create' ? '正在创建…' : '创建恢复点'}</button>
        </div>
      ) : (
        <div className="sheet-banner">查看者可以查看恢复点记录，但不能创建、校验或恢复沙盒。</div>
      )}

      <div className="workspace-recovery-heading">
        <div><strong>全部恢复点</strong><span>{snapshots.length} 条 · 包含历史来源</span></div>
        <button type="button" className="workspace-recovery-link" aria-busy={loading} disabled={busy || loading} onClick={() => void loadSnapshots(true)}>{showProgress && loading ? '校验中…' : '刷新'}</button>
      </div>

      {error && <div className="workspace-recovery-error" role="alert">{error}</div>}
      {loading ? (
        <div className="workspace-recovery-loading" role="status"><span>正在校验恢复点目录…</span></div>
      ) : snapshots.length ? (
        <div className="workspace-recovery-list">
          {snapshots.map((snapshot, index) => {
            const source = workspaceByKey.get(snapshot.sourceWorkspaceKey);
            const sourceDeleted = !source;
            const sourceCurrent = snapshot.sourceWorkspaceKey === requestScope?.workspaceKey;
            const statusLabel = snapshot.status === 'ready' ? '可恢复' : snapshot.status === 'missing' ? '文件缺失' : '校验失败';
            const verifying = busyAction === `verify:${snapshot.snapshotKey}`;
            return (
              <article key={snapshot.snapshotKey || `${snapshot.sourceWorkspaceKey}-${index}`} className={`workspace-recovery-card ${snapshot.status}`}>
                <div className="workspace-recovery-card-head">
                  <div>
                    <strong>{snapshot.label || '未命名恢复点'}</strong>
                    <span>{REASON_LABELS[snapshot.reason] || snapshot.reason} · {snapshot.origin === 'automatic' ? '系统自动' : '手动'}</span>
                  </div>
                  <span className={`workspace-recovery-status ${snapshot.status}`}>{statusLabel}</span>
                </div>
                <div className="workspace-recovery-source">
                  <span className={`workspace-recovery-source-kind ${sourceDeleted ? 'deleted' : sourceCurrent ? 'current' : ''}`}>
                    {sourceDeleted ? '历史来源 · 已删除' : sourceCurrent ? '当前来源' : '其他沙盒'}
                  </span>
                  <strong>{source?.name || snapshot.sourceWorkspaceName || snapshot.sourceWorkspaceKey || '来源未知'}</strong>
                  <span>{snapshot.sourceWorkspaceKey || '键未知'}</span>
                </div>
                <dl className="workspace-recovery-meta">
                  <div><dt>创建时间</dt><dd>{formatLocalTimestamp(snapshot.createdAt) || '时间未知'}</dd></div>
                  <div><dt>创建者</dt><dd>{createdByLabel(snapshot.createdBy)}</dd></div>
                  <div><dt>快照大小</dt><dd>{formatBytes(snapshot.sizeBytes)}</dd></div>
                </dl>
                {snapshot.error && <div className="workspace-recovery-card-error" role="alert">{snapshot.error}</div>}
                <div className="workspace-recovery-actions">
                  {canManage && (
                    <button type="button" aria-busy={verifying} disabled={busy || !snapshot.snapshotKey || !snapshot.sourceWorkspaceKey} onClick={() => void verifySnapshot(snapshot)}>{showProgress && verifying ? '校验中…' : '重新校验'}</button>
                  )}
                  {canRestore && (
                    <button type="button" className="workspace-recovery-primary" disabled={busy || snapshot.status !== 'ready'} onClick={() => beginRestore(snapshot)}>恢复为新沙盒</button>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <div className="workspace-recovery-empty">
          <span className="workspace-recovery-mark" aria-hidden="true">↶</span>
          <strong>还没有恢复点</strong>
          <span>{canManage ? '先为当前沙盒创建一个手动恢复点。' : '当前用户工作区还没有可查看的恢复点。'}</span>
        </div>
      )}

      {restoreTarget && (
        <AppDialogFrame
          compact
          ariaLabel="恢复工作区快照"
          eyebrow="恢复点"
          title="恢复为新沙盒"
          busy={restoring || busyAction === 'inventory'}
          onClose={() => setRestoreTarget(null)}
          onSubmit={requestRestore}
          actions={(
            <>
              <button type="button" className="workspace-recovery-button" disabled={busy} onClick={() => setRestoreTarget(null)}>取消</button>
              <button
                type="submit"
                className="workspace-recovery-primary"
                aria-busy={restoring}
                disabled={!name || duplicateRestoreName || busy}
              >
                {showProgress && restoring ? '正在恢复…' : '创建恢复副本'}
              </button>
            </>
          )}
        >
          <div className="workspace-restore-dialog-copy">
            <p>系统会先再次校验“{restoreTarget.label || '未命名恢复点'}”，然后在当前用户工作区中新建一个同级沙盒。</p>
            <p>原表、视图和仪表盘以恢复点保存的内容为准。此操作只恢复一个沙盒，不恢复用户账号和权限。</p>
            <p>DuckDB 恢复点内的复盘方案、待办、结案和经验可在「日常复盘 → 查看旧版方案」只读核对。早期未保存的方案定义无法补回。新沙盒需重新选表保存，旧确认不能继续使用。</p>
            {inventory ? <p role="status">{inventory}</p> : <button type="button" className="workspace-recovery-button"
              disabled={busy || !restoreTarget.manifestSha256} onClick={() => void previewCounts(restoreTarget)}>
              {busyAction === 'inventory' ? '正在核对…' : '核对恢复点内的原表和复盘数量'}</button>}
            <div className="workspace-restore-boundary"><strong>不会覆盖</strong><span>当前沙盒、原始来源和其他工作区都不会被修改。</span></div>
            <label>
              <span>新沙盒名称</span>
              <input value={restoreName} onChange={(event) => setRestoreName(event.currentTarget.value)} maxLength={80} autoFocus aria-label="恢复后的新沙盒名称" />
            </label>
            {duplicateRestoreName && <div className="workspace-form-error">已存在同名沙盒，请换一个名称。</div>}
          </div>
        </AppDialogFrame>
      )}
    </section>
  );
}
