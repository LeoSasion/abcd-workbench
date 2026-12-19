import type { ReactNode } from 'react';
import {
  IconApps,
  IconFile,
  IconHistogram,
  IconLink,
  IconListView,
  IconMoreStroked,
} from '@douyinfe/semi-icons';

import { DisclosureMenu } from './DisclosureMenu';
import { AREA_NAV_LABELS } from './workspaceNavigation';
import type { Area } from './workspaceNavigation';

type AppNavigationRailProps = {
  area: Area;
  onSelectArea: (area: Area) => void;
  preloadWorkflowWorkspace: () => void;
  preloadDashboardEditor: () => void;
  preloadSourceWorkspace: () => void;
  preloadViewWorkspace: () => void;
  preloadRelationshipWorkspace: () => void;
  preloadJobsWorkspace: () => void;
  children: ReactNode;
};

function RailButton({
  active,
  icon,
  label,
  onClick,
  onIntent,
  className = '',
}: {
  active: boolean;
  icon: ReactNode;
  label: string;
  onClick: () => void;
  onIntent?: () => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      className={`rail-button${active ? ' active' : ''}${className ? ` ${className}` : ''}`}
      onClick={onClick}
      onMouseEnter={onIntent}
      onFocus={onIntent}
      title={label}
      aria-label={label}
    >
      <span aria-hidden="true">{icon}</span>
      <span>{label}</span>
    </button>
  );
}

export function AppNavigationRail({
  area,
  onSelectArea,
  preloadWorkflowWorkspace,
  preloadDashboardEditor,
  preloadSourceWorkspace,
  preloadViewWorkspace,
  preloadRelationshipWorkspace,
  preloadJobsWorkspace,
  children,
}: AppNavigationRailProps) {
  const secondary = [
    { target: 'views', Icon: IconApps, preload: preloadViewWorkspace },
    { target: 'connectors', Icon: IconLink, preload: preloadRelationshipWorkspace },
    { target: 'jobs', Icon: IconFile, preload: preloadJobsWorkspace },
  ] as const;

  return (
    <aside className="left-rail">
      <div className="rail-brand" title="Analytics for Business. Control over Data." aria-label="ABCD：智能业务，驾驭数据。">ABCD</div>
      <RailButton active={area === 'workflow'} icon={<IconApps />} label={AREA_NAV_LABELS.workflow} onClick={() => onSelectArea('workflow')} onIntent={preloadWorkflowWorkspace} />
      <RailButton active={area === 'dashboards'} icon={<IconHistogram />} label={AREA_NAV_LABELS.dashboards} onClick={() => onSelectArea('dashboards')} onIntent={preloadDashboardEditor} />
      <RailButton active={area === 'sources'} icon={<IconListView />} label={AREA_NAV_LABELS.sources} onClick={() => onSelectArea('sources')} onIntent={preloadSourceWorkspace} />
      {secondary.map(({ target, Icon, preload }) => (
        <RailButton key={target} className="rail-mobile-secondary" active={area === target} icon={<Icon />} label={AREA_NAV_LABELS[target]} onClick={() => onSelectArea(target)} onIntent={preload} />
      ))}
      <DisclosureMenu className="rail-mobile-more" label="更多模块" title="更多模块" summary={<><IconMoreStroked /><span>更多</span></>}>
        {secondary.map(({ target, Icon, preload }) => (
          <button key={target} type="button" className={area === target ? 'active' : ''} onClick={() => onSelectArea(target)} onMouseEnter={preload}><Icon /><span>{AREA_NAV_LABELS[target]}</span></button>
        ))}
      </DisclosureMenu>
      {children}
    </aside>
  );
}
