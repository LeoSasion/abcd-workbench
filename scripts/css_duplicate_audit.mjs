import fs from 'fs';
import path from 'path';
import { createRequire } from 'module';
import { FRONTEND_STYLE_FILES } from './lib/frontend_styles.mjs';
import { frontendSourceRoot, projectRoot, walkSourceFiles } from './lib/source_scan.mjs';

const require = createRequire(path.join(projectRoot, 'frontend', 'package.json'));
const postcss = require('postcss');
const ts = require('typescript');
const cssFiles = FRONTEND_STYLE_FILES.map((file) => path.join(projectRoot, file));
const write = process.argv.includes('--write');
const check = process.argv.includes('--check');
const writeOverridden = process.argv.includes('--write-overridden');
const writeAdjacent = process.argv.includes('--write-adjacent');
const verbose = process.argv.includes('--verbose');

function splitTopLevelSelectors(selector) {
  const selectors = [];
  let current = '';
  let roundDepth = 0;
  let squareDepth = 0;
  let quote = '';
  for (let index = 0; index < selector.length; index += 1) {
    const character = selector[index];
    if (quote) {
      current += character;
      if (character === quote && selector[index - 1] !== '\\') quote = '';
      continue;
    }
    if (character === '"' || character === "'") {
      quote = character;
      current += character;
      continue;
    }
    if (character === '(') roundDepth += 1;
    else if (character === ')') roundDepth = Math.max(0, roundDepth - 1);
    else if (character === '[') squareDepth += 1;
    else if (character === ']') squareDepth = Math.max(0, squareDepth - 1);
    if (character === ',' && roundDepth === 0 && squareDepth === 0) {
      selectors.push(current);
      current = '';
      continue;
    }
    current += character;
  }
  if (current.trim()) selectors.push(current);
  return selectors.map((item) => item.replace(/\s+/g, ' ').trim()).filter(Boolean);
}

function normalizeSelector(selector) {
  return [...new Set(splitTopLevelSelectors(selector))].sort().join(', ');
}

function ruleContext(rule) {
  const context = [];
  let parent = rule.parent;
  while (parent && parent.type !== 'root') {
    if (parent.type === 'atrule') context.unshift(`@${parent.name} ${parent.params}`.trim());
    parent = parent.parent;
  }
  return context.join(' > ');
}

function declarationKey(item) {
  return [
    item.context,
    item.selector,
    item.node.prop.trim().toLowerCase(),
    item.node.value.trim(),
    item.node.important ? 'important' : 'normal',
  ].join('\n');
}

function selectorDeclarationKey(item, selector) {
  return [
    item.context,
    selector,
    item.node.prop.trim().toLowerCase(),
    item.node.value.trim(),
    item.node.important ? 'important' : 'normal',
  ].join('\n');
}

function selectorCascadeKey(item, selector) {
  return [item.context, selector, item.node.prop.trim().toLowerCase()].join('\n');
}

function removeEmptyContainers(node) {
  let current = node;
  while (current && current.type !== 'root' && (!current.nodes || current.nodes.length === 0)) {
    const parent = current.parent;
    current.remove();
    current = parent;
  }
}

function isStaticStyleValue(node) {
  return ts.isStringLiteral(node)
    || ts.isNumericLiteral(node)
    || node.kind === ts.SyntaxKind.TrueKeyword
    || node.kind === ts.SyntaxKind.FalseKeyword
    || node.kind === ts.SyntaxKind.NullKeyword;
}

const inlineStyleGroups = new Map();
let inlineStyleObjects = 0;
let staticInlineStyleObjects = 0;
const sourceFiles = walkSourceFiles(frontendSourceRoot, new Set(['.ts', '.tsx']));

