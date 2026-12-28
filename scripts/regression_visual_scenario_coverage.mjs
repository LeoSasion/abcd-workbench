import { createRequire } from 'node:module';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { compileTypeScriptFixture } from './lib/typescript_fixture.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const scriptPath = path.join(projectRoot, 'scripts', 'visual-check.mjs');
const text = fs.readFileSync(scriptPath, 'utf8');
const appNavigationRail = fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'AppNavigationRail.tsx'), 'utf8');
const workspaceNavigation = fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'workspaceNavigation.ts'), 'utf8');
const workspaceLoadBoundary = fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'WorkspaceLoadBoundary.tsx'), 'utf8');

const requireFrontend = createRequire(path.join(projectRoot, 'frontend', 'package.json'));
const ts = requireFrontend('typescript');
const navigation = compileTypeScriptFixture(ts, workspaceNavigation, 'workspaceNavigation.ts')({});
const jsx = (type, props) => typeof type === 'function' ? type(props) : { type, props };
const icons = Object.fromEntries(['Apps', 'File', 'Histogram', 'Link', 'ListView', 'MoreStroked']
  .map((name) => ['Icon' + name, () => null]));
const { AppNavigationRail } = compileTypeScriptFixture(ts, appNavigationRail, 'AppNavigationRail.tsx')({
  './workspaceNavigation': navigation,
  './DisclosureMenu': { DisclosureMenu: (props) => jsx('details', props) },
  '@douyinfe/semi-icons': icons,
  'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
});
const actions = [];
const rail = AppNavigationRail({
  area: 'workflow',
  onSelectArea: (area) => actions.push(area),
});
const railButtons = rail.props.children.flat().filter((node) => node?.type === 'button');
const railDisclosure = rail.props.children.find((node) => node?.type === 'details');
const mobileButtons = railDisclosure.props.children.flat();
function hasRouteButton(buttons, label, target) {
  const button = buttons.find((node) => node.props['aria-label'] === label
    || node.props.children.some((child) => child?.props?.children === label));
  button?.props.onClick();
  return actions.pop() === target;
}

const requiredNavTargets = [
  { name: 'dashboards', label: '仪表盘', topbar: '仪表盘', readySelector: ':is(.canvas-frame, .workspace-empty)' },
  { name: 'sources', label: '数据源', topbar: '数据源', readySelector: '.source-quality-workbench' },
  { name: 'views', label: '视图', topbar: '分析视图', readySelector: '.view-workspace' },
  { name: 'connectors', label: '建模', topbar: '关联建模', readySelector: '.connector-workspace' },
  { name: 'jobs', label: '任务', topbar: '导入任务', readySelector: '.jobs-workspace' },
];

const requiredScenarios = [
  { target: 'dashboards', name: 'workspace-switcher', label: '用户工作区：', scope: '.left-rail' },
  { target: 'dashboards', name: 'system-status', label: '系统体检', scope: '.topbar-actions' },
  { target: 'dashboards', name: 'settings', label: '设置', scope: '.topbar-actions' },
  { target: 'dashboards', name: 'settings-theme-editor', label: '设置', scope: '.topbar-actions', followUpLabel: '新建自定义主题', followUpScope: '.settings-panel' },
  { target: 'dashboards', name: 'extension-fields', label: '口径管理', scope: '.topbar-actions' },
  { target: 'dashboards', name: 'extension-formula-editor', label: '口径管理', scope: '.topbar-actions', followUpLabel: '新建公式', followUpScope: '.extension-field-panel' },
  { target: 'dashboards', name: 'talent-manager', label: '达人ID管理', scope: '.topbar-actions' },
  { target: 'dashboards', name: 'config-code', label: '配置代码', scope: '.topbar-actions' },
  { target: 'dashboards', name: 'dashboard-filter', label: '筛选器', scope: '.dashboard-toolbar' },
  { target: 'sources', name: 'source-rename', label: '重命名', scope: '.source-workspace' },
  { target: 'sources', name: 'source-fields', label: '字段设置', scope: '.source-workspace' },
  { target: 'sources', name: 'source-filter-export', label: '抽查原表', scope: '.source-workspace' },
  { target: 'views', name: 'view-rename', label: '重命名', scope: '.view-workspace' },
  { target: 'jobs', name: 'job-import', label: '导入数据源', scope: '.jobs-workspace' },
];

