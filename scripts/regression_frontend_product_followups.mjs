import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { APP_STYLE_FILES } from './lib/frontend_styles.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const read = (file) => fs.readFileSync(path.join(root, file), 'utf8');
const main = read('frontend/src/main.tsx');
const app = read('frontend/src/App.tsx');
const metadataActions = read('frontend/src/useMetadataActions.ts');
const appLazyModules = read('frontend/src/appLazyModules.tsx');
const appNavigationRail = read('frontend/src/AppNavigationRail.tsx');
const appTopbar = read('frontend/src/AppTopbar.tsx');
const disclosureMenu = read('frontend/src/DisclosureMenu.tsx');
const frontendTemplate = read('frontend/index.html');
const appDialogFrame = read('frontend/src/AppDialogFrame.tsx');
const viewportFloor = read('frontend/src/viewportFloor.ts');
const toastAccessibility = read('frontend/src/toastAccessibility.ts');
const workspaceNavigation = read('frontend/src/workspaceNavigation.ts');
const api = read('frontend/src/api.ts');
const webAgentApi = read('frontend/src/webAgentApi.ts');
const dashboardApi = read('frontend/src/dashboardApi.ts');
const sourceApi = read('frontend/src/sourceApi.ts');
const workspaceApi = read('frontend/src/workspaceApi.ts');
const relationshipApi = read('frontend/src/relationshipApi.ts');
const serviceConnection = read('frontend/src/useServiceConnection.ts');
const panelBody = read('frontend/src/AppPanelBody.tsx');
const assetPanel = read('frontend/src/AssetPanel.tsx');
const assetOriginBadge = read('frontend/src/AssetOriginBadge.tsx');
const aiAssistantPanel = read('frontend/src/AiAssistantPanel.tsx');
const agentActionExecutor = read('frontend/src/agentActionExecutor.ts');
const agentDashboardActionExecutor = read('frontend/src/agentDashboardActionExecutor.ts');
const formulaApi = read('frontend/src/formulaApi.ts');
const formulaUsageIndex = read('frontend/src/formulaUsageIndex.ts');
const settingsPanel = read('frontend/src/SettingsPanel.tsx');
const tableImportPanel = read('frontend/src/TableImportPanel.tsx');
const importTaskReceipt = read('frontend/src/ImportTaskReceipt.tsx');
const connectorConfig = read('frontend/src/ConnectorConfigSection.tsx');
const talentApi = read('frontend/src/talentImportApi.ts');
const talentManagement = read('frontend/src/TalentManagementPanel.tsx');
const talentImportDialog = read('frontend/src/TalentImportDialog.tsx');
const talentMapTable = read('frontend/src/TalentMapTable.tsx');
const talentRelationship = read('frontend/src/TalentRelationshipSection.tsx');
const douyinAuthDialog = read('frontend/src/DouyinAuthDialog.tsx');
const talentCleanupDialog = read('frontend/src/TalentSourceCleanupDialog.tsx');
const dashboardFilterPanel = read('frontend/src/DashboardFilterPanel.tsx');
const formulaManagementPanel = read('frontend/src/FormulaManagementPanel.tsx');
const formulaCatalogLists = read('frontend/src/FormulaCatalogLists.tsx');
const formulaManagementModel = read('frontend/src/formulaManagementModel.ts');
const formulaEditorDialog = read('frontend/src/FormulaEditorDialog.tsx');
const fileDownload = read('frontend/src/fileDownload.ts');
const fieldPicker = read('frontend/src/FieldPicker.tsx');
const sourceWorkspace = read('frontend/src/SourceWorkspace.tsx');
const sourceQualityWorkbench = read('frontend/src/SourceQualityWorkbench.tsx');
const viewWorkspace = read('frontend/src/ViewWorkspace.tsx');
const pivotViewWorkspace = read('frontend/src/PivotViewWorkspace.tsx');
const dashboardWidgetCard = read('frontend/src/DashboardWidgetCard.tsx');
const dashboardRelationshipWidgetCard = read('frontend/src/DashboardRelationshipWidgetCard.tsx');
const dashboardInspector = read('frontend/src/DashboardInspectorPanel.tsx');
const widgetProperties = read('frontend/src/DashboardWidgetPropertiesPanel.tsx');
const widgetDisplaySections = read('frontend/src/DashboardWidgetDisplaySections.tsx');
const widgetAdvancedSettings = read('frontend/src/DashboardWidgetAdvancedSettings.tsx');
const dashboardEditor = read('frontend/src/DashboardEditor.tsx');
const dashboardEditorController = read('frontend/src/useDashboardEditorController.ts');
const dashboardCanvasLifecycle = read('frontend/src/useDashboardCanvasLifecycle.ts');
const dashboardEditorChrome = read('frontend/src/DashboardEditorChrome.tsx');
const charting = read('frontend/src/charting.tsx');
const workspaceContextStrip = read('frontend/src/WorkspaceContextStrip.tsx');
const dashboardModel = read('frontend/src/dashboardModel.ts');
const workflowWorkspace = read('frontend/src/WorkflowWorkspace.tsx');
const dashboardDrilldown = read('frontend/src/DashboardDrilldownPanel.tsx');
const relationship = read('frontend/src/RelationshipWorkspace.tsx');
const relationshipGraph = read('frontend/src/RelationshipGraphView.tsx');
const systemStatusPanel = read('frontend/src/SystemStatusPanel.tsx');
const viewSourceDialogs = read('frontend/src/ViewSourceDialogs.tsx');
const metadataDialogs = read('frontend/src/MetadataDialogs.tsx');
const styles = APP_STYLE_FILES.map(read).join('\n');
const foundationResponsiveStyles = read('frontend/src/styles-foundation-responsive.css');
const operationFeedbackStyles = read('frontend/src/operation-feedback.css');
const talentManagementStyles = read('frontend/src/talent-management.css');
const shellStyles = read('frontend/src/styles-shell.css');
const shellLayoutStyles = read('frontend/src/styles-shell-layout.css');
const settingsStyles = read('frontend/src/styles-settings.css');
const llmSettingsStyles = read('frontend/src/styles-llm-settings.css');
const workspaceStyles = read('frontend/src/styles-workspaces.css');
const productStyles = read('frontend/src/styles-product.css');
const responsiveStyles = read('frontend/src/styles-responsive.css');
const dashboardEditorStyles = read('frontend/src/styles-dashboard-editor.css');
const governanceStyles = read('frontend/src/styles-governance.css');
const importStyles = read('frontend/src/styles-import.css');
const server = read('dashboard_server.py');
const dashboardSchema = read('dashboard_schema.py');
const dashboardExport = read('export_dashboard_data.py');
const analysisMatching = read('analysis_matching.py');
const checks = [];
const check = (name, passed) => checks.push({ name, passed: Boolean(passed) });
const spreadsheetFormulaPrefix = /^[\u0000-\u0020]*[=+\-@]/;

