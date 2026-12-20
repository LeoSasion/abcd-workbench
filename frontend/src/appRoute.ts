import { AREA_PAGE_TITLES, PANEL_TITLES, type Area, type PanelKind } from './workspaceNavigation';

export type AppRouteState = {
  area: Area;
  dashboardKey: string;
  moduleKey: string;
  viewKey: string;
  panel: PanelKind;
};

export function readAppRoute(url = window.location.href): AppRouteState {
  const params = new URL(url).searchParams;
  const areaValue = params.get('area') as Area | null;
  const panelValue = params.get('panel') as Exclude<PanelKind, null> | null;
  return {
    area: areaValue && Object.prototype.hasOwnProperty.call(AREA_PAGE_TITLES, areaValue) ? areaValue : 'workflow',
    dashboardKey: params.get('dashboard')?.trim() || '',
    moduleKey: params.get('source')?.trim() || '',
    viewKey: params.get('view')?.trim() || '',
    panel: panelValue && Object.prototype.hasOwnProperty.call(PANEL_TITLES, panelValue) ? panelValue : null,
  };
}

export function appRouteUrl(route: AppRouteState): string {
  const url = new URL(window.location.href);
  ['area', 'dashboard', 'source', 'view', 'panel'].forEach((key) => url.searchParams.delete(key));
  if (route.area !== 'workflow') url.searchParams.set('area', route.area);
  if (route.area === 'dashboards' && route.dashboardKey) url.searchParams.set('dashboard', route.dashboardKey);
  if (route.area === 'sources' && route.moduleKey) url.searchParams.set('source', route.moduleKey);
  if (route.area === 'views' && route.viewKey) url.searchParams.set('view', route.viewKey);
  if (route.panel) url.searchParams.set('panel', route.panel);
  return `${url.pathname.replace(/^\/{2,}/, '/')}${url.search}${url.hash}`;
}
