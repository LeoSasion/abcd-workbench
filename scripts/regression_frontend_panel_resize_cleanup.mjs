import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend', 'src', 'App.tsx');
const dashboardEditorPath = path.join(projectRoot, 'frontend', 'src', 'DashboardEditor.tsx');
const resizeHookPath = path.join(projectRoot, 'frontend', 'src', 'useHorizontalPanelResize.ts');
const shellLayoutPath = path.join(projectRoot, 'frontend', 'src', 'styles-shell-layout.css');
const app = fs.readFileSync(appPath, 'utf8');
const dashboardEditor = fs.readFileSync(dashboardEditorPath, 'utf8');
const resizeHook = fs.readFileSync(resizeHookPath, 'utf8');
const shellLayout = fs.readFileSync(shellLayoutPath, 'utf8');

function assertMatch(source, pattern, rule, detail, findings) {
  if (!pattern.test(source)) findings.push({ rule, detail });
}

const findings = [];

const checks = [
  {
    rule: 'inspector-resize-shared-hook-missing',
    detail: 'DashboardEditor inspector resize should use the shared horizontal panel resize lifecycle.',
    source: dashboardEditor,
    pattern: /const\s+beginInspectorResize\s*=\s*useHorizontalPanelResize\(\{[\s\S]*?direction:\s*'left'[\s\S]*?disabled:\s*inspectorCollapsed/,
  },
  {
    rule: 'inspector-resize-keyboard-contract-missing',
    detail: 'Dashboard inspector separator should expose value semantics and use shared keyboard resizing.',
    source: `${dashboardEditor}\n${resizeHook}`,
    pattern: /role="separator"[\s\S]*?aria-orientation="vertical"[\s\S]*?aria-valuemin=\{INSPECTOR_WIDTH_MIN\}[\s\S]*?aria-valuemax=\{INSPECTOR_WIDTH_MAX\}[\s\S]*?aria-valuenow=\{inspectorWidth\}[\s\S]*?tabIndex=\{0\}[\s\S]*?resizeHorizontalPanelWithKeyboard[\s\S]*?event\.key === 'Home'[\s\S]*?event\.key === 'End'[\s\S]*?event\.key !== 'ArrowLeft'/,
  },
  {
    rule: 'asset-panel-resize-shared-hook-missing',
    detail: 'App asset panel resize should use the shared horizontal panel resize lifecycle.',
    source: app,
    pattern: /const\s+beginAssetPanelResize\s*=\s*useHorizontalPanelResize\(\{[\s\S]*?direction:\s*'right'[\s\S]*?disabled:\s*assetPanelCollapsed/,
  },
  {
    rule: 'asset-panel-toggle-long-press-resize-missing',
    detail: 'The asset panel toggle should use delayed shared resizing while preserving its click handler.',
    source: app,
    pattern: /const\s+beginAssetPanelToggleResize\s*=\s*useHorizontalPanelResize\(\{[\s\S]*?activationDelayMs:\s*ASSET_PANEL_TOGGLE_RESIZE_DELAY_MS[\s\S]*?onMouseDown=\{handleAssetPanelToggleMouseDown\}[\s\S]*?onClick=\{handleAssetPanelToggleClick\}/,
  },
  {
    rule: 'asset-panel-toggle-drag-click-suppression-missing',
    detail: 'A completed long-press resize should consume the following mouse click without breaking ordinary clicks.',
    source: app,
    pattern: /const\s+handleAssetPanelToggleClick\s*=\s*useCallback\(\(\)\s*=>\s*\{[\s\S]*?assetPanelToggleResizeActivatedRef\.current[\s\S]*?setAssetPanelCollapsed/,
  },
  {
    rule: 'delayed-panel-resize-activation-missing',
    detail: 'Shared panel resizing should defer activation until movement occurs after the configured hold delay.',
    source: resizeHook,
    pattern: /activationDelayMs\?:\s*number[\s\S]*?Date\.now\(\)\s*-\s*pressedAt\s*<\s*activationDelayMs[\s\S]*?activate\(\)/,
  },
  {
    rule: 'resize-start-should-clear-prior-listeners',
    detail: 'Shared resize start should clear unfinished listeners before registering a new drag.',
    source: resizeHook,
    pattern: /cleanupRef\.current\?\.\(\)[\s\S]*?window\.addEventListener\('mousemove',\s*handleMove\)/,
  },
  {
    rule: 'resize-cleanup-should-remove-window-listeners',
    detail: 'Shared resize cleanup should remove mouse listeners and body drag state.',
    source: resizeHook,
    pattern: /const\s+handleUp\s*=\s*\(\)\s*=>\s*cleanup\(\)[\s\S]*?document\.body\.classList\.remove\('is-panel-resizing'\)[\s\S]*?window\.removeEventListener\('mousemove',\s*handleMove\)[\s\S]*?window\.removeEventListener\('mouseup',\s*handleUp\)[\s\S]*?cleanupRef\.current\s*=\s*null/,
  },
  {
    rule: 'resize-unmount-cleanup-missing',
    detail: 'Shared resize lifecycle should release active listeners on unmount.',
    source: resizeHook,
    pattern: /useEffect\(\(\)\s*=>\s*\(\)\s*=>\s*\{\s*cleanupRef\.current\?\.\(\);\s*cleanupRef\.current\s*=\s*null;\s*\},\s*\[\]\)/,
  },
  {
    rule: 'collapsed-panel-toggle-hit-target-too-small',
    detail: 'Collapsed asset and inspector toggles should retain a stable 28px hit target.',
    source: shellLayout,
    pattern: /\.bi-shell\.asset-panel-collapsed\s+\.asset-panel-toggle\s*\{[\s\S]*?width:\s*28px !important;[\s\S]*?min-width:\s*28px;[\s\S]*?\.editor-content\.inspector-collapsed\s+\.inspector-panel-toggle\s*\{[\s\S]*?width:\s*28px !important;[\s\S]*?min-width:\s*28px;/,
  },
];

for (const check of checks) {
  assertMatch(check.source, check.pattern, check.rule, check.detail, findings);
}

const payload = {
  ok: findings.length === 0,
  checked: ['frontend/src/App.tsx', 'frontend/src/DashboardEditor.tsx', 'frontend/src/useHorizontalPanelResize.ts', 'frontend/src/styles-shell-layout.css'],
  sharedHook: 'useHorizontalPanelResize',
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
