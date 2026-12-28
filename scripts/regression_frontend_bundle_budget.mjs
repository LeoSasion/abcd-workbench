import fs from 'fs';
import path from 'path';
import zlib from 'zlib';
import { fileURLToPath } from 'url';
import { assert, assertFiniteBudgets } from './lib/regression_assertions.mjs';
import { localModuleScriptPaths } from './lib/frontend_entries.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const distRoot = path.join(projectRoot, 'frontend', 'dist');

const KB = 1024;
// Reviewed baseline includes the persistent one-upload import workflow, durable task receipt,
// optional preview/commit path, resilient import feedback, replace-schema confirmation report,
// explicit archive/restore confirmation, dashboard recommendations, lazy recovery routes,
// the manual whole-table duplicate health dialog, and confirmed first-workspace multi-file import.
// Field equivalence and its editor are loaded on demand. The reviewed addition is bounded below.
// The schema report and import styles are deferred chunks with their own ceilings. The 2026-08-16 baseline also
// includes source-bound filter rules, explicit widget targeting, and the portaled interactive-filter controls.
// The 2026-08-27 security baseline adds exact-name workspace deletion with durable replay proofs and
// server-frozen, receipt-verified WebAgent execution/recovery. Preserve the tight gzip and feature-specific
// ceilings below; the adjusted totals retain only about 0.1% headroom over the reviewed build.
const budgets = {
  // Shared switch and navigation live in the shell. Studio screens and CSS have separate ceilings.
  // 店铺拆解按需加载，视图查询与导出共用搜索范围校验，主入口收紧。
  // 工作流按导航意图加载，独立限制其样式、依赖检查和共享的透视导出校验。
  // 仅载入 Semi 基础主题和所用组件的样式。原表预览和检查详情分别延迟加载。
  // 复现核对和跟进分块均按需加载，主包限额不变。
  // 双口径驾驶舱与方法预演随日常复盘加载，主入口预算保持不变。
  // 两套界面共用视图草稿恢复和过期查询保护，锁定依赖下实测约 3134 / 903 KiB。
  // 订单和售后临时复盘、合并差异及多文件更新均由功能面板按需加载，另限新增分块。
  // 变化分解和按对象复盘分别随 DailyReview 和 ReviewFollowup 加载，主包上限保持不变。
  // P7 历史、回查、计划核对及执行登记分块单独限制。实测约 3235 / 949.2 KiB，主包限额不变。
  // P8 续做、查原任务、结案查询和交接说明按需加载。主包上限保持不变。
  // P9 覆盖核对随批次面板加载，交接包按下载请求加载。入口上限保持不变。
  // P10 双版合计约 3288.1 / 973.5 KiB。补单核对和交接包延迟载入，首屏上限不变。
  totalRawKB: Number(process.env.BI_BUNDLE_TOTAL_RAW_KB || 3290),
  totalGzipKB: Number(process.env.BI_BUNDLE_TOTAL_GZIP_KB || 974.5),
  largestAssetRawKB: Number(process.env.BI_BUNDLE_LARGEST_ASSET_RAW_KB || 700),
  // 普通保存和管理动作的版本校验在主包，冲突选择留在按需弹窗。
  appJsRawKB: Number(process.env.BI_BUNDLE_APP_JS_RAW_KB || 131.25),
  workspaceSwitcherRawKB: Number(process.env.BI_BUNDLE_WORKSPACE_SWITCHER_RAW_KB || 25),
  workspaceRecoveryPanelRawKB: Number(process.env.BI_BUNDLE_WORKSPACE_RECOVERY_PANEL_RAW_KB || 13.25),
  workspaceRecoveryCssRawKB: Number(process.env.BI_BUNDLE_WORKSPACE_RECOVERY_CSS_RAW_KB || 5),
  workspaceAccessRecoveryRawKB: Number(process.env.BI_BUNDLE_WORKSPACE_ACCESS_RECOVERY_RAW_KB || 3.25),
  tabKeyboardNavigationRawKB: Number(process.env.BI_BUNDLE_TAB_KEYBOARD_NAVIGATION_RAW_KB || 0.85),
  appPanelBodyRawKB: Number(process.env.BI_BUNDLE_APP_PANEL_BODY_RAW_KB || 5),
  aiAssistantPanelRawKB: Number(process.env.BI_BUNDLE_AI_ASSISTANT_PANEL_RAW_KB || 49),
  agentActionModelRawKB: Number(process.env.BI_BUNDLE_AGENT_ACTION_MODEL_RAW_KB || 14),
  agentActionExecutorRawKB: Number(process.env.BI_BUNDLE_AGENT_ACTION_EXECUTOR_RAW_KB || 18.5),
  appUtilityPanelsRawKB: Number(process.env.BI_BUNDLE_APP_UTILITY_PANELS_RAW_KB || 50),
  appPanelRouteRawKB: Number(process.env.BI_BUNDLE_APP_PANEL_ROUTE_RAW_KB || 63.5),
  agentExecutionRouteRawKB: Number(process.env.BI_BUNDLE_AGENT_EXECUTION_ROUTE_RAW_KB || 82),
  tableImportPanelRawKB: Number(process.env.BI_BUNDLE_TABLE_IMPORT_PANEL_RAW_KB || 29),
  // Lazy batch flow includes grouped confirmation and the per-file fallback.
  batchImportFlowRawKB: Number(process.env.BI_BUNDLE_BATCH_IMPORT_FLOW_RAW_KB || 24.75),
  importTaskReceiptRawKB: Number(process.env.BI_BUNDLE_IMPORT_TASK_RECEIPT_RAW_KB || 8.5),
  importStylesRawKB: Number(process.env.BI_BUNDLE_IMPORT_STYLES_RAW_KB || 14.125),
  dashboardFilterPanelRawKB: Number(process.env.BI_BUNDLE_DASHBOARD_FILTER_PANEL_RAW_KB || 12.25),
  formulaManagementPanelRawKB: Number(process.env.BI_BUNDLE_FORMULA_MANAGEMENT_PANEL_RAW_KB || 27),
  dashboardEditorRawKB: Number(process.env.BI_BUNDLE_DASHBOARD_EDITOR_RAW_KB || 82),
  widgetPropertiesRawKB: Number(process.env.BI_BUNDLE_WIDGET_PROPERTIES_RAW_KB || 29.375),
  dashboardDrilldownRawKB: Number(process.env.BI_BUNDLE_DASHBOARD_DRILLDOWN_RAW_KB || 8.375),
  relationshipWorkspaceRawKB: Number(process.env.BI_BUNDLE_RELATIONSHIP_WORKSPACE_RAW_KB || 74),
  appCssRawKB: Number(process.env.BI_BUNDLE_APP_CSS_RAW_KB || 473),
  lazyWorkspaceRawKB: Number(process.env.BI_BUNDLE_LAZY_WORKSPACE_RAW_KB || 72),
  viewWorkspaceRawKB: Number(process.env.BI_BUNDLE_VIEW_WORKSPACE_RAW_KB || 43.5),
  pivotQueryRawKB: Number(process.env.BI_BUNDLE_PIVOT_QUERY_RAW_KB || 7),
  echartsRawKB: Number(process.env.BI_BUNDLE_ECHARTS_RAW_KB || 600),
  echartsAdvancedRawKB: Number(process.env.BI_BUNDLE_ECHARTS_ADVANCED_RAW_KB || 120),
  semiCssRawKB: Number(process.env.BI_BUNDLE_SEMI_CSS_RAW_KB || 180),
};
assertFiniteBudgets(budgets);

