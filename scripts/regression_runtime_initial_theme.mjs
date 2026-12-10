import { assert } from './lib/regression_assertions.mjs';
import { readAuditResponse } from './lib/runtime_audit_http.mjs';

const baseUrl = process.env.UI_AUDIT_URL || process.argv[2] || 'http://localhost:8765/';

const { bytes, headers } = await readAuditResponse(baseUrl, async (response) => {
  assert(response.ok, `HTTP ${response.status} for ${baseUrl}`);
  return { bytes: Buffer.from(await response.arrayBuffer()), headers: response.headers };
});
const html = bytes.toString('utf8').replace(/<!--[\s\S]*?-->/g, '');

const headIndex = html.indexOf('<head>');
const htmlTagMatch = html.match(/<html\b[^>]*>/i);
assert(htmlTagMatch, 'The BI HTML response must contain an <html> tag.');
assert(headIndex > htmlTagMatch.index, 'The <html> tag must appear before <head>.');

const htmlTag = htmlTagMatch[0];
assert(!htmlTag.includes('data-bi-theme-key='), 'Generic index HTML must not expose the default workspace theme key.');
assert(!htmlTag.includes('data-bi-theme-mode='), 'Generic index HTML must not expose the default workspace theme mode.');
const scopedBootstrapTag = '<script id="bi-scoped-theme-bootstrap">';
const scopedBootstrapCount = html.split(scopedBootstrapTag).length - 1;
const legacyBootstrapStyle = 'id="bi-initial-theme-style"';
let packagedTheme;
if (scopedBootstrapCount) {
  assert(html.includes('id="bi-static-initial-theme-style"'), 'Marked HTML must include the official static first-paint style.');
  assert(scopedBootstrapCount === 1, 'Marked HTML must include exactly one first-paint bootstrap.');
  assert(!html.includes(legacyBootstrapStyle), 'The marked deployment must not also receive the legacy server bootstrap.');
  const scriptStart = html.indexOf(scopedBootstrapTag) + scopedBootstrapTag.length;
  const bootstrap = html.slice(scriptStart, html.indexOf('</script>', scriptStart));
  const fallback = bootstrap.match(/var staticFallbackTheme = (\{[^\r\n]+\});/);
  if (fallback) packagedTheme = JSON.parse(fallback[1]);
} else {
  assert(html.includes(legacyBootstrapStyle), 'Unmarked HTML must retain the legacy server first-paint style.');
}
// Already deployed indexes may still carry the earlier literal L1 fallback.
const background = packagedTheme?.tokens.bg ?? '#F5F8FB';
const mode = packagedTheme?.mode ?? 'light';
assert(htmlTag.includes('background:' + background), 'The HTML tag and its packaged first-paint background must agree.');
assert(htmlTag.includes('color-scheme:' + mode), 'The HTML tag and its packaged first-paint color scheme must agree.');
if (packagedTheme) {
  assert(htmlTag.includes('color:' + packagedTheme.tokens.text), 'The HTML tag and its packaged first-paint text color must agree.');
}
assert(headers.get('cache-control') === 'no-store, max-age=0' && headers.get('pragma') === 'no-cache', 'Runtime index must stay uncached.');
assert(headers.get('content-length') === String(bytes.length), 'Runtime GET must report the byte length of the index.');
await readAuditResponse(baseUrl, (response) => {
  assert(response.ok, `HTTP ${response.status} for HEAD ${baseUrl}`);
  for (const name of ['content-type', 'content-length', 'cache-control', 'pragma']) {
    assert(response.headers.get(name) === headers.get(name), `HEAD must match GET for ${name}.`);
  }
}, { method: 'HEAD' });
assert(
  html.includes("localStorage.getItem('biActiveUserWorkspaceKey')")
    && html.includes("localStorage.getItem('biActiveWorkspaceKey')")
    && html.includes("localStorage.getItem('biThemeBootstrap:' + userKey + ':' + workspaceKey)"),
  'Runtime theme bootstrap must resolve a dual-scoped cache key.',
);
assert(
  !/localStorage\.(?:getItem|setItem|removeItem)\(['"]biThemeBootstrap['"]/.test(html),
  'Runtime theme bootstrap must not use the global legacy cache key.',
);

console.log(JSON.stringify({
  ok: true,
  baseUrl,
  neutralFirstPaint: true,
  scopedThemeCache: true,
}, null, 2));
