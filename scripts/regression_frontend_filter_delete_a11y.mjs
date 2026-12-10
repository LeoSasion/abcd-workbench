import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const sources = new Map([
  ['frontend/src/App.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'App.tsx'), 'utf8')],
  ['frontend/src/AppPanelBody.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'AppPanelBody.tsx'), 'utf8')],
  ['frontend/src/DashboardFilterPanel.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'DashboardFilterPanel.tsx'), 'utf8')],
  ['frontend/src/DashboardFilterRuleEditor.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'DashboardFilterRuleEditor.tsx'), 'utf8')],
  ['frontend/src/DashboardEditor.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'DashboardEditor.tsx'), 'utf8')],
  ['frontend/src/DashboardEditorChrome.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'DashboardEditorChrome.tsx'), 'utf8')],
  ['frontend/src/DashboardInspectorPanel.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'DashboardInspectorPanel.tsx'), 'utf8')],
  ['frontend/src/DashboardWidgetPropertiesPanel.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'DashboardWidgetPropertiesPanel.tsx'), 'utf8')],
  ['frontend/src/ViewWorkspace.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'ViewWorkspace.tsx'), 'utf8')],
  ['frontend/src/PivotViewWorkspace.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'PivotViewWorkspace.tsx'), 'utf8')],
  ['frontend/src/ViewDraftFilterEditor.tsx', fs.readFileSync(path.join(projectRoot, 'frontend', 'src', 'ViewDraftFilterEditor.tsx'), 'utf8')],
]);

function lineNumberAt(source, index) {
  return source.slice(0, index).split(/\r?\n/).length;
}

function inspectButtonAround(file, action) {
  const source = sources.get(file) ?? '';
  const actionIndex = source.indexOf(action);
  if (actionIndex === -1) {
    return { found: false, line: 1, block: '' };
  }
  const start = source.lastIndexOf('<Button', actionIndex);
  const end = source.indexOf('/>', actionIndex);
  return {
    found: true,
    line: lineNumberAt(source, actionIndex),
    block: start === -1 || end === -1
      ? source.slice(Math.max(0, actionIndex - 240), actionIndex + 240)
      : source.slice(start, end + 2),
  };
}

const checks = [
  {
    label: 'global filter delete',
    file: 'frontend/src/DashboardFilterRuleEditor.tsx',
    action: 'onClick={onDelete}',
    expectedLabel: '删除筛选条件',
  },
  {
    label: 'widget filter delete',
    file: 'frontend/src/DashboardWidgetPropertiesPanel.tsx',
    action: 'selectedWidgetFilters.filter((item) => item.id !== filter.id)',
    expectedLabel: '删除组件筛选条件',
  },
  {
    label: 'view filter delete',
    file: 'frontend/src/ViewDraftFilterEditor.tsx',
    action: 'setDraftFilters((current) => current.filter((item) => item.id !== filter.id))',
    labelProp: 'deleteLabel',
  },
];

const findings = [];
const dashboardChromeSource = sources.get('frontend/src/DashboardEditorChrome.tsx') ?? '';

for (const check of checks) {
  const result = inspectButtonAround(check.file, check.action);
  if (!result.found) {
    findings.push({
      file: check.file,
      line: result.line,
      label: check.label,
      issue: 'Delete action not found',
    });
    continue;
  }
  const expectedAttributeValue = check.labelProp ? `{${check.labelProp}}` : `"${check.expectedLabel}"`;
  if (!result.block.includes(`aria-label=${expectedAttributeValue}`) || !result.block.includes(`title=${expectedAttributeValue}`)) {
    findings.push({
      file: check.file,
      line: result.line,
      label: check.label,
      issue: 'Filter delete icon button must expose matching aria-label and title.',
      button: result.block.replace(/\s+/g, ' ').trim().slice(0, 360),
    });
  }
}

for (const [file, expectedLabel] of [
  ['frontend/src/ViewWorkspace.tsx', '删除视图筛选条件'],
  ['frontend/src/PivotViewWorkspace.tsx', '删除透视筛选条件'],
]) {
  const source = sources.get(file);
  const editor = source.match(/<ViewDraftFilterEditor\b[\s\S]*?\/>/);
  if (!editor?.[0].includes(`deleteLabel="${expectedLabel}"`)) {
    findings.push({
      file,
      line: editor ? lineNumberAt(source, editor.index) : 1,
      label: 'view filter delete',
      issue: 'The shared view filter editor must receive the view’s delete label.',
    });
  }
}

if (!dashboardChromeSource.includes('applicableFilters.map((filter) => renderFilterTag(filter))')
  || !dashboardChromeSource.includes('staleFilters.map((filter) => renderFilterTag(filter, true))')
  || !/const renderFilterTag = [\s\S]*?<DashboardFilterTag[\s\S]*?onRemove=\{removeFilter\}/.test(dashboardChromeSource)
  || dashboardChromeSource.includes('applicableFilters.slice(0, 3)')
  || !dashboardChromeSource.includes('closable')
  || !dashboardChromeSource.includes('onClose={() => onRemove(filter)}')
  || !dashboardChromeSource.includes('按删除键或关闭图标取消')) {
  findings.push({
    file: 'frontend/src/DashboardEditorChrome.tsx',
    line: 1,
    label: 'dashboard filter removable tags',
    issue: 'Every visible dashboard filter must expose an accessible individual remove interaction.',
  });
}

if (!/activeFilterCount > 0[\s\S]*?aria-label="清空全部筛选"[\s\S]*?>清空全部</.test(dashboardChromeSource)) {
  findings.push({
    file: 'frontend/src/DashboardEditorChrome.tsx',
    line: 1,
    label: 'dashboard clear all filters',
    issue: 'Dashboard preview and edit modes must expose one accessible clear-all action.',
  });
}

if (findings.length) {
  console.error(JSON.stringify({
    ok: false,
    message: 'Filter delete icon buttons should be accessible.',
    findings,
  }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({
  ok: true,
  checked: [...sources.keys()],
  filterDeleteButtonCount: checks.length + 2,
}, null, 2));
