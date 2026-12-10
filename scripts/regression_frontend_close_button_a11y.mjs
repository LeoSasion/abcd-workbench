import assert from 'node:assert/strict';
import { jsxAttributes, jsxAttributeValue, ts, visitJsxOpenings } from './lib/frontend_jsx.mjs';
import { readSourceFiles } from './lib/source_scan.mjs';

function includesCloseIcon(node, file) {
  if (!node) return false;
  if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText(file) === 'IconClose') {
    return true;
  }
  return Boolean(ts.forEachChild(node, (child) => includesCloseIcon(child, file)));
}

function inspectCloseButtons(sourceFile) {
  const findings = [];
  let count = 0;
  visitJsxOpenings(sourceFile, (opening, _children, file) => {
    if (opening.tagName.getText(file) !== 'Button') return;
    const attributes = jsxAttributes(opening, file);
    if (!includesCloseIcon(jsxAttributeValue(attributes.get('icon')), file)) return;
    count += 1;
    if (!attributes.get('aria-label')?.initializer || !attributes.get('title')?.initializer) {
      findings.push({
        file: sourceFile.relativeFile,
        line: file.getLineAndCharacterOfPosition(opening.getStart(file)).line + 1,
        issue: 'IconClose Button must expose both aria-label and title.',
        button: opening.getText(file).replace(/\s+/g, ' ').trim().slice(0, 360),
      });
    }
  });
  return { findings, count };
}

const fixture = [
  '// <Button icon={<IconClose />} />',
  "export const example = '<Button icon={<IconClose />} />';",
  'export const group = <ButtonGroup icon={<IconClose />} />;',
  'export const other = <Button tooltip={<IconClose />} icon={<IconAdd />} />;',
  'export const prefix = <Button icon={<IconClose />} data-aria-label="close" data-title="close" />;',
  'export const child = <Button icon={<IconClose aria-label="close" title="close" />} />;',
  'export const visible = <Button icon={<IconClose />}>Close</Button>;',
  'export const valid = <Button aria-label={shownLabel} icon={closing ? <IconClose /> : <IconAdd />} title="Close" />;',
].join('\n');
const tested = inspectCloseButtons({ relativeFile: 'fixture.tsx', source: fixture });
assert.equal(tested.count, 4);
assert.deepEqual(tested.findings.map(({ line }) => line), [5, 6, 7]);

const files = readSourceFiles();
const results = files.map(inspectCloseButtons);
const findings = results.flatMap((result) => result.findings);

if (findings.length) {
  console.error(JSON.stringify({
    ok: false,
    message: 'IconClose buttons must expose both aria-label and title so close controls are readable and testable.',
    findings,
  }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({
  ok: true,
  filesScanned: files.length,
  closeButtonCount: results.reduce((sum, result) => sum + result.count, 0),
}, null, 2));
