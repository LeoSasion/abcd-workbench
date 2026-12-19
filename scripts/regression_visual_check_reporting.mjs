import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import fs from 'node:fs/promises';
import { createServer } from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const temporaryRoot = path.join(await fs.realpath(projectRoot), 'tmp');
await fs.mkdir(temporaryRoot, { recursive: true });
assert.equal(await fs.realpath(temporaryRoot), temporaryRoot, 'Visual fixture root must be inside the repository.');
const fixture = await fs.mkdtemp(path.join(temporaryRoot, 'visual-report-'));
const scripts = {
  general: { script: 'visual-check.mjs', output: 'ui-audit', failureType: 'visual-boot-failure', fields: ['themeSamples'] },
  theme: { script: 'visual-check-themes.mjs', output: 'ui-theme-audit', failureType: 'theme-boot-failure', fields: ['themeCount', 'viewportCount', 'checkCount'] },
};
const run = promisify(execFile);
const fakePackage = path.join(fixture, 'scripts', 'fake-playwright.cjs');
let unavailablePalettes = false;
let activePalette = false;
const server = createServer((request, response) => {
  if (request.url !== '/api/dashboard-data') {
    response.writeHead(404).end();
    return;
  }
  if (unavailablePalettes) {
    response.writeHead(503).end();
    return;
  }
  response.writeHead(200, { 'content-type': 'application/json' });
  response.end(JSON.stringify({ config: { themePalettes: [{ themeKey: 'fixture', mode: 'dark', tokens: {}, enabled: activePalette }] } }));
});

