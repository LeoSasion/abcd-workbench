import fs from 'fs';
import path from 'path';
import { createRequire } from 'module';
import { fileURLToPath } from 'url';
import { compileTypeScriptFixture, createHookFixture } from './lib/typescript_fixture.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const dashboardEditorPath = path.join(projectRoot, 'frontend', 'src', 'DashboardEditor.tsx');
const dashboardChromePath = path.join(projectRoot, 'frontend', 'src', 'DashboardEditorChrome.tsx');
const widgetPath = path.join(projectRoot, 'frontend', 'src', 'DashboardWidgetCard.tsx');
const widgetChromePath = path.join(projectRoot, 'frontend', 'src', 'DashboardWidgetCardChrome.tsx');
const widgetPresentationPath = path.join(projectRoot, 'frontend', 'src', 'dashboardWidgetPresentation.tsx');
const dashboardLayoutPath = path.join(projectRoot, 'frontend', 'src', 'dashboardLayout.ts');
const dashboardLayoutSelectionPath = path.join(projectRoot, 'frontend', 'src', 'useDashboardLayoutSelection.ts');
const dashboardLayoutToolbarPath = path.join(projectRoot, 'frontend', 'src', 'DashboardLayoutSelectionToolbar.tsx');
const dashboardShortcutsPath = path.join(projectRoot, 'frontend', 'src', 'useDashboardWidgetShortcuts.ts');
const appPath = path.join(projectRoot, 'frontend', 'src', 'App.tsx');
const dashboardControllerPath = path.join(projectRoot, 'frontend', 'src', 'useDashboardEditorController.ts');
const agentDashboardExecutorPath = path.join(projectRoot, 'frontend', 'src', 'agentDashboardActionExecutor.ts');
const relationshipWidgetPath = path.join(projectRoot, 'frontend', 'src', 'DashboardRelationshipWidgetCard.tsx');
const pivotWidgetPath = path.join(projectRoot, 'frontend', 'src', 'DashboardPivotWidgetCard.tsx');
const chartingPath = path.join(projectRoot, 'frontend', 'src', 'charting.tsx');
const dashboardEditorSource = fs.readFileSync(dashboardEditorPath, 'utf8');
const dashboardChromeSource = fs.readFileSync(dashboardChromePath, 'utf8');
const widgetSource = fs.readFileSync(widgetPath, 'utf8');
const widgetChromeSource = fs.readFileSync(widgetChromePath, 'utf8');
const widgetPresentationSource = fs.readFileSync(widgetPresentationPath, 'utf8');
const dashboardLayoutSource = fs.readFileSync(dashboardLayoutPath, 'utf8');
const dashboardLayoutSelectionSource = fs.readFileSync(dashboardLayoutSelectionPath, 'utf8');
const dashboardLayoutToolbarSource = fs.readFileSync(dashboardLayoutToolbarPath, 'utf8');
const dashboardShortcutsSource = fs.readFileSync(dashboardShortcutsPath, 'utf8');
const widgetActionsSource = fs.readFileSync(path.join(projectRoot, 'frontend/src/useDashboardWidgetActions.ts'), 'utf8');
const appSource = fs.readFileSync(appPath, 'utf8');
const dashboardControllerSource = fs.readFileSync(dashboardControllerPath, 'utf8');
const agentDashboardExecutorSource = fs.readFileSync(agentDashboardExecutorPath, 'utf8');
const relationshipWidgetSource = fs.readFileSync(relationshipWidgetPath, 'utf8');
const pivotWidgetSource = fs.readFileSync(pivotWidgetPath, 'utf8');
const source = `${widgetChromeSource}\n${widgetPresentationSource}\n${widgetSource}`;
const widgetFamilySource = `${source}\n${relationshipWidgetSource}\n${pivotWidgetSource}`;
const chartingSource = fs.readFileSync(chartingPath, 'utf8');

const rules = [
  { action: 'onDuplicate(widget)', label: 'duplicate widget action' },
  { action: 'onRemove(widget)', label: 'remove widget action' },
  { action: 'onDrillDown(widget)', label: 'drilldown widget action' },
];

