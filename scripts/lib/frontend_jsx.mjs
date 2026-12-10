import { createRequire } from 'node:module';

export const ts = createRequire(new URL('../../frontend/package.json', import.meta.url))('typescript');

export function visitJsxOpenings({ relativeFile, source }, inspect) {
  const file = ts.createSourceFile(relativeFile, source, ts.ScriptTarget.Latest, true);

  function visit(node) {
    if (ts.isJsxElement(node)) inspect(node.openingElement, node.children, file);
    else if (ts.isJsxSelfClosingElement(node)) inspect(node, [], file);
    ts.forEachChild(node, visit);
  }

  visit(file);
}

export function jsxAttributes(opening, file) {
  return new Map(opening.attributes.properties
    .filter(ts.isJsxAttribute)
    .map((attribute) => [attribute.name.getText(file), attribute]));
}

export function jsxAttributeValue(attribute) {
  const initializer = attribute?.initializer;
  return initializer && ts.isJsxExpression(initializer) ? initializer.expression : initializer;
}
