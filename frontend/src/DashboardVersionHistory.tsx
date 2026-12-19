import { useLayoutEffect, useRef, useState } from 'react';
import Button from './Button';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import Modal from '@douyinfe/semi-ui/lib/es/modal';
import SideSheet from '@douyinfe/semi-ui/lib/es/sideSheet';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconHistory, IconRefresh } from '@douyinfe/semi-icons';
import { fetchDashboardVersions, previewDashboardRestore, restoreDashboardVersion } from './dashboardApi';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import type { DashboardDataPayload, DashboardVersionInfo, DashboardRestorePreview } from './types';

const SOURCE_BADGES = new Map<string, { children: string; color: 'green' | 'blue' | 'grey' }>([
  ['human', { children: '人工', color: 'green' }],
  ['cli', { children: 'CLI', color: 'green' }],
  ['ai', { children: 'AI', color: 'blue' }],
  ['system', { children: '系统', color: 'grey' }],
]);
const CURRENT_VERSION_BADGE = { color: 'cyan' } as const;

export function RestoreImpact({ plan }: { plan: DashboardRestorePreview }) {
  const groups: [string, number, string[]][] = [
    ['移除', plan.removedCount, plan.removed], ['新增', plan.addedCount, plan.added], ['修改', plan.changedCount, plan.changed],
  ];
  return <div className="dashboard-restore-impact">
    <strong>从已保存的「{plan.currentName || plan.dashboardKey}」恢复到 v{plan.version}</strong>
    {plan.currentName !== plan.targetName && <span>恢复后名称　{plan.targetName || plan.dashboardKey}</span>}
    <span>组件 {plan.currentCount} → {plan.targetCount}　筛选 {plan.currentFilterCount} → {plan.targetFilterCount}</span>
    {groups.map(([label, count, names]) => count > 0 && <p key={label}>
      <b className={label === '移除' ? 'restore-removed' : undefined}>{label} {count} 个组件</b>　{names.join('、')}{count > names.length && ' 等'}
    </p>)}
    <span>{plan.filtersChanged ? '筛选条件会改变' : '筛选条件不变'} · {plan.layoutChanged ? '布局会改变' : '布局不变'}</span>
    {plan.sourceChanged && <span>看板的领域来源会改变。</span>}
    {plan.settingsChanged && <span>其他看板设置也会改变。</span>}
    {!plan.hasRecoveryMetadata && <span>旧版本没有完整的来源记录，部分来源可能无法恢复。</span>}
  </div>;
}

