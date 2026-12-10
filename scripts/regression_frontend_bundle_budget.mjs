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
// The schema report and import styles are deferred chunks with their own ceilings. The 2026-08-16 baseline also
// includes source-bound filter rules, explicit widget targeting, and the portaled interactive-filter controls.
// The 2026-08-27 security baseline adds exact-name workspace deletion with durable replay proofs and
// server-frozen, receipt-verified WebAgent execution/recovery. Preserve the tight gzip and feature-specific
// ceilings below; the adjusted totals retain only about 0.1% headroom over the reviewed build.
const budgets = {
  totalRawKB: Number(process.env.BI_BUNDLE_TOTAL_RAW_KB || 3348),
  // Reviewed viewport admission and independent query scheduling add < 0.5 KB gzip;
  // retain every raw, per-chunk and feature ceiling rather than relaxing them.
  totalGzipKB: Number(process.env.BI_BUNDLE_TOTAL_GZIP_KB || 835.5),
  largestAssetRawKB: Number(process.env.BI_BUNDLE_LARGEST_ASSET_RAW_KB || 700),
  appJsRawKB: Number(process.env.BI_BUNDLE_APP_JS_RAW_KB || 132.5),
  workspaceSwitcherRawKB: Number(process.env.BI_BUNDLE_WORKSPACE_SWITCHER_RAW_KB || 25),
  workspaceRecoveryPanelRawKB: Number(process.env.BI_BUNDLE_WORKSPACE_RECOVERY_PANEL_RAW_KB || 12),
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
  batchImportFlowRawKB: Number(process.env.BI_BUNDLE_BATCH_IMPORT_FLOW_RAW_KB || 20),
  importTaskReceiptRawKB: Number(process.env.BI_BUNDLE_IMPORT_TASK_RECEIPT_RAW_KB || 8.5),
  importStylesRawKB: Number(process.env.BI_BUNDLE_IMPORT_STYLES_RAW_KB || 13.5),
  dashboardFilterPanelRawKB: Number(process.env.BI_BUNDLE_DASHBOARD_FILTER_PANEL_RAW_KB || 11.5),
  formulaManagementPanelRawKB: Number(process.env.BI_BUNDLE_FORMULA_MANAGEMENT_PANEL_RAW_KB || 27),
  dashboardEditorRawKB: Number(process.env.BI_BUNDLE_DASHBOARD_EDITOR_RAW_KB || 80),
  widgetPropertiesRawKB: Number(process.env.BI_BUNDLE_WIDGET_PROPERTIES_RAW_KB || 29),
  dashboardDrilldownRawKB: Number(process.env.BI_BUNDLE_DASHBOARD_DRILLDOWN_RAW_KB || 8),
  relationshipWorkspaceRawKB: Number(process.env.BI_BUNDLE_RELATIONSHIP_WORKSPACE_RAW_KB || 74),
  appCssRawKB: Number(process.env.BI_BUNDLE_APP_CSS_RAW_KB || 473),
  lazyWorkspaceRawKB: Number(process.env.BI_BUNDLE_LAZY_WORKSPACE_RAW_KB || 72),
  viewWorkspaceRawKB: Number(process.env.BI_BUNDLE_VIEW_WORKSPACE_RAW_KB || 40),
  pivotQueryRawKB: Number(process.env.BI_BUNDLE_PIVOT_QUERY_RAW_KB || 5),
  echartsRawKB: Number(process.env.BI_BUNDLE_ECHARTS_RAW_KB || 600),
  echartsAdvancedRawKB: Number(process.env.BI_BUNDLE_ECHARTS_ADVANCED_RAW_KB || 120),
  semiCssRawKB: Number(process.env.BI_BUNDLE_SEMI_CSS_RAW_KB || 700),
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
