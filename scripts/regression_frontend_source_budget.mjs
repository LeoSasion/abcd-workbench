import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { assert, assertFiniteBudgets } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const srcRoot = path.join(projectRoot, 'frontend', 'src');
const KB = 1024;

// Reviewed product baseline through workspace access recovery and independently verified recovery points,
// viewer read-only controls,
// durable file-import jobs and receipts, dashboard recommendation evidence and aggregation safety, keyboard/collision-free layout editing,
// zoom-safe viewport flooring, manual derived analysis, archive/restore feedback, resilient import panels,
// schema-changing whole-table replacement confirmation, resumable sealed previews,
// manual whole-table duplicate health checks, server-reserved and resumable first-workspace multi-file import,
// and the scrollbar-free, resizable relationship modeling canvas with dedicated reference-key drag routing (2026-08-14).
// The 2026-08-27 security baseline adds exact-name workspace deletion with durable replay proofs and
// server-frozen, receipt-verified dashboard actions with durable WebAgent recovery. Per-file ceilings keep
// narrow headroom above that reviewed implementation; new growth must be re-reviewed.
const budgets = {
  // Includes the scoped Studio stylesheet, data workbench and comparison controls.
  // Studio chunks are bounded individually by the distribution budget.
  // 同一编辑版本上的并发保存校验与冲突恢复，管理逻辑从 App 独立计量。
  // 建模试算与编辑冲突处理只在关系页面加载。
  // 店铺拆解、关系变更影响与叠加搜索。下方单列可独立加载的复盘组件及其依赖。
  // 工作台核对、会话内视图草稿和共享搜索修复分别设置文件上限。
  // 共享单列检查、历史结果与明细核对模板。新增模块逐项限制，发布包另行收紧。
  // 复现核对和复盘跟进按需加载。总量增量与下方独立文件限额配套。
  // 多文件预演、合并差异和临时复盘按实际增量核定。下方单列新增模块，主入口保持原限额。
  // 按对象跟进、变化分解和方案经验库共用日常复盘入口。各自的文件上限如下。
  // P7 的版本查询、执行登记、原号回查和历史按模块限额。合并实测约 2795 KiB / 62200 行，主入口不变。
  // P8 按批次续做、交接凭据和结案查询的增量核定，新增模块均单列限额。
  // P9 核对副本缺口、同源看板版本、复算文件。三个新增模块逐项限额。
  // P10 合并实测约 2878.4 KiB。分别限制经营核对、批次过期提示和财务交接。
  totalSourceKB: Number(process.env.BI_FRONTEND_SOURCE_TOTAL_KB || 2880),
  totalSourceLines: Number(process.env.BI_FRONTEND_SOURCE_TOTAL_LINES || 63625),
  appTsxKB: Number(process.env.BI_FRONTEND_APP_TSX_KB || 63),
  appTsxLines: Number(process.env.BI_FRONTEND_APP_TSX_LINES || 1290),
  appLazyModulesKB: Number(process.env.BI_FRONTEND_APP_LAZY_MODULES_KB || 2.625),
  appLazyModulesLines: Number(process.env.BI_FRONTEND_APP_LAZY_MODULES_LINES || 36),
  workspaceAccessRecoveryKB: Number(process.env.BI_FRONTEND_WORKSPACE_ACCESS_RECOVERY_KB || 5.2),
  workspaceAccessRecoveryLines: Number(process.env.BI_FRONTEND_WORKSPACE_ACCESS_RECOVERY_LINES || 125),
  workspaceRecoveryPanelKB: Number(process.env.BI_FRONTEND_WORKSPACE_RECOVERY_PANEL_KB || 16.5),
  workspaceRecoveryPanelLines: Number(process.env.BI_FRONTEND_WORKSPACE_RECOVERY_PANEL_LINES || 360),
  workspaceSnapshotApiKB: Number(process.env.BI_FRONTEND_WORKSPACE_SNAPSHOT_API_KB || 5.2),
  workspaceSnapshotApiLines: Number(process.env.BI_FRONTEND_WORKSPACE_SNAPSHOT_API_LINES || 145),
  tabKeyboardNavigationKB: Number(process.env.BI_FRONTEND_TAB_KEYBOARD_NAVIGATION_KB || 1.8),
  tabKeyboardNavigationLines: Number(process.env.BI_FRONTEND_TAB_KEYBOARD_NAVIGATION_LINES || 40),
  horizontalPanelResizeKB: Number(process.env.BI_FRONTEND_HORIZONTAL_PANEL_RESIZE_KB || 3.6),
  horizontalPanelResizeLines: Number(process.env.BI_FRONTEND_HORIZONTAL_PANEL_RESIZE_LINES || 125),
  viewportFloorKB: Number(process.env.BI_FRONTEND_VIEWPORT_FLOOR_KB || 6),
  viewportFloorLines: Number(process.env.BI_FRONTEND_VIEWPORT_FLOOR_LINES || 170),
  dashboardCreateModelKB: Number(process.env.BI_FRONTEND_DASHBOARD_CREATE_MODEL_KB || 3),
  dashboardCreateModelLines: Number(process.env.BI_FRONTEND_DASHBOARD_CREATE_MODEL_LINES || 80),
  apiEntryKB: Number(process.env.BI_FRONTEND_API_ENTRY_KB || 15),
  apiEntryLines: Number(process.env.BI_FRONTEND_API_ENTRY_LINES || 400),
  dashboardApiKB: Number(process.env.BI_FRONTEND_DASHBOARD_API_KB || 4),
  dashboardApiLines: Number(process.env.BI_FRONTEND_DASHBOARD_API_LINES || 100),
  importApiKB: Number(process.env.BI_FRONTEND_IMPORT_API_KB || 13),
  importApiLines: Number(process.env.BI_FRONTEND_IMPORT_API_LINES || 342),
  persistentImportTaskKB: Number(process.env.BI_FRONTEND_PERSISTENT_IMPORT_TASK_KB || 15.5),
  persistentImportTaskLines: Number(process.env.BI_FRONTEND_PERSISTENT_IMPORT_TASK_LINES || 370),
  importTaskReceiptKB: Number(process.env.BI_FRONTEND_IMPORT_TASK_RECEIPT_KB || 9.5),
  importTaskReceiptLines: Number(process.env.BI_FRONTEND_IMPORT_TASK_RECEIPT_LINES || 150),
  jobsWorkspaceKB: Number(process.env.BI_FRONTEND_JOBS_WORKSPACE_KB || 18.75),
  jobsWorkspaceLines: Number(process.env.BI_FRONTEND_JOBS_WORKSPACE_LINES || 370),
  sourceApiKB: Number(process.env.BI_FRONTEND_SOURCE_API_KB || 6.125),
  sourceApiLines: Number(process.env.BI_FRONTEND_SOURCE_API_LINES || 145),
  systemApiKB: Number(process.env.BI_FRONTEND_SYSTEM_API_KB || 3),
  systemApiLines: Number(process.env.BI_FRONTEND_SYSTEM_API_LINES || 80),
  workspaceApiKB: Number(process.env.BI_FRONTEND_WORKSPACE_API_KB || 7.25),
  workspaceApiLines: Number(process.env.BI_FRONTEND_WORKSPACE_API_LINES || 110),
  relationshipApiKB: Number(process.env.BI_FRONTEND_RELATIONSHIP_API_KB || 5.375),
  relationshipApiLines: Number(process.env.BI_FRONTEND_RELATIONSHIP_API_LINES || 115),
  apiClientKB: Number(process.env.BI_FRONTEND_API_CLIENT_KB || 3),
  apiClientLines: Number(process.env.BI_FRONTEND_API_CLIENT_LINES || 75),
  formulaApiKB: Number(process.env.BI_FRONTEND_FORMULA_API_KB || 4),
  formulaApiLines: Number(process.env.BI_FRONTEND_FORMULA_API_LINES || 105),
  sourceViewActionsKB: Number(process.env.BI_FRONTEND_SOURCE_VIEW_ACTIONS_KB || 15.25),
  sourceViewActionsLines: Number(process.env.BI_FRONTEND_SOURCE_VIEW_ACTIONS_LINES || 380),
  workspaceActionsKB: Number(process.env.BI_FRONTEND_WORKSPACE_ACTIONS_KB || 10.25),
  workspaceActionsLines: Number(process.env.BI_FRONTEND_WORKSPACE_ACTIONS_LINES || 230),
  metadataActionsKB: Number(process.env.BI_FRONTEND_METADATA_ACTIONS_KB || 20.25),
  metadataActionsLines: Number(process.env.BI_FRONTEND_METADATA_ACTIONS_LINES || 475),
  workspaceSwitcherKB: Number(process.env.BI_FRONTEND_WORKSPACE_SWITCHER_KB || 25.6),
  workspaceSwitcherLines: Number(process.env.BI_FRONTEND_WORKSPACE_SWITCHER_LINES || 415),
  agentActionExecutorKB: Number(process.env.BI_FRONTEND_AGENT_ACTION_EXECUTOR_KB || 15),
  agentActionExecutorLines: Number(process.env.BI_FRONTEND_AGENT_ACTION_EXECUTOR_LINES || 330),
  agentDashboardActionExecutorKB: Number(process.env.BI_FRONTEND_AGENT_DASHBOARD_ACTION_EXECUTOR_KB || 21.5),
  agentDashboardActionExecutorLines: Number(process.env.BI_FRONTEND_AGENT_DASHBOARD_ACTION_EXECUTOR_LINES || 410),
  agentActionModelKB: Number(process.env.BI_FRONTEND_AGENT_ACTION_MODEL_KB || 24),
  agentActionModelLines: Number(process.env.BI_FRONTEND_AGENT_ACTION_MODEL_LINES || 600),
  aiAssistantStateKB: Number(process.env.BI_FRONTEND_AI_ASSISTANT_STATE_KB || 8),
  aiAssistantStateLines: Number(process.env.BI_FRONTEND_AI_ASSISTANT_STATE_LINES || 180),
  aiAssistantPanelKB: Number(process.env.BI_FRONTEND_AI_ASSISTANT_PANEL_KB || 40),
  aiAssistantPanelLines: Number(process.env.BI_FRONTEND_AI_ASSISTANT_PANEL_LINES || 910),
  agentActionControllerKB: Number(process.env.BI_FRONTEND_AGENT_ACTION_CONTROLLER_KB || 8.5),
  agentActionControllerLines: Number(process.env.BI_FRONTEND_AGENT_ACTION_CONTROLLER_LINES || 210),
  aiAssistantPromptComposerKB: Number(process.env.BI_FRONTEND_AI_ASSISTANT_PROMPT_COMPOSER_KB || 4),
  aiAssistantPromptComposerLines: Number(process.env.BI_FRONTEND_AI_ASSISTANT_PROMPT_COMPOSER_LINES || 110),
  aiAssistantAnalysisStatusKB: Number(process.env.BI_FRONTEND_AI_ASSISTANT_ANALYSIS_STATUS_KB || 6),
  aiAssistantAnalysisStatusLines: Number(process.env.BI_FRONTEND_AI_ASSISTANT_ANALYSIS_STATUS_LINES || 135),
  aiAssistantMatchSectionKB: Number(process.env.BI_FRONTEND_AI_ASSISTANT_MATCH_SECTION_KB || 8),
  aiAssistantMatchSectionLines: Number(process.env.BI_FRONTEND_AI_ASSISTANT_MATCH_SECTION_LINES || 190),
  appPanelBodyKB: Number(process.env.BI_FRONTEND_APP_PANEL_BODY_KB || 7.4),
  appPanelBodyLines: Number(process.env.BI_FRONTEND_APP_PANEL_BODY_LINES || 190),
  talentManagementPanelKB: Number(process.env.BI_FRONTEND_TALENT_MANAGEMENT_PANEL_KB || 20.5),
  talentManagementPanelLines: Number(process.env.BI_FRONTEND_TALENT_MANAGEMENT_PANEL_LINES || 410),
  tableImportPanelKB: Number(process.env.BI_FRONTEND_TABLE_IMPORT_PANEL_KB || 40.25),
  tableImportPanelLines: Number(process.env.BI_FRONTEND_TABLE_IMPORT_PANEL_LINES || 790),
  batchImportFlowKB: Number(process.env.BI_FRONTEND_BATCH_IMPORT_FLOW_KB || 14),
  batchImportFlowLines: Number(process.env.BI_FRONTEND_BATCH_IMPORT_FLOW_LINES || 320),
  batchImportTaskKB: Number(process.env.BI_FRONTEND_BATCH_IMPORT_TASK_KB || 24.5),
  batchImportTaskLines: Number(process.env.BI_FRONTEND_BATCH_IMPORT_TASK_LINES || 580),
  formulaManagementKB: Number(process.env.BI_FRONTEND_FORMULA_MANAGEMENT_KB || 23.5),
  formulaManagementLines: Number(process.env.BI_FRONTEND_FORMULA_MANAGEMENT_LINES || 460),
  formulaCatalogKB: Number(process.env.BI_FRONTEND_FORMULA_CATALOG_KB || 10),
  formulaCatalogLines: Number(process.env.BI_FRONTEND_FORMULA_CATALOG_LINES || 180),
  formulaEditorKB: Number(process.env.BI_FRONTEND_FORMULA_EDITOR_KB || 9),
  formulaEditorLines: Number(process.env.BI_FRONTEND_FORMULA_EDITOR_LINES || 170),
  formulaModelKB: Number(process.env.BI_FRONTEND_FORMULA_MODEL_KB || 6),
  formulaModelLines: Number(process.env.BI_FRONTEND_FORMULA_MODEL_LINES || 120),
  dashboardInspectorKB: Number(process.env.BI_FRONTEND_DASHBOARD_INSPECTOR_KB || 28),
  dashboardInspectorLines: Number(process.env.BI_FRONTEND_DASHBOARD_INSPECTOR_LINES || 600),
  dashboardFilterPanelKB: Number(process.env.BI_FRONTEND_DASHBOARD_FILTER_PANEL_KB || 21),
  dashboardFilterPanelLines: Number(process.env.BI_FRONTEND_DASHBOARD_FILTER_PANEL_LINES || 485),
  dashboardFilterRuleEditorKB: Number(process.env.BI_FRONTEND_DASHBOARD_FILTER_RULE_EDITOR_KB || 5),
  dashboardFilterRuleEditorLines: Number(process.env.BI_FRONTEND_DASHBOARD_FILTER_RULE_EDITOR_LINES || 130),
  widgetPropertiesKB: Number(process.env.BI_FRONTEND_WIDGET_PROPERTIES_KB || 35.25),
  widgetPropertiesLines: Number(process.env.BI_FRONTEND_WIDGET_PROPERTIES_LINES || 685),
  widgetDisplaySectionsKB: Number(process.env.BI_FRONTEND_WIDGET_DISPLAY_SECTIONS_KB || 21),
  widgetDisplaySectionsLines: Number(process.env.BI_FRONTEND_WIDGET_DISPLAY_SECTIONS_LINES || 435),
  dashboardWidgetCardKB: Number(process.env.BI_FRONTEND_DASHBOARD_WIDGET_CARD_KB || 38),
  dashboardWidgetCardLines: Number(process.env.BI_FRONTEND_DASHBOARD_WIDGET_CARD_LINES || 845),
  dashboardSlicerControlsKB: Number(process.env.BI_FRONTEND_DASHBOARD_SLICER_CONTROLS_KB || 10),
  dashboardSlicerControlsLines: Number(process.env.BI_FRONTEND_DASHBOARD_SLICER_CONTROLS_LINES || 245),
  pivotModelKB: Number(process.env.BI_FRONTEND_PIVOT_MODEL_KB || 24),
  pivotModelLines: Number(process.env.BI_FRONTEND_PIVOT_MODEL_LINES || 570),
  pivotQueryKB: Number(process.env.BI_FRONTEND_PIVOT_QUERY_KB || 4.375),
  pivotQueryLines: Number(process.env.BI_FRONTEND_PIVOT_QUERY_LINES || 100),
  pivotTableKB: Number(process.env.BI_FRONTEND_PIVOT_TABLE_KB || 8),
  pivotTableLines: Number(process.env.BI_FRONTEND_PIVOT_TABLE_LINES || 180),
  pivotWorkspaceKB: Number(process.env.BI_FRONTEND_PIVOT_WORKSPACE_KB || 34),
  pivotWorkspaceLines: Number(process.env.BI_FRONTEND_PIVOT_WORKSPACE_LINES || 620),
  dashboardPivotCardKB: Number(process.env.BI_FRONTEND_DASHBOARD_PIVOT_CARD_KB || 7),
  dashboardPivotCardLines: Number(process.env.BI_FRONTEND_DASHBOARD_PIVOT_CARD_LINES || 180),
  dashboardPivotDisplayKB: Number(process.env.BI_FRONTEND_DASHBOARD_PIVOT_DISPLAY_KB || 4),
  dashboardPivotDisplayLines: Number(process.env.BI_FRONTEND_DASHBOARD_PIVOT_DISPLAY_LINES || 100),
  relationshipWidgetCardKB: Number(process.env.BI_FRONTEND_RELATIONSHIP_WIDGET_CARD_KB || 11.5),
  relationshipWidgetCardLines: Number(process.env.BI_FRONTEND_RELATIONSHIP_WIDGET_CARD_LINES || 290),
  widgetCardChromeKB: Number(process.env.BI_FRONTEND_WIDGET_CARD_CHROME_KB || 4.5),
  widgetCardChromeLines: Number(process.env.BI_FRONTEND_WIDGET_CARD_CHROME_LINES || 115),
  dashboardEditorKB: Number(process.env.BI_FRONTEND_DASHBOARD_EDITOR_KB || 28),
  dashboardEditorLines: Number(process.env.BI_FRONTEND_DASHBOARD_EDITOR_LINES || 650),
  dashboardControllerKB: Number(process.env.BI_FRONTEND_DASHBOARD_CONTROLLER_KB || 12.5),
  dashboardControllerLines: Number(process.env.BI_FRONTEND_DASHBOARD_CONTROLLER_LINES || 275),
  dashboardCanvasLifecycleKB: Number(process.env.BI_FRONTEND_DASHBOARD_CANVAS_LIFECYCLE_KB || 3),
  dashboardCanvasLifecycleLines: Number(process.env.BI_FRONTEND_DASHBOARD_CANVAS_LIFECYCLE_LINES || 75),
  dashboardShortcutsKB: Number(process.env.BI_FRONTEND_DASHBOARD_SHORTCUTS_KB || 4.25),
  dashboardShortcutsLines: Number(process.env.BI_FRONTEND_DASHBOARD_SHORTCUTS_LINES || 100),
  dashboardLayoutSelectionKB: Number(process.env.BI_FRONTEND_DASHBOARD_LAYOUT_SELECTION_KB || 14),
  dashboardLayoutSelectionLines: Number(process.env.BI_FRONTEND_DASHBOARD_LAYOUT_SELECTION_LINES || 280),
  dashboardEditorChromeKB: Number(process.env.BI_FRONTEND_DASHBOARD_EDITOR_CHROME_KB || 16),
  dashboardEditorChromeLines: Number(process.env.BI_FRONTEND_DASHBOARD_EDITOR_CHROME_LINES || 450),
  dashboardDrilldownKB: Number(process.env.BI_FRONTEND_DASHBOARD_DRILLDOWN_KB || 16.5),
  dashboardDrilldownLines: Number(process.env.BI_FRONTEND_DASHBOARD_DRILLDOWN_LINES || 350),
  relationshipWorkspaceKB: Number(process.env.BI_FRONTEND_RELATIONSHIP_WORKSPACE_KB || 33.5),
  relationshipWorkspaceLines: Number(process.env.BI_FRONTEND_RELATIONSHIP_WORKSPACE_LINES || 600),
  relationshipControllerKB: Number(process.env.BI_FRONTEND_RELATIONSHIP_CONTROLLER_KB || 28.125),
  relationshipControllerLines: Number(process.env.BI_FRONTEND_RELATIONSHIP_CONTROLLER_LINES || 625),
  relationshipDraftEditorKB: Number(process.env.BI_FRONTEND_RELATIONSHIP_DRAFT_EDITOR_KB || 15.75),
  relationshipDraftEditorLines: Number(process.env.BI_FRONTEND_RELATIONSHIP_DRAFT_EDITOR_LINES || 310),
  relationshipAnalysisPanelsKB: Number(process.env.BI_FRONTEND_RELATIONSHIP_ANALYSIS_PANELS_KB || 10),
  relationshipAnalysisPanelsLines: Number(process.env.BI_FRONTEND_RELATIONSHIP_ANALYSIS_PANELS_LINES || 220),
  stylesCssKB: Number(process.env.BI_FRONTEND_STYLES_CSS_KB || 132),
  stylesCssLines: Number(process.env.BI_FRONTEND_STYLES_CSS_LINES || 5800),
  stylesFoundationResponsiveKB: Number(process.env.BI_FRONTEND_STYLES_FOUNDATION_RESPONSIVE_KB || 7.6),
  stylesFoundationResponsiveLines: Number(process.env.BI_FRONTEND_STYLES_FOUNDATION_RESPONSIVE_LINES || 425),
  stylesControlsKB: Number(process.env.BI_FRONTEND_STYLES_CONTROLS_KB || 58),
  stylesControlsLines: Number(process.env.BI_FRONTEND_STYLES_CONTROLS_LINES || 2020),
  stylesShellKB: Number(process.env.BI_FRONTEND_STYLES_SHELL_KB || 113),
  stylesShellLines: Number(process.env.BI_FRONTEND_STYLES_SHELL_LINES || 2900),
  stylesShellLayoutKB: Number(process.env.BI_FRONTEND_STYLES_SHELL_LAYOUT_KB || 10),
  stylesShellLayoutLines: Number(process.env.BI_FRONTEND_STYLES_SHELL_LAYOUT_LINES || 370),
  stylesSettingsKB: Number(process.env.BI_FRONTEND_STYLES_SETTINGS_KB || 7.5),
  stylesSettingsLines: Number(process.env.BI_FRONTEND_STYLES_SETTINGS_LINES || 310),
  stylesLlmSettingsKB: Number(process.env.BI_FRONTEND_STYLES_LLM_SETTINGS_KB || 2),
  stylesLlmSettingsLines: Number(process.env.BI_FRONTEND_STYLES_LLM_SETTINGS_LINES || 80),
  stylesDarkKB: Number(process.env.BI_FRONTEND_STYLES_DARK_KB || 54),
  stylesDarkLines: Number(process.env.BI_FRONTEND_STYLES_DARK_LINES || 900),
  stylesRelationshipsKB: Number(process.env.BI_FRONTEND_STYLES_RELATIONSHIPS_KB || 19),
  stylesRelationshipsLines: Number(process.env.BI_FRONTEND_STYLES_RELATIONSHIPS_LINES || 280),
  stylesWorkspacesKB: Number(process.env.BI_FRONTEND_STYLES_WORKSPACES_KB || 7.6),
  stylesWorkspacesLines: Number(process.env.BI_FRONTEND_STYLES_WORKSPACES_LINES || 280),
  stylesWorkspaceRecoveryKB: Number(process.env.BI_FRONTEND_STYLES_WORKSPACE_RECOVERY_KB || 5),
  stylesWorkspaceRecoveryLines: Number(process.env.BI_FRONTEND_STYLES_WORKSPACE_RECOVERY_LINES || 85),
  stylesImportKB: Number(process.env.BI_FRONTEND_STYLES_IMPORT_KB || 16),
  stylesImportLines: Number(process.env.BI_FRONTEND_STYLES_IMPORT_LINES || 402),
  stylesProductKB: Number(process.env.BI_FRONTEND_STYLES_PRODUCT_KB || 7),
  stylesProductLines: Number(process.env.BI_FRONTEND_STYLES_PRODUCT_LINES || 270),
  stylesResponsiveKB: Number(process.env.BI_FRONTEND_STYLES_RESPONSIVE_KB || 6),
  stylesResponsiveLines: Number(process.env.BI_FRONTEND_STYLES_RESPONSIVE_LINES || 100),
  stylesGovernanceKB: Number(process.env.BI_FRONTEND_STYLES_GOVERNANCE_KB || 3),
  stylesGovernanceLines: Number(process.env.BI_FRONTEND_STYLES_GOVERNANCE_LINES || 130),
  stylesDataWorkspacesKB: Number(process.env.BI_FRONTEND_STYLES_DATA_WORKSPACES_KB || 18),
  stylesDataWorkspacesLines: Number(process.env.BI_FRONTEND_STYLES_DATA_WORKSPACES_LINES || 900),
  stylesPivotKB: Number(process.env.BI_FRONTEND_STYLES_PIVOT_KB || 9),
  stylesPivotLines: Number(process.env.BI_FRONTEND_STYLES_PIVOT_LINES || 160),
  largestSourceKB: Number(process.env.BI_FRONTEND_LARGEST_SOURCE_KB || 175),
};
assertFiniteBudgets(budgets);