export default function DashboardVersionHistory({ dashboardKey, requestScope, dashboardDirty, onRestored }: {
  dashboardKey: string;
  requestScope?: WorkspaceRequestScope;
  dashboardDirty: boolean;
  onRestored: (payload: DashboardDataPayload) => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [restoringId, setRestoringId] = useState(0);
  const [versions, setVersions] = useState<DashboardVersionInfo[]>([]);
  const [canRestore, setCanRestore] = useState(false);
  const [confirmVersion, setConfirmVersion] = useState<DashboardVersionInfo | null>(null);
  const [plan, setPlan] = useState<DashboardRestorePreview>();
  const [error, setError] = useState('');
  const previewing = useRef(false);
  const channel = useMetadataActionChannel(setBusy, isCurrentWorkspaceRequestScope, (message) => {
    if (previewing.current) {
      setPlan(undefined);
      setError(message);
    } else {
      setVersions([]);
      Toast.error(message);
    }
  });
  useLayoutEffect(() => channel.cancel, [channel.cancel]);
  const loadVersions = () => {
    previewing.current = false;
    setCanRestore(false);
    return channel.run(
      requestScope, (options) => fetchDashboardVersions(dashboardKey, options),
      (result) => {
        if (result.dashboardKey !== dashboardKey) throw new Error('看板已切换，请重新打开版本历史');
        setVersions(result.versions);
        setCanRestore(result.canRestore === true);
      }, '读取看板版本失败', setBusy,
    );
  };
  const openHistory = () => {
    if (!open && !restoringId) void loadVersions();
    setOpen(true);
  };
  const preview = async (version: DashboardVersionInfo) => {
    if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) {
      Toast.warning('工作区已切换，请重开版本历史');
      return;
    }
    previewing.current = true;
    setConfirmVersion(version);
    setError('');
    setPlan(undefined);
    return channel.run(
      requestScope, (options) => previewDashboardRestore(dashboardKey, version.id, options),
      (result) => {
        if (result.dashboardKey !== dashboardKey || result.versionId !== version.id || result.version !== version.version
          || !/^[a-f0-9]{64}$/.test(result.currentSignature)) throw new Error('版本信息有变，请重新选择');
        setPlan(result);
      }, '无法读取恢复影响',
    );
  };
  const closePreview = () => {
    if (restoringId) return;
    channel.cancel();
    setConfirmVersion(null);
    setPlan(undefined);
  };
  const restore = async () => {
    if (!plan || plan.versionId !== confirmVersion?.id || restoringId || !canRestore) return;
    if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) {
      Toast.warning('工作区已切换，请重开版本历史');
      return;
    }
    const restored = await channel.run(
      requestScope, (options) => restoreDashboardVersion(dashboardKey, plan.versionId, plan.currentSignature, options),
      (response) => {
        const result = response.dashboardVersionRestore;
        if (result.dashboardKey !== dashboardKey || result.restoredVersion !== plan.version) throw new Error('恢复结果待核对，请刷新看板');
        setConfirmVersion(null);
        setPlan(undefined);
        onRestored(response);
        Toast.success(`已恢复到 v${result.restoredVersion}，当前为 v${result.newVersion}`);
      }, '恢复看板版本失败', (busy) => setRestoringId(busy ? plan.versionId : 0),
    );
    if (restored) void loadVersions();
  };
  return <>
    <button type="button" className="toolbar-action-button" aria-label="看板版本历史" title="版本历史" onClick={openHistory}><IconHistory /><span>版本</span></button>
    <SideSheet title="看板版本历史" visible={open} width="min(560px, calc(var(--bi-viewport-width) - 16px))" footer={null} closeOnEsc={!confirmVersion}
      onCancel={() => { if (!confirmVersion) { channel.cancel(); setOpen(false); setVersions([]); } }}>
      <div className="dashboard-version-panel">
        <div className="dashboard-version-head"><span>{canRestore ? '恢复前可查看组件、筛选和布局的变化。' : !busy && '仅工作区所有者可恢复版本。'}</span>
          <Button size="small" theme="borderless" icon={<IconRefresh />} loading={busy} disabled={!!confirmVersion} onClick={() => void loadVersions()}>刷新</Button></div>
        {busy && !versions.length ? <div className="status-loading"><span>正在读取版本...</span></div> : versions.length ? <div className="dashboard-version-list">
          {versions.map((version, index) => <article key={version.id}>
            <div><strong>v{version.version}</strong><Tag {...(SOURCE_BADGES.get(version.source) ?? { children: version.source, color: 'green' })} />{index === 0 && <Tag {...CURRENT_VERSION_BADGE}>当前</Tag>}</div>
            <span>{version.summary || '看板配置变更'} · {version.actor || 'local-owner'}</span><time dateTime={version.createdAt}>{version.createdAt.replace('T', ' ')}</time>
            {canRestore && index > 0 && <Button size="small" disabled={!!confirmVersion} onClick={() => void preview(version)}>预览恢复</Button>}
          </article>)}
        </div> : <Empty title="暂无版本" />}
      </div>
    </SideSheet>
    <Modal
      width="min(540px, calc(100vw - 24px))"
      title={confirmVersion ? `恢复到 v${confirmVersion.version}` : '恢复看板版本'}
      visible={Boolean(confirmVersion)}
      closeOnEsc={!restoringId}
      closable={!restoringId}
      onCancel={closePreview}
      footer={<><Button disabled={!!restoringId} onClick={closePreview}>取消</Button>
        {error ? <Button onClick={() => confirmVersion && void preview(confirmVersion)}>重新预览</Button>
          : <Button theme="solid" disabled={!plan || !!restoringId} loading={!!restoringId} onClick={() => void restore()}>确认恢复</Button>}</>}
    >
      {plan ? <RestoreImpact plan={plan} /> : error ? <p role="alert">{error}</p> : <p role="status">正在对比已保存看板…</p>}
      <div className="app-modal-meta warning">
        {dashboardDirty && <strong>当前未保存改动将被放弃。</strong>}
        <span>系统会保留当前已保存的看板配置。数据表里的记录不会随版本回退。</span>
      </div>
    </Modal>
  </>;
}