function toPosix(relativePath) {
  return relativePath.replace(/\\/g, '/');
}

function walk(dir, result = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const fullPath = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(fullPath, result);
    else if (entry.isFile()) result.push(fullPath);
  }
  return result;
}

function findAsset(assets, matcher) {
  return assets.find((asset) => matcher(asset.relativePath));
}

function appEntryBudget(assets, indexHtml) {
  const paths = [...new Set(localModuleScriptPaths(indexHtml).map((pathname) => pathname.slice(1)))];
  if (!paths.length) return { actualKB: Infinity, asset: 'missing app js entry in index.html' };
  let bytes = 0;
  for (const entry of paths) {
    const asset = assets.find(({ relativePath }) => relativePath === entry);
    if (!asset || !/\.m?js$/.test(entry)) {
      return { actualKB: Infinity, asset: `missing app js asset (${entry})` };
    }
    bytes += asset.rawBytes;
  }
  return { actualKB: bytes / KB, asset: paths.join(' + ') };
}

const entryFixtureAssets = [
  { relativePath: 'assets/index-old.js', rawBytes: 1 },
  { relativePath: 'assets/main.js', rawBytes: 2 * KB },
  { relativePath: 'assets/startup.js', rawBytes: KB },
];
const entryFixtureHtml = `
  <!-- <script type="module" src="/assets/index-old.js"></script> -->
  <template><script type="module" src="/assets/index-old.js"></script></template>
  <div data-sample='<script type="module" src="/assets/index-old.js"></script>'></div>
  <style>span::before { content: '<script type="module" src="/assets/index-old.js"></script>'; }</style>
  <script>const sample = '<!-- <script type="module" src="/assets/index-old.js">';</script>
  <script type=module src=./assets/main.js?v=build#app src="/assets/index-old.js"></script>
  <script type="module" src="/assets/startup.js" vite-ignore></script>
  <script type="module" src="https://external.invalid/sample.js"></script>
  <!-- End of fixture. -->`;