const extensions = new Set(['.css', '.ts', '.tsx']);
const allowedLargeFiles = new Set([
  'App.tsx',
]);

function toPosix(relativePath) {
  return relativePath.replace(/\\/g, '/');
}

function walk(dir, result = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(fullPath, result);
    else if (entry.isFile() && extensions.has(path.extname(entry.name))) result.push(fullPath);
  }
  return result;
}

function readStats(fullPath) {
  const text = fs.readFileSync(fullPath, 'utf8');
  return {
    relativePath: toPosix(path.relative(srcRoot, fullPath)),
    bytes: Buffer.byteLength(text, 'utf8'),
    lines: text.split(/\r?\n/).length,
  };
}

assert(fs.existsSync(srcRoot), 'frontend/src does not exist.');

const files = walk(srcRoot).map(readStats);
const totalBytes = files.reduce((sum, file) => sum + file.bytes, 0);
const totalLines = files.reduce((sum, file) => sum + file.lines, 0);
const app = files.find((file) => file.relativePath === 'App.tsx');
const appLazyModules = files.find((file) => file.relativePath === 'appLazyModules.tsx');
const workspaceAccessRecovery = files.find((file) => file.relativePath === 'WorkspaceAccessRecovery.tsx');
const workspaceRecoveryPanel = files.find((file) => file.relativePath === 'WorkspaceRecoveryPanel.tsx');
const workspaceSnapshotApi = files.find((file) => file.relativePath === 'workspaceSnapshotApi.ts');
const tabKeyboardNavigation = files.find((file) => file.relativePath === 'tabKeyboardNavigation.ts');
const horizontalPanelResize = files.find((file) => file.relativePath === 'useHorizontalPanelResize.ts');
const viewportFloor = files.find((file) => file.relativePath === 'viewportFloor.ts');
const dashboardCreateModel = files.find((file) => file.relativePath === 'dashboardCreateModel.ts');
const apiEntry = files.find((file) => file.relativePath === 'api.ts');
const dashboardApi = files.find((file) => file.relativePath === 'dashboardApi.ts');
const importApi = files.find((file) => file.relativePath === 'importApi.ts');
const persistentImportTask = files.find((file) => file.relativePath === 'usePersistentImportTask.ts');
const importTaskReceipt = files.find((file) => file.relativePath === 'ImportTaskReceipt.tsx');
const jobsWorkspace = files.find((file) => file.relativePath === 'JobsWorkspace.tsx');
const sourceApi = files.find((file) => file.relativePath === 'sourceApi.ts');
const systemApi = files.find((file) => file.relativePath === 'systemApi.ts');
const workspaceApi = files.find((file) => file.relativePath === 'workspaceApi.ts');
const relationshipApi = files.find((file) => file.relativePath === 'relationshipApi.ts');
const apiClient = files.find((file) => file.relativePath === 'apiClient.ts');
const formulaApi = files.find((file) => file.relativePath === 'formulaApi.ts');
const sourceViewActions = files.find((file) => file.relativePath === 'useSourceViewActions.ts');
const workspaceActions = files.find((file) => file.relativePath === 'useWorkspaceActions.ts');
const metadataActions = files.find((file) => file.relativePath === 'useMetadataActions.ts');
const workspaceSwitcher = files.find((file) => file.relativePath === 'WorkspaceSwitcher.tsx');
const agentActionExecutor = files.find((file) => file.relativePath === 'agentActionExecutor.ts');
const agentDashboardActionExecutor = files.find((file) => file.relativePath === 'agentDashboardActionExecutor.ts');
const agentActionModel = files.find((file) => file.relativePath === 'agentActionModel.ts');
const aiAssistantState = files.find((file) => file.relativePath === 'aiAssistantState.ts');
const aiAssistantPanel = files.find((file) => file.relativePath === 'AiAssistantPanel.tsx');
const agentActionController = files.find((file) => file.relativePath === 'useAgentActionController.ts');
const aiAssistantPromptComposer = files.find((file) => file.relativePath === 'AiAssistantPromptComposer.tsx');
const aiAssistantAnalysisStatus = files.find((file) => file.relativePath === 'AiAssistantAnalysisStatus.tsx');
const aiAssistantMatchSection = files.find((file) => file.relativePath === 'AiAssistantMatchSection.tsx');
const appPanelBody = files.find((file) => file.relativePath === 'AppPanelBody.tsx');
const talentManagementPanel = files.find((file) => file.relativePath === 'TalentManagementPanel.tsx');
const tableImportPanel = files.find((file) => file.relativePath === 'TableImportPanel.tsx');
const batchImportFlow = files.find((file) => file.relativePath === 'BatchImportFlow.tsx');
const batchImportTask = files.find((file) => file.relativePath === 'useBatchImportTask.ts');
const formulaManagement = files.find((file) => file.relativePath === 'FormulaManagementPanel.tsx');
const formulaCatalog = files.find((file) => file.relativePath === 'FormulaCatalogLists.tsx');
const formulaEditor = files.find((file) => file.relativePath === 'FormulaEditorDialog.tsx');
const formulaModel = files.find((file) => file.relativePath === 'formulaManagementModel.ts');
const dashboardInspector = files.find((file) => file.relativePath === 'DashboardInspectorPanel.tsx');
const dashboardFilterPanel = files.find((file) => file.relativePath === 'DashboardFilterPanel.tsx');
const dashboardFilterRuleEditor = files.find((file) => file.relativePath === 'DashboardFilterRuleEditor.tsx');
const widgetProperties = files.find((file) => file.relativePath === 'DashboardWidgetPropertiesPanel.tsx');
const widgetDisplaySections = files.find((file) => file.relativePath === 'DashboardWidgetDisplaySections.tsx');
const dashboardWidgetCard = files.find((file) => file.relativePath === 'DashboardWidgetCard.tsx');
const dashboardSlicerControls = files.find((file) => file.relativePath === 'DashboardSlicerControls.tsx');
const pivotModel = files.find((file) => file.relativePath === 'pivotModel.ts');
const pivotQuery = files.find((file) => file.relativePath === 'usePivotTableData.ts');
const pivotTable = files.find((file) => file.relativePath === 'PivotTable.tsx');
const pivotWorkspace = files.find((file) => file.relativePath === 'PivotViewWorkspace.tsx');
const dashboardPivotCard = files.find((file) => file.relativePath === 'DashboardPivotWidgetCard.tsx');
const dashboardPivotDisplay = files.find((file) => file.relativePath === 'DashboardPivotDisplaySections.tsx');
const relationshipWidgetCard = files.find((file) => file.relativePath === 'DashboardRelationshipWidgetCard.tsx');
const widgetCardChrome = files.find((file) => file.relativePath === 'DashboardWidgetCardChrome.tsx');
const dashboardEditor = files.find((file) => file.relativePath === 'DashboardEditor.tsx');
const dashboardController = files.find((file) => file.relativePath === 'useDashboardEditorController.ts');
const dashboardCanvasLifecycle = files.find((file) => file.relativePath === 'useDashboardCanvasLifecycle.ts');
const dashboardShortcuts = files.find((file) => file.relativePath === 'useDashboardWidgetShortcuts.ts');
const dashboardLayoutSelection = files.find((file) => file.relativePath === 'useDashboardLayoutSelection.ts');
const dashboardEditorChrome = files.find((file) => file.relativePath === 'DashboardEditorChrome.tsx');
const dashboardDrilldown = files.find((file) => file.relativePath === 'DashboardDrilldownPanel.tsx');
const relationshipWorkspace = files.find((file) => file.relativePath === 'RelationshipWorkspace.tsx');
const relationshipController = files.find((file) => file.relativePath === 'useRelationshipWorkbenchController.ts');
const relationshipDraftEditor = files.find((file) => file.relativePath === 'RelationshipDraftEditor.tsx');
const relationshipAnalysisPanels = files.find((file) => file.relativePath === 'RelationshipAnalysisPanels.tsx');
const largest = [...files].sort((a, b) => b.bytes - a.bytes)[0];
const fileStats = Object.fromEntries(files.map((file) => [file.relativePath, file]));

