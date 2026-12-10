import { useLayoutEffect, useState } from 'react';
import Button from './Button';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import Modal from '@douyinfe/semi-ui/lib/es/modal';
import SideSheet from '@douyinfe/semi-ui/lib/es/sideSheet';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconHistory, IconRefresh } from '@douyinfe/semi-icons';
import { fetchDashboardVersions, restoreDashboardVersion } from './dashboardApi';
import type { DashboardDataPayload, DashboardVersionInfo } from './types';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

const SOURCE_BADGES = new Map<string, { children: string; color: 'green' | 'blue' | 'grey' }>([
  ['human', { children: '人工', color: 'green' }],
  ['ai', { children: 'AI', color: 'blue' }],
  ['system', { children: '系统', color: 'grey' }],
]);
const CURRENT_VERSION_BADGE = { color: 'cyan' } as const;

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
  const [confirmVersion, setConfirmVersion] = useState<DashboardVersionInfo | null>(null);
  const channel = useMetadataActionChannel(setBusy);
  useLayoutEffect(() => channel.cancel, [channel.cancel]);
  const loadVersions = () => channel.run(
    requestScope, (options) => fetchDashboardVersions(dashboardKey, options),
    ({ versions }) => setVersions(versions), '读取看板版本失败', setBusy,
  );
  const openHistory = () => {
    if (!open && !restoringId) void loadVersions();
    setOpen(true);
  };
  const restore = async () => {
    const version = confirmVersion;
    if (!version) return;
    setConfirmVersion(null);
    if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) {
      Toast.warning('工作区已切换，请重开版本历史');
      return;
    }
    const restored = await channel.run(
      requestScope, (options) => restoreDashboardVersion(dashboardKey, version.id, options),
      (response) => {
        onRestored(response);
        Toast.success('已恢复到 v' + response.dashboardVersionRestore.restoredVersion);
      },
      '恢复看板版本失败', (busy) => setRestoringId(busy ? version.id : 0),
    );
    if (restored) void loadVersions();
  };
  return <>
    <button type="button" className="toolbar-action-button" aria-label="看板版本历史" title="版本历史" onClick={openHistory}><IconHistory /><span>版本</span></button>
    <SideSheet title="看板版本历史" visible={open} width="min(560px, calc(var(--bi-viewport-width) - 16px))" footer={null} onCancel={() => setOpen(false)}>
      <div className="dashboard-version-panel">
        <div className="dashboard-version-head"><span>只在配置变化时创建版本；恢复前会自动保留当前快照。</span><Button size="small" theme="borderless" icon={<IconRefresh />} loading={busy} disabled={Boolean(restoringId)} onClick={() => void loadVersions()}>刷新</Button></div>
        {busy && !versions.length ? <div className="status-loading"><span>正在读取版本...</span></div> : versions.length ? <div className="dashboard-version-list">
          {versions.map((version, index) => <article key={version.id}>
            <div><strong>v{version.version}</strong><Tag {...(SOURCE_BADGES.get(version.source) ?? { children: version.source, color: 'green' })} />{index === 0 && <Tag {...CURRENT_VERSION_BADGE}>当前</Tag>}</div>
            <span>{version.summary || '看板配置变更'} · {version.actor || 'local-owner'}</span><time>{version.createdAt}</time>
            <Button size="small" disabled={index === 0 || Boolean(restoringId)} loading={restoringId === version.id} onClick={() => setConfirmVersion(version)}>恢复</Button>
          </article>)}
        </div> : <Empty title="暂无版本" />}
      </div>
    </SideSheet>
    <Modal
      title={confirmVersion ? `恢复到 v${confirmVersion.version}` : '恢复看板版本'}
      visible={Boolean(confirmVersion)}
      closeOnEsc
      onCancel={() => setConfirmVersion(null)}
      footer={<><Button onClick={() => setConfirmVersion(null)}>取消</Button><Button theme="solid" loading={Boolean(restoringId)} onClick={restore}>确认恢复</Button></>}
    >
      <div className="app-modal-meta warning">
        {dashboardDirty && <strong>当前未保存改动将被放弃。</strong>}
        <span>系统会先自动保留当前看板快照，再恢复所选版本，因此可以继续回到恢复前状态。</span>
      </div>
    </Modal>
  </>;
}
