import { InterfaceSwitch, useStudio } from './InterfaceMode';
import { useMemo } from 'react';
import type { ReactNode } from 'react';
import Button from './Button';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import {
  IconApps,
  IconBranch,
  IconCalendarStroked,
  IconCodeStroked,
  IconMoreStroked,
  IconRefresh,
  IconSetting,
} from '@douyinfe/semi-icons';

import { DisclosureMenu } from './DisclosureMenu';
import { formatLocalTimestamp } from './displayFormat';
import type { ServiceConnectionState } from './useServiceConnection';
import { AREA_PAGE_TITLES } from './workspaceNavigation';
import type { Area, PanelKind } from './workspaceNavigation';
import type { WorkspaceMemberRole } from './types';

type AppTopbarProps = {
  area: Area;
  workspaceName: string;
  generatedAt: string;
  serviceConnectionState: ServiceConnectionState;
  serviceRetryDelayMs: number;
  talentPluginEnabled: boolean;
  memberRole: WorkspaceMemberRole;
  onOpenPanel: (panel: Exclude<PanelKind, null>) => void;
  onRetryServiceConnection: (manual?: boolean) => Promise<void>;
};

type TopbarToolAction = {
  key: string;
  label: string;
  icon: ReactNode;
  onClick: () => void;
};

export function AppTopbar({
  area,
  workspaceName,
  generatedAt,
  serviceConnectionState,
  serviceRetryDelayMs,
  talentPluginEnabled,
  memberRole,
  onOpenPanel,
  onRetryServiceConnection,
}: AppTopbarProps) {
  const studio = useStudio();
  const toolActions = useMemo<TopbarToolAction[]>(() => [
    ...(memberRole !== 'viewer' ? [{ key: 'settings', label: '设置', icon: <IconSetting />, onClick: () => onOpenPanel('settings') }] : []),
    { key: 'agentAsk', label: 'AI 助手', icon: <IconApps />, onClick: () => onOpenPanel('agentAsk') },
    ...(memberRole !== 'viewer' ? [{ key: 'extensionFields', label: '口径管理', icon: <IconBranch />, onClick: () => onOpenPanel('extensionFields') }] : []),
    { key: 'systemStatus', label: '系统体检', icon: <IconRefresh />, onClick: () => onOpenPanel('systemStatus') },
    ...(memberRole !== 'viewer' && talentPluginEnabled ? [{ key: 'talent', label: '达人ID管理', icon: <IconBranch />, onClick: () => onOpenPanel('talent') }] : []),
    ...(memberRole !== 'viewer' ? [{ key: 'configCode', label: '配置代码', icon: <IconCodeStroked />, onClick: () => onOpenPanel('configCode') }] : []),
  ], [memberRole, onOpenPanel, talentPluginEnabled]);

  const inlineTools = toolActions.filter((action) => action.key === 'agentAsk' || action.key === 'extensionFields');
  const overflowTools = toolActions.filter((action) => !inlineTools.includes(action));
  return (
    <>
      <header className="bi-topbar">
        <div className="topbar-context">
          <div className="topbar-kicker">
            <span title="Analytics for Business. Control over Data.">ABCD</span>
            {studio && <b className="su-name">Studio</b>}
            <i>/</i>
            <span>{AREA_PAGE_TITLES[area]}</span>
          </div>
          <strong>{workspaceName}</strong>
        </div>
        <div className="topbar-actions topbar-adaptive-actions">
          <div className="topbar-fixed-actions">
            <Tag className="bi-info-tag" prefixIcon={<IconCalendarStroked />}>
              <time dateTime={generatedAt} title={`页面数据生成时间：${generatedAt}`}>数据更新于 {formatLocalTimestamp(generatedAt)}</time>
            </Tag>
          </div>
          {inlineTools.map((action) => <Button key={action.key} className="topbar-inline-tool" aria-label={action.label} icon={action.icon} onClick={action.onClick}>{action.label}</Button>)}
          {overflowTools.length > 0 && (
            <DisclosureMenu className="topbar-more-menu" label="打开更多工具" title="更多工具" summary={<><IconMoreStroked /><span>更多</span></>}>
              <InterfaceSwitch menu />
              {overflowTools.map((action) => <button key={action.key} className="topbar-more-item" type="button" aria-label={action.label} onClick={action.onClick}>{action.icon}<span>{action.label}</span></button>)}
            </DisclosureMenu>
          )}
        </div>
      </header>
      {serviceConnectionState !== 'connected' && (
        <div className="service-connection-banner" role="status" aria-live="polite">
          <div>
            <strong>{serviceConnectionState === 'reconnecting' ? '正在重新连接本地服务' : '本地服务连接中断'}</strong>
            <span>
              {serviceConnectionState === 'reconnecting'
                ? '连接恢复后会自动刷新当前数据。'
                : `当前页面会保留，系统将在约 ${Math.ceil(serviceRetryDelayMs / 1000)} 秒后重试。`}
            </span>
          </div>
          <Button size="small" loading={serviceConnectionState === 'reconnecting'} icon={<IconRefresh />} onClick={() => void onRetryServiceConnection(true)}>
            立即重试
          </Button>
        </div>
      )}
    </>
  );
}