const entryFixture = appEntryBudget(entryFixtureAssets, entryFixtureHtml);
assert(entryFixture.actualKB === 3 && entryFixture.asset === 'assets/main.js + assets/startup.js',
  'App budget must include real local module entries and ignore old assets or script examples.');
assert(localModuleScriptPaths(entryFixtureHtml, { skipViteIgnored: true }).join() === '/assets/main.js',
  'Source entry checks must honor vite-ignore and use the first HTML attribute value.');
assert(localModuleScriptPaths('<base href="/prefix/"><script type="module" src="./entry.js"></script>').join()
  === '/prefix/entry.js', 'Local script URLs resolve against the active document base.');
assert(appEntryBudget(entryFixtureAssets, '<script type="module" src="/assets/missing.js"></script>').actualKB === Infinity,
  'An absent module entry asset must fail the app budget.');
assert(appEntryBudget(entryFixtureAssets, '<script>/* No module script. */</script>').actualKB === Infinity,
  'An index without a local module entry must fail the app budget.');

assert(fs.existsSync(distRoot), 'frontend/dist does not exist. Run npm run build before bundle budget regression.');

const assets = walk(distRoot).map((fullPath) => {
  const bytes = fs.readFileSync(fullPath);
  return {
    relativePath: toPosix(path.relative(distRoot, fullPath)),
    rawBytes: bytes.length,
    gzipBytes: zlib.gzipSync(bytes).length,
  };
});

assert(assets.length > 0, 'frontend/dist is empty. Run npm run build before bundle budget regression.');

const totalRawBytes = assets.reduce((sum, asset) => sum + asset.rawBytes, 0);
const totalGzipBytes = assets.reduce((sum, asset) => sum + asset.gzipBytes, 0);
const largestAsset = [...assets].sort((a, b) => b.rawBytes - a.rawBytes)[0];
const indexHtml = assets.some(({ relativePath }) => relativePath === 'index.html')
  ? fs.readFileSync(path.join(distRoot, 'index.html'), 'utf8')
  : '';
