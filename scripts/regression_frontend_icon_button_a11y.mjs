import assert from 'node:assert/strict';
import { jsxAttributes, ts, visitJsxOpenings } from './lib/frontend_jsx.mjs';
import { readSourceFiles } from './lib/source_scan.mjs';

function inspectIconButtons(sourceFile) {
  const findings = [];
  let count = 0;
  visitJsxOpenings(sourceFile, (opening, _children, file) => {
    if (!ts.isJsxSelfClosingElement(opening) || opening.tagName.getText(file) !== 'Button') return;
    const attributes = jsxAttributes(opening, file);
    if (!attributes.get('icon')?.initializer) return;
    count += 1;
    if (!['aria-label', 'aria-labelledby', 'title'].some((name) => attributes.get(name)?.initializer)) {
      findings.push({
        file: sourceFile.relativeFile,
        line: file.getLineAndCharacterOfPosition(opening.getStart(file)).line + 1,
        issue: 'Self-closing icon Button must expose aria-label, aria-labelledby, or title.',
        button: opening.getText(file).replace(/\s+/g, ' ').trim().slice(0, 360),
      });
    }
  });
  return { findings, count };
}

const fixture = [
  '// <Button icon={<IconAdd />} />',
  "export const example = '<Button icon={<IconAdd />} />';",
  'export const group = <ButtonGroup icon={<IconAdd />} />;',
  'export const wrongIcon = <Button data-icon="decorative" />;',
  'export const prefix = <Button icon={<IconAdd />} data-aria-label="open" />;',
  'export const child = <Button icon={<IconAdd title="open" />} />;',
  'export const visible = <Button icon={<IconAdd />}>Open</Button>;',
  'export const valid = <Button aria-labelledby="context" icon={<IconAdd />} />;',
].join('\n');
const tested = inspectIconButtons({ relativeFile: 'fixture.tsx', source: fixture });
assert.equal(tested.count, 3);
assert.deepEqual(tested.findings.map(({ line }) => line), [5, 6]);

const files = readSourceFiles();
const results = files.map(inspectIconButtons);
const findings = results.flatMap((result) => result.findings);

if (findings.length) {
  console.error(JSON.stringify({ ok: false, message: 'Self-closing icon buttons should have accessible names.', findings }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({
  ok: true,
  filesScanned: files.length,
  selfClosingIconButtonCount: results.reduce((sum, result) => sum + result.count, 0),
}, null, 2));
