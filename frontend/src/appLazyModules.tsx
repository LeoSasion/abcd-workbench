import { lazy } from 'react';

type LazyModuleComponent = Awaited<ReturnType<Parameters<typeof lazy>[0]>>['default'];

function lazyWithPreload<Component extends LazyModuleComponent>(load: () => Promise<{ default: Component }>) {
  const preload = () => { void load().catch(() => undefined); };
  return [lazy(load), preload] as const;
}

export const [LazyWorkflowWorkspace, preloadWorkflowWorkspace] = lazyWithPreload(
  () => import('./WorkflowWorkspace').then((module) => ({ default: module.WorkflowWorkspace })),
);
export const [LazySourceWorkspace, preloadSourceWorkspace] = lazyWithPreload(
  () => import('./SourceWorkspace').then((module) => ({ default: module.SourceWorkspace })),
);
export const [LazyDashboardEditor, preloadDashboardEditor] = lazyWithPreload(
  () => import('./DashboardEditor').then((module) => ({ default: module.DashboardEditor })),
);
export const [LazyViewWorkspace, preloadViewWorkspace] = lazyWithPreload(
  () => import('./ViewWorkspace').then((module) => ({ default: module.ViewWorkspace })),
);
export const [LazyRelationshipWorkspace, preloadRelationshipWorkspace] = lazyWithPreload(
  () => import('./RelationshipWorkspace').then((module) => ({ default: module.RelationshipWorkspace })),
);
export const [LazyJobsWorkspace, preloadJobsWorkspace] = lazyWithPreload(
  () => import('./JobsWorkspace').then((module) => ({ default: module.JobsWorkspace })),
);
export const [LazyAppPanelBody, preloadAppPanelBody] = lazyWithPreload(
  () => import('./AppPanelBody').then((module) => ({ default: module.PanelBody })),
);
export const LazyWorkspaceSwitcher = lazy(() => import('./WorkspaceSwitcher'));
export const LazyWorkspaceAccessRecovery = lazy(() => import('./WorkspaceAccessRecovery')
  .then((module) => ({ default: module.WorkspaceAccessRecovery })));