const appJs = appEntryBudget(assets, indexHtml);
const workspaceSwitcher = findAsset(assets, (file) => /^assets\/WorkspaceSwitcher-[^/]+\.js$/.test(file));
const workspaceRecoveryPanel = findAsset(assets, (file) => /^assets\/WorkspaceRecoveryPanel-[^/]+\.js$/.test(file));
const workspaceRecoveryCss = findAsset(assets, (file) => /^assets\/WorkspaceRecoveryPanel-[^/]+\.css$/.test(file));
const workspaceAccessRecovery = findAsset(assets, (file) => /^assets\/WorkspaceAccessRecovery-[^/]+\.js$/.test(file));
const tabKeyboardNavigation = findAsset(assets, (file) => /^assets\/tabKeyboardNavigation-[^/]+\.js$/.test(file));
const appPanelBody = findAsset(assets, (file) => /^assets\/AppPanelBody-[^/]+\.js$/.test(file));
const aiAssistantPanel = findAsset(assets, (file) => /^assets\/AiAssistantPanel-[^/]+\.js$/.test(file));
const agentActionModel = findAsset(assets, (file) => /^assets\/agentActionModel-[^/]+\.js$/.test(file));
const agentActionExecutor = findAsset(assets, (file) => /^assets\/agentActionExecutor-[^/]+\.js$/.test(file));
const appUtilityPanels = findAsset(assets, (file) => /^assets\/AppUtilityPanels-[^/]+\.js$/.test(file));
const tableImportPanel = findAsset(assets, (file) => /^assets\/TableImportPanel-[^/]+\.js$/.test(file));
const batchImportFlow = findAsset(assets, (file) => /^assets\/BatchImportFlow-[^/]+\.js$/.test(file));
const importTaskReceipt = findAsset(assets, (file) => /^assets\/ImportTaskReceipt-[^/]+\.js$/.test(file));
const importStyles = findAsset(assets, (file) => /^assets\/styles-import-[^/]+\.css$/.test(file));
const dashboardFilterPanel = findAsset(assets, (file) => /^assets\/DashboardFilterPanel-[^/]+\.js$/.test(file));
const formulaManagementPanel = findAsset(assets, (file) => /^assets\/FormulaManagementPanel-[^/]+\.js$/.test(file));
const dashboardEditor = findAsset(assets, (file) => /^assets\/DashboardEditor-[^/]+\.js$/.test(file));
const widgetProperties = findAsset(assets, (file) => /^assets\/DashboardWidgetPropertiesPanel-[^/]+\.js$/.test(file));
const dashboardDrilldown = findAsset(assets, (file) => /^assets\/DashboardDrilldownPanel-[^/]+\.js$/.test(file));
const equivalencePage = findAsset(assets, (file) => /^assets\/FieldEquivalence-[^/]+\.js$/.test(file));
const relationshipEffect = findAsset(assets, (file) => /^assets\/RelationshipEffectDialog-[^/]+\.js$/.test(file));
const relationshipWorkspace = findAsset(assets, (file) => /^assets\/RelationshipWorkspace-[^/]+\.js$/.test(file));
const viewWorkspace = findAsset(assets, (file) => /^assets\/ViewWorkspace-[^/]+\.js$/.test(file));
const pivotQuery = findAsset(assets, (file) => /^assets\/usePivotTableData-[^/]+\.js$/.test(file));
const appCss = findAsset(assets, (file) => /^assets\/index-[^/]+\.css$/.test(file));
const echarts = findAsset(assets, (file) => /^assets\/vendor-echarts-(?!advanced-)[^/]+\.js$/.test(file));
const echartsAdvanced = findAsset(assets, (file) => /^assets\/vendor-echarts-advanced-[^/]+\.js$/.test(file));
const semiCss = findAsset(assets, (file) => /^assets\/vendor-semi-[^/]+\.css$/.test(file));
const lazyWorkspaceChunks = ['SourceWorkspace', 'ViewWorkspace', 'JobsWorkspace'].map((name) => ({
  name,
  asset: findAsset(assets, (file) => new RegExp(`^assets/${name}-[^/]+\\.js$`).test(file)),
}));

