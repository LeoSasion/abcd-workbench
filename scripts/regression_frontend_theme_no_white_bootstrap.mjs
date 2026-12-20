import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { runInNewContext } from 'node:vm';
import { renderInitialTheme } from '../frontend/theme-template.mjs';
import { assert } from './lib/regression_assertions.mjs';

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const templatePath = path.join(projectRoot, 'frontend', 'index.html');
const serverPath = path.join(projectRoot, 'dashboard_server.py');
const defaultsPath = path.join(projectRoot, 'config', 'user_preferences_defaults.json');
const palettesPath = path.join(projectRoot, 'config', 'theme_palettes.json');

const templateSource = fs.readFileSync(templatePath, 'utf8');
const template = renderInitialTheme(templateSource);
const server = fs.readFileSync(serverPath, 'utf8');
const { themeKey: defaultThemeKey } = JSON.parse(fs.readFileSync(defaultsPath, 'utf8'));
assert(defaultThemeKey === 'L1', 'Shared user preference defaults should use the built-in L1 theme.');
const palettes = JSON.parse(fs.readFileSync(palettesPath, 'utf8'));
const fallback = palettes.find(({ themeKey }) => themeKey === defaultThemeKey);
assert(fallback, 'The default preference must name a built-in palette.');
const { themeKey, mode, tokens } = fallback;

const initialTheme = template.match(/var staticFallbackTheme = (\{[^\n]+\});/);
assert(initialTheme, 'The initial theme script must receive a fallback palette.');
assert(JSON.stringify(JSON.parse(initialTheme[1])) === JSON.stringify({ themeKey, mode, tokens }),
  'The initial theme script must receive the complete built-in default palette.');
assert(!templateSource.includes(tokens.bg) && !templateSource.includes(tokens.text),
  'The source template must get its default colors from the palette catalog.');
assert(!template.includes('__ABCD_THEME_'), 'All initial theme fields must be rendered.');
assert(
  template.includes('<html lang="zh-CN" style="background:' + tokens.bg + ';color:' + tokens.text + ';color-scheme:' + mode + '">'),
  'The html tag must carry the default theme before any CSS or script loads.',
);
assert(template.includes('background: var(--bi-bg, ' + tokens.bg + ')'), 'Static fallback style should use the default background.');
assert(template.includes('color: var(--bi-text, ' + tokens.text + ')'), 'Static fallback style should use the default text color.');
assert(template.includes('color-scheme: ' + mode), 'Static fallback style should use the default color scheme.');
assert(
  template.indexOf('<style id="bi-static-initial-theme-style">') < template.indexOf('<script id="bi-scoped-theme-bootstrap">'),
  'Static first-paint style should precede the theme bootstrap script.',
);
assert(
  template.includes('<body style="background:var(--bi-bg, ' + tokens.bg + ');color:var(--bi-text, ' + tokens.text + ')">'),
  'The body tag must carry the default theme until the bootstrap syncs its styles.',
);

const script = template.match(/<script id="bi-scoped-theme-bootstrap">([\s\S]*?)<\/script>/);
assert(script, 'The current index must contain its initial theme script.');
function bootstrap(biScope, cached) {
  const reads = [];
  const root = { dataset: {}, style: { setProperty() {}, removeProperty() {} }, removeAttribute() {} };
  const ready = [];
  const document = {
    documentElement: root,
    body: null,
    addEventListener(name, callback) { if (name === 'DOMContentLoaded') ready.push(callback); },
  };
  const window = {
    history: { state: biScope === undefined ? null : { biScope } },
    localStorage: { getItem(key) { reads.push(key); return cached?.[key] ?? null; } },
  };
  runInNewContext(script[1], { document, window });
  document.body = {
    style: { removeProperty(key) { delete this[key === 'background-color' ? 'backgroundColor' : key]; } },
    setAttribute(key, value) { this[key] = value; },
    removeAttribute(key) { delete this[key]; },
  };
  return { root, reads, body: document.body, apply: window.applyAbcdThemePalette, ready: () => ready.forEach((fn) => fn()) };
}

const initial = bootstrap();
const { root, reads } = initial;
initial.ready();
assert(initial.body['theme-mode'] === mode && initial.body.style.backgroundColor === tokens.bg,
  'A deferred body must inherit the first palette when nothing supersedes it.');
assert(root.dataset.biThemeKey === themeKey && root.dataset.biThemeMode === mode, 'The empty-cache script must apply the default palette.');
assert(root.style.backgroundColor === tokens.bg && root.style.color === tokens.text, 'The script must apply the default foreground and background.');
assert(reads.join() === 'biActiveUserWorkspaceKey,biActiveWorkspaceKey,biThemeBootstrap:user-main:main',
  'The initial theme script must consult only the dual-scoped theme cache.');

const other = palettes.find((palette) => palette.mode !== mode);
assert(other, 'The bootstrap fixture needs a contrasting built-in theme.');
const cached = {
  biActiveUserWorkspaceKey: 'user-main', biActiveWorkspaceKey: 'main',
  'biThemeBootstrap:user-main:main': JSON.stringify(fallback),
  'biThemeBootstrap:user-test:demo': JSON.stringify(other),
};
const tab = bootstrap(['user-test', 'demo'], cached);
assert(tab.root.dataset.biThemeKey === other.themeKey && !tab.reads.includes('biThemeBootstrap:user-main:main'),
  'Tab scope takes priority over another workspace in shared storage.');
tab.apply(fallback);
tab.ready();
assert(tab.body['theme-mode'] === mode && tab.body.style.backgroundColor === tokens.bg,
  'A late DOMContentLoaded cannot revert the palette already selected by the application.');
const reset = bootstrap(['user-test', 'demo'], cached);
reset.apply(null);
reset.ready();
assert(!reset.body['theme-mode'] && !reset.body.style.backgroundColor, 'A cleared theme must stay cleared.');
const invalid = bootstrap(['user-test', ''], cached);
assert(!invalid.reads.some((key) => key.startsWith('biThemeBootstrap:')), 'Invalid tab scope cannot read another theme.');
invalid.apply(other);
assert(invalid.body['theme-mode'] === other.mode, 'The shared renderer must remain available after invalid storage.');

assert(server.includes('fallback_tokens = DEFAULT_THEME_PALETTE["tokens"]'), 'The legacy fallback must use the built-in default palette.');

console.log(JSON.stringify({
  ok: true,
  checked: [templatePath, serverPath, defaultsPath, palettesPath].map((file) => path.relative(projectRoot, file)),
}, null, 2));
