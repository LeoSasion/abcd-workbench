import fs from 'node:fs';
import path from 'node:path';
import { assertPhysicalInventoryRoot } from './source_scan.mjs';

export function listFrontendApiFiles(sourceRoot) {
  assertPhysicalInventoryRoot(sourceRoot);
  const files = fs.readdirSync(sourceRoot, { withFileTypes: true })
    .filter(({ name }) => name === 'api.ts' || name.endsWith('Api.ts'))
    .map((entry) => {
      const file = path.join(sourceRoot, entry.name);
      if (!entry.isFile()) throw new Error(`Frontend API module must be a physical file (${file}).`);
      return file;
    });
  const entry = path.join(sourceRoot, 'api.ts');
  if (!files.includes(entry)) throw new Error(`Frontend API module must be a physical file (${entry}).`);
  return files;
}

export function frontendApiCalls(ts, root) {
  const calls = [];
  function visit(node) {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)
      && (node.expression.text === 'request' || node.expression.text === 'postJson')) {
      calls.push(node);
    }
    ts.forEachChild(node, visit);
  }
  if (root) visit(root);
  return calls;
}

export function frontendApiRouteLiteral(ts, argument, source) {
  let prefix = argument;
  while (prefix && ts.isBinaryExpression(prefix) && prefix.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    prefix = prefix.left;
  }
  return prefix && (ts.isStringLiteralLike(prefix) || ts.isTemplateExpression(prefix))
    ? prefix.getText(source).slice(1, -1)
    : '';
}

// An unresolved computed name may override an earlier property. A missing property returns undefined.
export function lastObjectProperty(ts, literal, target, resolveKey = (expression) => expression) {
  for (const property of literal.properties.toReversed()) {
    if (ts.isSpreadAssignment(property)) {
      const spread = ts.skipOuterExpressions(property.expression);
      if (!ts.isObjectLiteralExpression(spread)) return property;
      const nested = lastObjectProperty(ts, spread, target, resolveKey);
      if (nested !== undefined) return nested;
      continue;
    }
    const { name } = property;
    if (!ts.isComputedPropertyName(name)) {
      if (name.text === target) return property;
      continue;
    }
    const key = ts.skipOuterExpressions(resolveKey(name.expression));
    if (!ts.isStringLiteralLike(key) && !ts.isNumericLiteral(key)) return null;
    if (key.text === target) return property;
  }
  return undefined;
}