const checks = [
  // Cap each new on-demand feature independently of the existing entry budgets.
  ...[['TemplateCoverage', 'js', 4.75], ['TemplateCoverage', 'css', 1.25],
    ['ReviewArchive', 'js', 4.375], ['ReviewPlanChanges', 'js', 7.875], ['ReviewReceipts', 'js', 1.75],
    ['reviewRecoveryApi', 'js', 2.125], ['ReviewFollowup', 'js', 30.5], ['ReviewFollowup', 'css', 1.5],
    ['ReviewEvidence', 'js', 11.125], ['ReviewEvidence', 'css', 1.25], ['reviewActions', 'js', 5.5],
    ['ReviewClosed', 'js', 4.25], ['ReviewLookup', 'js', 4.375], ['CsvHandoff', 'js', 0.75],
    ['DailyWorkbench', 'js', 11.875], ['styles-daily-workbench', 'css', 2.625],
    ['TradeReview', 'js', 11.25], ['TradeLedger', 'js', 2.5], ['TradeReview', 'css', 2.625],
    ['TradeSupport', 'js', 14.875], ['TradeSupport', 'css', 2],
    ['ApparelReport', 'js', 15.125], ['ApparelReport', 'css', 4], ['DashboardVersionHistory', 'js', 6],
    ['RelationshipWidgetSettings', 'js', 6.25], ['RelationshipWidgetSettings', 'css', 1.625],
    ['StudioMatch', 'js', 6.25], ['StudioSource', 'js', 7.5], ['StudioSource', 'css', 3.5], ['skin', 'css', 19.375],
    ['SourceWorkspace', 'js', 30], ['SourceWorkspace', 'css', 18.5], ['SourceCheckResults', 'js', 6.5],
    ['ViewFormDialog', 'js', 6], ['ViewFormDialog', 'css', 0.75],
    ['WorkflowWorkspace', 'js', 10.625], ['StudioWorkflow', 'js', 7], ['StudioWorkflow', 'css', 4.875], ['pivotViewSource', 'js', 3.125],
    ['ShopReviewDialog', 'js', 8.25], ['ShopReviewDialog', 'css', 3.125],
    ['DailyReview', 'js', 39.25], ['DailyReview', 'css', 2], ['AppDialogLayer', 'js', 31.5], ['AppDialogLayer', 'css', 2],
    ['MultiUpdatePanel', 'js', 13.75], ['styles-multi-update', 'css', 1.75], ['ImportUpdateBatches', 'js', 11],
    ['csvPackage', 'js', 2.75],
    ['ImportAnalysis', 'js', 2.5], ['ImportMergePreview', 'js', 9.5]]
    .map(([name, ext, budgetKB]) => {
      const asset = findAsset(assets, (file) => file.startsWith(`assets/${name}-`) && file.endsWith(`.${ext}`));
      return { name: `${name}.${ext}`, actualKB: (asset?.rawBytes ?? Infinity) / KB, budgetKB };
    }),
  {
    name: 'totalRawKB',
    actualKB: totalRawBytes / KB,
    budgetKB: budgets.totalRawKB,
  },
  {
    name: 'totalGzipKB',
    actualKB: totalGzipBytes / KB,
    budgetKB: budgets.totalGzipKB,
  },
  {
    name: 'largestAssetRawKB',
    actualKB: largestAsset.rawBytes / KB,
    budgetKB: budgets.largestAssetRawKB,
    asset: largestAsset.relativePath,
  },
  {
    name: 'appJsRawKB',
    actualKB: appJs.actualKB,
    budgetKB: budgets.appJsRawKB,
    asset: appJs.asset,
  },
  {
    name: 'workspaceSwitcherRawKB',
    actualKB: workspaceSwitcher ? workspaceSwitcher.rawBytes / KB : Infinity,
    budgetKB: budgets.workspaceSwitcherRawKB,
    asset: workspaceSwitcher?.relativePath ?? 'missing WorkspaceSwitcher lazy chunk',
  },
  {
    name: 'workspaceRecoveryPanelRawKB',
    actualKB: workspaceRecoveryPanel ? workspaceRecoveryPanel.rawBytes / KB : Infinity,
    budgetKB: budgets.workspaceRecoveryPanelRawKB,
    asset: workspaceRecoveryPanel?.relativePath ?? 'missing WorkspaceRecoveryPanel lazy chunk',
  },
  {
    name: 'workspaceRecoveryCssRawKB',
    actualKB: workspaceRecoveryCss ? workspaceRecoveryCss.rawBytes / KB : Infinity,
    budgetKB: budgets.workspaceRecoveryCssRawKB,
    asset: workspaceRecoveryCss?.relativePath ?? 'missing WorkspaceRecoveryPanel lazy css',
  },
  {
    name: 'workspaceAccessRecoveryRawKB',
    actualKB: workspaceAccessRecovery ? workspaceAccessRecovery.rawBytes / KB : Infinity,
    budgetKB: budgets.workspaceAccessRecoveryRawKB,
    asset: workspaceAccessRecovery?.relativePath ?? 'missing WorkspaceAccessRecovery lazy chunk',
  },
  {
    name: 'tabKeyboardNavigationRawKB',
    actualKB: tabKeyboardNavigation ? tabKeyboardNavigation.rawBytes / KB : Infinity,
    budgetKB: budgets.tabKeyboardNavigationRawKB,
    asset: tabKeyboardNavigation?.relativePath ?? 'missing tabKeyboardNavigation shared chunk',
  },
  {
    name: 'appPanelBodyRawKB',
    actualKB: appPanelBody ? appPanelBody.rawBytes / KB : Infinity,
    budgetKB: budgets.appPanelBodyRawKB,
    asset: appPanelBody?.relativePath ?? 'missing AppPanelBody lazy chunk',
  },
  {
    name: 'aiAssistantPanelRawKB',
    actualKB: aiAssistantPanel ? aiAssistantPanel.rawBytes / KB : Infinity,
    budgetKB: budgets.aiAssistantPanelRawKB,
    asset: aiAssistantPanel?.relativePath ?? 'missing AiAssistantPanel lazy chunk',
  },
  {
    name: 'agentActionModelRawKB',
    actualKB: agentActionModel ? agentActionModel.rawBytes / KB : Infinity,
    budgetKB: budgets.agentActionModelRawKB,
    asset: agentActionModel?.relativePath ?? 'missing agentActionModel shared chunk',
  },
  {
    name: 'agentActionExecutorRawKB',
    actualKB: agentActionExecutor ? agentActionExecutor.rawBytes / KB : Infinity,
    budgetKB: budgets.agentActionExecutorRawKB,
    asset: agentActionExecutor?.relativePath ?? 'missing agentActionExecutor lazy chunk',
  },
  {
    name: 'appUtilityPanelsRawKB',
    actualKB: appUtilityPanels ? appUtilityPanels.rawBytes / KB : Infinity,
    budgetKB: budgets.appUtilityPanelsRawKB,
    asset: appUtilityPanels?.relativePath ?? 'missing AppUtilityPanels lazy chunk',
  },
  {
    name: 'appPanelRouteRawKB',
    actualKB: appPanelBody && aiAssistantPanel && agentActionModel && appUtilityPanels
      ? (appPanelBody.rawBytes + Math.max(aiAssistantPanel.rawBytes + agentActionModel.rawBytes, appUtilityPanels.rawBytes)) / KB
      : Infinity,
    budgetKB: budgets.appPanelRouteRawKB,
    asset: 'AppPanelBody + largest deferred panel route',
  },
  {
    name: 'agentExecutionRouteRawKB',
    actualKB: appPanelBody && aiAssistantPanel && agentActionModel && agentActionExecutor
      ? (appPanelBody.rawBytes + aiAssistantPanel.rawBytes + agentActionModel.rawBytes + agentActionExecutor.rawBytes) / KB
      : Infinity,
    budgetKB: budgets.agentExecutionRouteRawKB,
    asset: 'AppPanelBody + AiAssistantPanel + agentActionModel + agentActionExecutor',
  },
  {
    name: 'tableImportPanelRawKB',
    actualKB: tableImportPanel ? tableImportPanel.rawBytes / KB : Infinity,
    budgetKB: budgets.tableImportPanelRawKB,
    asset: tableImportPanel?.relativePath ?? 'missing TableImportPanel lazy chunk',
  },
  {
    name: 'batchImportFlowRawKB',
    actualKB: batchImportFlow ? batchImportFlow.rawBytes / KB : Infinity,
    budgetKB: budgets.batchImportFlowRawKB,
    asset: batchImportFlow?.relativePath ?? 'missing BatchImportFlow lazy chunk',
  },
  {
    name: 'importTaskReceiptRawKB',
    actualKB: importTaskReceipt ? importTaskReceipt.rawBytes / KB : Infinity,
    budgetKB: budgets.importTaskReceiptRawKB,
    asset: importTaskReceipt?.relativePath ?? 'missing ImportTaskReceipt lazy chunk',
  },
  {
    name: 'importStylesRawKB',
    actualKB: importStyles ? importStyles.rawBytes / KB : Infinity,
    budgetKB: budgets.importStylesRawKB,
    asset: importStyles?.relativePath ?? 'missing import styles lazy chunk',
  },
  {
    name: 'dashboardFilterPanelRawKB',
    actualKB: dashboardFilterPanel ? dashboardFilterPanel.rawBytes / KB : Infinity,
    budgetKB: budgets.dashboardFilterPanelRawKB,
    asset: dashboardFilterPanel?.relativePath ?? 'missing DashboardFilterPanel lazy chunk',
  },
  {
    name: 'formulaManagementPanelRawKB',
    actualKB: formulaManagementPanel ? formulaManagementPanel.rawBytes / KB : Infinity,
    budgetKB: budgets.formulaManagementPanelRawKB,
    asset: formulaManagementPanel?.relativePath ?? 'missing FormulaManagementPanel lazy chunk',
  },
  {
    name: 'dashboardEditorRawKB',
    actualKB: dashboardEditor ? dashboardEditor.rawBytes / KB : Infinity,
    budgetKB: budgets.dashboardEditorRawKB,
    asset: dashboardEditor?.relativePath ?? 'missing DashboardEditor chunk',
  },
  {
    name: 'widgetPropertiesRawKB',
    actualKB: widgetProperties ? widgetProperties.rawBytes / KB : Infinity,
    budgetKB: budgets.widgetPropertiesRawKB,
    asset: widgetProperties?.relativePath ?? 'missing DashboardWidgetPropertiesPanel lazy chunk',
  },
  {
    name: 'dashboardDrilldownRawKB',
    actualKB: dashboardDrilldown ? dashboardDrilldown.rawBytes / KB : Infinity,
    budgetKB: budgets.dashboardDrilldownRawKB,
    asset: dashboardDrilldown?.relativePath ?? 'missing DashboardDrilldownPanel lazy chunk',
  },
  {
    name: 'relationshipEffectRawKB', actualKB: relationshipEffect ? relationshipEffect.rawBytes / KB : Infinity, budgetKB: 5,
  }, {
    name: 'fieldEquivalenceRawKB', actualKB: equivalencePage ? equivalencePage.rawBytes / KB : Infinity, budgetKB: 13,
  },
  {
    name: 'relationshipWorkspaceRawKB',
    actualKB: relationshipWorkspace ? relationshipWorkspace.rawBytes / KB : Infinity,
    budgetKB: budgets.relationshipWorkspaceRawKB,
    asset: relationshipWorkspace?.relativePath ?? 'missing RelationshipWorkspace lazy chunk',
  },
  {
    name: 'viewWorkspaceRawKB',
    actualKB: viewWorkspace ? viewWorkspace.rawBytes / KB : Infinity,
    budgetKB: budgets.viewWorkspaceRawKB,
    asset: viewWorkspace?.relativePath ?? 'missing ViewWorkspace lazy chunk',
  },
  {
    name: 'pivotQueryRawKB',
    actualKB: pivotQuery ? pivotQuery.rawBytes / KB : Infinity,
    budgetKB: budgets.pivotQueryRawKB,
    asset: pivotQuery?.relativePath ?? 'missing pivot query shared chunk',
  },
  {
    name: 'appCssRawKB',
    actualKB: appCss ? appCss.rawBytes / KB : Infinity,
    budgetKB: budgets.appCssRawKB,
    asset: appCss?.relativePath ?? 'missing app css',
  },
  {
    name: 'echartsRawKB',
    actualKB: echarts ? echarts.rawBytes / KB : Infinity,
    budgetKB: budgets.echartsRawKB,
    asset: echarts?.relativePath ?? 'missing echarts chunk',
  },
  {
    name: 'echartsAdvancedRawKB',
    actualKB: echartsAdvanced ? echartsAdvanced.rawBytes / KB : Infinity,
    budgetKB: budgets.echartsAdvancedRawKB,
    asset: echartsAdvanced?.relativePath ?? 'missing advanced echarts chunk',
  },
  {
    name: 'semiCssRawKB',
    actualKB: semiCss ? semiCss.rawBytes / KB : Infinity,
    budgetKB: budgets.semiCssRawKB,
    asset: semiCss?.relativePath ?? 'missing semi css chunk',
  },
  ...lazyWorkspaceChunks.map(({ name, asset }) => ({
    name: `${name}RawKB`,
    actualKB: asset ? asset.rawBytes / KB : Infinity,
    budgetKB: budgets.lazyWorkspaceRawKB,
    asset: asset?.relativePath ?? `missing ${name} lazy chunk`,
  })),
];