sourceFiles.forEach((file) => {
  const sourceText = fs.readFileSync(file, 'utf8');
  const source = ts.createSourceFile(
    file,
    sourceText,
    ts.ScriptTarget.Latest,
    true,
    file.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  function visit(node) {
    if (
      ts.isJsxAttribute(node)
      && node.name.getText(source) === 'style'
      && node.initializer
      && ts.isJsxExpression(node.initializer)
      && node.initializer.expression
      && ts.isObjectLiteralExpression(node.initializer.expression)
    ) {
      inlineStyleObjects += 1;
      const properties = node.initializer.expression.properties;
      const staticProperties = properties.every((property) => (
        ts.isPropertyAssignment(property) && isStaticStyleValue(property.initializer)
      ));
      if (staticProperties) {
        staticInlineStyleObjects += 1;
        const key = properties
          .map((property) => `${property.name.getText(source)}:${property.initializer.getText(source)}`)
          .sort()
          .join(';');
        const line = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
        const item = { file, line, style: node.initializer.expression.getText(source) };
        inlineStyleGroups.set(key, [...(inlineStyleGroups.get(key) ?? []), item]);
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
});

const duplicateInlineStyleGroups = [...inlineStyleGroups.values()].filter((items) => items.length > 1);

const stylesheets = cssFiles.map((file) => ({
  file,
  beforeBytes: fs.statSync(file).size,
  root: postcss.parse(fs.readFileSync(file, 'utf8'), { from: file }),
}));

function ruleDeclarationBlockKey(rule) {
  if (rule.type !== 'rule' || !rule.nodes?.length || rule.nodes.some((node) => node.type !== 'decl')) return '';
  return rule.nodes.map((node) => (
    `${node.prop.trim().toLowerCase()}:${node.value.trim()}${node.important ? '!important' : ''}`
  )).join('\n');
}

function collectAdjacentRuleBlocks(stylesheet, parent = stylesheet.root, output = []) {
  const nodes = parent.nodes ?? [];
  for (let index = 1; index < nodes.length; index += 1) {
    const previous = nodes[index - 1];
    const current = nodes[index];
    const previousKey = ruleDeclarationBlockKey(previous);
    if (previousKey && previousKey === ruleDeclarationBlockKey(current)) {
      output.push({ stylesheet, previous, current });
    }
  }
  nodes.forEach((node) => {
    if (node.type === 'atrule' && node.nodes) collectAdjacentRuleBlocks(stylesheet, node, output);
  });
  return output;
}

const adjacentRuleBlocks = stylesheets.flatMap((stylesheet) => collectAdjacentRuleBlocks(stylesheet));
if (writeAdjacent) {
  const mergeAdjacentRuleBlocks = (parent) => {
    let index = 1;
    while (index < (parent.nodes?.length ?? 0)) {
      const previous = parent.nodes[index - 1];
      const current = parent.nodes[index];
      const previousKey = ruleDeclarationBlockKey(previous);
      if (previousKey && previousKey === ruleDeclarationBlockKey(current)) {
        previous.selector = `${previous.selector},\n${current.selector}`;
        current.remove();
        continue;
      }
      index += 1;
    }
    parent.nodes?.forEach((node) => {
      if (node.type === 'atrule' && node.nodes) mergeAdjacentRuleBlocks(node);
    });
  };
  stylesheets.forEach((stylesheet) => mergeAdjacentRuleBlocks(stylesheet.root));
}

const groups = new Map();
const cascadeGroups = new Map();
const selectorDeclarationGroups = new Map();
const selectorCascadeGroups = new Map();
const ruleBlockGroups = new Map();
const duplicateSelectorEntries = [];
const declarationItems = [];
let ruleOrder = 0;

stylesheets.forEach((stylesheet, fileOrder) => {
  let declarationOrder = 0;
  stylesheet.root.walkRules((rule) => {
    const currentRuleOrder = ruleOrder++;
    const selectorEntries = splitTopLevelSelectors(rule.selector);
    const selector = normalizeSelector(rule.selector);
    if (new Set(selectorEntries).size !== selectorEntries.length) {
      duplicateSelectorEntries.push({ stylesheet, rule, selectorEntries });
    }
    const context = ruleContext(rule);
    const declarations = (rule.nodes ?? [])
      .filter((node) => node.type === 'decl')
      .map((node) => `${node.prop.trim().toLowerCase()}:${node.value.trim()}${node.important ? '!important' : ''}`)
      .sort();
    if (declarations.length >= 2) {
      const blockKey = [context, ...declarations].join('\n');
      const blockItem = { stylesheet, rule, selector, context, declarations };
      ruleBlockGroups.set(blockKey, [...(ruleBlockGroups.get(blockKey) ?? []), blockItem]);
    }
    rule.nodes?.forEach((node) => {
      if (node.type !== 'decl') return;
      const item = {
        stylesheet,
        fileOrder,
        declarationOrder: declarationOrder++,
        ruleOrder: currentRuleOrder,
        rule,
        node,
        selector,
        selectorEntries: [...new Set(selectorEntries)].sort(),
        context,
      };
      declarationItems.push(item);
      const key = declarationKey(item);
      groups.set(key, [...(groups.get(key) ?? []), item]);
      item.selectorEntries.forEach((selectorEntry) => {
        const selectorKey = selectorDeclarationKey(item, selectorEntry);
        selectorDeclarationGroups.set(selectorKey, [
          ...(selectorDeclarationGroups.get(selectorKey) ?? []),
          item,
        ]);
        const selectorPropertyKey = selectorCascadeKey(item, selectorEntry);
        selectorCascadeGroups.set(selectorPropertyKey, [
          ...(selectorCascadeGroups.get(selectorPropertyKey) ?? []),
          item,
        ]);
      });
      const cascadeKey = [context, selector, node.prop.trim().toLowerCase()].join('\n');
      cascadeGroups.set(cascadeKey, [...(cascadeGroups.get(cascadeKey) ?? []), item]);
    });
  });
});

const duplicateGroups = [...groups.values()].filter((items) => items.length > 1);
const repeatedRuleBlocks = [...ruleBlockGroups.values()]
  .filter((items) => new Set(items.map((item) => item.selector)).size > 1)
  .sort((left, right) => (
    (right.length - 1) * right[0].declarations.length
    - (left.length - 1) * left[0].declarations.length
  ));
const removable = duplicateGroups.flatMap((items) => items.slice(0, -1));
const coveredRemovable = declarationItems.filter((item) => (
  item.selectorEntries.length > 0
  && item.selectorEntries.every((selectorEntry) => (
    (selectorDeclarationGroups.get(selectorDeclarationKey(item, selectorEntry)) ?? [])
      .some((candidate) => candidate.ruleOrder > item.ruleOrder)
  ))
));
const allRemovable = [...new Set([...removable, ...coveredRemovable])];
const overridden = [];
const coveredOverridden = declarationItems.filter((item) => {
  const property = item.node.prop.trim().toLowerCase();
  if (property.startsWith('--') || property.startsWith('-webkit-') || item.node.value.includes('-webkit-')) return false;
  return item.selectorEntries.length > 0 && item.selectorEntries.every((selectorEntry) => (
    (selectorCascadeGroups.get(selectorCascadeKey(item, selectorEntry)) ?? [])
      .some((candidate) => (
        candidate.ruleOrder > item.ruleOrder
        && (candidate.node.important || !item.node.important)
        && !candidate.node.value.includes('-webkit-')
      ))
  ));
});

cascadeGroups.forEach((items) => {
  items.slice(0, -1).forEach((item, index) => {
    const property = item.node.prop.trim().toLowerCase();
    if (property.startsWith('--') || property.startsWith('-webkit-') || item.node.value.includes('-webkit-')) return;
    const later = items.slice(index + 1).find((candidate) => (
      candidate.ruleOrder !== item.ruleOrder
      && (candidate.node.important || !item.node.important)
      && !candidate.node.value.includes('-webkit-')
    ));
    if (later) overridden.push({ item, later });
  });
});

if (write || writeOverridden) {
  const nodesToRemove = writeOverridden
    ? [...overridden.map(({ item }) => item), ...coveredOverridden]
    : allRemovable;
  [...new Set(nodesToRemove)].forEach((item) => {
    const rule = item.rule;
    item.node.remove();
    removeEmptyContainers(rule);
  });
}
if (write || writeOverridden || writeAdjacent) {
  stylesheets.forEach((stylesheet) => {
    fs.writeFileSync(stylesheet.file, stylesheet.root.toString(), 'utf8');
  });
}

const hasBlockingFindings = allRemovable.length > 0
  || overridden.length > 0
  || coveredOverridden.length > 0
  || duplicateInlineStyleGroups.length > 0;

const summary = {
  ok: !hasBlockingFindings || (!check && (write || writeOverridden || writeAdjacent)),
  mode: writeOverridden
    ? 'write-overridden'
    : writeAdjacent ? 'write-adjacent' : write ? 'write' : check ? 'check' : 'audit',
  files: stylesheets.map((stylesheet) => ({
    file: path.relative(projectRoot, stylesheet.file).replaceAll('\\', '/'),
    beforeBytes: stylesheet.beforeBytes,
    afterBytes: write || writeOverridden || writeAdjacent ? fs.statSync(stylesheet.file).size : stylesheet.beforeBytes,
  })),
  adjacentRuleBlocks: {
    groups: adjacentRuleBlocks.length,
    sample: (verbose ? adjacentRuleBlocks.slice(0, 12) : []).map(({ stylesheet, previous, current }) => ({
      selectors: [previous.selector, current.selector],
      locations: [previous, current].map((rule) => (
        `${path.relative(projectRoot, stylesheet.file).replaceAll('\\', '/')}:${rule.source?.start?.line ?? 0}`
      )),
    })),
  },
  duplicateDeclarationGroups: duplicateGroups.length,
  removableDeclarations: allRemovable.length,
  coveredDuplicateDeclarations: coveredRemovable.length,
  overriddenDeclarations: new Set([
    ...overridden.map(({ item }) => item),
    ...coveredOverridden,
  ]).size,
  coveredOverriddenDeclarations: coveredOverridden.length,
  inlineStyles: {
    sourceFiles: sourceFiles.length,
    objectLiterals: inlineStyleObjects,
    staticObjectLiterals: staticInlineStyleObjects,
    duplicateStaticGroups: duplicateInlineStyleGroups.length,
    duplicateStaticOccurrences: duplicateInlineStyleGroups.reduce((total, items) => total + items.length - 1, 0),
    crossFileDuplicateGroups: duplicateInlineStyleGroups.filter((items) => (
      new Set(items.map((item) => item.file)).size > 1
    )).length,
    sample: duplicateInlineStyleGroups.slice(0, 12).map((items) => ({
      style: items[0].style,
      locations: items.map((item) => (
        `${path.relative(projectRoot, item.file).replaceAll('\\', '/')}:${item.line}`
      )),
    })),
  },
  repeatedRuleBlocks: {
    groups: repeatedRuleBlocks.length,
    extraRules: repeatedRuleBlocks.reduce((total, items) => total + items.length - 1, 0),
    repeatedDeclarations: repeatedRuleBlocks.reduce((total, items) => (
      total + (items.length - 1) * items[0].declarations.length
    ), 0),
    sample: (verbose ? repeatedRuleBlocks.slice(0, 12) : []).map((items) => ({
      declarations: items[0].declarations,
      selectors: items.map((item) => item.selector),
      locations: items.map((item) => (
        `${path.relative(projectRoot, item.stylesheet.file).replaceAll('\\', '/')}:${item.rule.source?.start?.line ?? 0}`
      )),
    })),
  },
  duplicateSelectorEntries: {
    rules: duplicateSelectorEntries.length,
    extras: duplicateSelectorEntries.reduce((total, item) => (
      total + item.selectorEntries.length - new Set(item.selectorEntries).size
    ), 0),
    sample: (verbose ? duplicateSelectorEntries.slice(0, 12) : []).map((item) => ({
      selector: item.rule.selector,
      location: `${path.relative(projectRoot, item.stylesheet.file).replaceAll('\\', '/')}:${item.rule.source?.start?.line ?? 0}`,
    })),
  },
  sample: duplicateGroups.slice(0, 12).map((items) => ({
    selector: items[0].selector,
    context: items[0].context || 'root',
    property: items[0].node.prop,
    value: items[0].node.value,
    locations: items.map((item) => (
      `${path.relative(projectRoot, item.stylesheet.file).replaceAll('\\', '/')}:${item.node.source?.start?.line ?? 0}`
    )),
  })),
  coveredDuplicateSample: coveredRemovable.slice(0, 12).map((item) => ({
    selector: item.selector,
    context: item.context || 'root',
    property: item.node.prop,
    value: item.node.value,
    location: `${path.relative(projectRoot, item.stylesheet.file).replaceAll('\\', '/')}:${item.node.source?.start?.line ?? 0}`,
  })),
  overriddenSample: overridden.slice(0, 12).map(({ item, later }) => ({
    selector: item.selector,
    context: item.context || 'root',
    property: item.node.prop,
    value: item.node.value,
    location: `${path.relative(projectRoot, item.stylesheet.file).replaceAll('\\', '/')}:${item.node.source?.start?.line ?? 0}`,
    overriddenBy: `${path.relative(projectRoot, later.stylesheet.file).replaceAll('\\', '/')}:${later.node.source?.start?.line ?? 0}`,
    finalValue: later.node.value,
  })),
  coveredOverriddenSample: coveredOverridden.slice(0, 12).map((item) => ({
    selector: item.selector,
    context: item.context || 'root',
    property: item.node.prop,
    value: item.node.value,
    location: `${path.relative(projectRoot, item.stylesheet.file).replaceAll('\\', '/')}:${item.node.source?.start?.line ?? 0}`,
  })),
};

console.log(JSON.stringify(summary, null, 2));
if (check && !summary.ok) {
  process.exitCode = 1;
}
