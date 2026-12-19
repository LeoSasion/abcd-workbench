import { useCallback, useMemo, useRef, useState } from 'react';
import type { Layout } from 'react-grid-layout';
import { createDashboardStateSignature, type DashboardCanvasWidthMode } from './dashboardLayout';
import { restoreDashboardState } from './dashboardModel';
import type { DashboardDataPayload, DashboardFilterRule, DashboardPageConfig, DashboardWidget } from './types';
import { getPayloadRequestScope, hasSameScope, type WorkspaceRequestScope } from './workspaceClient';

type DashboardDraftSelection = { dashboardKey: string; activeDashboard?: DashboardPageConfig; scope?: WorkspaceRequestScope };
type DashboardDraftRevision = DashboardDraftSelection & { signature: string };

export function useDashboardDraft(initialDashboardKey: string) {
  const [selection, setSelection] = useState<DashboardDraftSelection>({ dashboardKey: initialDashboardKey });
  const [widgets, setWidgets] = useState<DashboardWidget[]>([]);
  const [layout, setLayout] = useState<Layout>([]);
  const [filters, setFilters] = useState<DashboardFilterRule[]>([]);
  const [canvasWidthMode, setCanvasWidthMode] = useState<DashboardCanvasWidthMode>('stretch');
  const [selectedWidgetId, setSelectedWidgetId] = useState('');
  const [savedSignature, setSavedSignature] = useState('');

  const draft = useMemo(() => {
    const state = { widgets, layout, filters, canvasWidthMode };
    return { ...selection, ...state, signature: createDashboardStateSignature(selection.dashboardKey, state) };
  }, [selection, widgets, layout, filters, canvasWidthMode]);
  const dashboardDirty = Boolean(savedSignature && draft.signature !== savedSignature);
  const revision = { draft, dirty: dashboardDirty };
  const latestDraft = useRef(revision);
  latestDraft.current = revision;

  const applyDashboardState = useCallback((payload: DashboardDataPayload, key: string, preserveSelection = false) => {
    const state = restoreDashboardState(payload, key);
    const activeDashboard = payload.config.dashboards.find(item => item.key === key);
    setSelection({ dashboardKey: key, activeDashboard, scope: getPayloadRequestScope(payload) });
    setWidgets(state.widgets);
    setLayout(state.layout);
    setFilters(state.filters);
    setCanvasWidthMode(state.canvasWidthMode);
    setSelectedWidgetId((current) => preserveSelection && state.widgets.some((widget) => widget.id === current)
      ? current : state.widgets[0]?.id ?? '');
    setSavedSignature(createDashboardStateSignature(key, state));
  }, []);

  const reconcileDashboardRefresh = useCallback((payload: DashboardDataPayload) => {
    const current = latestDraft.current;
    const dashboards = payload.config.dashboards;
    const { dashboardKey } = current.draft;
    const currentExists = dashboards?.some((item) => item.key === dashboardKey);
    if (current.dirty) return currentExists ? 'preserved' : 'blocked';
    const nextKey = currentExists ? dashboardKey : dashboards?.[0]?.key ?? '';
    applyDashboardState(payload, nextKey, nextKey === dashboardKey);
    return 'applied';
  }, [applyDashboardState]);

  const classifyDashboardSaveResponse = useCallback((submitted: DashboardDraftRevision) => {
    const current = latestDraft.current.draft;
    if (!submitted.scope || !hasSameScope(submitted.scope, current.scope)) return;
    return submitted.dashboardKey !== current.dashboardKey ? 'ignore-response'
      : submitted.signature === current.signature ? 'replace-draft' : 'preserve-newer-draft';
  }, []);

  const acknowledgeDashboardSave = useCallback((key: string, payload: DashboardDataPayload) => {
    const activeDashboard = payload.config.dashboards.find(item => item.key === key);
    setSelection(current => current.dashboardKey === key ? { ...current, activeDashboard } : current);
    setSavedSignature(createDashboardStateSignature(key, restoreDashboardState(payload, key)));
  }, []);

  return {
    draft, dashboardDirty,
    setWidgets, setLayout, setFilters, setCanvasWidthMode,
    selectedWidgetId, setSelectedWidgetId,
    applyDashboardState, reconcileDashboardRefresh, classifyDashboardSaveResponse, acknowledgeDashboardSave,
  };
}