check(
  'single-bootstrap-request',
  (app.match(/await fetchAppBootstrap\(/g) ?? []).length === 1
    && !app.includes('await fetchWorkspaces(')
    && app.includes('const workspaceRecoveryRequired = error instanceof WorkspaceSelectorError')
    && app.includes('error.status === 401')
    && app.includes('WORKSPACE_(?:NOT_FOUND|ARCHIVED|INACTIVE|SCOPE_(?:REQUIRED|INVALID))')
    && app.includes('await fetchUserWorkspaces({ signal: lease.controller.signal })'),
);
check(
  'csv-spreadsheet-formula-injection-neutralized',
  ['=SUM(A1:A2)', '+cmd', '-2+3', '@IMPORT', '\t=HYPERLINK("x")', '\r@cmd', '  +cmd'].every((value) => spreadsheetFormulaPrefix.test(value))
    && ['plain text', '123', "'=SUM(A1:A2)"].every((value) => !spreadsheetFormulaPrefix.test(value))
    && fileDownload.includes(`const SPREADSHEET_FORMULA_PREFIX = ${spreadsheetFormulaPrefix.toString()};`)
    && fileDownload.includes("typeof value === 'string' && SPREADSHEET_FORMULA_PREFIX.test(rawText) ? `'${rawText}` : rawText"),
);
check('bootstrap-route', workspaceApi.includes("request('/api/app-bootstrap'") && server.includes('if route == "/api/app-bootstrap"') && server.includes('def send_app_bootstrap'));
check('bootstrap-contract', workspaceApi.includes('isAppBootstrap') && workspaceApi.includes("'应用初始化失败', isAppBootstrap"));
check(
  'root-static-entry-no-legacy-next',
  server.includes('DASHBOARD_DIR = ROOT / "dashboard"')
    && server.includes('if route in {"", "/", "/index.html"}:')
    && server.includes('index_path = DASHBOARD_DIR / "index.html"')
    && !server.includes('def send_root_redirect(self) -> None:')
    && !/["']\/next(?:\/|\/index\.html)?["']/.test(server),
);
check('critical-api-contracts', /function ownedRun\([\s\S]*?ownedWebAgentRecord\(value, scope\)[\s\S]*?isOperationReceiptStatus\(value\.status\)[\s\S]*?postJson<WebAgentRunResponse>\([\s\S]*?ownedRun\(value\.agentRun, requestOptions\.requestScope\)/.test(webAgentApi) && sourceApi.includes('isTableQueryEnvelope') && dashboardApi.includes("'保存失败', isDashboardPayload") && relationshipApi.includes('isRelationshipPreviewEnvelope'));
check('hidden-page-polling-paused', serviceConnection.includes('suspended || !pageVisible') && serviceConnection.includes("document.addEventListener('visibilitychange'") && app.includes('useServiceConnection({'));
check(
  'named-sidesheet',
  /const sideSheetAccessibleLabel = [^;]*PANEL_TITLES\[visiblePanel\]/.test(app)
    && /<SideSheet\s+[\s\S]*?aria-label=\{sideSheetAccessibleLabel \|\| undefined\}/.test(app),
);
check('sidesheet-focus-return', app.includes('panelTriggerRef.current?.focus()'));
check(
  'lazy-dialog-layer-focus-return',
  app.includes('dialogReturnFocusRef.current = active')
    && app.includes('if (target?.isConnected) target.focus({ preventScroll: true })'),
);
check(
  'topbar-primary-tools-and-overflow',
  ['设置', 'AI 助手', '口径管理', '系统体检', '达人ID管理', '配置代码'].every((label) => appTopbar.includes(`label: '${label}'`))
    && appTopbar.includes("toolActions.filter((action) => action.key === 'agentAsk' || action.key === 'extensionFields')")
    && appTopbar.includes('toolActions.filter((action) => !inlineTools.includes(action))')
    && appTopbar.includes('aria-label={action.label}'),
);
check(
  'abcd-brand-surfaces',
  frontendTemplate.includes('<title>ABCD｜智能业务，驾驭数据。</title>')
    && frontendTemplate.includes('content="ABCD：智能数据分析、自动化与可视化平台"')
    && appTopbar.includes('Analytics for Business. Control over Data.')
    && appTopbar.includes('>ABCD</span>')
    && appNavigationRail.includes('aria-label="ABCD：智能业务，驾驭数据。"')
    && appNavigationRail.includes('>ABCD</div>')
    && !appTopbar.includes('轻量 BI')
    && !appNavigationRail.includes('>BI</div>'),
);
check(
  'nested-dialog-focus-boundary',
  appDialogFrame.includes('createPortal(')
    && appDialogFrame.includes('dialogStack[dialogStack.length - 1]')
    && appDialogFrame.includes("if (event.key === 'Escape')")
    && appDialogFrame.includes('if (!busyRef.current) onCloseRef.current()')
    && appDialogFrame.includes('root.parentElement ?? document.body')
    && appDialogFrame.includes("child.matches('#bi-overlay-root')")
    && appDialogFrame.includes('isolateBackgroundElement(overlayChild)')
    && appDialogFrame.includes("child.matches('#bi-live-root, .semi-toast-wrapper, .semi-notification-list, [aria-live]')")
    && douyinAuthDialog.includes('<AppDialogFrame'),
);
check(
  'toast-accessibility-compatibility',
  main.includes('installToastAccessibility();')
    && toastAccessibility.includes("toast.setAttribute('aria-label', `${TOAST_TYPE_LABELS[type]}：${message}`)")
    && toastAccessibility.includes("closeButton.setAttribute('aria-label', '关闭通知')")
    && toastAccessibility.includes("rootObserver.observe(document.body, { childList: true, subtree: true })"),
);
check('mobile-navigation', appNavigationRail.includes('rail-mobile-more') && appNavigationRail.includes('rail-mobile-secondary') && styles.includes('.workspace-switcher-shell { margin: 0 0 0 auto'));
check(
  'viewport-floor-contract',
  viewportFloor.includes('VIEWPORT_SHORT_SIDE_FLOOR = 720')
    && viewportFloor.includes('resolveBrowserPageZoom')
    && viewportFloor.includes('const windowRatio = Math.min(widthRatio, heightRatio)')
    && viewportFloor.includes('resolveViewportFloor(width: number, height: number, pageZoom = 1)')
    && viewportFloor.includes('Math.min(physicalWidth, physicalHeight) * Math.max(1, pageZoom)')
    && viewportFloor.includes('virtualWidth: physicalWidth / scale')
    && viewportFloor.includes("ensureChild(document.body, 'bi-viewport-frame', appRoot)")
    && viewportFloor.includes("ensureChild(frame, 'bi-viewport-canvas')")
    && main.includes('installViewportFloor(appRoot)')
    && viewportFloor.includes("visualViewport?.addEventListener('resize', schedule")
    && main.includes("import ConfigContext from '@douyinfe/semi-ui/lib/es/configProvider/context'")
    && main.includes('<ConfigContext.Provider value={{ getPopupContainer: () => viewport.overlayRoot }}>')
    && main.includes('const GLOBAL_FEEDBACK_Z_INDEX = 1600')
    && main.includes('Toast.config({ getPopupContainer: () => viewport.liveRoot, zIndex: GLOBAL_FEEDBACK_Z_INDEX })')
    && foundationResponsiveStyles.includes('container: bi-viewport / size')
    && foundationResponsiveStyles.includes('transform: scale(var(--bi-viewport-scale, 1))')
    && foundationResponsiveStyles.includes('#bi-overlay-root,')
    && foundationResponsiveStyles.includes('#app-dialog-root > *')
    && foundationResponsiveStyles.includes('pointer-events: none;')
    && !/@media \((?:min|max)-width/.test(`${styles}\n${operationFeedbackStyles}\n${talentManagementStyles}`),
);
check(
  'foundation-responsive-style-domain-boundary',
  /styles\.css'[\s\S]*?styles-foundation-responsive\.css'[\s\S]*?styles-controls\.css'/.test(main)
    && foundationResponsiveStyles.includes('@container bi-viewport (max-width: 1180px)')
    && foundationResponsiveStyles.includes('@container bi-viewport (max-width: 560px)')
    && !read('frontend/src/styles.css').includes('@container bi-viewport (max-width: 1180px) {\n.canvas-header,'),
);
check(
  'shell-layout-style-domain-boundary',
  /styles-shell\.css'[\s\S]*?styles-shell-layout\.css'[\s\S]*?styles-settings\.css'/.test(main)
    && shellLayoutStyles.startsWith('body.is-panel-resizing,')
    && shellLayoutStyles.includes('.panel-resize-handle')
    && shellLayoutStyles.includes('.canvas-frame.canvas-width-center')
    && !shellStyles.includes('body.is-panel-resizing,'),
);
check(
  'desktop-asset-panel-height-stability',
  /@container bi-viewport \(min-width: 861px\)[\s\S]*?\.bi-shell \.asset-panel \{[\s\S]*?height:\s*var\(--bi-viewport-height\);/.test(shellLayoutStyles)
    && /\.bi-shell \.asset-panel \.asset-list \{[\s\S]*?max-height:\s*none;/.test(shellLayoutStyles),
);
check(
  'settings-style-domain-boundary',
  /styles-shell\.css'[\s\S]*?styles-settings\.css'[\s\S]*?styles-llm-settings\.css'[\s\S]*?styles-dark\.css'/.test(main)
    && settingsStyles.includes('.semi-sidesheet .theme-manager')
    && settingsStyles.includes('.semi-sidesheet .settings-theme-row')
    && !settingsStyles.includes('.settings-llm-config')
    && llmSettingsStyles.includes('.semi-sidesheet .settings-llm-config')
    && !llmSettingsStyles.includes('.theme-manager')
    && !shellStyles.includes('.semi-sidesheet .theme-card-grid'),
);
check(
  'workspace-style-domain-boundary',
  /styles-relationships\.css'[\s\S]*?styles-workspaces\.css'[\s\S]*?styles-product\.css'[\s\S]*?styles-responsive\.css'[\s\S]*?styles-governance\.css'/.test(main)
    && workspaceStyles.includes('.workspace-switcher-popover')
    && workspaceStyles.includes('.workspace-recycle-bin')
    && !productStyles.includes('/* Workspace switcher */'),
);
check(
  'responsive-style-domain-boundary',
  responsiveStyles.includes('@container bi-viewport (max-width: 1180px)')
    && responsiveStyles.includes('@media (prefers-reduced-motion: reduce)')
    && responsiveStyles.includes('.rail-mobile-more { display: none; }')
    && !productStyles.includes('@container bi-viewport (max-width: 1180px)'),
);
check(
  'governance-style-domain-boundary',
  governanceStyles.includes('.dashboard-version-panel')
    && governanceStyles.includes('.relationship-history-panel')
    && governanceStyles.includes('.workspace-member-panel')
    && !productStyles.includes('.dashboard-version-panel'),
);
check('mobile-topbar-spacing', /\.bi-shell \.bi-topbar \{[\s\S]*?padding:\s*10px 16px !important;/.test(shellStyles));
check(
  'mobile-panel-toggle-glyph',
  styles.includes('border-left: 4px solid transparent !important; border-right: 4px solid transparent !important; border-bottom: 6px solid var(--bi-accent-deep) !important;')
    && styles.includes('border-left: 4px solid transparent !important; border-right: 4px solid transparent !important; border-top: 6px solid var(--bi-accent-deep) !important;'),
);
check('source-rename-standard-modal', /function SourceRenameDialog[\s\S]*?<AppDialogFrame ariaLabel="重命名数据源"[\s\S]*?onSubmit=\{onSubmit\}/.test(viewSourceDialogs));
check(
  'dashboard-origin-badge-placement',
  dashboardEditorChrome.includes('<AssetOriginBadge createdBy={createdBy}')
    && dashboardEditor.includes('createdBy={activeDashboard?.createdBy}')
    && !/area === 'dashboards'[\s\S]*?AssetOriginBadge/.test(assetPanel.split("{area === 'sources'")[0])
    && assetOriginBadge.includes("const label = isAgent ? 'AI创建' : '人工创建'")
    && !/agentManaged|preferences|isManageable/.test(assetOriginBadge),
);
check(
  'agent-manual-dashboard-permission-boundary',
  aiAssistantPanel.includes("if (actionKind === 'insert-widget' || actionKind === 'insert-recommended-widgets') return '';")
    && aiAssistantPanel.includes('AI 可添加组件，但尚未获得删除人工创建仪表盘内容的权限。')
    && aiAssistantPanel.includes("new Set(['insert-widget', 'insert-recommended-widgets', 'delete-dashboard'])"),
);
check(
  'agent-source-and-view-permission-boundary',
  !/kind === ['\"](?:delete-source|import-file|overwrite-source)['\"]/.test(agentActionExecutor)
    && !aiAssistantPanel.includes("new Set(['copy-view'")
    && settingsPanel.includes('并可删除或覆盖人工导入的数据源；视图不受此设置限制。'),
);
check(
  'relationship-library-and-trial-disclosure',
  relationship.includes('const [showRelationshipTrial, setShowRelationshipTrial]')
    && relationship.includes('{!showRelationshipTrial && showRelationshipGraph && <RelationshipGraphView')
    && relationship.includes('onAnalyze={openRelationshipTrialWorkspace}')
    && relationship.includes('createPortal(')
    && relationship.includes('<RelationshipNavigator')
    && relationshipGraph.includes('relationship-two-pane-workbench')
    && assetPanel.includes('className="relationship-asset-navigator-host"')
    && !assetPanel.includes('<strong>关联图</strong>')
    && !/relationship-two-pane-workbench[\s\S]*?<aside className="relationship-navigator"/.test(relationshipGraph)
    && relationshipGraph.includes('RelationshipValidationHistory')
    && relationshipGraph.includes('disabled={!selectedEdge.enabled || selectedEdge.validationState !== \'validated\'}')
    && relationship.includes('{showRelationshipTrial && canBuildAnalyticalRelationship && (')
    && relationship.includes('relationship-trial-workspace')
    && relationship.includes('返回关联概览')
    && !relationship.includes('showRelationshipWorkbench')
    && !relationship.includes('relationship-workbench-launcher')
    && !relationship.includes('relationship-layout'),
);
check(
  'relationship-graph-editor-routing',
  relationship.includes('onLoadEdge={openCanvasRelationshipEdge}')
    && relationship.includes('onSaveEdge={openCanvasRelationshipEdge}')
    && /function openCanvasRelationshipEdge[\s\S]*?loadRelationshipEdge\(edge\)[\s\S]*?setShowTalentRelationshipBuilder\(true\)/.test(relationship)
    && /function openCanvasDraftConnection[\s\S]*?createRelationshipDraftFromCanvas\(connection, !drawing\)[\s\S]*?setTalentDraftConnection\(/.test(relationship)
    && !relationship.includes('saveRelationshipEdge')
    && relationshipGraph.includes('onSaveEdge: (edge: RelationshipGraphEdge) => void;')
    && relationshipGraph.includes('onClick={() => onSaveEdge(selectedEdge)}'),
);
check(
  'relationship-centered-editor-modal',
  relationship.includes('function openRelationshipCreateDialog()')
    && relationship.includes('openEditor: openRelationshipEditor')
    && relationship.includes('modalClassName={`relationship-create-dialog')
    && relationship.includes('ariaLabel={relationshipDialogTitle}')
    && relationship.includes('onClick={openRelationshipCreateDialog}>新建关联</Button>')
    && relationship.includes('onLoadEdge={openCanvasRelationshipEdge}')
    && /function openCanvasRelationshipEdge[\s\S]*?setShowRelationshipCreateDialog\(false\)[\s\S]*?setShowTalentRelationshipBuilder\(true\)/.test(relationship)
    && !relationship.includes('onClick={openRelationshipCreateDialog}>手动新建</Button>')
    && styles.includes('.app-modal.relationship-create-dialog'),
);
check(
  'relationship-selects-follow-configured-theme',
  styles.includes('.relationship-create-dialog select option')
    && styles.includes('html[data-bi-theme-mode="light"] .relationship-create-dialog select { color-scheme: light; }')
    && styles.includes('html[data-bi-theme-mode="dark"] .relationship-create-dialog select { color-scheme: dark; }')
    && styles.includes('html[data-bi-theme-mode="light"] #app-dialog-root { color-scheme: light; }')
    && styles.includes('html[data-bi-theme-mode="dark"] #app-dialog-root { color-scheme: dark; }')
    && styles.includes('html[data-bi-theme-mode] #app-dialog-root *::-webkit-scrollbar-thumb,')
    && styles.includes('html[data-bi-theme-mode] #app-dialog-root *::-webkit-scrollbar-thumb:hover,')
    && shellStyles.includes('#app-dialog-root *::-webkit-scrollbar,'),
);
check(
  'relationship-preview-modal-layout',
  relationship.includes("${preview ? ' has-preview' : ''}")
    && styles.includes('.app-modal.relationship-create-dialog.has-preview { width: min(1080px, calc(var(--bi-viewport-width) - 32px)); }')
    && styles.includes('.relationship-create-dialog .app-modal-body { grid-template-columns: minmax(0, 1fr);')
    && styles.includes('.relationship-create-dialog .app-modal-body > * { min-width: 0; }'),
);
check(
  'relationship-unified-save-lock',
  relationship.includes('const relationshipSaveLockRef = useRef(false);')
    && relationship.includes('async function runRelationshipSave(operation: () => Promise<boolean>)')
    && relationship.includes('if (relationshipSaveLockRef.current) return;')
    && relationship.includes('relationshipSaveLockRef.current = true;')
    && relationship.includes('setRelationshipCreateSaving(true);')
    && relationship.includes('if (await operation()) {')
    && relationship.includes('setShowRelationshipCreateDialog(false);')
    && relationship.includes('relationshipSaveLockRef.current = false;')
    && relationship.includes('setRelationshipCreateSaving(false);')
    && relationship.includes('const saveRelationshipEditorDraft = () => runRelationshipSave(submitRelationship);')
    && relationship.includes('const saveRelationshipEditorAsNew = () => runRelationshipSave(saveRelationshipAsNew);')
    && relationship.includes('const saveRelationshipEditorMigration = () => runRelationshipSave(migrateRelationshipWidgets);')
    && relationship.includes('busy={previewLoading || relationshipCreateSaving}')
    && relationship.includes('onSaveAsNew={() => void saveRelationshipEditorAsNew()}')
    && relationship.includes('onMigrateWidgets={() => void saveRelationshipEditorMigration()}'),
);
check(
  'blank-workspace-real-counts',
  workflowWorkspace.includes('const dashboardCount = payload.config.dashboards.length;')
    && dashboardModel.includes('if (!firstTable) return [];')
    && dashboardModel.includes("if (!includeStarters || !dashboardPage || dashboardKey !== 'default')")
    && app.includes("area === 'dashboards' && payload.config.dashboards.length === 0")
    && app.includes('title="暂无仪表盘"')
    && app.includes("data.config.dashboards?.[0]?.key ?? ''")
    && !app.includes("nextPayload.config.dashboards?.[0]?.key ?? 'default'")
    && !agentDashboardActionExecutor.includes("context.activeDashboardKey ?? 'default'")
    && agentDashboardActionExecutor.includes('const targetDashboard = requireDashboard(context, dashboardKey);')
    && /if \(kind === 'show-recommendations'\)[\s\S]*?requireDashboard\(context, dashboardKey\);[\s\S]*?if \(kind !== 'delete-dashboard'/.test(agentDashboardActionExecutor)
    && !dashboardExport.includes('if not config["dashboards"]:')
    && dashboardSchema.includes('if row or legacy_default_widgets_exist:')
    && !analysisMatching.includes('dashboards.insert(0, {"key": "default"'),
);
check(
  'empty-state-recovery-actions',
  assetPanel.includes("hasSearch ? '没有匹配的数据源' : '暂无数据源'")
    && assetPanel.includes('导入 CSV 或 Excel 工作簿，开始分析。')
    && app.includes('title="暂无数据源"')
    && app.includes("actionLabel={isViewer ? undefined : '导入数据源'}")
    && app.includes("onAction={isViewer ? undefined : () => createAsset('views')}")
    && relationship.includes('{!readOnly && <Button theme="solid" onClick={onImport}>导入数据源</Button>}')
    && !app.includes('已打开关联，可填写后保存关系'),
);
check(
  'connector-scope-and-validation',
  connectorConfig.includes("useState('draft')")
    && connectorConfig.includes('disabled={saveBusy || Boolean(draftIssue)}')
    && connectorConfig.includes('ERP、API 和数据库接入暂未开放。')
    && !connectorConfig.includes('JushuitanRpaPanel')
    && !connectorConfig.includes('file / local'),
);
check(
  'product-terminology-and-file-types',
  workspaceNavigation.includes("connectors: '建模'")
    && workspaceNavigation.includes("connectors: '关联建模'")
    && workspaceNavigation.includes('AREA_NAV_LABELS')
    && workspaceNavigation.includes('AREA_PAGE_TITLES')
    && appNavigationRail.includes('AREA_NAV_LABELS')
    && appTopbar.includes('AREA_PAGE_TITLES')
    && relationshipGraph.includes('<span>关系列表</span>')
    && relationshipGraph.includes('aria-label="搜索关系列表"')
    && relationshipGraph.includes('aria-label="关系列表筛选"')
    && relationshipGraph.includes('<span>关系画布</span>')
    && relationshipGraph.includes('关系图（简图）')
    && talentRelationship.includes('达人ID是唯一关联键')
    && talentManagement.includes('视频账号仅保存在本系统，不回写抖音')
    && talentImportDialog.includes('选择 CSV / Excel 工作簿')
    && tableImportPanel.includes('选择单个 CSV / Excel 工作簿')
    && tableImportPanel.includes('选择多个 CSV / Excel 工作簿')
    && /\.import-upload-methods\s*\{[\s\S]*?grid-template-columns:\s*minmax\(0, 1fr\);[\s\S]*?gap:\s*16px;/.test(importStyles)
    && /\.import-upload-methods\s*>\s*\.upload-box\s*\{[\s\S]*?border:\s*1px dashed var\(--bi-accent-border\) !important;/.test(importStyles)
    && !/\.folder-upload-option\s*\{[\s\S]*?grid-column:/.test(importStyles)
    && ![app, settingsPanel, dashboardEditor, dashboardEditorController, dashboardEditorChrome, widgetDisplaySections, viewSourceDialogs, talentRelationship].some((source) => /SQL|SQLite|\bRPA\b|\bJOIN\b|12 栅格|拉伸模式/.test(source)),
);
check(
  'talent-table-mobile-affordance',
  talentMapTable.includes('talent-table-scroll-hint')
    && talentMapTable.includes('role="region"')
    && talentMapTable.includes('tabIndex={0}')
    && talentMapTable.includes('可左右滚动查看完整字段'),
);
check('system-status-composite-relationship-display', systemStatusPanel.includes("fieldMappings.map") && systemStatusPanel.includes("join('；')") && systemStatusPanel.includes('relationshipJoinTypeLabel') && !systemStatusPanel.includes('fieldMappings[0]'));
check('relationship-delete-composite-display', metadataDialogs.includes('fieldMappings') && metadataDialogs.includes("join('；')") && metadataDialogs.includes('relationshipJoinTypeLabel') && !metadataDialogs.includes('fieldMappings[0]'));
check('system-status-mobile-tag-fit', styles.includes('.status-hero > .semi-tag') && styles.includes('min-width: max-content') && styles.includes('flex: 0 0 auto'));
check('app-panel-boundary', /export const \[LazyAppPanelBody, preloadAppPanelBody\] = lazyWithPreload\(\s*\(\) => import\('\.\/AppPanelBody'\)/.test(appLazyModules) && app.includes('<LazyAppPanelBody') && !app.includes('function PanelBody(') && panelBody.includes('export function PanelBody('));
check(
  'dashboard-filter-panel-boundary',
  panelBody.includes("const LazyDashboardFilterPanel = lazy(async () =>")
    && panelBody.includes("await import('./DashboardFilterPanel')")
    && panelBody.includes('<LazyDashboardFilterPanel')
    && !panelBody.includes('function getQuickDateRange(')
    && dashboardFilterPanel.includes('export function DashboardFilterPanel(')
    && dashboardFilterPanel.includes('scope: \'dashboard\' | \'table\''),
);
check(
  'table-import-panel-boundary',
  panelBody.includes("const LazyTableImportPanel = lazy(async () =>")
    && panelBody.includes("await import('./TableImportPanel')")
    && panelBody.includes('<LazyTableImportPanel')
    && !panelBody.includes('async function submitImport()')
    && tableImportPanel.includes('export function TableImportPanel(')
    && tableImportPanel.includes('const importTask = usePersistentImportTask()')
    && tableImportPanel.includes('预演检测（不写入）')
    && tableImportPanel.includes("previewMatchesCurrentSpec ? '按预演结果导入' : '直接导入'"),
);
check(
  'table-import-error-global-feedback',
  tableImportPanel.includes("Toast.warning(`导入结果尚未确认：${importTask.error}`)")
    && tableImportPanel.includes('Toast.error(importTask.error)')
    && importStyles.includes('.import-global-error {')
    && /\.import-global-error \{[\s\S]*?position:\s*sticky;[\s\S]*?top:\s*8px;[\s\S]*?z-index:\s*20;/.test(importStyles),
);
check(
  'table-import-complete-visible-receipt',
  ['导入前', '读取', '新增', '覆盖 / 补齐', '跳过', '拒绝', '匹配冲突', '导入后']
    .every((label) => importTaskReceipt.includes(`'${label}'`))
    && ['事务状态', '审计事件', '后处理'].every((label) => importTaskReceipt.includes(`['${label}',`))
    && importTaskReceipt.includes('metrics.map(([label, value, unit])')
    && importTaskReceipt.includes('summary.map(([label, value])')
    && importTaskReceipt.includes('业务数据与审计已提交')
    && importStyles.includes('repeat(auto-fit, minmax(112px, 1fr))'),
);
check(
  'connector-import-entry-boundary',
  tableImportPanel.includes('role="tablist"')
    && tableImportPanel.includes('上传文件')
    && tableImportPanel.includes('连接器')
    && panelBody.includes('connectorActions={connector}')
    && assetPanel.includes('上传文件或配置连接器')
    && !assetPanel.includes('connectors.map')
    && !relationship.includes('ConnectorConfigSection')
    && !relationship.includes('onSaveConnector')
    && connectorConfig.includes("type: 'file'")
    && connectorConfig.includes("schedule: { mode: 'manual' }")
    && connectorConfig.includes('connector.capabilities.configurable')
    && connectorConfig.includes('connector.capabilities.executable')
    && !connectorConfig.includes('CONNECTOR_TYPE_OPTIONS')
    && !connectorConfig.includes('value="daily"')
    && !connectorConfig.includes('value="hourly"'),
);
check(
  'dashboard-editor-chrome-boundary',
  dashboardEditor.includes("from './DashboardEditorChrome'")
    && dashboardEditor.includes('<DashboardEditorToolbar')
    && dashboardEditor.includes('<DashboardCanvasHeader')
    && dashboardEditor.includes('<DashboardGlobalFilterStrip')
    && dashboardEditorChrome.includes('export function DashboardEditorToolbar(')
    && dashboardEditorChrome.includes('export function DashboardCanvasHeader(')
    && dashboardEditorChrome.includes('export function DashboardGlobalFilterStrip(')
    && dashboardEditorChrome.includes("lazy(() => import('./DashboardVersionHistory'))")
    && !dashboardEditor.includes('className="toolbar-actions"'),
);
check(
  'workspace-context-strip-standard',
  workspaceContextStrip.includes('export function WorkspaceContextStrip(')
    && workspaceContextStrip.includes('className="workspace-context-summary"')
    && viewWorkspace.includes('<WorkspaceContextStrip')
    && pivotViewWorkspace.includes('<WorkspaceContextStrip')
    && workflowWorkspace.includes('<WorkspaceContextStrip')
    && sourceWorkspace.includes('<WorkspaceContextStrip')
    && relationship.includes('<WorkspaceContextStrip')
    && dashboardEditorChrome.includes('<WorkspaceContextStrip')
    && dashboardEditor.indexOf('<DashboardCanvasHeader') < dashboardEditor.indexOf('className={editorContentClassName}')
    && workspaceStyles.includes('.workspace-context-strip {')
    && workspaceStyles.includes('min-width: 0; min-height: 52px; padding: 8px 16px;'),
);
check(
  'dashboard-editor-controller-boundary',
  dashboardEditor.includes("from './useDashboardEditorController'")
    && dashboardEditor.includes('useDashboardEditorController({')
    && dashboardEditor.includes('onDragStop={onLayoutCommit}')
    && dashboardEditorController.includes('export function useDashboardEditorController(')
    && dashboardEditorController.includes('const exportCountQuery = useTableQueryResult(')
    && dashboardEditor.includes('dashboardDirty={dashboardDirty}')
    && dashboardEditor.includes('onSave={saveDashboard}'),
);
check(
  'dashboard-drilldown-panel-boundary',
  !dashboardEditor.includes('function saveDrilldownAsView()')
    && dashboardDrilldown.includes('} = usePaginatedTableQuery('),
);
check(
  'widget-display-sections-boundary',
  widgetProperties.includes("import { DashboardWidgetAdvancedSettings } from './DashboardWidgetAdvancedSettings'")
    && widgetProperties.includes('<DashboardWidgetAdvancedSettings')
    && widgetProperties.includes('useMetadataActionChannel(resetFormulaAction)')
    && widgetAdvancedSettings.includes("import { DashboardWidgetDisplaySections } from './DashboardWidgetDisplaySections'")
    && widgetAdvancedSettings.includes('<DashboardWidgetDisplaySections')
    && widgetAdvancedSettings.includes('inspector-advanced-settings')
    && widgetDisplaySections.includes('export function DashboardWidgetDisplaySections(')
    && widgetDisplaySections.includes('展示方式')
    && widgetDisplaySections.includes('排序与限制')
    && widgetDisplaySections.includes('样式')
    && widgetDisplaySections.includes('交互')
    && !widgetDisplaySections.includes('useLatestRequest(')
    && !widgetDisplaySections.includes('previewFormula(')
    && !widgetDisplaySections.includes('suggestFormula('),
);
check(
  'widget-properties-panel-boundary',
  !dashboardInspector.includes('async function previewWidgetFormula()')
    && widgetProperties.includes('useMetadataActionChannel(resetFormulaAction)'),
);
check(
  'dashboard-field-picker-progressive-disclosure',
    fieldPicker.includes('progressiveDisclosure = true')
    && fieldPicker.includes("className={`field-picker-group field-picker-group-disclosure${isOpen ? ' open' : ''}`}")
    && fieldPicker.includes('className="field-picker-group-toggle"')
    && fieldPicker.includes('aria-expanded={isOpen}')
    && fieldPicker.includes('aria-controls={contentId}')
    && fieldPicker.includes("const selectedGroupTitle = groups.find((group) => group.fields.includes(value ?? ''))?.title")
    && fieldPicker.includes('if (!progressiveDisclosure || !selectedGroupTitle || searchActiveRef.current) return;')
    && fieldPicker.includes('if (current.has(selectedGroupTitle)) return current;')
    && fieldPicker.includes('onClick={() => toggleExpandedGroup(group.title)}')
    && fieldPicker.includes('aria-pressed={value === field}')
    && fieldPicker.includes('fields: measureColumns')
    && dashboardModel.includes('.filter((column) => !isIdentifierColumn(column))')
    && fieldPicker.includes('progressiveDisclosure={false}')
    && dashboardEditorStyles.includes('outline: 2px solid var(--bi-accent-border) !important'),
);
check(
  'formula-management-panel-boundary',
  !panelBody.includes('function buildFormulaTemplate(')
    && formulaManagementPanel.includes('export default function FormulaManagementPanel(')
    && formulaManagementPanel.includes('const formulaRequest = useLatestRequest()'),
);
check(
  'formula-usage-indexed-once-per-workspace',
  formulaManagementPanel.includes('const usageIndex = useMemo(() => buildFormulaUsageIndex(payload), [payload]);')
    && formulaManagementPanel.includes('usageIndex={usageIndex}')
    && formulaUsageIndex.includes('export function buildFormulaUsageIndex(payload: DashboardDataPayload)')
    && formulaUsageIndex.includes('getCalculatedFieldUsage(index: FormulaUsageIndex')
    && formulaUsageIndex.includes('getMetricFormulaUsage(index: FormulaUsageIndex')
    && (formulaUsageIndex.match(/JSON\.stringify\(config\)/g) ?? []).length === 1
    && !formulaCatalogLists.includes('getCalculatedFieldUsage(payload, field)')
    && !formulaCatalogLists.includes('getMetricFormulaUsage(payload, metric)'),
);
check(
  'formula-and-addon-field-terminology',
  formulaManagementPanel.includes('<div className="sheet-banner">{FORMULA_MANAGEMENT_COPY.boundary}</div>')
    && /renderTabList\('formula-scope',\s*'指标口径类型',\s*\[\['row', '附加字段'\], \['metric', '公式计算'\]\],\s*extensionTab,\s*setExtensionTab,\s*'extension-field-tabs'\)/.test(formulaManagementPanel)
    && formulaCatalogLists.includes('当前数据源暂无附加字段')
    && formulaCatalogLists.includes('当前数据源暂无公式计算')
    && formulaEditorDialog.includes("editor.scope === 'row' ? '附加字段' : '公式计算'")
    && fieldPicker.includes("title: '附加字段'")
    && sourceWorkspace.includes('<SourceQualityWorkbench')
    && sourceQualityWorkbench.includes('附加字段')
    && viewWorkspace.includes('<em>附加</em>')
    && dashboardWidgetCard.includes('公式计算 · ${selectedFormulaMetric.name}')
    && !formulaManagementPanel.includes('聚合指标')
    && !formulaCatalogLists.includes('聚合指标')
    && !viewWorkspace.includes('<em>计算</em>'),
);
check('app-lifecycle-boundaries', !app.includes("window.addEventListener('popstate'") && !app.includes("document.addEventListener('visibilitychange'"));
check(
  'metadata-actions-boundary',
  app.includes("import { useMetadataActions } from './useMetadataActions'")
    && app.includes('useMetadataActions({')
    && !app.includes('async function saveRelationship(')
    && !app.includes('async function confirmDeleteImportJob(')
    && metadataActions.includes('export function useMetadataActions(')
    && metadataActions.includes('run: runConfigAction')
    && metadataActions.includes('useMetadataActionChannel(resetMetadataBusyStates)')
    && metadataActions.includes('const beginDashboardDataRequest = useCallback(')
    && metadataActions.includes('const refreshDashboardDataOnly = useCallback(async (scope?: WorkspaceRequestScope) =>'),
);
check(
  'talent-mutation-operation-keys',
  talentApi.includes("headers.set('X-BI-Operation-Key', options.operationKey)")
    && talentCleanupDialog.includes('operationKey: lease.operationKey')
    && talentManagement.includes('syncDouyinTalentMap(talentIds, { signal: lease.controller.signal, operationKey: lease.operationKey })')
    && talentCleanupDialog.includes('finishMutation(lease, outcome)')
    && api.includes("headers.set('X-BI-Operation-Key', options.operationKey)"),
);
check(
  'agent-write-operation-keys',
  agentActionExecutor.includes("const operationKey = String(action.operationKey ?? action.id ?? '');")
    && /submit\(\{ signal: lease\.controller\.signal, requestScope, operationKey \}, isCurrent\)/.test(agentActionExecutor)
    && /runMutation\(configRequest, \(options\) => saveCalculatedFormula\([\s\S]*?\}, options\), setPayload\)/.test(agentActionExecutor)
    && /runMutation\(configRequest, \(options\) => deleteCalculatedFormula\(tableKey, fieldKey, options\), setPayload\)/.test(agentActionExecutor)
    && /runMutation\(context\.dashboardRequest, \(options\) => saveDashboardModules\([\s\S]*?actionLogKey: options\.operationKey,[\s\S]*?\}, options\)/.test(agentDashboardActionExecutor)
    && /runMutation\(context\.dashboardRequest,\s*\(options\) => updateDashboardConfig\(dashboardKey, \{ action: 'delete', expectedDashboardRevision: targetDashboard\.templateRevision \?\? '' \}, options\)/.test(agentDashboardActionExecutor)
    && /saveCalculatedFormula\([\s\S]*?options:\s*[^=\n]+ = \{\}[\s\S]*?postJson\([\s\S]*?, options\);/.test(formulaApi),
);
check(
  'talent-change-count-linear',
  talentManagement.includes('const talentOriginalById = useMemo(() => new Map(')
    && talentManagement.includes('talentOriginalById.get(')
    && !talentManagement.includes('talentOriginal.find('),
);
check(
  'disclosure-native-button-semantics',
  !disclosureMenu.includes('role="menu"')
    && ![appNavigationRail, appTopbar, sourceWorkspace, viewWorkspace, pivotViewWorkspace, dashboardEditorChrome].join('\n').includes('role="menuitem"')
    && disclosureMenu.includes("event.target.closest('button:not(:disabled)')")
    && disclosureMenu.includes("if (event.key === 'Escape' && detailsRef.current?.open)")
    && disclosureMenu.includes('if (restoreFocus) summaryRef.current?.focus()')
    && !disclosureMenu.includes("['Enter', ' '].includes(event.key)")
    && !disclosureMenu.includes('requestAnimationFrame'),
);
check(
  'workspace-more-menu-narrow-collision-guard',
  /@container bi-viewport \(max-width: 900px\)[\s\S]*?\.workspace-toolbar \.topbar-more-menu > div \{[\s\S]*?left: 0;[\s\S]*?right: auto;[\s\S]*?max-width: calc\(var\(--bi-viewport-width\) - 24px\);/.test(responsiveStyles),
);
check(
  'dashboard-header-grid-semantics',
  dashboardEditorChrome.includes("{ label: '网格', value: `${DASHBOARD_GRID_COLUMNS} 列` }")
    && dashboardEditor.includes('gridConfig={{ cols: DASHBOARD_GRID_COLUMNS,')
    && dashboardEditorChrome.includes("{ label: '模式', value: editMode ? '编辑' : '预览' }"),
);
check(
  'dashboard-layer-copy-distinguishes-duplicates',
  dashboardInspector.includes('widgets.map((widget, index) =>')
    && dashboardInspector.includes('第 {index + 1} 层 · {WIDGET_NAME[widget.type]}')
    && dashboardInspector.includes('getDashboardWidgetSourceSummary(payload, widget).label'),
);
check(
  'dashboard-recommendation-evidence-wraps-long-fields',
  /\.recommendation-evidence small \{[\s\S]*?min-width: 0;[\s\S]*?max-width: 100%;[\s\S]*?overflow-wrap: anywhere;[\s\S]*?white-space: normal;/.test(dashboardEditorStyles),
);
check(
  'dashboard-chart-theme-refresh-contract',
  app.includes('themeRevision={themeRevision}')
    && dashboardEditor.includes('themeRevision: number;')
    && dashboardEditor.includes('themeRevision={themeRevision}')
    && dashboardWidgetCard.includes('themeRevision: number;')
    && dashboardWidgetCard.includes('<DashboardRelationshipWidgetCard {...props} />')
    && dashboardWidgetCard.includes('<TableWidgetCard {...props} />')
    && dashboardWidgetCard.includes('selectedFormulaMetric?.name, themeRevision, widget]')
    && dashboardRelationshipWidgetCard.includes('[chartRows, metricLabel, rate, themeRevision, widget]')
    && charting.includes("readCssToken('--bi-success', '#15803d')")
    && charting.includes("readCssToken('--bi-danger', '#dc2626')")
    && !charting.includes("color: '#16a34a'")
    && !charting.includes("color: '#dc2626'"),
);
check(
  'dashboard-panel-resize-frame-contract',
  dashboardCanvasLifecycle.includes('window.requestAnimationFrame(() => {')
    && dashboardCanvasLifecycle.includes('}, [activeDashboardKey, selectedWidgetId]);')
    && !dashboardCanvasLifecycle.includes('[activeDashboardKey, gridWidth'),
);
check(
  'dashboard-export-edit-context-boundary',
  dashboardEditorChrome.includes('const exportLabel = exportUnavailableReason ? `${exportActionLabel}，${exportUnavailableReason}` : exportActionLabel')
    && dashboardEditorChrome.includes('disabled={exportingDashboard || Boolean(exportUnavailableReason)}')
    && dashboardEditorChrome.includes('<span>{exportLabel}</span>')
    && dashboardEditor.includes('exportWidget: selectedWidget')
    && !dashboardEditor.includes('?? widgets[0]')
    && !dashboardEditorChrome.includes('导出仪表盘数据'),
);
check(
  'dashboard-inspector-tabpanels-persist',
  ['components', 'properties', 'layers', 'data'].every((key) => (
    dashboardInspector.includes(`id="dashboard-inspector-panel-${key}"`)
      && dashboardInspector.includes(`hidden={tab !== '${key}'}`)
      && dashboardInspector.includes(`{tab === '${key}' && (`)
  )),
);
check(
  'disclosure-disabled-action-style',
  productStyles.includes('.topbar-more-menu > div button:hover:not(:disabled)')
    && productStyles.includes('.topbar-more-menu > div button:disabled { opacity: .52; cursor: default; }'),
);

const result = { ok: checks.every((item) => item.passed), checks };
console.log(JSON.stringify(result, null, 2));
if (!result.ok) process.exitCode = 1;
