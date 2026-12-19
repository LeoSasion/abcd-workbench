import fs from 'fs';
import path from 'path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'url';
import { runInNewContext } from 'node:vm';
import { initialTheme, renderInitialTheme } from '../frontend/theme-template.mjs';
import { assert } from './lib/regression_assertions.mjs';
import { compileTypeScriptFixture } from './lib/typescript_fixture.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');

const files = {
  colorUtils: path.join(projectRoot, 'frontend', 'src', 'colorUtils.ts'),
  charting: path.join(projectRoot, 'frontend', 'src', 'charting.tsx'),
  themeRuntime: path.join(projectRoot, 'frontend', 'src', 'theme.ts'),
  template: path.join(projectRoot, 'frontend', 'index.html'),
  server: path.join(projectRoot, 'dashboard_server.py'),
};

const expectedMap = {
  bg: '--bi-bg',
  surface: '--bi-surface',
  panel: '--bi-panel',
  soft: '--bi-accent-soft',
  selected: '--bi-accent-tint',
  border: '--bi-border',
  text: '--bi-text',
  muted: '--bi-muted',
  primary: '--bi-accent',
  primaryHover: '--bi-accent-strong',
  railActive: '--bi-rail-active',
  railTop: '--bi-rail-top',
  railMid: '--bi-rail-mid',
  railBottom: '--bi-rail-bottom',
};

function read(file) {
  return fs.readFileSync(file, 'utf8');
}

