import assert from 'node:assert/strict';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { runInNewContext } from 'node:vm';
import { applyVisualTheme } from './lib/visual_theme.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const scriptPath = path.join(projectRoot, 'scripts', 'visual-check-themes.mjs');
const text = fs.readFileSync(scriptPath, 'utf8');

const requiredHoverTargets = [
  { name: 'widget-card', selector: '.widget-card' },
  { name: 'active-asset-item', selector: '.asset-item.active' },
  { name: 'component-palette-button', selector: '.component-palette button' },
  { name: 'topbar-primary-button', selector: '.toolbar-action-button.primary, .bi-topbar .semi-button-primary' },
  { name: 'interactive-chart-canvas', selector: '.chart-canvas.interactive' },
];

const checks = [
  {
    rule: 'interactive-collector-exists',
    ok: /async function collectInteractiveThemeIssues\s*\(/.test(text),
    detail: 'visual-check-themes.mjs must keep a dedicated interactive theme collector.',
  },
  {
    rule: 'hover-action-used',
    ok: /\.hover\(\{\s*timeout:\s*5000\s*\}\)/.test(text),
    detail: 'Interactive theme checks must exercise real CSS hover state with Playwright.',
  },
  {
    rule: 'low-contrast-hover-detected',
    ok: text.includes("type: 'low-contrast-hover'"),
    detail: 'Interactive theme checks must fail on low-contrast hover text.',
  },
  {
    rule: 'dark-bright-hover-detected',
    ok: text.includes("type: 'bright-hover-background'") && /theme\.mode\s*===\s*'dark'/.test(text),
    detail: 'Interactive theme checks must fail when dark themes produce bright hover backgrounds.',
  },
  {
    rule: 'button-visible-text-layer-used',
    ok: text.includes(".semi-button-content,.semi-button-content-right,strong,span") && /colors\.sampleHoverContrast\(textElement,\s*element\)/.test(text),
    detail: 'Interactive theme checks must measure the visible Semi button text layer and text-fill color, not only the button root color.',
  },
  {
    rule: 'interactive-issues-merged',
    ok: /\.\.\.\s*await collectInteractiveThemeIssues\(page,\s*theme,\s*colors\)/.test(text),
    detail: 'Interactive theme issues must be merged into each theme/viewport result.',
  },
];

for (const target of requiredHoverTargets) {
  checks.push({
    rule: `hover-target-${target.name}`,
    ok: text.includes(`name: '${target.name}'`) && text.includes(`selector: '${target.selector}'`),
    detail: `Missing required hover target ${target.name} (${target.selector}).`,
  });
}

const findings = checks
  .filter((check) => !check.ok)
  .map(({ rule, detail }) => ({ file: 'scripts/visual-check-themes.mjs', rule, detail }));

async function assertProductThemeApplication() {
  const baseUrl = 'https://fixture.invalid/';
  const scope = { userWorkspaceKey: 'fixture-parent', workspaceKey: 'fixture-sandbox' };
  const theme = { themeKey: 'fixture-dark', mode: 'dark' };
  const payload = {
    userWorkspaceRegistry: { activeUserWorkspaceKey: scope.userWorkspaceKey },
    workspaceRegistry: { activeUserWorkspaceKey: scope.userWorkspaceKey, activeWorkspaceKey: scope.workspaceKey },
    dashboardData: {
      workspace: { userWorkspaceKey: scope.userWorkspaceKey, key: scope.workspaceKey },
      config: {
        preferences: { themeKey: 'L1', keep: true },
        preferenceSettings: { context: { ...scope }, effective: { themeKey: 'L1', keep: true }, overrides: { workspace: {} } },
        themePalettes: [theme],
      },
    },
  };
  const fixture = ({ renderer, headers = {}, changePayload, status = 200, failReload, ignoreProjection } = {}) => {
    const state = { key: 'L1', root: 'light', body: 'light' };
    const showTheme = (selected) => {
      state.key = selected.themeKey;
      state.root = selected.mode;
      state.body = selected.mode;
    };
    const calls = [];
    const document = {
      documentElement: { get dataset() { return { biThemeKey: state.key, biThemeMode: state.root }; } },
      body: { getAttribute() { return state.body; } },
    };
    const window = renderer && { applyAbcdThemePalette(palette) {
      calls.push('renderer');
      showTheme(palette);
      if (renderer === 'stale-body') state.body = 'light';
    } };
    let activeRoute;
    const page = {
      async evaluate(callback, argument) {
        return runInNewContext(`(${callback})(argument)`, { document, window: window ?? {}, argument });
      },
      async route(match, handler) {
        assert.ok(match(new URL('/api/app-bootstrap', baseUrl)));
        assert.ok(!match(new URL('/api/preferences', baseUrl)) && !match(new URL('https://other.invalid/api/app-bootstrap')));
        calls.push('route');
        activeRoute = { match, handler };
      },
      async unroute(match, handler) {
        assert.deepEqual({ match, handler }, activeRoute);
        calls.push('unroute');
        activeRoute = null;
      },
    };
    const responsePayload = structuredClone(payload);
    changePayload?.(responsePayload);
    async function openDashboard() {
      calls.push('reload');
      if (failReload) throw new Error('Fixture legacy app did not load');
      const response = {
        ok: () => status === 200, status: () => status, json: async () => structuredClone(responsePayload),
        headers: () => ({ 'content-length': '24', 'content-encoding': 'gzip', 'cache-control': 'no-store' }),
      };
      await activeRoute.handler({
        request: () => ({ method: () => 'GET', headers: () => ({
          'x-bi-user-workspace-key': scope.userWorkspaceKey, 'x-bi-workspace-key': scope.workspaceKey, ...headers,
        }) }),
        async fetch(options) { assert.deepEqual(options, { maxRedirects: 0 }); calls.push('fetch'); return response; },
        async fulfill(projected) {
          assert.equal(projected.response, response);
          if (!projected.json) { calls.push('original'); return; }
          calls.push('projected');
          assert.deepEqual(projected.headers, { 'cache-control': 'no-store' });
          const expected = structuredClone(responsePayload);
          expected.dashboardData.config.preferences.themeKey = theme.themeKey;
          if (expected.dashboardData.config.preferenceSettings) expected.dashboardData.config.preferenceSettings.effective.themeKey = theme.themeKey;
          assert.deepEqual(projected.json, expected, 'Only the effective theme selection should be projected.');
          if (!ignoreProjection) showTheme(theme);
        },
        async abort() { calls.push('abort'); },
      });
    }
    return { calls, apply: () => applyVisualTheme(page, theme, { baseUrl, scope, openDashboard }) };
  };
  const cases = [
    [{ renderer: 'current' }, null, ['renderer']],
    [{ renderer: 'stale-body' }, /was not applied by the dashboard/, ['renderer']],
    [{}, null, ['route', 'reload', 'fetch', 'projected', 'unroute']],
    [{ changePayload: (response) => { delete response.dashboardData.workspace; } }, null, ['route', 'reload', 'fetch', 'projected', 'unroute']],
    [{ headers: { 'x-bi-user-workspace-key': 'other' } }, /request is outside/, ['route', 'reload', 'abort', 'unroute']],
    [{ headers: { 'x-bi-workspace-key': 'other' } }, /request is outside/, ['route', 'reload', 'abort', 'unroute']],
    [{ changePayload: (response) => { response.dashboardData.workspace.key = 'other'; } }, /response is outside/,
      ['route', 'reload', 'fetch', 'original', 'unroute']],
    [{ changePayload: (response) => { response.dashboardData.config.preferenceSettings.context.userWorkspaceKey = 'other'; } }, /response is outside/,
      ['route', 'reload', 'fetch', 'original', 'unroute']],
    [{ status: 503 }, /HTTP 503/, ['route', 'reload', 'fetch', 'original', 'unroute']],
    [{ changePayload: (response) => { response.dashboardData.config.themePalettes = []; } }, /missing from the legacy/,
      ['route', 'reload', 'fetch', 'original', 'unroute']],
    [{ failReload: true }, /did not load/, ['route', 'reload', 'unroute']],
    [{ ignoreProjection: true }, /was not applied by the dashboard/, ['route', 'reload', 'fetch', 'projected', 'unroute']],
  ];
  for (const [options, failure, expected] of cases) {
    const attempt = fixture(options);
    if (failure) await assert.rejects(attempt.apply, failure);
    else await attempt.apply();
    assert.deepEqual(attempt.calls, expected);
  }
  return cases.length;
}

let applicationCaseCount = 0;
try {
  applicationCaseCount = await assertProductThemeApplication();
} catch (error) {
  findings.push({ file: 'scripts/lib/visual_theme.mjs', rule: 'theme-application', detail: String(error) });
}

const payload = {
  ok: findings.length === 0,
  checked: 'scripts/visual-check-themes.mjs',
  hoverTargetCount: requiredHoverTargets.length,
  ruleCount: checks.length,
  applicationCaseCount,
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