const requiredRuntimeContracts = [
  {
    rule: 'scenario-map-exists',
    ok: /const scenarioMap\s*=/.test(text),
    detail: 'visual-check.mjs must keep a scenarioMap for expanded UI workflows.',
  },
  {
    rule: 'follow-up-click-supported',
    ok: text.includes('scenario.followUpLabel') && text.includes('scenario.followUpScope'),
    detail: 'visual-check.mjs must keep follow-up click support for nested dialogs such as theme and formula editors.',
  },
  {
    rule: 'missing-scenario-reported',
    ok: text.includes("type: 'scenario-missing'"),
    detail: 'visual-check.mjs must report missing scenario triggers as structured issues.',
  },
  {
    rule: 'scenario-screenshots-written',
    ok: /`\$\{viewportName\}-\$\{targetName\}-\$\{scenario\.name\}\.png`/.test(text),
    detail: 'visual-check.mjs must keep per-scenario screenshot output.',
  },
  {
    rule: 'scenarios-run-after-nav',
    ok: /for \(const scenario of scenarioMap\[target\.name\] \|\| \[\]\)/.test(text),
    detail: 'visual-check.mjs must execute scenarios for each navigation target.',
  },
  {
    rule: 'dashboard-widget-selection-scenario-runs',
    ok: text.includes('async function runDashboardWidgetSelectionScenario')
      && /if \(target\.name === 'dashboards'\)[\s\S]*?runDashboardWidgetSelectionScenario/.test(text),
    detail: 'The visual audit must run the dashboard widget selection scenario after dashboard navigation.',
  },
  {
    rule: 'dashboard-widget-selection-uses-real-pointer',
    ok: text.includes('await page.mouse.down()')
      && text.includes('await page.mouse.up()')
      && text.includes("type: 'dashboard-widget-pointer-jump'")
      && text.includes("type: 'dashboard-widget-drag-scale'")
      && text.includes("type: 'dashboard-widget-drag-return'")
      && text.includes("type: 'dashboard-widget-layout-changed'")
      && text.includes("type: 'dashboard-widget-edge-overflow'")
      && text.includes("type: 'dashboard-widget-edge-return'"),
    detail: 'Verify real pointer threshold, directional drag, grid bounds and all widget positions after release.',
  },
  {
    rule: 'dashboard-widget-selection-verifies-inspector',
    ok: text.includes('targetWidgetId')
      && text.includes("type: 'widget-click-did-not-select'")
      && text.includes("type: 'inspector-did-not-open'")
      && text.includes("type: 'inspector-tab-not-properties'"),
    detail: 'Dashboard widget selection must keep a stable widget id while verifying selected state, inspector visibility, and the properties tab.',
  },
  {
    rule: 'dashboard-invalid-widget-fixture-runs',
    ok: text.includes('async function runDashboardInvalidWidgetScenario')
      && text.includes("fixturePage.route('**/api/app-bootstrap*'")
      && text.includes('injectInvalidWidgetFixture(bootstrap.dashboardData)')
      && text.includes("colorPalette: 'contrast'")
      && text.includes("target: 'dashboards-invalid-widget-state'")
      && text.includes('await runDashboardInvalidWidgetScenario(browser, results)'),
    detail: 'The visual audit must inject the invalid-widget fixture through the current app bootstrap contract and run it read-only.',
  },
  {
    rule: 'dashboard-invalid-widget-state-verified',
    ok: text.includes("type: 'invalid-widget-state-missing'")
      && text.includes("type: 'invalid-widget-border-not-danger'")
      && text.includes("type: 'invalid-widget-hover-border-lost'")
      && text.includes("type: 'invalid-widget-selected-border-lost'"),
    detail: 'The invalid-widget scenario must verify the accessible error state and danger border before, during hover, and after selection.',
  },
  {
    rule: 'dashboard-invalid-widget-diagnostic-verified',
    ok: text.includes("type: 'invalid-widget-inspector-copy-missing'")
      && text.includes("type: 'valid-widget-false-positive'")
      && text.includes("type: 'invalid-widget-query-not-blocked'")
      && text.includes("type: 'widget-palette-control-still-visible'")
      && text.includes("type: 'legacy-widget-palette-not-ignored'"),
    detail: 'The invalid-widget scenario must verify inspector guidance, a valid-widget counterexample, the query gate, and theme-only chart colors for legacy widgets.',
  },
  {
    rule: 'navigation-failures-are-fatal',
    ok: text.includes('visual-check nav target missing') && text.includes('visual-check nav failed'),
    detail: 'Visual navigation must fail the audit instead of silently capturing the previous page.',
  },
  {
    rule: 'navigation-requires-ready-content',
    ok: text.includes('if (!text.includes(expected)) return false;')
      && text.includes('if (!readySelector) return true;'),
    detail: 'Visual navigation must require both the expected topbar and visible target content.',
  },
  {
    rule: 'dashboard-empty-state-ready-marker',
    ok: workspaceLoadBoundary.includes('className="workspace-load-state workspace-empty"'),
    detail: 'The dashboard empty state must expose the semantic marker used by visual navigation.',
  },
  {
    rule: 'formula-specific-whitelist',
    ok: text.includes('.extension-field-tabs,.formula-template-row,.formula-chip-list'),
    detail: 'Formula editor controls should remain whitelisted from generic unstyled-button false positives.',
  },
  {
    rule: 'relationship-canvas-node-whitelist',
    ok: text.includes("'.relationship-overview-canvas'"),
    detail: 'Relationship table nodes should be treated as large canvas objects, not oversized command buttons.',
  },
  {
    rule: 'workspace-transparent-button-whitelist',
    ok: text.includes('workspace-switcher-row-main|workspace-inline-action'),
    detail: 'Only the intentional transparent workspace list and text actions should bypass the generic unstyled-button check.',
  },
];