function lineNumberAt(index) {
  return source.slice(0, index).split(/\r?\n/).length;
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

const findings = [];
const actionCounts = {};

function recordModelCheck(passed, action, detail) {
  if (!passed) findings.push({
    file: 'frontend/src/dashboardLayout.ts',
    line: 1,
    action,
    label: 'atomic dashboard layout transaction',
    detail,
  });
}

try {
  const require = createRequire(import.meta.url);
  const typescript = require(path.join(projectRoot, 'frontend', 'node_modules', 'typescript'));
  const compiledLayout = typescript.transpileModule(dashboardLayoutSource, {
    compilerOptions: {
      module: typescript.ModuleKind.ES2020,
      target: typescript.ScriptTarget.ES2020,
    },
  }).outputText;
  const layoutModel = await import(`data:text/javascript;base64,${Buffer.from(compiledLayout).toString('base64')}`);
  const baseLayout = [
    { i: 'a', x: 0, y: 0, w: 2, h: 2, minW: 1, minH: 1 },
    { i: 'b', x: 4, y: 0, w: 2, h: 2, minW: 1, minH: 1 },
    { i: 'c', x: 0, y: 4, w: 2, h: 2, minW: 1, minH: 1 },
  ];
  const moved = layoutModel.moveDashboardLayoutSelection(baseLayout, ['a'], 1, 0);
  recordModelCheck(moved.changed && moved.layout[0].x === 1, 'keyboard move', JSON.stringify(moved));
  const groupMoved = layoutModel.moveDashboardLayoutSelection(baseLayout, ['a', 'b'], 0, 2);
  recordModelCheck(groupMoved.changed && groupMoved.layout[0].y === 2 && groupMoved.layout[1].y === 2, 'atomic group move', JSON.stringify(groupMoved));
  const moveCollision = layoutModel.moveDashboardLayoutSelection(baseLayout, ['a'], 3, 0);
  recordModelCheck(!moveCollision.changed && moveCollision.blockedReason === 'collision' && moveCollision.layout === baseLayout, 'move collision rollback', JSON.stringify(moveCollision));
  const moveBoundary = layoutModel.moveDashboardLayoutSelection(baseLayout, ['a'], -1, 0);
  recordModelCheck(!moveBoundary.changed && moveBoundary.blockedReason === 'boundary' && moveBoundary.layout === baseLayout, 'move boundary rollback', JSON.stringify(moveBoundary));
  const resized = layoutModel.resizeDashboardLayoutItem(baseLayout, 'a', 1, 0);
  recordModelCheck(resized.changed && resized.layout[0].w === 3, 'keyboard resize', JSON.stringify(resized));
  const resizeCollision = layoutModel.resizeDashboardLayoutItem(baseLayout, 'a', 3, 0);
  recordModelCheck(!resizeCollision.changed && resizeCollision.blockedReason === 'collision' && resizeCollision.layout === baseLayout, 'resize collision rollback', JSON.stringify(resizeCollision));
  const resizeConstraint = layoutModel.resizeDashboardLayoutItem(baseLayout, 'a', -2, 0);
  recordModelCheck(!resizeConstraint.changed && resizeConstraint.blockedReason === 'constraint' && resizeConstraint.layout === baseLayout, 'resize constraint rollback', JSON.stringify(resizeConstraint));
  const automaticWidgets = [
    { id: 'metric-long', type: 'metric', title: '这是一个需要完整显示且不能被边框遮挡的较长指标标题' },
    { id: 'chart', type: 'line', title: '趋势' },
  ];
  const looseLayout = [
    { i: 'metric-long', x: 8, y: 10, w: 2, h: 4, minW: 2, minH: 4 },
    { i: 'chart', x: 0, y: 20, w: 5, h: 6, minW: 4, minH: 5 },
  ];
  const autoSized = layoutModel.createAutoSizedDashboardLayout(automaticWidgets, looseLayout);
  recordModelCheck(
    autoSized[0].x === 8 && autoSized[0].y === 10 && autoSized[0].w === 4 && autoSized[0].h === 4
      && autoSized[1].x === 0 && autoSized[1].y === 20 && autoSized[1].w === 6 && autoSized[1].h === 7,
    'content-aware automatic sizing preserves available positions',
    JSON.stringify(autoSized),
  );
  const compacted = layoutModel.createCompactDashboardLayout(automaticWidgets, autoSized);
  recordModelCheck(
    compacted[0].x === 0 && compacted[0].y === 0 && compacted[0].w === 4 && compacted[0].h === 4
      && compacted[1].x === 4 && compacted[1].y === 0 && compacted[1].w === 6 && compacted[1].h === 7,
    'tetris-style compaction preserves current component sizes',
    JSON.stringify(compacted),
  );
  const alignableLayout = [
    { i: 'a', x: 1, y: 0, w: 2, h: 2 },
    { i: 'b', x: 4, y: 3, w: 2, h: 2 },
    { i: 'c', x: 8, y: 6, w: 2, h: 2 },
  ];
  const aligned = layoutModel.alignDashboardLayoutSelection(alignableLayout, ['a', 'b', 'c'], 'a', 'left');
  recordModelCheck(aligned.changed && aligned.layout.every((item) => item.x === 1), 'batch alignment', JSON.stringify(aligned));
  const blockedAlignmentLayout = [...alignableLayout, { i: 'd', x: 1, y: 3, w: 2, h: 2 }];
  const blockedAlignment = layoutModel.alignDashboardLayoutSelection(blockedAlignmentLayout, ['a', 'b'], 'a', 'left');
  recordModelCheck(!blockedAlignment.changed && blockedAlignment.blockedReason === 'collision' && blockedAlignment.layout === blockedAlignmentLayout, 'batch alignment rollback', JSON.stringify(blockedAlignment));
  const occupiedLayout = [{ i: 'source', x: 0, y: 0, w: 6, h: 7 }];
  const overlappingCopy = { i: 'copy', x: 1, y: 1, w: 6, h: 7 };
  const appendedCopy = layoutModel.appendDashboardLayoutItems(occupiedLayout, [overlappingCopy]);
  recordModelCheck(
    appendedCopy.length === 2
      && appendedCopy[0] === occupiedLayout[0]
      && appendedCopy[1].x === 6
      && appendedCopy[1].y === 0,
    'deterministic collision-free append',
    JSON.stringify(appendedCopy),
  );
  const copySource = { i: 'origin', x: 10, y: 3, w: 1, h: 1, minW: 1, static: true };
  const copyFallback = { i: 'copy', x: 0, y: 6, w: 4, h: 4 };
  const pasted = layoutModel.appendCopiedDashboardWidgetLayout([copySource], 'origin', copyFallback);
  const pastedWithoutSource = layoutModel.appendCopiedDashboardWidgetLayout([copySource], 'removed', copyFallback);
  recordModelCheck(
    pasted.length === 2
      && pasted[0] === copySource
      && JSON.stringify(pasted[1]) === JSON.stringify({ ...copySource, i: 'copy', x: 9, y: 4 })
      && JSON.stringify(pastedWithoutSource[1]) === JSON.stringify(copyFallback),
    'copy placement uses current source geometry and falls back after source removal',
    JSON.stringify({ pasted, pastedWithoutSource }),
  );
  const collidingCopy = layoutModel.appendCopiedDashboardWidgetLayout(occupiedLayout, 'source', copyFallback);
  recordModelCheck(
    JSON.stringify(collidingCopy) === JSON.stringify(appendedCopy),
    'copy and paste retain collision resolution',
    JSON.stringify(collidingCopy),
  );

  const actionsFile = typescript.createSourceFile('useDashboardWidgetActions.ts', widgetActionsSource, typescript.ScriptTarget.ES2020, true);
  const actions = actionsFile.statements.find((node) => typescript.isFunctionDeclaration(node) && node.name?.text === 'useDashboardWidgetActions');
  const action = (name) => actions.body.statements.find((node) => typescript.isFunctionDeclaration(node) && node.name?.text === name);
  for (const name of ['addWidget', 'addViewToDashboard', 'addWidgetsFromRecommendations', 'addAnalysisWidget']) {
    recordModelCheck(
      action(name)?.body?.getText(actionsFile).includes('appendNewDashboardWidgets('),
      name,
      'Default placement should use the same draft insertion function.',
    );
  }

  const defaultIndices = [];
  const toasts = [];
  let widgets = [{ id: 'existing', title: 'existing' }];
  let updateLayout;
  let selectedWidgetId;
  const hooks = createHookFixture();
  const { useDashboardWidgetActions } = compileTypeScriptFixture(typescript, widgetActionsSource, 'useDashboardWidgetActions.ts')({
    react: hooks.react,
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: { success: (message) => toasts.push(message) } },
    './dashboardLayout': layoutModel,
    './workspaceNavigation': {},
    './dashboardWidgetModel': { pickWidgetDimension: () => undefined },
    './chartCapabilities': {
      WIDGET_NAME: {}, getChartCapability: () => undefined,
      capabilityDefault: (_, __, fallback) => fallback, capabilityBoolean: () => false,
    },
    './dashboardModel': {
      inferMeasureColumns: () => [],
      getRecommendationDuplicateKey: ({ title }) => title,
      getDefaultLayoutForType: (type, id, index) => {
        defaultIndices.push([type, index]);
        return { i: id, x: index, y: 3, w: 1, h: 1 };
      },
    },
  });
  const { editorActions } = hooks.render(() => useDashboardWidgetActions({
    payload: { config: { navigation: [] } },
    widgets,
    setWidgets: (update) => { widgets = update(widgets); },
    setLayout: (update) => { updateLayout = update; },
    setSelectedWidgetId: (id) => { selectedWidgetId = id; },
  }));
  const added = editorActions.addWidgetsFromRecommendations([
    { type: 'bar', title: 'Different label', preset: { title: 'existing' } },
    { type: 'metric', title: 'new', preset: { title: 'new' } },
    { type: 'text', title: 'second', preset: { title: 'second' } },
    { type: 'metric', title: 'new', preset: { title: 'new' } },
  ]);
  const currentLayout = [...occupiedLayout, { i: 'second', x: 6, y: 0, w: 6, h: 7 }];
  const nextLayout = updateLayout(currentLayout);
  recordModelCheck(
    added === 3
      && widgets.length === 4
      && widgets[1].title === 'new' && widgets[2].title === 'second' && widgets[3].title === 'new'
      && selectedWidgetId === widgets[1].id
      && nextLayout.length === 5 && nextLayout[0] === currentLayout[0] && nextLayout[1] === currentLayout[1]
      && nextLayout[2].i === widgets[1].id && nextLayout[3].i === widgets[2].id && nextLayout[4].i === widgets[3].id
      && JSON.stringify(defaultIndices) === JSON.stringify([['metric', 2], ['text', 3], ['metric', 4]])
      && toasts.length === 1 && /\u8df3\u8fc7 1 个/.test(toasts[0]),
    'default insertion uses current layout length, retains incoming order, and selects the first addition',
    JSON.stringify({ added, widgets, selectedWidgetId, nextLayout, defaultIndices, toasts }),
  );

  const fullRowLayout = [{ i: 'full', x: 0, y: 0, w: 12, h: 4 }];
  const appendedBatch = layoutModel.appendDashboardLayoutItems(fullRowLayout, [
    { i: 'next-a', x: 0, y: 1, w: 8, h: 4 },
    { i: 'next-b', x: 0, y: 1, w: 4, h: 4 },
  ]);
  recordModelCheck(
    appendedBatch.length === 3
      && appendedBatch[1].x === 0
      && appendedBatch[1].y === 4
      && appendedBatch[2].x === 8
      && appendedBatch[2].y === 4,
    'ordered batch append',
    JSON.stringify(appendedBatch),
  );
  const repeatedBatch = layoutModel.appendDashboardLayoutItems(fullRowLayout, [
    { i: 'next-a', x: 0, y: 1, w: 8, h: 4 },
    { i: 'next-b', x: 0, y: 1, w: 4, h: 4 },
  ]);
  recordModelCheck(
    JSON.stringify(repeatedBatch) === JSON.stringify(appendedBatch),
    'repeatable batch append',
    JSON.stringify(repeatedBatch),
  );
  const normalizedLegacyOverlap = layoutModel.appendDashboardLayoutItems([], [
    { i: 'legacy-a', x: 9, y: 4, w: 3, h: 4 },
    { i: 'legacy-b', x: 9, y: 4, w: 3, h: 4 },
  ]);
  recordModelCheck(
    normalizedLegacyOverlap[0].x === 9
      && normalizedLegacyOverlap[0].y === 4
      && !(normalizedLegacyOverlap[1].x === 9 && normalizedLegacyOverlap[1].y === 4),
    'legacy overlap normalization',
    JSON.stringify(normalizedLegacyOverlap),
  );
} catch (error) {
  recordModelCheck(false, 'layout model load', error instanceof Error ? error.message : String(error));
}

