import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { jsxAttributes, jsxAttributeValue, ts, visitJsxOpenings } from './lib/frontend_jsx.mjs';
import { projectRoot, readSourceFiles } from './lib/source_scan.mjs';

const dialogFramePath = 'frontend/src/AppDialogFrame.tsx';

function isIdentifier(node, name) {
  return node && ts.isIdentifier(node) && node.text === name;
}

function ownsDialogRef(ref) {
  if (isIdentifier(ref, 'dialogRef')) return true;
  if (!ref || (!ts.isArrowFunction(ref) && !ts.isFunctionExpression(ref))) return false;
  const parameter = ref.parameters[0]?.name;
  const statement = ts.isBlock(ref.body) ? ref.body.statements[0] : undefined;
  const assignment = ts.isBlock(ref.body)
    ? (statement && ts.isExpressionStatement(statement) ? statement.expression : undefined)
    : ref.body;
  return parameter && ts.isIdentifier(parameter) && assignment && ts.isBinaryExpression(assignment)
    && assignment.operatorToken.kind === ts.SyntaxKind.EqualsToken
    && ts.isPropertyAccessExpression(assignment.left)
    && isIdentifier(assignment.left.expression, 'dialogRef') && assignment.left.name.text === 'current'
    && isIdentifier(assignment.right, parameter.text);
}

function hasLiteralValue(node, expected) {
  return node && ts.isStringLiteralLike(node) && node.text === expected;
}

function dialogRefIssue(element) {
  return `AppDialogFrame must bind its ${element} dialog root to dialogRef.`;
}

function inspectDialogs(sourceFile) {
  const findings = [];
  const frameElements = new Set();
  let dialogRootCount = 0;
  let backdropCount = 0;
  visitJsxOpenings(sourceFile, (opening, _children, file) => {
    const element = opening.tagName.getText(file);
    if (element !== 'div' && element !== 'form') return;
    const attributes = jsxAttributes(opening, file);
    const read = (name) => jsxAttributeValue(attributes.get(name));
    const className = read('className');
    const classTokens = new Set(className && ts.isStringLiteralLike(className) ? className.text.split(/\s+/) : []);
    const isFrame = sourceFile.relativeFile === dialogFramePath;
    const hasDialogRef = isFrame && ownsDialogRef(read('ref'));
    const isDialogRoot = classTokens.has('app-modal') || classTokens.has('formula-editor-dialog') || hasDialogRef;
    const isBackdrop = classTokens.has('app-modal-backdrop') || classTokens.has('formula-editor-backdrop');
    if (!isDialogRoot && !isBackdrop) return;

    const line = file.getLineAndCharacterOfPosition(opening.getStart(file)).line + 1;
    const tag = opening.getText(file).replace(/\s+/g, ' ').trim().slice(0, 360);
    const report = (issue) => findings.push({ file: sourceFile.relativeFile, line, issue, tag });
    const role = read('role');
    if (isDialogRoot) {
      dialogRootCount += 1;
      if (isFrame) {
        frameElements.add(element);
        if (!hasDialogRef) report(dialogRefIssue(element));
      }
      if (!hasLiteralValue(role, 'dialog')) report('Dialog root must declare role="dialog".');
      const modal = read('aria-modal');
      if (!hasLiteralValue(modal, 'true') && modal?.kind !== ts.SyntaxKind.TrueKeyword) {
        report('Dialog root must declare aria-modal="true".');
      }
      if (!attributes.get('aria-label')?.initializer && !attributes.get('aria-labelledby')?.initializer) {
        report('Dialog root must expose aria-label or aria-labelledby.');
      }
    }
    if (isBackdrop) {
      backdropCount += 1;
      if (!hasLiteralValue(role, 'presentation')) report('Dialog backdrop must declare role="presentation".');
    }
  });
  if (sourceFile.relativeFile === dialogFramePath) {
    for (const element of ['form', 'div']) {
      if (!frameElements.has(element)) {
        findings.push({ file: dialogFramePath, line: 1, issue: dialogRefIssue(element) });
      }
    }
  }
  return { findings, dialogRootCount, backdropCount };
}