const styleChecks = [
  ['styles.css', 'stylesCssKB', 'stylesCssLines'],
  ['styles-foundation-responsive.css', 'stylesFoundationResponsiveKB', 'stylesFoundationResponsiveLines'],
  ['styles-controls.css', 'stylesControlsKB', 'stylesControlsLines'],
  ['styles-shell.css', 'stylesShellKB', 'stylesShellLines'],
  ['styles-shell-layout.css', 'stylesShellLayoutKB', 'stylesShellLayoutLines'],
  ['styles-settings.css', 'stylesSettingsKB', 'stylesSettingsLines'],
  ['styles-llm-settings.css', 'stylesLlmSettingsKB', 'stylesLlmSettingsLines'],
  ['styles-dark.css', 'stylesDarkKB', 'stylesDarkLines'],
  ['styles-relationships.css', 'stylesRelationshipsKB', 'stylesRelationshipsLines'],
  ['styles-workspaces.css', 'stylesWorkspacesKB', 'stylesWorkspacesLines'],
  ['styles-workspace-recovery.css', 'stylesWorkspaceRecoveryKB', 'stylesWorkspaceRecoveryLines'],
  ['styles-import.css', 'stylesImportKB', 'stylesImportLines'],
  ['styles-product.css', 'stylesProductKB', 'stylesProductLines'],
  ['styles-responsive.css', 'stylesResponsiveKB', 'stylesResponsiveLines'],
  ['styles-governance.css', 'stylesGovernanceKB', 'stylesGovernanceLines'],
  ['styles-data-workspaces.css', 'stylesDataWorkspacesKB', 'stylesDataWorkspacesLines'],
  ['styles-pivot.css', 'stylesPivotKB', 'stylesPivotLines'],
].flatMap(([file, kbBudget, lineBudget]) => {
  const stats = fileStats[file];
  return [
    { name: kbBudget, actual: stats ? stats.bytes / KB : Infinity, budget: budgets[kbBudget], file },
    { name: lineBudget, actual: stats ? stats.lines : Infinity, budget: budgets[lineBudget], file },
  ];
});