for (const rule of rules) {
  let cursor = 0;
  let count = 0;
  while (cursor < source.length) {
    const actionIndex = source.indexOf(rule.action, cursor);
    if (actionIndex === -1) break;
    count += 1;
    const start = source.lastIndexOf('<Button', actionIndex);
    const end = source.indexOf('/>', actionIndex);
    const block = start === -1 || end === -1
      ? source.slice(Math.max(0, actionIndex - 160), actionIndex + 160)
      : source.slice(start, end + 2);
    if (!/\baria-label\s*=/.test(block) || !/\btitle\s*=/.test(block)) {
      findings.push({
        file: 'frontend/src/DashboardWidgetCard.tsx',
        line: lineNumberAt(actionIndex),
        action: rule.action,
        label: rule.label,
        button: block.replace(/\s+/g, ' ').trim().slice(0, 320),
      });
    }
    cursor = actionIndex + rule.action.length;
  }
  actionCounts[rule.action] = count;
}

if (!/DashboardGlobalFilterStrip[\s\S]*?<span>筛选中心<\/span>/.test(dashboardChromeSource)
  || !/DashboardCanvasHeader/.test(dashboardEditorSource)) {
  findings.push({
    file: 'frontend/src/DashboardEditorChrome.tsx',
    line: 1,
    action: 'dashboard advanced filter',
    label: 'advanced filter entry visible name',
  });
}