const checks = [...requiredRuntimeContracts];

for (const target of requiredNavTargets) {
  checks.push({
    rule: `nav-target-${target.name}`,
    ok: text.includes(`name: '${target.name}'`)
      && text.includes(`label: '${target.label}'`)
      && text.includes(`topbar: '${target.topbar}'`)
      && text.includes(`readySelector: '${target.readySelector}'`)
      && navigation.AREA_NAV_LABELS[target.name] === target.label
      && hasRouteButton(railButtons, target.label, target.name)
      && (!['views', 'connectors', 'jobs'].includes(target.name)
        || hasRouteButton(mobileButtons, target.label, target.name)),
    detail: `Missing or product-mismatched nav target ${target.name} (${target.label}).`,
  });
}

for (const scenario of requiredScenarios) {
  checks.push({
    rule: `scenario-${scenario.target}-${scenario.name}`,
    ok: text.includes(`name: '${scenario.name}'`)
      && text.includes(`label: '${scenario.label}'`)
      && text.includes(`scope: '${scenario.scope}'`)
      && (!scenario.followUpLabel || text.includes(`followUpLabel: '${scenario.followUpLabel}'`))
      && (!scenario.followUpScope || text.includes(`followUpScope: '${scenario.followUpScope}'`)),
    detail: `Missing required visual scenario ${scenario.target}.${scenario.name}.`,
  });
}

const findings = checks
  .filter((check) => !check.ok)
  .map(({ rule, detail }) => ({ file: 'scripts/visual-check.mjs', rule, detail }));

const payload = {
  ok: findings.length === 0,
  checked: 'scripts/visual-check.mjs',
  navTargetCount: requiredNavTargets.length,
  scenarioCount: requiredScenarios.length,
  ruleCount: checks.length,
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