const checks = [
  ...[['useDashboardPageActions.ts', 12], ['useDashboardWidgetActions.ts', 13], ['DashboardDialogs.tsx', 10.5],
    ['RelationshipWidgetSettings.tsx', 9.75], ['styles-relationship-widget.css', 2.25],
    ['studio/StudioMatch.tsx', 7.25], ['studio/StudioSource.tsx', 8.75], ['studio/sourcePreview.ts', 1.875], ['studio/SourcePreviewExport.tsx', 2.5],
    ['GroupedImportPanel.tsx', 7], ['groupedImportApi.ts', 1.25], ['styles-grouped-import.css', 1.25],
    ['AuxiliaryTablesDialog.tsx', 4.75], ['auxiliaryTableApi.ts', 1.125],
    // 缺单、历史批次与主播别名按需加载，独立限制新增代码。
    ['TradeReview.tsx', 11.5], ['TradeLedger.tsx', 2.125], ['tradeReviewApi.ts', 1.75], ['styles-trade-review.css', 2.625],
    ['TradeSupport.tsx', 15.5], ['tradeSupportApi.ts', 3.75], ['styles-trade-support.css', 2.125],
    ['TemplateCoverage.tsx', 6], ['styles-template-coverage.css', 1.375],
    ['DecisionBrief.tsx', 15.25], ['styles-decision.css', 2.25], ['reviewPriorities.ts', 4.625],
    ['ReviewEvidence.tsx', 12.625], ['reviewEvidenceApi.ts', 2.75], ['styles-review-evidence.css', 1.375],
    ['ReviewFollowup.tsx', 26.125], ['reviewFollowupApi.ts', 4.25], ['styles-review-followup.css', 1.625],
    ['ReviewClosed.tsx', 5.375], ['ReviewLookup.tsx', 3.75],
    ['ImportUpdateBatches.tsx', 10.5], ['importUpdateApi.ts', 4.375], ['ImportUpdateCoverage.tsx', 6.5],
    ['dashboardSourceVersions.tsx', 2.5], ['csvPackage.ts', 4.75],
    ['csvDelivery.ts', 3.75], ['CsvHandoff.tsx', 1.125], ['pivotCsvExport.ts', 5],
    ['ReviewExperience.tsx', 3.75], ['reviewActions.ts', 4.125],
    ['ReviewActionSummary.tsx', 8.75], ['ReviewActionDetails.tsx', 3.75],
    ['BusinessTemplateDialog.tsx', 7.375], ['businessTemplateApi.ts', 1.75], ['styles-business-template.css', 2],
    ['SourceWorkspace.tsx', 11.375], ['SourceQualityWorkbench.tsx', 13.75], ['SourceFieldInspector.tsx', 11.25],
    ['fieldCheckApi.ts', 1.5], ['fieldChecks.ts', 9], ['SourceCheckResults.tsx', 7.25],
    ['styles-source-quality.css', 20.25], ['studio/sourcePreview.css', 2.875],
    ['viewReviewPresets.ts', 1.75], ['ViewFormDialog.tsx', 7.625], ['view-form.css', 0.75],
    ['viewModel.ts', 5.625], ['DependentViews.tsx', 0.75], ['pivotExport.ts', 2.125],
    ['ApparelReport.tsx', 14.75], ['styles-apparel.css', 4.5], ['apparelModel.ts', 3.375], ['apparelResults.ts', 6.125],
    ['apparelApi.ts', 5.25], ['apparelReview.ts', 6.875], ['DailyReview.tsx', 27.125],
    ['DailyWorkbench.tsx', 9.375], ['reviewReadiness.ts', 8.25], ['styles-daily-workbench.css', 3.125],
    ['viewDrafts.ts', 3.25], ['ViewSearchConditions.tsx', 1.75], ['pivotViewSource.ts', 1.875],
    ['WorkflowWorkspace.tsx', 15.25], ['studio/StudioWorkflow.tsx', 6.75], ['studio/workflowChecks.ts', 4.125], ['studio/workflow.css', 3.375],
    ['ShopReviewDialog.tsx', 6.75], ['reviewShops.ts', 4.5], ['styles-shop-review.css', 3.75],
    ['reviewTracking.ts', 5.75], ['ReviewTrackingPanel.tsx', 3.875],
    ['businessDashboardTemplates.ts', 11.375], ['BusinessDashboardTemplateDialog.tsx', 10], ['styles-business-dashboard.css', 2.25],
    ['dashboardRollingDates.ts', 1.75], ['useRollingFilters.ts', 1.375],
    ['MultiUpdatePanel.tsx', 21.5], ['styles-multi-update.css', 2.125], ['ImportMergeReview.tsx', 5.5],
    ['importHistory.ts', 3.375], ['ReviewQuestions.tsx', 7.75], ['detailCsvExport.ts', 4], ['pivotQueryApi.ts', 2.875],
    ['ReviewExecution.tsx', 0.875], ['reviewHandoff.ts', 5], ['ReviewArchive.tsx', 5.75],
    ['ReviewPlanChanges.tsx', 4.875], ['ReviewReceipts.tsx', 2.375], ['reviewRecovery.ts', 2.125], ['reviewRecoveryApi.ts', 2.375],
    ['DashboardVersionHistory.tsx', 8.75], ['ImportAnalysis.tsx', 4], ['ImportMergePreview.tsx', 8.875], ['ImportUpdateChoices.tsx', 3]]
    .map(([file, budget]) => ({ name: file, actual: (fileStats[file]?.bytes ?? Infinity) / KB, budget, file })),
  { name: 'totalSourceKB', actual: totalBytes / KB, budget: budgets.totalSourceKB },
  { name: 'totalSourceLines', actual: totalLines, budget: budgets.totalSourceLines },
  { name: 'appTsxKB', actual: app ? app.bytes / KB : Infinity, budget: budgets.appTsxKB, file: 'App.tsx' },
  { name: 'appTsxLines', actual: app ? app.lines : Infinity, budget: budgets.appTsxLines, file: 'App.tsx' },
  { name: 'appLazyModulesKB', actual: appLazyModules ? appLazyModules.bytes / KB : Infinity, budget: budgets.appLazyModulesKB, file: 'appLazyModules.tsx' },
  { name: 'appLazyModulesLines', actual: appLazyModules ? appLazyModules.lines : Infinity, budget: budgets.appLazyModulesLines, file: 'appLazyModules.tsx' },
  { name: 'workspaceAccessRecoveryKB', actual: workspaceAccessRecovery ? workspaceAccessRecovery.bytes / KB : Infinity, budget: budgets.workspaceAccessRecoveryKB, file: 'WorkspaceAccessRecovery.tsx' },
  { name: 'workspaceAccessRecoveryLines', actual: workspaceAccessRecovery ? workspaceAccessRecovery.lines : Infinity, budget: budgets.workspaceAccessRecoveryLines, file: 'WorkspaceAccessRecovery.tsx' },
  { name: 'workspaceRecoveryPanelKB', actual: workspaceRecoveryPanel ? workspaceRecoveryPanel.bytes / KB : Infinity, budget: budgets.workspaceRecoveryPanelKB, file: 'WorkspaceRecoveryPanel.tsx' },
  { name: 'workspaceRecoveryPanelLines', actual: workspaceRecoveryPanel ? workspaceRecoveryPanel.lines : Infinity, budget: budgets.workspaceRecoveryPanelLines, file: 'WorkspaceRecoveryPanel.tsx' },
  { name: 'workspaceSnapshotApiKB', actual: workspaceSnapshotApi ? workspaceSnapshotApi.bytes / KB : Infinity, budget: budgets.workspaceSnapshotApiKB, file: 'workspaceSnapshotApi.ts' },
  { name: 'workspaceSnapshotApiLines', actual: workspaceSnapshotApi ? workspaceSnapshotApi.lines : Infinity, budget: budgets.workspaceSnapshotApiLines, file: 'workspaceSnapshotApi.ts' },
  { name: 'tabKeyboardNavigationKB', actual: tabKeyboardNavigation ? tabKeyboardNavigation.bytes / KB : Infinity, budget: budgets.tabKeyboardNavigationKB, file: 'tabKeyboardNavigation.ts' },
  { name: 'tabKeyboardNavigationLines', actual: tabKeyboardNavigation ? tabKeyboardNavigation.lines : Infinity, budget: budgets.tabKeyboardNavigationLines, file: 'tabKeyboardNavigation.ts' },
  { name: 'horizontalPanelResizeKB', actual: horizontalPanelResize ? horizontalPanelResize.bytes / KB : Infinity, budget: budgets.horizontalPanelResizeKB, file: 'useHorizontalPanelResize.ts' },
  { name: 'horizontalPanelResizeLines', actual: horizontalPanelResize ? horizontalPanelResize.lines : Infinity, budget: budgets.horizontalPanelResizeLines, file: 'useHorizontalPanelResize.ts' },
  { name: 'viewportFloorKB', actual: viewportFloor ? viewportFloor.bytes / KB : Infinity, budget: budgets.viewportFloorKB, file: 'viewportFloor.ts' },
  { name: 'viewportFloorLines', actual: viewportFloor ? viewportFloor.lines : Infinity, budget: budgets.viewportFloorLines, file: 'viewportFloor.ts' },
  { name: 'dashboardCreateModelKB', actual: dashboardCreateModel ? dashboardCreateModel.bytes / KB : Infinity, budget: budgets.dashboardCreateModelKB, file: 'dashboardCreateModel.ts' },
  { name: 'dashboardCreateModelLines', actual: dashboardCreateModel ? dashboardCreateModel.lines : Infinity, budget: budgets.dashboardCreateModelLines, file: 'dashboardCreateModel.ts' },
  { name: 'apiEntryKB', actual: apiEntry ? apiEntry.bytes / KB : Infinity, budget: budgets.apiEntryKB, file: 'api.ts' },
  { name: 'apiEntryLines', actual: apiEntry ? apiEntry.lines : Infinity, budget: budgets.apiEntryLines, file: 'api.ts' },
  { name: 'dashboardApiKB', actual: dashboardApi ? dashboardApi.bytes / KB : Infinity, budget: budgets.dashboardApiKB, file: 'dashboardApi.ts' },
  { name: 'dashboardApiLines', actual: dashboardApi ? dashboardApi.lines : Infinity, budget: budgets.dashboardApiLines, file: 'dashboardApi.ts' },
  { name: 'importApiKB', actual: importApi ? importApi.bytes / KB : Infinity, budget: budgets.importApiKB, file: 'importApi.ts' },
  { name: 'importApiLines', actual: importApi ? importApi.lines : Infinity, budget: budgets.importApiLines, file: 'importApi.ts' },
  { name: 'persistentImportTaskKB', actual: persistentImportTask ? persistentImportTask.bytes / KB : Infinity, budget: budgets.persistentImportTaskKB, file: 'usePersistentImportTask.ts' },
  { name: 'persistentImportTaskLines', actual: persistentImportTask ? persistentImportTask.lines : Infinity, budget: budgets.persistentImportTaskLines, file: 'usePersistentImportTask.ts' },
  { name: 'importTaskReceiptKB', actual: importTaskReceipt ? importTaskReceipt.bytes / KB : Infinity, budget: budgets.importTaskReceiptKB, file: 'ImportTaskReceipt.tsx' },
  { name: 'importTaskReceiptLines', actual: importTaskReceipt ? importTaskReceipt.lines : Infinity, budget: budgets.importTaskReceiptLines, file: 'ImportTaskReceipt.tsx' },
  { name: 'jobsWorkspaceKB', actual: jobsWorkspace ? jobsWorkspace.bytes / KB : Infinity, budget: budgets.jobsWorkspaceKB, file: 'JobsWorkspace.tsx' },
  { name: 'jobsWorkspaceLines', actual: jobsWorkspace ? jobsWorkspace.lines : Infinity, budget: budgets.jobsWorkspaceLines, file: 'JobsWorkspace.tsx' },
  { name: 'sourceApiKB', actual: sourceApi ? sourceApi.bytes / KB : Infinity, budget: budgets.sourceApiKB, file: 'sourceApi.ts' },
  { name: 'sourceApiLines', actual: sourceApi ? sourceApi.lines : Infinity, budget: budgets.sourceApiLines, file: 'sourceApi.ts' },
  { name: 'systemApiKB', actual: systemApi ? systemApi.bytes / KB : Infinity, budget: budgets.systemApiKB, file: 'systemApi.ts' },
  { name: 'systemApiLines', actual: systemApi ? systemApi.lines : Infinity, budget: budgets.systemApiLines, file: 'systemApi.ts' },
  { name: 'workspaceApiKB', actual: workspaceApi ? workspaceApi.bytes / KB : Infinity, budget: budgets.workspaceApiKB, file: 'workspaceApi.ts' },
  { name: 'workspaceApiLines', actual: workspaceApi ? workspaceApi.lines : Infinity, budget: budgets.workspaceApiLines, file: 'workspaceApi.ts' },
  { name: 'relationshipApiKB', actual: relationshipApi ? relationshipApi.bytes / KB : Infinity, budget: budgets.relationshipApiKB, file: 'relationshipApi.ts' },
  { name: 'relationshipApiLines', actual: relationshipApi ? relationshipApi.lines : Infinity, budget: budgets.relationshipApiLines, file: 'relationshipApi.ts' },
  { name: 'apiClientKB', actual: apiClient ? apiClient.bytes / KB : Infinity, budget: budgets.apiClientKB, file: 'apiClient.ts' },
  { name: 'apiClientLines', actual: apiClient ? apiClient.lines : Infinity, budget: budgets.apiClientLines, file: 'apiClient.ts' },
  { name: 'formulaApiKB', actual: formulaApi ? formulaApi.bytes / KB : Infinity, budget: budgets.formulaApiKB, file: 'formulaApi.ts' },
  { name: 'formulaApiLines', actual: formulaApi ? formulaApi.lines : Infinity, budget: budgets.formulaApiLines, file: 'formulaApi.ts' },
  { name: 'sourceViewActionsKB', actual: sourceViewActions ? sourceViewActions.bytes / KB : Infinity, budget: budgets.sourceViewActionsKB, file: 'useSourceViewActions.ts' },
  { name: 'sourceViewActionsLines', actual: sourceViewActions ? sourceViewActions.lines : Infinity, budget: budgets.sourceViewActionsLines, file: 'useSourceViewActions.ts' },
  { name: 'workspaceActionsKB', actual: workspaceActions ? workspaceActions.bytes / KB : Infinity, budget: budgets.workspaceActionsKB, file: 'useWorkspaceActions.ts' },
  { name: 'workspaceActionsLines', actual: workspaceActions ? workspaceActions.lines : Infinity, budget: budgets.workspaceActionsLines, file: 'useWorkspaceActions.ts' },
  { name: 'metadataActionsKB', actual: metadataActions ? metadataActions.bytes / KB : Infinity, budget: budgets.metadataActionsKB, file: 'useMetadataActions.ts' },
  { name: 'metadataActionsLines', actual: metadataActions ? metadataActions.lines : Infinity, budget: budgets.metadataActionsLines, file: 'useMetadataActions.ts' },
  { name: 'workspaceSwitcherKB', actual: workspaceSwitcher ? workspaceSwitcher.bytes / KB : Infinity, budget: budgets.workspaceSwitcherKB, file: 'WorkspaceSwitcher.tsx' },
  { name: 'workspaceSwitcherLines', actual: workspaceSwitcher ? workspaceSwitcher.lines : Infinity, budget: budgets.workspaceSwitcherLines, file: 'WorkspaceSwitcher.tsx' },
  { name: 'agentActionExecutorKB', actual: agentActionExecutor ? agentActionExecutor.bytes / KB : Infinity, budget: budgets.agentActionExecutorKB, file: 'agentActionExecutor.ts' },
  { name: 'agentActionExecutorLines', actual: agentActionExecutor ? agentActionExecutor.lines : Infinity, budget: budgets.agentActionExecutorLines, file: 'agentActionExecutor.ts' },
  { name: 'agentDashboardActionExecutorKB', actual: agentDashboardActionExecutor ? agentDashboardActionExecutor.bytes / KB : Infinity, budget: budgets.agentDashboardActionExecutorKB, file: 'agentDashboardActionExecutor.ts' },
  { name: 'agentDashboardActionExecutorLines', actual: agentDashboardActionExecutor ? agentDashboardActionExecutor.lines : Infinity, budget: budgets.agentDashboardActionExecutorLines, file: 'agentDashboardActionExecutor.ts' },
  { name: 'agentActionModelKB', actual: agentActionModel ? agentActionModel.bytes / KB : Infinity, budget: budgets.agentActionModelKB, file: 'agentActionModel.ts' },
  { name: 'agentActionModelLines', actual: agentActionModel ? agentActionModel.lines : Infinity, budget: budgets.agentActionModelLines, file: 'agentActionModel.ts' },
  { name: 'aiAssistantStateKB', actual: aiAssistantState ? aiAssistantState.bytes / KB : Infinity, budget: budgets.aiAssistantStateKB, file: 'aiAssistantState.ts' },
  { name: 'aiAssistantStateLines', actual: aiAssistantState ? aiAssistantState.lines : Infinity, budget: budgets.aiAssistantStateLines, file: 'aiAssistantState.ts' },
  { name: 'aiAssistantPanelKB', actual: aiAssistantPanel ? aiAssistantPanel.bytes / KB : Infinity, budget: budgets.aiAssistantPanelKB, file: 'AiAssistantPanel.tsx' },
  { name: 'aiAssistantPanelLines', actual: aiAssistantPanel ? aiAssistantPanel.lines : Infinity, budget: budgets.aiAssistantPanelLines, file: 'AiAssistantPanel.tsx' },
  { name: 'agentActionControllerKB', actual: agentActionController ? agentActionController.bytes / KB : Infinity, budget: budgets.agentActionControllerKB, file: 'useAgentActionController.ts' },
  { name: 'agentActionControllerLines', actual: agentActionController ? agentActionController.lines : Infinity, budget: budgets.agentActionControllerLines, file: 'useAgentActionController.ts' },
  { name: 'aiAssistantPromptComposerKB', actual: aiAssistantPromptComposer ? aiAssistantPromptComposer.bytes / KB : Infinity, budget: budgets.aiAssistantPromptComposerKB, file: 'AiAssistantPromptComposer.tsx' },
  { name: 'aiAssistantPromptComposerLines', actual: aiAssistantPromptComposer ? aiAssistantPromptComposer.lines : Infinity, budget: budgets.aiAssistantPromptComposerLines, file: 'AiAssistantPromptComposer.tsx' },
  { name: 'aiAssistantAnalysisStatusKB', actual: aiAssistantAnalysisStatus ? aiAssistantAnalysisStatus.bytes / KB : Infinity, budget: budgets.aiAssistantAnalysisStatusKB, file: 'AiAssistantAnalysisStatus.tsx' },
  { name: 'aiAssistantAnalysisStatusLines', actual: aiAssistantAnalysisStatus ? aiAssistantAnalysisStatus.lines : Infinity, budget: budgets.aiAssistantAnalysisStatusLines, file: 'AiAssistantAnalysisStatus.tsx' },
  { name: 'aiAssistantMatchSectionKB', actual: aiAssistantMatchSection ? aiAssistantMatchSection.bytes / KB : Infinity, budget: budgets.aiAssistantMatchSectionKB, file: 'AiAssistantMatchSection.tsx' },
  { name: 'aiAssistantMatchSectionLines', actual: aiAssistantMatchSection ? aiAssistantMatchSection.lines : Infinity, budget: budgets.aiAssistantMatchSectionLines, file: 'AiAssistantMatchSection.tsx' },
  { name: 'appPanelBodyKB', actual: appPanelBody ? appPanelBody.bytes / KB : Infinity, budget: budgets.appPanelBodyKB, file: 'AppPanelBody.tsx' },
  { name: 'appPanelBodyLines', actual: appPanelBody ? appPanelBody.lines : Infinity, budget: budgets.appPanelBodyLines, file: 'AppPanelBody.tsx' },
  { name: 'talentManagementPanelKB', actual: talentManagementPanel ? talentManagementPanel.bytes / KB : Infinity, budget: budgets.talentManagementPanelKB, file: 'TalentManagementPanel.tsx' },
  { name: 'talentManagementPanelLines', actual: talentManagementPanel ? talentManagementPanel.lines : Infinity, budget: budgets.talentManagementPanelLines, file: 'TalentManagementPanel.tsx' },
  { name: 'tableImportPanelKB', actual: tableImportPanel ? tableImportPanel.bytes / KB : Infinity, budget: budgets.tableImportPanelKB, file: 'TableImportPanel.tsx' },
  { name: 'tableImportPanelLines', actual: tableImportPanel ? tableImportPanel.lines : Infinity, budget: budgets.tableImportPanelLines, file: 'TableImportPanel.tsx' },
  { name: 'batchImportFlowKB', actual: batchImportFlow ? batchImportFlow.bytes / KB : Infinity, budget: budgets.batchImportFlowKB, file: 'BatchImportFlow.tsx' },
  { name: 'batchImportFlowLines', actual: batchImportFlow ? batchImportFlow.lines : Infinity, budget: budgets.batchImportFlowLines, file: 'BatchImportFlow.tsx' },
  { name: 'batchImportTaskKB', actual: batchImportTask ? batchImportTask.bytes / KB : Infinity, budget: budgets.batchImportTaskKB, file: 'useBatchImportTask.ts' },
  { name: 'batchImportTaskLines', actual: batchImportTask ? batchImportTask.lines : Infinity, budget: budgets.batchImportTaskLines, file: 'useBatchImportTask.ts' },
  { name: 'formulaManagementKB', actual: formulaManagement ? formulaManagement.bytes / KB : Infinity, budget: budgets.formulaManagementKB, file: 'FormulaManagementPanel.tsx' },
  { name: 'formulaManagementLines', actual: formulaManagement ? formulaManagement.lines : Infinity, budget: budgets.formulaManagementLines, file: 'FormulaManagementPanel.tsx' },
  { name: 'formulaCatalogKB', actual: formulaCatalog ? formulaCatalog.bytes / KB : Infinity, budget: budgets.formulaCatalogKB, file: 'FormulaCatalogLists.tsx' },
  { name: 'formulaCatalogLines', actual: formulaCatalog ? formulaCatalog.lines : Infinity, budget: budgets.formulaCatalogLines, file: 'FormulaCatalogLists.tsx' },
  { name: 'formulaEditorKB', actual: formulaEditor ? formulaEditor.bytes / KB : Infinity, budget: budgets.formulaEditorKB, file: 'FormulaEditorDialog.tsx' },
  { name: 'formulaEditorLines', actual: formulaEditor ? formulaEditor.lines : Infinity, budget: budgets.formulaEditorLines, file: 'FormulaEditorDialog.tsx' },
  { name: 'formulaModelKB', actual: formulaModel ? formulaModel.bytes / KB : Infinity, budget: budgets.formulaModelKB, file: 'formulaManagementModel.ts' },
  { name: 'formulaModelLines', actual: formulaModel ? formulaModel.lines : Infinity, budget: budgets.formulaModelLines, file: 'formulaManagementModel.ts' },
  { name: 'dashboardInspectorKB', actual: dashboardInspector ? dashboardInspector.bytes / KB : Infinity, budget: budgets.dashboardInspectorKB, file: 'DashboardInspectorPanel.tsx' },
  { name: 'dashboardInspectorLines', actual: dashboardInspector ? dashboardInspector.lines : Infinity, budget: budgets.dashboardInspectorLines, file: 'DashboardInspectorPanel.tsx' },
  { name: 'dashboardFilterPanelKB', actual: dashboardFilterPanel ? dashboardFilterPanel.bytes / KB : Infinity, budget: budgets.dashboardFilterPanelKB, file: 'DashboardFilterPanel.tsx' },
  { name: 'dashboardFilterPanelLines', actual: dashboardFilterPanel ? dashboardFilterPanel.lines : Infinity, budget: budgets.dashboardFilterPanelLines, file: 'DashboardFilterPanel.tsx' },
  { name: 'dashboardFilterRuleEditorKB', actual: dashboardFilterRuleEditor ? dashboardFilterRuleEditor.bytes / KB : Infinity, budget: budgets.dashboardFilterRuleEditorKB, file: 'DashboardFilterRuleEditor.tsx' },
  { name: 'dashboardFilterRuleEditorLines', actual: dashboardFilterRuleEditor ? dashboardFilterRuleEditor.lines : Infinity, budget: budgets.dashboardFilterRuleEditorLines, file: 'DashboardFilterRuleEditor.tsx' },
  { name: 'widgetPropertiesKB', actual: widgetProperties ? widgetProperties.bytes / KB : Infinity, budget: budgets.widgetPropertiesKB, file: 'DashboardWidgetPropertiesPanel.tsx' },
  { name: 'widgetPropertiesLines', actual: widgetProperties ? widgetProperties.lines : Infinity, budget: budgets.widgetPropertiesLines, file: 'DashboardWidgetPropertiesPanel.tsx' },
  { name: 'widgetDisplaySectionsKB', actual: widgetDisplaySections ? widgetDisplaySections.bytes / KB : Infinity, budget: budgets.widgetDisplaySectionsKB, file: 'DashboardWidgetDisplaySections.tsx' },
  { name: 'widgetDisplaySectionsLines', actual: widgetDisplaySections ? widgetDisplaySections.lines : Infinity, budget: budgets.widgetDisplaySectionsLines, file: 'DashboardWidgetDisplaySections.tsx' },
  { name: 'dashboardWidgetCardKB', actual: dashboardWidgetCard ? dashboardWidgetCard.bytes / KB : Infinity, budget: budgets.dashboardWidgetCardKB, file: 'DashboardWidgetCard.tsx' },
  { name: 'dashboardWidgetCardLines', actual: dashboardWidgetCard ? dashboardWidgetCard.lines : Infinity, budget: budgets.dashboardWidgetCardLines, file: 'DashboardWidgetCard.tsx' },
  { name: 'dashboardSlicerControlsKB', actual: dashboardSlicerControls ? dashboardSlicerControls.bytes / KB : Infinity, budget: budgets.dashboardSlicerControlsKB, file: 'DashboardSlicerControls.tsx' },
  { name: 'dashboardSlicerControlsLines', actual: dashboardSlicerControls ? dashboardSlicerControls.lines : Infinity, budget: budgets.dashboardSlicerControlsLines, file: 'DashboardSlicerControls.tsx' },
  { name: 'pivotModelKB', actual: pivotModel ? pivotModel.bytes / KB : Infinity, budget: budgets.pivotModelKB, file: 'pivotModel.ts' },
  { name: 'pivotModelLines', actual: pivotModel ? pivotModel.lines : Infinity, budget: budgets.pivotModelLines, file: 'pivotModel.ts' },
  { name: 'pivotQueryKB', actual: pivotQuery ? pivotQuery.bytes / KB : Infinity, budget: budgets.pivotQueryKB, file: 'usePivotTableData.ts' },
  { name: 'pivotQueryLines', actual: pivotQuery ? pivotQuery.lines : Infinity, budget: budgets.pivotQueryLines, file: 'usePivotTableData.ts' },
  { name: 'pivotTableKB', actual: pivotTable ? pivotTable.bytes / KB : Infinity, budget: budgets.pivotTableKB, file: 'PivotTable.tsx' },
  { name: 'pivotTableLines', actual: pivotTable ? pivotTable.lines : Infinity, budget: budgets.pivotTableLines, file: 'PivotTable.tsx' },
  { name: 'pivotWorkspaceKB', actual: pivotWorkspace ? pivotWorkspace.bytes / KB : Infinity, budget: budgets.pivotWorkspaceKB, file: 'PivotViewWorkspace.tsx' },
  { name: 'pivotWorkspaceLines', actual: pivotWorkspace ? pivotWorkspace.lines : Infinity, budget: budgets.pivotWorkspaceLines, file: 'PivotViewWorkspace.tsx' },
  { name: 'dashboardPivotCardKB', actual: dashboardPivotCard ? dashboardPivotCard.bytes / KB : Infinity, budget: budgets.dashboardPivotCardKB, file: 'DashboardPivotWidgetCard.tsx' },
  { name: 'dashboardPivotCardLines', actual: dashboardPivotCard ? dashboardPivotCard.lines : Infinity, budget: budgets.dashboardPivotCardLines, file: 'DashboardPivotWidgetCard.tsx' },
  { name: 'dashboardPivotDisplayKB', actual: dashboardPivotDisplay ? dashboardPivotDisplay.bytes / KB : Infinity, budget: budgets.dashboardPivotDisplayKB, file: 'DashboardPivotDisplaySections.tsx' },
  { name: 'dashboardPivotDisplayLines', actual: dashboardPivotDisplay ? dashboardPivotDisplay.lines : Infinity, budget: budgets.dashboardPivotDisplayLines, file: 'DashboardPivotDisplaySections.tsx' },
  { name: 'relationshipWidgetCardKB', actual: relationshipWidgetCard ? relationshipWidgetCard.bytes / KB : Infinity, budget: budgets.relationshipWidgetCardKB, file: 'DashboardRelationshipWidgetCard.tsx' },
  { name: 'relationshipWidgetCardLines', actual: relationshipWidgetCard ? relationshipWidgetCard.lines : Infinity, budget: budgets.relationshipWidgetCardLines, file: 'DashboardRelationshipWidgetCard.tsx' },
  { name: 'widgetCardChromeKB', actual: widgetCardChrome ? widgetCardChrome.bytes / KB : Infinity, budget: budgets.widgetCardChromeKB, file: 'DashboardWidgetCardChrome.tsx' },
  { name: 'widgetCardChromeLines', actual: widgetCardChrome ? widgetCardChrome.lines : Infinity, budget: budgets.widgetCardChromeLines, file: 'DashboardWidgetCardChrome.tsx' },
  { name: 'dashboardEditorKB', actual: dashboardEditor ? dashboardEditor.bytes / KB : Infinity, budget: budgets.dashboardEditorKB, file: 'DashboardEditor.tsx' },
  { name: 'dashboardEditorLines', actual: dashboardEditor ? dashboardEditor.lines : Infinity, budget: budgets.dashboardEditorLines, file: 'DashboardEditor.tsx' },
  { name: 'dashboardControllerKB', actual: dashboardController ? dashboardController.bytes / KB : Infinity, budget: budgets.dashboardControllerKB, file: 'useDashboardEditorController.ts' },
  { name: 'dashboardControllerLines', actual: dashboardController ? dashboardController.lines : Infinity, budget: budgets.dashboardControllerLines, file: 'useDashboardEditorController.ts' },
  { name: 'dashboardCanvasLifecycleKB', actual: dashboardCanvasLifecycle ? dashboardCanvasLifecycle.bytes / KB : Infinity, budget: budgets.dashboardCanvasLifecycleKB, file: 'useDashboardCanvasLifecycle.ts' },
  { name: 'dashboardCanvasLifecycleLines', actual: dashboardCanvasLifecycle ? dashboardCanvasLifecycle.lines : Infinity, budget: budgets.dashboardCanvasLifecycleLines, file: 'useDashboardCanvasLifecycle.ts' },
  { name: 'dashboardShortcutsKB', actual: dashboardShortcuts ? dashboardShortcuts.bytes / KB : Infinity, budget: budgets.dashboardShortcutsKB, file: 'useDashboardWidgetShortcuts.ts' },
  { name: 'dashboardShortcutsLines', actual: dashboardShortcuts ? dashboardShortcuts.lines : Infinity, budget: budgets.dashboardShortcutsLines, file: 'useDashboardWidgetShortcuts.ts' },
  { name: 'dashboardLayoutSelectionKB', actual: dashboardLayoutSelection ? dashboardLayoutSelection.bytes / KB : Infinity, budget: budgets.dashboardLayoutSelectionKB, file: 'useDashboardLayoutSelection.ts' },
  { name: 'dashboardLayoutSelectionLines', actual: dashboardLayoutSelection ? dashboardLayoutSelection.lines : Infinity, budget: budgets.dashboardLayoutSelectionLines, file: 'useDashboardLayoutSelection.ts' },
  { name: 'dashboardEditorChromeKB', actual: dashboardEditorChrome ? dashboardEditorChrome.bytes / KB : Infinity, budget: budgets.dashboardEditorChromeKB, file: 'DashboardEditorChrome.tsx' },
  { name: 'dashboardEditorChromeLines', actual: dashboardEditorChrome ? dashboardEditorChrome.lines : Infinity, budget: budgets.dashboardEditorChromeLines, file: 'DashboardEditorChrome.tsx' },
  { name: 'dashboardDrilldownKB', actual: dashboardDrilldown ? dashboardDrilldown.bytes / KB : Infinity, budget: budgets.dashboardDrilldownKB, file: 'DashboardDrilldownPanel.tsx' },
  { name: 'dashboardDrilldownLines', actual: dashboardDrilldown ? dashboardDrilldown.lines : Infinity, budget: budgets.dashboardDrilldownLines, file: 'DashboardDrilldownPanel.tsx' },
  { name: 'relationshipWorkspaceKB', actual: relationshipWorkspace ? relationshipWorkspace.bytes / KB : Infinity, budget: budgets.relationshipWorkspaceKB, file: 'RelationshipWorkspace.tsx' },
  { name: 'relationshipWorkspaceLines', actual: relationshipWorkspace ? relationshipWorkspace.lines : Infinity, budget: budgets.relationshipWorkspaceLines, file: 'RelationshipWorkspace.tsx' },
  { name: 'relationshipControllerKB', actual: relationshipController ? relationshipController.bytes / KB : Infinity, budget: budgets.relationshipControllerKB, file: 'useRelationshipWorkbenchController.ts' },
  { name: 'relationshipControllerLines', actual: relationshipController ? relationshipController.lines : Infinity, budget: budgets.relationshipControllerLines, file: 'useRelationshipWorkbenchController.ts' },
  { name: 'relationshipDraftEditorKB', actual: relationshipDraftEditor ? relationshipDraftEditor.bytes / KB : Infinity, budget: budgets.relationshipDraftEditorKB, file: 'RelationshipDraftEditor.tsx' },
  { name: 'relationshipDraftEditorLines', actual: relationshipDraftEditor ? relationshipDraftEditor.lines : Infinity, budget: budgets.relationshipDraftEditorLines, file: 'RelationshipDraftEditor.tsx' },
  { name: 'relationshipAnalysisPanelsKB', actual: relationshipAnalysisPanels ? relationshipAnalysisPanels.bytes / KB : Infinity, budget: budgets.relationshipAnalysisPanelsKB, file: 'RelationshipAnalysisPanels.tsx' },
  { name: 'relationshipAnalysisPanelsLines', actual: relationshipAnalysisPanels ? relationshipAnalysisPanels.lines : Infinity, budget: budgets.relationshipAnalysisPanelsLines, file: 'RelationshipAnalysisPanels.tsx' },
  { name: 'fieldEquivalenceKB', actual: (fileStats['FieldEquivalence.tsx']?.bytes ?? Infinity) / KB, budget: 21, file: 'FieldEquivalence.tsx' },
  ...styleChecks,
  {
    name: 'largestSourceKB',
    actual: largest ? largest.bytes / KB : Infinity,
    budget: budgets.largestSourceKB,
    file: largest?.relativePath ?? 'missing source file',
  },
];

const unexpectedLargeFiles = files
  .filter((file) => file.bytes / KB > 180)
  .filter((file) => !allowedLargeFiles.has(file.relativePath))
  .map((file) => ({
    file: file.relativePath,
    kb: Number((file.bytes / KB).toFixed(1)),
    lines: file.lines,
  }));

const failures = checks
  .filter((check) => check.actual > check.budget)
  .map((check) => ({
    name: check.name,
    actual: check.actual,
    budget: check.budget,
    file: check.file,
  }));

const ok = failures.length === 0 && unexpectedLargeFiles.length === 0;
const payload = {
  ok,
  src: toPosix(path.relative(projectRoot, srcRoot)),
  fileCount: files.length,
  totals: {
    bytes: totalBytes,
    kb: Number((totalBytes / KB).toFixed(1)),
    lines: totalLines,
  },
  budgets,
  largestFiles: [...files]
    .sort((a, b) => b.bytes - a.bytes)
    .slice(0, 8)
    .map((file) => ({
      file: file.relativePath,
      kb: Number((file.bytes / KB).toFixed(1)),
      lines: file.lines,
    })),
  unexpectedLargeFiles,
  failures,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(ok ? 0 : 1);