function parseMapBlock(label, text, pattern) {
  const match = text.match(pattern);
  assert(match, `Cannot find theme token map in ${label}.`);
  const block = match[1];
  const result = {};
  const entryPattern = /["']?([A-Za-z][A-Za-z0-9]*)["']?\s*:\s*["'](--[A-Za-z0-9-]+)["']/g;
  for (const entry of block.matchAll(entryPattern)) {
    result[entry[1]] = entry[2];
  }
  return result;
}

function assertSameMap(label, actual) {
  const expectedKeys = Object.keys(expectedMap).sort();
  const actualKeys = Object.keys(actual).sort();
  assert(
    JSON.stringify(actualKeys) === JSON.stringify(expectedKeys),
    `${label} theme token keys drifted. Expected=${expectedKeys.join(',')} Actual=${actualKeys.join(',')}`,
  );
  const mismatches = expectedKeys.filter((key) => actual[key] !== expectedMap[key]);
  assert(
    mismatches.length === 0,
    `${label} theme token values drifted: ${mismatches.map((key) => `${key}:${actual[key]}!=${expectedMap[key]}`).join(', ')}`,
  );
}

const colorUtils = read(files.colorUtils);
const charting = read(files.charting);
const themeRuntime = read(files.themeRuntime);
const template = read(files.template);
const server = read(files.server);

const maps = {
  serverScript: parseMapBlock('dashboard_server.py scoped-cache bootstrap', server, /var map = \{\{([\s\S]*?)\n\s*\}\};/),
};

Object.entries(maps).forEach(([label, map]) => assertSameMap(label, map));

const semanticVars = [
  '--semi-color-primary',
  '--semi-color-link',
  '--bi-accent-deep',
  '--semi-color-primary-hover',
  '--semi-color-primary-active',
  '--bi-selected',
  '--semi-color-primary-light-default',
  '--semi-color-primary-light-hover',
  '--semi-color-primary-light-active',
  '--bi-accent-border',
];

for (const [label, text] of Object.entries({ template, server })) {
  const missing = semanticVars.filter((cssVar) => !text.includes(cssVar));
  assert(missing.length === 0, `${label} is missing semantic theme variables: ${missing.join(', ')}`);
  for (const alias of ['--bi-brand', '--bi-teal', '--bi-blue']) {
    assert(!text.includes(alias), `${label} must use the primary token mapping instead of ${alias}.`);
  }
}

assert(colorUtils.includes('export function hexToRgb'), 'Shared color utilities must export hexToRgb.');
assert(colorUtils.includes('export function rgbToHex'), 'Shared color utilities must export rgbToHex.');
assert(charting.includes("from './colorUtils'"), 'Charting must reuse shared color utilities.');
assert(!/function\s+(?:hexToRgb|rgbToHex)\s*\(/.test(charting), 'Charting must not redefine shared color utilities.');

const require = createRequire(path.join(projectRoot, 'frontend/package.json'));
const compileTheme = compileTypeScriptFixture(require('typescript'), themeRuntime, 'theme.ts');
const imports = { '../../config/user_preferences_defaults.json': {}, './workspaceClient': {} };
const appStyle = () => ({
  properties: {},
  setProperty(key, value) { this.properties[key] = value; },
  removeProperty(key) { delete this[key]; },
});
const root = { dataset: {}, style: appStyle(), removeAttribute(name) {
  delete this.dataset[name === 'data-bi-theme-key' ? 'biThemeKey' : 'biThemeMode'];
} };
const body = {
  style: appStyle(), attributes: {},
  setAttribute(key, value) { this.attributes[key] = value; },
  removeAttribute(key) { delete this.attributes[key]; },
};
const document = { documentElement: root, body };
const window = { history: { state: null }, localStorage: { getItem: () => null } };
const script = renderInitialTheme(template).match(/<script id="bi-scoped-theme-bootstrap">([\s\S]*?)<\/script>/);
assert(script, 'The packaged index must install its first-paint mapper.');
runInNewContext(script[1], { document, window });
for (const [token, property] of Object.entries(expectedMap)) {
  assert(root.style.properties[property] === initialTheme.tokens[token], `The first-paint mapper should apply ${token} to ${property}.`);
}
const { applyThemePalette } = compileTheme(imports, { window });
const runtimeTokens = Object.fromEntries(Object.keys(expectedMap).map((token, index) => [
  token, '#' + (0x901020 + index * 0x13302).toString(16).padStart(6, '0').toUpperCase(),
]));
runtimeTokens.primaryHover = '#8FE7DB';
applyThemePalette({ themeKey: 'runtime-fixture', mode: 'dark', tokens: runtimeTokens });
for (const [token, property] of Object.entries(expectedMap)) {
  assert(root.style.properties[property] === runtimeTokens[token], `The compiled runtime should apply ${token} to ${property}.`);
}
assert(root.dataset.biThemeKey === 'runtime-fixture' && body.attributes['theme-mode'] === 'dark', 'Runtime transitions must update the root and body together.');
assert(root.style.properties['--bi-accent-readable-solid'] === '#3C7371', 'Runtime contrast must use the same uppercase readable accent as first paint.');
const runtimeAliases = [
  runtimeTokens.primary, runtimeTokens.primary, runtimeTokens.primaryHover, runtimeTokens.primaryHover,
  runtimeTokens.primaryHover, runtimeTokens.selected, runtimeTokens.selected, runtimeTokens.selected, runtimeTokens.soft,
  `color-mix(in srgb, ${runtimeTokens.primary} 45%, ${runtimeTokens.border})`,
];
for (const [index, property] of semanticVars.entries()) {
  assert(root.style.properties[property] === runtimeAliases[index], `The runtime should preserve the derived value for ${property}.`);
}
applyThemePalette(null);
assert(!root.dataset.biThemeKey && !body.attributes['theme-mode'], 'Clearing the runtime theme must remove document and body theme attributes.');
compileTheme(imports, { window: {} }).applyThemePalette(initialTheme);

console.log(JSON.stringify({
  ok: true,
  checkedMaps: ['firstPaint', 'compiledRuntime', ...Object.keys(maps)],
  sharedColorUtilities: true,
  tokenCount: Object.keys(expectedMap).length,
  semanticVarCount: semanticVars.length,
}, null, 2));