const failures = checks
  .filter((check) => check.actualKB > check.budgetKB)
  .map((check) => ({
    name: check.name,
    actualKB: check.actualKB,
    budgetKB: check.budgetKB,
    asset: check.asset,
  }));

const payload = {
  ok: failures.length === 0,
  dist: toPosix(path.relative(projectRoot, distRoot)),
  assetCount: assets.length,
  totals: {
    rawBytes: totalRawBytes,
    gzipBytes: totalGzipBytes,
    rawKB: Number((totalRawBytes / KB).toFixed(1)),
    gzipKB: Number((totalGzipBytes / KB).toFixed(1)),
  },
  budgets,
  lazyWorkspaceChunks: lazyWorkspaceChunks.map(({ name, asset }) => ({
    name,
    path: asset?.relativePath ?? '',
    rawKB: asset ? Number((asset.rawBytes / KB).toFixed(1)) : null,
    gzipKB: asset ? Number((asset.gzipBytes / KB).toFixed(1)) : null,
  })),
  largestAssets: [...assets]
    .sort((a, b) => b.rawBytes - a.rawBytes)
    .slice(0, 8)
    .map((asset) => ({
      path: asset.relativePath,
      rawKB: Number((asset.rawBytes / KB).toFixed(1)),
      gzipKB: Number((asset.gzipBytes / KB).toFixed(1)),
    })),
  failures,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
