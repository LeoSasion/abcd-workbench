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
const root = { dataset: {}, style: { setProperty() {} } };
const reads = [];
runInNewContext(script[1], {
  document: { documentElement: root, body: null, addEventListener() {} },
  window: { history: { state: null }, localStorage: { getItem(key) { reads.push(key); return null; } } },
});
assert(root.dataset.biThemeKey === themeKey && root.dataset.biThemeMode === mode, 'The empty-cache script must apply the default palette.');
assert(root.style.backgroundColor === tokens.bg && root.style.color === tokens.text, 'The script must apply the default foreground and background.');
assert(reads.join() === 'biActiveUserWorkspaceKey,biActiveWorkspaceKey,biThemeBootstrap:user-main:main',
  'The initial theme script must consult only the dual-scoped theme cache.');

assert(server.includes('fallback_tokens = DEFAULT_THEME_PALETTE["tokens"]'), 'The legacy fallback must use the built-in default palette.');

console.log(JSON.stringify({
  ok: true,
  checked: [templatePath, serverPath, defaultsPath, palettesPath].map((file) => path.relative(projectRoot, file)),
}, null, 2));
