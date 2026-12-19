import { execFile } from 'node:child_process';
import { createServer } from 'node:http';
import { promisify } from 'node:util';
import fs from 'fs';
import path from 'path';
import { initialTheme, renderInitialTheme } from '../frontend/theme-template.mjs';
import { fileURLToPath } from 'url';
import { assert } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const templatePath = path.join(projectRoot, 'frontend', 'index.html');
const appPath = path.join(projectRoot, 'frontend', 'src', 'App.tsx');
const settingsPath = path.join(projectRoot, 'frontend', 'src', 'SettingsPanel.tsx');
const themeManagerPath = path.join(projectRoot, 'frontend', 'src', 'ThemeManager.tsx');
const themePath = path.join(projectRoot, 'frontend', 'src', 'theme.ts');
const serverPath = path.join(projectRoot, 'dashboard_server.py');
const frontendSourceRoot = path.join(projectRoot, 'frontend', 'src');
const baseStylesPath = path.join(frontendSourceRoot, 'styles.css');
const responsiveStylesPath = path.join(frontendSourceRoot, 'styles-responsive.css');

const template = fs.readFileSync(templatePath, 'utf8');
const app = fs.readFileSync(appPath, 'utf8');
const settings = fs.readFileSync(settingsPath, 'utf8');
const themeManager = fs.readFileSync(themeManagerPath, 'utf8');
const theme = fs.readFileSync(themePath, 'utf8');
const server = fs.readFileSync(serverPath, 'utf8');
const baseStyles = fs.readFileSync(baseStylesPath, 'utf8');
const responsiveStyles = fs.readFileSync(responsiveStylesPath, 'utf8');
const allStyles = fs.readdirSync(frontendSourceRoot)
  .filter((name) => name.startsWith('styles') && name.endsWith('.css'))
  .map((name) => fs.readFileSync(path.join(frontendSourceRoot, name), 'utf8'))
  .join('\n');

function count(text, pattern) {
  return (text.match(pattern) ?? []).length;
}

const scopedBootstrapTag = '<script id="bi-scoped-theme-bootstrap">';
const staticStyleIndex = template.indexOf('id="bi-static-initial-theme-style"');
const scopedBootstrapIndex = template.indexOf(scopedBootstrapTag);
const bootstrapCacheIndex = template.indexOf("localStorage.getItem('biThemeBootstrap:' + userKey + ':' + workspaceKey)");