try {
  await fs.mkdir(path.join(fixture, 'scripts', 'lib'), { recursive: true });
  for (const relative of [
    ...Object.values(scripts).map(({ script }) => script),
    'lib/fixture_url.mjs', 'lib/visual_audit_reporting.mjs', 'lib/browser_audit_runtime.mjs', 'lib/visual_theme.mjs', 'lib/visual_color.mjs',
  ]) {
    await fs.copyFile(path.join(projectRoot, 'scripts', relative), path.join(fixture, 'scripts', relative));
  }
  await fs.writeFile(fakePackage, `
const fs = require('node:fs/promises');
const mode = process.env.VISUAL_FIXTURE_MODE;
exports.chromium = {
  async launch({ executablePath }) {
    if (executablePath !== process.env.UI_AUDIT_BROWSER) throw new Error('fixture browser override was ignored');
    if (mode === 'launch') throw new Error('fixture browser launch failed');
    let pages = 0;
    return {
      async newPage() {
        const initial = ++pages === 1;
        let bodyMode = 'light';
        let paletteApplied = false;
        let hovered;
        const contrastFixture = ['contrast', 'general-contrast'].includes(mode);
        const generalContrastFixture = mode === 'general-contrast';
        const handles = new Set();
        const root = { dataset: {}, style: { setProperty() {} }, scrollWidth: 1000,
          computed: { backgroundColor: 'rgb(255, 255, 255)',
            getPropertyValue: (key) => key === '--bi-accent-readable-solid' ? 'rgb(0, 0, 0)' : '',
          },
        };
        function label(textContent, fontSize, fontWeight, color, webkitTextFillColor = color) {
          return {
            textContent, parentElement: root, tagName: 'BUTTON', className: '', childNodes: [],
            getBoundingClientRect: () => ({ width: 160, height: 32, left: 0, right: 160 }),
            closest: () => null,
            matches: (selector) => selector.split(',').includes('button'),
            getAttribute: () => null,
            querySelector: () => null,
            computed: { fontSize, fontWeight, color, webkitTextFillColor },
          };
        }
        function primaryButton(button, child = null) {
          button.className = 'table-action-button primary';
          button.classList = { contains: (name) => name === 'primary' };
          button.closest = (selector) => selector === '.table-action-button.primary' ? button : null;
          button.querySelector = () => child;
          button.matches = (selector) => selector === '.table-action-button.primary' || selector.split(',').includes('button');
          if (child) {
            child.closest = button.closest;
            child.parentElement = button;
          }
          return button;
        }
        const gray = 'rgb(136, 136, 136)';
        const white = 'rgb(255, 255, 255)';
        const black = 'rgb(0, 0, 0)';
        const hoverButton = label('Hover label', '14px', '700', black);
        const hoverText = label('Hover label', '14px', '700', black);
        hoverButton.matches = (selector) => selector.includes('button');
        hoverButton.querySelector = () => hoverText;
        const hoverAsset = label('Hover above sentinel', '14px', '700', black);
        hoverAsset.matches = (selector) => selector.includes('.asset-item');
        const hoverTargets = new Map([
          ['.asset-item.active', hoverAsset],
          ['.toolbar-action-button.primary, .bi-topbar .semi-button-primary', hoverButton],
        ]);
        const invisiblePrimaryLabel = label('Invisible primary label', '14px', '400', white);
        const readablePrimaryLabel = label('Readable primary label', '14px', '400', black);
        const targets = [
          label('Small bold', '14px', '700', gray), label('18px regular', '18px', '400', gray),
          label('14pt bold', '18.6667px', '700', gray), label('18pt regular', '24px', '400', gray),
          label('Invisible fill', '14px', '400', black, white), label('Readable fill', '14px', '400', white, black),
          primaryButton(label('Unpainted token', '14px', '400', white)),
          label('Translucent text', '14px', '400', 'rgba(0, 0, 0, 0.5)'),
          label('Translucent sRGB fill', '14px', '400', black, 'color(srgb 0 0 0 / 0.5)'),
          label('Transparent text', '14px', '400', 'rgba(0, 0, 0, 0)'),
          primaryButton(label('Invisible primary label', '14px', '400', black), invisiblePrimaryLabel), invisiblePrimaryLabel,
          primaryButton(label('Readable primary label', '14px', '400', white), readablePrimaryLabel), readablePrimaryLabel,
          hoverButton, hoverAsset,
        ];
        const document = { getAnimations: () => [], documentElement: root, body: { getAttribute() { return bodyMode; } },
          querySelector: (selector) => (contrastFixture && hoverTargets.get(selector)) || {},
          querySelectorAll: (selector) => contrastFixture && (selector.startsWith('.bi-shell button,') || selector.startsWith('button,.semi-button,')) ? targets : [],
        };
        const window = { innerWidth: 1000, innerHeight: 1000,
          localStorage: { getItem() { return null; } },
          sessionStorage: { getItem() { return null; } },
          getComputedStyle(element) {
            if (hovered === hoverButton && element === hoverText) return { ...element.computed, webkitTextFillColor: white };
            if (hovered === hoverAsset && element === hoverAsset) return { ...element.computed, webkitTextFillColor: gray };
            return element.computed;
          },
          applyAbcdThemePalette(palette) {
            root.dataset.biThemeKey = palette.themeKey;
            root.dataset.biThemeMode = palette.mode;
            if (mode !== 'stale-renderer') bodyMode = palette.mode;
            paletteApplied = true;
          },
        };
        return {
          on() {},
          off() {},
          async setViewportSize() {},
          async goto() {
            if (!['success', 'close-after-success', 'renderer', 'stale-renderer', 'contrast', 'general-contrast', 'sampler-error'].includes(mode)) throw new Error('fixture page open failed');
            paletteApplied = false;
            hovered = undefined;
          },
          async waitForSelector() {},
          async waitForLoadState() {},
          async waitForTimeout() {},
          keyboard: { async press() {} },
          locator(selector) {
            const target = contrastFixture && hoverTargets.get(selector);
            const entry = {
              async isVisible() { return true; },
              async count() { return target || (generalContrastFixture && selector.startsWith('.left-rail .rail-button[title="仪表盘"')) ? 1 : 0; },
              async hover() { hovered = target; },
              async textContent() { return '仪表盘'; },
            };
            return { ...entry, first: () => entry };
          },
          async evaluate(callback, argument) {
            if (argument?.colors || handles.has(argument)) {
              const handle = argument?.colors || argument;
              if (!handles.has(handle)) throw new Error('fixture sampler handle was already disposed');
              if (mode === 'sampler-error') throw new Error('fixture inspection failed');
              argument = argument?.colors ? { ...argument, colors: handle.value } : handle.value;
            }
            return new Function('window', 'document', 'requestAnimationFrame', 'argument', 'return (' + callback + ')(argument);')(window, document, fn => fn(), argument);
          },
          async evaluateHandle(callback) {
            const value = await this.evaluate(callback);
            const handle = { value, async dispose() {
              if (!handles.delete(handle)) throw new Error('fixture sampler handle was disposed twice');
            } };
            handles.add(handle);
            return handle;
          },
          async screenshot(options) {
            if (mode === 'screenshot') throw new Error('fixture screenshot failed');
            if (mode === 'renderer' && !paletteApplied) throw new Error('fixture product palette renderer was not used');
            await fs.writeFile(options.path, 'fixture screenshot');
          },
          async close() {
            if (handles.size) throw new Error('fixture sampler handle leaked');
            if (initial && mode === 'cleanup') throw new Error('fixture page close failed');
          },
        };
      },
      async close() {
        if (['cleanup', 'close-after-success'].includes(mode)) throw new Error('fixture browser close failed');
      },
    };
  },
};
`);
  await new Promise((resolve, reject) => server.listen(0, '127.0.0.1', resolve).once('error', reject));
  const baseUrl = `http://127.0.0.1:${server.address().port}/`;
  const cases = [
    { entry: scripts.theme, mode: 'success' },
    { entry: scripts.theme, mode: 'renderer' },
    { entry: scripts.theme, mode: 'contrast' },
    { entry: scripts.general, mode: 'general-contrast' },
    { entry: scripts.theme, mode: 'sampler-error', detail: 'fixture inspection failed' },
    { entry: scripts.theme, mode: 'stale-renderer', detail: 'Theme fixture was not applied by the dashboard (theme fixture, root dark, body light).' },
    { entry: scripts.theme, mode: 'palettes', detail: 'Cannot fetch dashboard data: HTTP 503' },
    { entry: scripts.general, mode: 'launch', detail: 'fixture browser launch failed' },
    { entry: scripts.theme, mode: 'page', detail: 'fixture page open failed' },
    { entry: scripts.general, mode: 'screenshot', detail: 'fixture page open failed' },
    { entry: scripts.theme, mode: 'screenshot', detail: 'fixture page open failed' },
    { entry: scripts.general, mode: 'cleanup', detail: 'fixture page open failed', cleanup: ['page', 'browser'] },
    { entry: scripts.theme, mode: 'close-after-success', cleanup: ['browser'] },
  ];
  for (const { entry, mode, detail, cleanup = [] } of cases) {
    unavailablePalettes = mode === 'palettes';
    activePalette = ['renderer', 'stale-renderer', 'contrast', 'sampler-error'].includes(mode);
    const result = await run(process.execPath, [path.join(fixture, 'scripts', entry.script)], {
      cwd: fixture,
      timeout: 10000,
      env: {
        ...process.env,
        NODE_USE_ENV_PROXY: '0',
        NO_PROXY: '127.0.0.1',
        UI_AUDIT_URL: baseUrl,
        UI_AUDIT_BROWSER: path.join(fixture, 'no-browser-executable'),
        PLAYWRIGHT_PACKAGE: './fake-playwright.cjs',
        VISUAL_FIXTURE_MODE: mode,
      },
    }).then((output) => ({ ...output, code: 0 }), (error) => error);
    const expectedOk = !detail && cleanup.length === 0 && !['contrast', 'general-contrast'].includes(mode);
    assert.equal(result.code, expectedOk ? 0 : 1, `${entry.script} ${mode}: ${result.stderr || result.stdout}`);
    const summaryPath = path.join(fixture, 'tmp', entry.output, 'summary.json');
    const json = await fs.readFile(summaryPath, 'utf8');
    const summary = JSON.parse(json);
    assert.equal(result.stdout.trimEnd(), json);
    assert.equal(summary.baseUrl, baseUrl);
    assert.equal(summary.ok, expectedOk);
    assert.equal(summary.issueCount, summary.results.flatMap(({ issues }) => issues).length);
    for (const field of entry.fields) assert.ok(Object.hasOwn(summary, field), `Missing ${field}`);
    if (mode === 'renderer') {
      assert.equal(summary.themeCount, 1);
      assert.equal(summary.results.length, summary.viewportCount);
      assert.ok(summary.results.every((result) => result.themeKey === 'fixture'));
    }
    if (['contrast', 'general-contrast'].includes(mode)) {
      const scans = mode === 'contrast' ? summary.results : summary.results.filter(({ target }) => target === 'dashboards');
      assert.equal(scans.length, mode === 'contrast' ? summary.viewportCount : summary.themeSamples.length, JSON.stringify(summary.results.slice(0, 2)));
      assert.ok(scans.length, 'The contrast fixture must reach a real audit entry.');
      const expectedText = [
        'Small bold', '18px regular', 'Invisible fill', 'Unpainted token',
        'Translucent text', 'Translucent sRGB fill', 'Invisible primary label',
      ];
      for (const { issues } of scans) {
        const textFindings = issues.filter(({ type }) => type === 'low-contrast-text');
        assert.deepEqual(textFindings.map(({ detail }) => detail.split('"')[1]), expectedText);
        const srgbFinding = textFindings.find(({ detail }) => detail.includes('"Translucent sRGB fill"'));
        assert.ok(srgbFinding.detail.includes('contrast=3.98 color=color(srgb 0 0 0 / 0.5)'), srgbFinding.detail);
        if (mode === 'general-contrast') continue;
        assert.deepEqual(issues.filter(({ type }) => type === 'bright-hover-background').map(({ detail }) => detail.split(' ')[0]),
          ['active-asset-item', 'topbar-primary-button']);
        assert.deepEqual(issues.filter(({ type }) => type === 'low-contrast-hover').map(({ detail }) => detail.split('"')[1]), ['Hover label']);
        assert.equal(issues.length, expectedText.length + 3);
      }
    }
    if (detail) {
      const first = summary.results[0];
      assert.deepEqual(first.issues[0], { type: entry.failureType, detail });
      if (mode === 'screenshot') {
        assert.equal(first.screenshot, null);
        assert.equal(first.screenshotError, 'fixture screenshot failed');
      }
      if (mode === 'page') {
        assert.equal(path.basename(first.screenshot), `landscape-1080p-${entry.failureType}.png`);
        await fs.access(path.join(fixture, first.screenshot));
      }
    }
    assert.deepEqual(
      summary.results.flatMap(({ issues }) => issues).filter(({ type }) => type === 'audit-cleanup-failure'),
      cleanup.map((resource) => ({ type: 'audit-cleanup-failure', resource, detail: `fixture ${resource} close failed` })),
    );
  }
  console.log(JSON.stringify({
    ok: true,
    checkedScripts: Object.values(scripts).map(({ script }) => `scripts/${script}`),
    cases: cases.length,
    findings: [],
  }, null, 2));
} finally {
  if (server.listening) await new Promise((resolve) => server.close(resolve));
  await fs.rm(fixture, { recursive: true, force: true });
}
