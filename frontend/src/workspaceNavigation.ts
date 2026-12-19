import type { NavigationModule } from './types';

export type Area = 'workflow' | 'dashboards' | 'sources' | 'views' | 'connectors' | 'jobs';

export type OpenAsset = (area: Extract<Area, 'views' | 'connectors' | 'dashboards'>, key: string, widgetKey?: string) => void;

export const AREA_NAV_LABELS: Record<Area, string> = {
  workflow: '工作流',
  dashboards: '仪表盘',
  sources: '数据源',
  views: '视图',
  connectors: '建模',
  jobs: '任务',
};

export const AREA_PAGE_TITLES: Record<Area, string> = {
  workflow: '工作流',
  dashboards: '仪表盘',
  sources: '数据源',
  views: '分析视图',
  connectors: '关联建模',
  jobs: '导入任务',
};

export type PanelKind =
  | 'filter'
  | 'talent'
  | 'systemStatus'
  | 'agentAsk'
  | 'settings'
  | 'extensionFields'
  | 'tableFields'
  | 'tableFilter'
  | 'tableImport'
  | 'tableView'
  | 'configCode'
  | 'workspaceRecovery'
  | null;

export const VIEWER_BLOCKED_PANELS = new Set<Exclude<PanelKind, null>>([
  'settings', 'talent', 'extensionFields', 'tableFields', 'tableImport', 'tableView', 'configCode',
]);

export const PANEL_TITLES: Record<Exclude<PanelKind, null>, string> = {
  filter: '筛选中心', talent: '达人ID管理', systemStatus: '系统体检', agentAsk: 'AI 分析助手',
  settings: '设置', extensionFields: '口径管理', tableFields: '字段配置', tableFilter: '筛选导出',
  tableImport: '导入数据源', tableView: '视图配置', configCode: '配置代码',
  workspaceRecovery: '工作区恢复点',
};

export function isWorkspaceTableModule(module: NavigationModule): boolean {
  return module.type === 'table' && Boolean(module.tableKey);
}