assert(count(template, /id="bi-static-initial-theme-style"/g) === 1, 'frontend/index.html must contain exactly one static initial theme style.');
assert(count(template, /id="bi-initial-theme-style"/g) === 0, 'frontend/index.html must not use the dynamic server theme style id.');
assert(count(template, /biThemeBootstrap/g) === 1, 'frontend/index.html should have exactly one static theme bootstrap script.');
assert(count(template, /<script id="bi-scoped-theme-bootstrap">/g) === 1, 'The deployed index must identify its dual-scoped bootstrap exactly once.');
assert(staticStyleIndex >= 0 && staticStyleIndex < scopedBootstrapIndex && scopedBootstrapIndex < bootstrapCacheIndex && bootstrapCacheIndex < template.indexOf('</script>', scopedBootstrapIndex), 'The static style must precede the marked scoped-cache script.');
assert(template.includes('--bi-accent-readable-solid'), 'The marked bootstrap must set the readable solid accent before React loads.');
assert(template.includes('root.style.colorScheme'), 'static theme bootstrap must set color-scheme before first paint.');
assert(template.includes('--semi-color-primary'), 'static theme bootstrap must seed Semi primary variables from the cached theme.');
assert(template.includes("document.body.setAttribute('theme-mode', mode)"), 'static theme bootstrap must sync body theme-mode for Semi dark variables.');
assert(template.includes('DOMContentLoaded'), 'static theme bootstrap must retry body theme sync when the script runs before <body>.');
assert(template.includes("localStorage.getItem('biActiveUserWorkspaceKey')") && template.includes("localStorage.getItem('biActiveWorkspaceKey')"), 'static theme bootstrap must resolve both active workspace selectors.');
assert(!/localStorage\.(?:getItem|setItem|removeItem)\(['"]biThemeBootstrap['"]/.test(template), 'static theme bootstrap must not read or write a global theme cache.');

assert(count(server, /id="bi-initial-theme-style"/g) === 1, 'Legacy index fallback must retain its dynamic initial theme style id.');
assert(!server.includes('bi-static-initial-theme-style'), 'The server should not emit the static fallback style id.');
assert(server.includes('body = index_path.read_bytes()') && server.includes(`if b'${scopedBootstrapTag}' not in body:`), 'The HTTP index must keep the official marked bytes and inject only for legacy assets.');
assert(!server.includes('bi-theme-runtime-lock'), 'server first-paint bootstrap should not inline runtime component contrast CSS.');
assert(server.includes('html_text.replace("<head>", f"<head>\\n    {bootstrap_script}", 1)'), 'The legacy theme fallback must be injected immediately after <head>.');
assert(!server.includes('load_initial_theme_payload') && !server.includes('inject_initial_theme_html_attributes'), 'generic index delivery must not load or expose the default workspace theme.');
assert(server.includes("document.body.setAttribute('theme-mode', mode)"), 'server bootstrap must keep body theme-mode synchronized after DOMContentLoaded.');
assert(!server.includes('html,\\n      body,\\n      #root'), 'server theme bootstrap must not define theme variables on body/#root; they must inherit html variables for runtime theme switching.');
assert(server.includes('color-scheme:'), 'server theme bootstrap must inline CSS color-scheme.');
assert(server.includes('root.style.colorScheme'), 'server theme bootstrap must set runtime colorScheme.');
assert(server.includes("localStorage.getItem('biThemeBootstrap:' + userKey + ':' + workspaceKey)"), 'server theme bootstrap must read only the dual-scoped browser cache.');
assert(server.includes("localStorage.getItem('biActiveUserWorkspaceKey')") && server.includes("localStorage.getItem('biActiveWorkspaceKey')"), 'server theme bootstrap must resolve both active workspace selectors.');
assert(!/localStorage\.(?:getItem|setItem|removeItem)\(['"]biThemeBootstrap['"]/.test(server), 'server theme bootstrap must not read or write a global theme cache.');
assert(server.includes('Cache-Control", "no-store, max-age=0"'), 'server BI index response must not be cached, otherwise old light templates can flash before the saved theme loads.');
assert(server.includes('Pragma", "no-cache"'), 'server BI index response should include legacy no-cache protection.');

assert(!app.includes('bi-theme-runtime-lock'), 'App.tsx should not inject runtime component contrast CSS; keep it in stylesheet files.');
assert(!app.includes('setInlineThemeButtonColor'), 'App.tsx should not write theme colors as inline button styles.');
assert(app.includes("from './theme'"), 'App.tsx should import runtime theme helpers from frontend/src/theme.ts instead of owning theme infrastructure.');
assert(theme.includes('function cacheThemeBootstrap(theme: ThemePaletteConfig | null)'), 'The scoped first-paint cache should be separate from theme application.');
assert(theme.includes("writeWorkspaceStorage('biThemeBootstrap', JSON.stringify(theme))"), 'Committed themes should refresh the dual-scoped first-paint cache.');
assert(theme.includes("removeWorkspaceStorage('biThemeBootstrap')"), 'Clearing a theme should remove only the active dual-scoped first-paint cache.');
assert(app.includes('cacheThemeBootstrap(activeTheme)') && app.includes('applyThemePalette(previewTheme ?? activeTheme)'), 'The App should cache the committed theme and apply an active preview independently.');
assert(!settings.includes('applyThemePalette'), 'Settings should not apply a palette directly or cache an unsaved theme.');
assert(themeManager.includes('正在预览') && themeManager.includes('保存本层设置后生效'), 'Theme manager should explain saved theme versus temporary preview.');
assert(baseStyles.includes('--bi-faint: #667085;'), 'Light-theme faint text token must keep WCAG AA contrast on light surfaces.');
assert(!allStyles.includes('transition-duration: 0.01ms'), 'Reduced-motion styles must not globally erase useful state feedback with 0.01ms transitions.');
assert(
  /@container bi-viewport \(max-width: 760px\)[\s\S]*?\.semi-toast-wrapper[\s\S]*?top: auto !important;[\s\S]*?bottom: 16px !important;/.test(responsiveStyles),
  'Narrow viewports must move toast notifications away from the primary navigation.',
);

async function checkRuntimeResponseDeadline() {
  const defaultBackground = initialTheme.tokens.bg;
  const otherBackground = defaultBackground === '#224466' ? '#113355' : '#224466';
  const olderArtifact = renderInitialTheme(template).replaceAll(defaultBackground, otherBackground);
  const mismatchedArtifact = olderArtifact.replace('background:' + otherBackground, 'background:' + defaultBackground);
  const html = `<html><head></head><script>localStorage.getItem('biThemeBootstrap:' + userKey + ':' + workspaceKey)</script></html>`;
  const original = { themeKey: 'original', unchanged: true };
  const writes = [];
  let lastPreferences = original;
  let fixtureError;
  let scenario;
  const server = createServer(async (request, response) => {
    try {
      if (request.url === '/') request.url = scenario;
      if (request.url === '/packaged-theme' || request.url === '/mismatched-theme') {
        const body = request.url === '/packaged-theme' ? olderArtifact : mismatchedArtifact;
        response.writeHead(200, {
          'content-type': 'text/html; charset=utf-8',
          'content-length': String(Buffer.byteLength(body)),
          'cache-control': 'no-store, max-age=0',
          pragma: 'no-cache',
        }).end(request.method === 'HEAD' ? undefined : body);
        return;
      }
      if (request.url === '/slow-html') {
        response.writeHead(200, { 'content-type': 'text/html' }).write('<html>');
        return;
      }
      if (request.url === '/roundtrip') {
        response.writeHead(200, { 'content-type': 'text/html' }).end(html);
        return;
      }
      assert(request.headers['x-bi-user-workspace-key'] === 'user-main', 'The fixture requires the expected user workspace.');
      assert(request.headers['x-bi-workspace-key'] === 'main', 'The fixture requires the expected sandbox workspace.');
      if (request.url === '/api/dashboard-data' && request.method === 'GET') {
        response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify({
          config: { preferences: lastPreferences, themePalettes: [{ themeKey: 'original' }, { themeKey: 'alternate' }] },
        }));
        return;
      }
      assert(request.url === '/api/preferences' && request.method === 'POST', `Unexpected request: ${request.method} ${request.url}`);
      const chunks = [];
      for await (const chunk of request) chunks.push(chunk);
      lastPreferences = JSON.parse(Buffer.concat(chunks).toString()).preferences;
      writes.push(lastPreferences);
      response.writeHead(200, { 'content-type': 'application/json' });
      if (lastPreferences.themeKey === 'alternate') response.write('{');
      else response.end('{}');
    } catch (error) {
      fixtureError = error;
      response.destroy();
    }
  });
  const timeoutMs = 750;
  const run = promisify(execFile);
  const cases = [
    ['regression_runtime_initial_theme.mjs', '/slow-html', '/'],
    ['regression_runtime_theme_preference_roundtrip.mjs', '/roundtrip', '/api/preferences'],
  ];
  await new Promise((resolve, reject) => server.listen(0, '127.0.0.1', resolve).once('error', reject));
  const origin = `http://127.0.0.1:${server.address().port}`;
  try {
    for (const [script, route, timedOutPath] of cases) {
      scenario = route;
      const failure = await run(process.execPath, [path.join(projectRoot, 'scripts', script)], {
        timeout: 5000,
        env: {
          ...process.env,
          NODE_USE_ENV_PROXY: '0',
          NO_PROXY: '127.0.0.1',
          UI_AUDIT_URL: origin,
          UI_AUDIT_REQUEST_TIMEOUT_MS: String(timeoutMs),
        },
      }).then(() => null, (error) => error);
      if (fixtureError) throw fixtureError;
      assert(
        failure?.code === 1 && failure.stderr.includes(`Request timed out after ${timeoutMs}ms: ${origin}${timedOutPath}`),
        `${script} must apply its timeout to the response body. ${failure?.stderr || failure?.message || ''}`,
      );
    }
    for (const [route, expectedError] of [
      ['/packaged-theme', ''],
      ['/mismatched-theme', 'The HTML tag and its packaged first-paint background must agree.'],
    ]) {
      scenario = route;
      const result = await run(process.execPath, [
        path.join(projectRoot, 'scripts', 'regression_runtime_initial_theme.mjs'),
      ], {
        timeout: 5000,
        env: {
          ...process.env,
          NODE_USE_ENV_PROXY: '0',
          NO_PROXY: '127.0.0.1',
          UI_AUDIT_URL: origin,
        },
      }).then(() => null, (error) => error);
      assert(expectedError ? result?.stderr.includes(expectedError) : result === null,
        'The live gate must compare the HTML tag with the fallback from the deployed index. ' + (result?.stderr || ''));
    }
    const expectedWrites = [{ ...original, themeKey: 'alternate' }, original];
    assert(JSON.stringify(writes) === JSON.stringify(expectedWrites), 'A timed-out save must restore the original scoped preferences.');
    return cases.length;
  } finally {
    const closed = new Promise((resolve) => server.close(resolve));
    server.closeAllConnections();
    await closed;
  }
}

const httpDeadlineCases = await checkRuntimeResponseDeadline();
console.log(JSON.stringify({
  ok: true,
  template: path.relative(projectRoot, templatePath),
  app: path.relative(projectRoot, appPath),
  settings: path.relative(projectRoot, settingsPath),
  themeManager: path.relative(projectRoot, themeManagerPath),
  theme: path.relative(projectRoot, themePath),
  server: path.relative(projectRoot, serverPath),
  baseStyles: path.relative(projectRoot, baseStylesPath),
  responsiveStyles: path.relative(projectRoot, responsiveStylesPath),
  httpDeadlineCases,
}, null, 2));