if (!/aria-label=\{`\$\{accessibleSummary\}/.test(chartingSource)
  || !/role=\{keyed \? 'group' : 'img'\}/.test(chartingSource)
  || !/tabIndex=\{keyed/.test(chartingSource)
  || !/onKeyDown=\{keyed/.test(chartingSource)
  || !/ArrowRight[\s\S]*?Enter/.test(chartingSource)) {
  findings.push({
    file: 'frontend/src/charting.tsx',
    line: 1,
    action: 'interactive chart',
    label: 'chart keyboard and screen reader support',
  });
}

if (!/chart\.on\('dblclick'/.test(chartingSource)
  || !/zrender\.on\('dblclick'/.test(chartingSource)
  || !/onDoubleClick=\{interactive/.test(chartingSource)
  || /chart\.on\('click'/.test(chartingSource)
  || /zrender\.on\('click'/.test(chartingSource)
  || /onClick=\{interactive/.test(chartingSource)
  || !/双击联动/.test(widgetFamilySource)) {
  findings.push({
    file: 'frontend/src/charting.tsx',
    line: 1,
    action: 'interactive chart pointer activation',
    label: 'mouse cross-filter requires a double click',
  });
}

if (!/getWidgetCardInteractionProps[\s\S]*?if \(editMode\) onSelect\(widget,[\s\S]*?source: 'pointer'/.test(widgetPresentationSource)
  || !/getWidgetSelectionControlProps[\s\S]*?'aria-pressed': selected[\s\S]*?'aria-keyshortcuts': DASHBOARD_WIDGET_KEYBOARD_SHORTCUTS/.test(widgetPresentationSource)
  || !widgetChromeSource.includes('data-widget-selection-control')
  || !widgetChromeSource.includes('getWidgetSelectionControlProps(widget, selected, onSelect)')
  || !widgetSource.includes('{...widgetInteractionProps}')
  || !relationshipWidgetSource.includes('{...widgetInteractionProps}')
  || !pivotWidgetSource.includes('{...widgetInteractionProps}')
  || /tabIndex:\s*editMode\s*\?\s*0/.test(widgetPresentationSource)
  || /role:\s*['"]button['"]/.test(source)) {
  findings.push({
    file: 'frontend/src/DashboardWidgetCardChrome.tsx',
    line: 1,
    action: 'select dashboard widget',
    label: 'dedicated pressed selection control without nested whole-card button semantics',
  });
}

if (!/export type WidgetSelectionIntent[\s\S]*?additive:\s*boolean[\s\S]*?source:\s*'pointer'\s*\|\s*'keyboard'/.test(widgetPresentationSource)
  || !/aria-keyshortcuts[\s\S]*?DASHBOARD_WIDGET_KEYBOARD_SHORTCUTS/.test(widgetPresentationSource)
  || !/onClick:[\s\S]*?event\.ctrlKey\s*\|\|\s*event\.metaKey/.test(widgetPresentationSource)
  || !/onKeyDown:[\s\S]*?event\.stopPropagation\(\)[\s\S]*?source:\s*'keyboard'/.test(widgetPresentationSource)
  || !widgetPresentationSource.includes("selected ? '已选择' : '选择'")
  || !widgetChromeSource.includes('selected={selected} onSelect={onSelect}')
  || !widgetSource.includes('getWidgetCardInteractionProps(widget, editMode, selected, onSelect)')
  || !relationshipWidgetSource.includes('getWidgetCardInteractionProps(widget, editMode, selected, onSelect)')
  || !pivotWidgetSource.includes('getWidgetCardInteractionProps(widget, editMode, selected, onSelect)')) {
  findings.push({
    file: 'frontend/src/dashboardWidgetPresentation.tsx',
    line: 1,
    action: 'multi-select dashboard widget',
    label: 'pointer and keyboard selection intent with shortcut metadata',
  });
}

if (!/useDashboardLayoutSelection[\s\S]*?selectedWidgetIds[\s\S]*?selectionCount/.test(dashboardLayoutSelectionSource)
  || !/target\.classList\.contains\('widget-card'\)/.test(dashboardLayoutSelectionSource)
  || !/data-widget-selection-control[\s\S]*?closest\('\.widget-card'\)/.test(dashboardLayoutSelectionSource)
  || !/event\.altKey\s*\|\|\s*event\.ctrlKey\s*\|\|\s*event\.metaKey/.test(dashboardLayoutSelectionSource)
  || !/event\.shiftKey[\s\S]*?resizeDashboardLayoutItem/.test(dashboardLayoutSelectionSource)
  || !/moveDashboardLayoutSelection[\s\S]*?alignDashboardLayoutSelection/.test(dashboardLayoutSelectionSource)
  || !/document\.addEventListener\('keydown'[\s\S]*?document\.removeEventListener\('keydown'/.test(dashboardLayoutSelectionSource)) {
  findings.push({
    file: 'frontend/src/useDashboardLayoutSelection.ts',
    line: 1,
    action: 'keyboard dashboard layout',
    label: 'card-root-only atomic movement, resize, alignment and geometry controller',
  });
}

if (!/noCompactor,\s*transformStrategy/.test(dashboardEditorSource)
  || !/<GridLayout[\s\S]*?layout=\{effectiveLayout\}[\s\S]*?compactor=\{noCompactor\}/.test(dashboardEditorSource)) {
  findings.push({
    file: 'frontend/src/DashboardEditor.tsx',
    line: 1,
    action: 'precise dashboard geometry',
    label: 'RGL must preserve explicit vertical positions without implicit compaction',
  });
}

if (!/getShortcutContext[\s\S]*?data-widget-selection-control[\s\S]*?button[\s\S]*?a[\s\S]*?\[role="button"\][\s\S]*?\.canvas-frame[\s\S]*?\.widget-card/.test(dashboardShortcutsSource)
  || !/focusedWidget[\s\S]*?focusedWidget\.id !== selectedWidgetId[\s\S]*?setSelectedWidgetId\(focusedWidget\.id\)/.test(dashboardShortcutsSource)
  || !/const shortcutContext = getShortcutContext\(event\.target\);[\s\S]*?if \(!shortcutContext\) return;/.test(dashboardShortcutsSource)) {
  findings.push({
    file: 'frontend/src/useDashboardWidgetShortcuts.ts',
    line: 1,
    action: 'copy or delete dashboard widget',
    label: 'shortcuts must stay in canvas context, ignore controls, and target the focused card',
  });
}

if (!/onAutoSize[\s\S]*?自动尺寸[\s\S]*?onAutoArrange[\s\S]*?自动排版/.test(dashboardLayoutToolbarSource)
  || !/拖动组件可移动；拖动右下角可调整大小/.test(dashboardLayoutToolbarSource)
  || !/全选组件/.test(dashboardLayoutToolbarSource)
  || !/bi-visually-hidden[\s\S]*?Shift 加方向键调整大小/.test(dashboardLayoutToolbarSource)
  || /LayoutNumberInput|type="number"|精确设置/.test(dashboardLayoutToolbarSource)
  || !/onAutoSize=\{autoSizeLayout\}[\s\S]*?onAutoArrange=\{autoArrangeLayout\}/.test(dashboardEditorSource)
  || !/createAutoSizedDashboardLayout[\s\S]*?function autoSizeLayout\(\)[\s\S]*?function autoArrangeLayout\(\)/.test(dashboardControllerSource)) {
  findings.push({
    file: 'frontend/src/DashboardLayoutSelectionToolbar.tsx',
    line: 1,
    action: 'simplify dashboard layout controls',
    label: 'mouse-first guidance plus separate automatic sizing and compact arrangement',
  });
}

if (!/function persistDashboardDraft[\s\S]*?appendDashboardLayoutItems\(\[\], widgets\.map\(/.test(appSource)
  || !/useDashboardWidgetActions\(\{[\s\S]*?<LazyDashboardEditor[\s\S]*?\{\.\.\.editorActions\}/.test(appSource)
  || !/function addWidgetsFromRecommendations[\s\S]*?const selectedRecommendations = recommendations\.filter\([\s\S]*?appendNewDashboardWidgets\(nextWidgets\)/.test(widgetActionsSource)
  || /function addWidgetsFromRecommendations[\s\S]*?\.slice\(0,\s*6\)/.test(widgetActionsSource)
  || !/function appendWidgetCopy[\s\S]*?setLayout\(\(current\) => appendCopiedDashboardWidgetLayout\(\s*current,\s*target\.id,\s*getDefaultLayoutForType\(target\.type, nextWidget\.id, current\.length\)/.test(widgetActionsSource)
  || !/pasteWidget\(cloneWidget\(copiedWidget\)\)/.test(dashboardShortcutsSource)
  || /setLayout|updateWidgets/.test(dashboardShortcutsSource)
  || !/appendDashboardLayoutItems\(\[\], \[\.\.\.retained, \.\.\.missing\]\)/.test(dashboardControllerSource)
  || !/function resolveDashboardMutationState[\s\S]*?restoreDashboardState\(context\.payload, dashboardKey, false\)[\s\S]*?function persistDashboardAction[\s\S]*?appendDashboardLayoutItems\(state\.baseLayout,[\s\S]*?newWidgets\.map\([\s\S]*?function insertRecommendedWidgets[\s\S]*?persistDashboardAction\(context, targetDashboard, state, nextWidgets\)[\s\S]*?function insertWidget[\s\S]*?persistDashboardAction\(context, targetDashboard, state, \[nextWidget\]\)/.test(agentDashboardExecutorSource)) {
  findings.push({
    file: 'frontend/src/dashboardLayout.ts',
    line: 1,
    action: 'add dashboard widgets',
    label: 'all manual, recommendation, duplicate, paste, fallback, and Agent insertion paths must allocate collision-free layout',
  });
}

for (const rule of rules) {
  const regex = new RegExp(escapeRegExp(rule.action), 'g');
  const actual = (source.match(regex) ?? []).length;
  if (actual !== actionCounts[rule.action]) {
    findings.push({
      file: 'frontend/src/DashboardWidgetCard.tsx',
      line: 1,
      action: rule.action,
      label: rule.label,
      button: `Action count mismatch: scanned ${actionCounts[rule.action]}, regex ${actual}`,
    });
  }
}

if (findings.length) {
  console.error(JSON.stringify({
    ok: false,
    message: 'Dashboard widgets and controls must expose keyboard and screen reader semantics.',
    findings,
  }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({
  ok: true,
  checked: [
    'frontend/src/DashboardEditor.tsx',
    'frontend/src/DashboardEditorChrome.tsx',
    'frontend/src/DashboardWidgetCard.tsx',
    'frontend/src/DashboardWidgetCardChrome.tsx',
    'frontend/src/DashboardRelationshipWidgetCard.tsx',
    'frontend/src/DashboardPivotWidgetCard.tsx',
    'frontend/src/dashboardLayout.ts',
    'frontend/src/useDashboardLayoutSelection.ts',
    'frontend/src/DashboardLayoutSelectionToolbar.tsx',
    'frontend/src/useDashboardWidgetShortcuts.ts',
    'frontend/src/useDashboardWidgetActions.ts',
    'frontend/src/App.tsx',
    'frontend/src/useDashboardEditorController.ts',
    'frontend/src/agentDashboardActionExecutor.ts',
  ],
  charting: 'frontend/src/charting.tsx',
  actionCounts,
}, null, 2));
