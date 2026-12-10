import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { jsxAttributes, jsxAttributeValue, ts, visitJsxOpenings } from './lib/frontend_jsx.mjs';
import { readSourceFiles } from './lib/source_scan.mjs';

function hasVisibleOrRuntimeName(children) {
  return children.some((child) => {
    if (ts.isJsxText(child)) return Boolean(child.text.trim());
    if (ts.isJsxElement(child) || ts.isJsxFragment(child)) return hasVisibleOrRuntimeName(child.children);
    if (!ts.isJsxExpression(child) || !child.expression) return false;
    const expression = child.expression;
    if (ts.isStringLiteralLike(expression)) return Boolean(expression.text.trim());
    if (ts.isJsxElement(expression) || ts.isJsxFragment(expression)) return hasVisibleOrRuntimeName(expression.children);
    if (ts.isJsxSelfClosingElement(expression)) return false;
    return ![ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword, ts.SyntaxKind.NullKeyword].includes(expression.kind);
  });
}

function inspectControls(sourceFile) {
  const { relativeFile } = sourceFile;
  const counts = { nativeButtonCount: 0, tabButtonCount: 0, tabListCount: 0 };
  const findings = [];

  function inspect(opening, children, file) {
    const name = opening.tagName.getText(file);
    if (name !== 'button' && name !== 'div') return;
    const attributes = jsxAttributes(opening, file);
    const hasValue = (key) => Boolean(attributes.get(key)?.initializer);
    const roleNode = jsxAttributeValue(attributes.get('role'));
    const role = roleNode && ts.isStringLiteralLike(roleNode) ? roleNode.text : '';

    function report(rule, issue) {
      const { line } = file.getLineAndCharacterOfPosition(opening.getStart(file));
      const tag = opening.getText(file).replace(/\s+/g, ' ').trim().slice(0, 360);
      findings.push({ rule, file: relativeFile, line: line + 1, issue, [name === 'button' ? 'button' : 'tablist']: tag });
    }

    if (name === 'button') {
      counts.nativeButtonCount += 1;
      if (!hasValue('type')) report('button-type', 'Native HTML <button> elements must explicitly declare their button type.');
      if (!['aria-label', 'aria-labelledby', 'title'].some(hasValue) && !hasVisibleOrRuntimeName(children)) {
        report('button-name', 'Native button must expose visible text or an accessible name.');
      }
      if (role === 'tab') {
        counts.tabButtonCount += 1;
        if (!['id', 'aria-controls', 'aria-selected', 'tabIndex'].every(hasValue)) {
          report('tab-linkage', 'Tabs must expose roving tabindex and an explicit tabpanel relationship.');
        }
      }
    }
    if (name === 'div' && role === 'tablist') {
      counts.tabListCount += 1;
      const handler = jsxAttributeValue(attributes.get('onKeyDown'));
      if (!handler || !ts.isIdentifier(handler) || handler.text !== 'handleTabListKeyDown') {
        report('tablist-keyboard', 'Tablists must use the shared Arrow/Home/End keyboard handler.');
      }
    }
  }

  visitJsxOpenings(sourceFile, inspect);
  return { findings, counts };
}

const fixture = [
  '// Documentation mentions <button data-type=button>.',
  "export const help = '<button>Example</button>';",
  'export const namedIcon = <button type="button" aria-label="Close this view" />;',
  'export const visibleName = <button type="button"><span>{label}</span></button>;',
  'export const fakeType = <button title="Example: type=button" />;',
  'export const unnamedIcon = <button type="button"><Icon aria-hidden={true} /></button>;',
  "export const fakeTab = <div role={'tablist'}><button type='button' role='tab'>View</button></div>;",
  'export const realTab = <div role="tablist" onKeyDown={handleTabListKeyDown}>',
  '  <button type="button" role="tab" id="tab" aria-controls="panel" aria-selected={true} tabIndex={0}>View</button>',
  '</div>;',
].join('\n');
assert.deepEqual(inspectControls({ relativeFile: 'fixture.tsx', source: fixture }).findings.map(({ rule, line }) => [rule, line]), [
  ['button-type', 5], ['button-name', 6], ['tablist-keyboard', 7], ['tab-linkage', 7],
]);

const files = readSourceFiles(undefined, new Set(['.ts', '.tsx']));
const results = files.map(inspectControls);
const findings = results.flatMap((result) => result.findings);

const tabKeyboardNavigation = readFileSync(
  new URL('../frontend/src/tabKeyboardNavigation.ts', import.meta.url),
  'utf8',
);
if (!tabKeyboardNavigation.includes("event.key === 'Home'")
  || !tabKeyboardNavigation.includes("event.key === 'End'")
  || !tabKeyboardNavigation.includes("role === 'radio' ? ['ArrowLeft', 'ArrowUp']")
  || !tabKeyboardNavigation.includes("role === 'radio' ? ['ArrowRight', 'ArrowDown']")
  || !tabKeyboardNavigation.includes("handleRovingKey(event, 'tab')")
  || !tabKeyboardNavigation.includes("handleRovingKey(event, 'radio')")
  || !tabKeyboardNavigation.includes('items[next].click()')) {
  findings.push({
    file: 'frontend/src/tabKeyboardNavigation.ts',
    line: 1,
    issue: 'Shared tab and radio keyboard navigation must support Arrow, Home, End, focus, and activation.',
  });
}

if (findings.length) {
  console.error(JSON.stringify({ ok: false, message: 'Native buttons and tab controls should expose their type and accessibility semantics.', findings }, null, 2));
  process.exit(1);
}

const count = (key) => results.reduce((total, { counts }) => total + counts[key], 0);
console.log(JSON.stringify({
  ok: true,
  filesScanned: files.length,
  nativeButtonCount: count('nativeButtonCount'),
  tabButtonCount: count('tabButtonCount'),
  tabListCount: count('tabListCount'),
}, null, 2));
