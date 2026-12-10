import { assert } from './lib/regression_assertions.mjs';
import { readAuditResponse } from './lib/runtime_audit_http.mjs';

const baseUrl = process.env.UI_AUDIT_URL || process.argv[2] || 'http://localhost:8765/';
const scopeHeaders = {
  'X-BI-User-Workspace-Key': 'user-main',
  'X-BI-Workspace-Key': 'main',
};

function endpoint(pathname) {
  return new URL(pathname, baseUrl).toString();
}

function fetchJson(url, options) {
  return readAuditResponse(url, async (response) => {
    const text = await response.text();
    assert(response.ok, `HTTP ${response.status} for ${url}: ${text.slice(0, 240)}`);
    return text ? JSON.parse(text) : {};
  }, options);
}

function fetchHtml() {
  return readAuditResponse(baseUrl, async (response) => {
    const text = await response.text();
    assert(response.ok, `HTTP ${response.status} for ${baseUrl}`);
    return text;
  });
}

function htmlTag(html) {
  const match = html.match(/<html\b[^>]*>/i);
  assert(match, 'The BI HTML response must contain an <html> tag.');
  return match[0];
}

async function loadState() {
  const payload = await fetchJson(endpoint('/api/dashboard-data'), { headers: scopeHeaders });
  const preferences = payload?.config?.preferences ?? {};
  const themes = (payload?.config?.themePalettes ?? []).filter((theme) => theme?.enabled !== false && theme?.themeKey);
  assert(themes.length >= 2, 'Theme preference roundtrip needs at least two enabled themes.');
  return { preferences, themes };
}

async function savePreferences(preferences) {
  await fetchJson(endpoint('/api/preferences'), {
    method: 'POST',
    headers: { ...scopeHeaders, 'Content-Type': 'application/json' },
    body: JSON.stringify({ preferences }),
  });
}

async function assertRuntimeIndexScopeNeutral() {
  const html = await fetchHtml();
  const tag = htmlTag(html);
  assert(!tag.includes('data-bi-theme-key='), `Generic index leaked a workspace theme key. Actual tag: ${tag}`);
  assert(!tag.includes('data-bi-theme-mode='), `Generic index leaked a workspace theme mode. Actual tag: ${tag}`);
  assert(html.includes("localStorage.getItem('biThemeBootstrap:' + userKey + ':' + workspaceKey)"), 'Generic index must read only the active dual-scoped theme cache.');
}

const { preferences: originalPreferences, themes } = await loadState();
const originalTheme = themes.find((theme) => theme.themeKey === originalPreferences.themeKey) ?? themes[0];
const alternateTheme = themes.find((theme) => theme.themeKey !== originalTheme.themeKey);
assert(originalTheme && alternateTheme, 'Cannot resolve original and alternate theme palettes.');

try {
  await assertRuntimeIndexScopeNeutral();
  await savePreferences({ ...originalPreferences, themeKey: alternateTheme.themeKey });
  const updated = await loadState();
  assert(updated.preferences.themeKey === alternateTheme.themeKey, 'Alternate theme preference was not persisted in the scoped workspace.');
  await assertRuntimeIndexScopeNeutral();
} finally {
  await savePreferences({ ...originalPreferences, themeKey: originalTheme.themeKey });
}

const restored = await loadState();
assert(restored.preferences.themeKey === originalTheme.themeKey, 'Original scoped theme preference was not restored.');
await assertRuntimeIndexScopeNeutral();

console.log(JSON.stringify({
  ok: true,
  baseUrl,
  originalThemeKey: originalTheme.themeKey,
  alternateThemeKey: alternateTheme.themeKey,
  restoredThemeKey: originalTheme.themeKey,
}, null, 2));