const fixture = [
  '// <div className="app-modal" />',
  "export const example = '<form className=\"app-modal\" />';",
  'export const inherited = <form className={dynamic} ref={element => { dialogRef.current = element; }} role="group" aria-modal="true" aria-label={label} />;',
  'export const frame = <div className={dynamic} ref={dialogRef} role={\'dialog\'} aria-modal={true} aria-labelledby="title" />;',
].join('\n');
const checkedFixture = inspectDialogs({ relativeFile: dialogFramePath, source: fixture });
assert.equal(checkedFixture.dialogRootCount, 2);
assert.deepEqual(checkedFixture.findings.map(({ line }) => line), [3]);
const literalClass = fixture.replace('<form className={dynamic}', '<form className="app-modal"').replace('role="group"', 'role="dialog"');
assert.equal(inspectDialogs({ relativeFile: dialogFramePath, source: literalClass }).findings.length, 0);
for (const [element, ref] of [
  ['form', ' ref={element => { dialogRef.current = element; }}'],
  ['div', ' ref={dialogRef}'],
]) {
  const missingRef = literalClass.replace('<div className={dynamic}', '<div className="app-modal"').replace(ref, '');
  const checkedMissingRef = inspectDialogs({ relativeFile: dialogFramePath, source: missingRef });
  assert.equal(checkedMissingRef.dialogRootCount, 2);
  assert.deepEqual(checkedMissingRef.findings.map(({ issue }) => issue), [dialogRefIssue(element)]);
}

const legacyFixture = [
  'export const legacy = <div className={"formula-editor-dialog"} data-role="dialog" aria-modal="true" icon={<Icon aria-label="fake" />} />;',
  'export const backdrop = <div className="formula-editor-backdrop" data-role="presentation" />;',
].join('\n');
const checkedLegacy = inspectDialogs({ relativeFile: 'fixture.tsx', source: legacyFixture });
assert.equal(checkedLegacy.dialogRootCount, 1);
assert.equal(checkedLegacy.backdropCount, 1);
assert.deepEqual(checkedLegacy.findings.map(({ line }) => line), [1, 1, 2]);

const files = readSourceFiles();
const results = files.map(inspectDialogs);
const findings = results.flatMap((result) => result.findings);
const dialogRootCount = results.reduce((sum, result) => sum + result.dialogRootCount, 0);
const backdropCount = results.reduce((sum, result) => sum + result.backdropCount, 0);
const formulaEditor = fs.readFileSync(path.join(projectRoot, 'frontend/src/FormulaEditorDialog.tsx'), 'utf8');
const appDialogFrame = fs.readFileSync(path.join(projectRoot, dialogFramePath), 'utf8');

if (!formulaEditor.includes('<AppDialogFrame')
  || formulaEditor.includes('formula-editor-backdrop')
  || !formulaEditor.includes('<Input autoFocus')) {
  findings.push({
    file: 'frontend/src/FormulaEditorDialog.tsx',
    line: 1,
    issue: 'Formula editor must reuse AppDialogFrame and expose an explicit initial focus target.',
  });
}
const focusCaptureIndex = appDialogFrame.indexOf('const previousFocusRef = useRef<HTMLElement | null>(');
const dialogEffectIndex = appDialogFrame.indexOf('useEffect(() => {', focusCaptureIndex);
if (!appDialogFrame.includes('event.stopImmediatePropagation()')
  || !appDialogFrame.includes('lockDialogBackground(portalRoot)')
  || focusCaptureIndex === -1
  || dialogEffectIndex === -1
  || focusCaptureIndex > dialogEffectIndex
  || !appDialogFrame.includes('const previousFocus = previousFocusRef.current;')
  || !appDialogFrame.includes('previousFocus?.isConnected')) {
  findings.push({
    file: 'frontend/src/AppDialogFrame.tsx',
    line: 1,
    issue: 'Shared dialogs must isolate nested Escape handling, lock background content, and restore focus.',
  });
}

if (findings.length) {
  console.error(JSON.stringify({
    ok: false,
    message: 'Dialog roots and backdrops should expose stable accessibility semantics.',
    findings,
  }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({
  ok: true,
  filesScanned: files.length,
  dialogRootCount,
  backdropCount,
}, null, 2));
