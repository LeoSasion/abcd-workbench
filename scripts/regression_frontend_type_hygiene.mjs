import assert from 'node:assert/strict';
import fs from 'fs';
import { createRequire } from 'node:module';
import path from 'path';
import { localModuleScriptPaths } from './lib/frontend_entries.mjs';
import { frontendSourceRoot, projectRoot, toPosix, walkSourceFiles } from './lib/source_scan.mjs';

const frontendRoot = path.dirname(frontendSourceRoot);
const showImports = process.argv.includes('--show-imports');
const extensions = new Set(['.ts', '.tsx']);
const ts = createRequire(path.join(frontendRoot, 'package.json'))('typescript');

const ruleMessages = {
  'explicit-any': 'Use unknown or a concrete interface instead of any.',
  'ts-ignore': 'Resolve the TypeScript error instead of suppressing it with @ts-ignore.',
  'ts-expect-error': 'Avoid committed @ts-expect-error in frontend source.',
  'eslint-disable': 'Avoid committed lint suppressions in frontend source.',
  debugger: 'Remove debugger statements from frontend source.',
  'console-log': 'Use user-visible UI state or Toast instead of console.log in frontend source.',
  'double-assertion': 'Define shared response types or narrow safely to avoid double assertions.',
  'payload-non-null-assertion': 'Guard empty and loading payloads explicitly.',
  'dashboard-non-null-assertion': 'Guard missing dashboards explicitly.',
  'drilldown-point-filter-non-null-assertion': 'Snapshot the optional point filter before filtering rows.',
  'selected-widget-non-null-assertion': 'Keep empty dashboards and deleted widget selections render-safe.',
};
const guardedNames = new Map([
  ['payload', 'payload-non-null-assertion'],
  ['activeDashboard', 'dashboard-non-null-assertion'],
  ['dashboard', 'dashboard-non-null-assertion'],
  ['pointFilter', 'drilldown-point-filter-non-null-assertion'],
  ['selectedWidget', 'selected-widget-non-null-assertion'],
]);

function withoutParentheses(node) {
  while (ts.isParenthesizedExpression(node) || ts.isParenthesizedTypeNode(node)) node = node.expression ?? node.type;
  return node;
}

function memberName(node) {
  if (ts.isPropertyAccessExpression(node)) return node.name.text;
  if (ts.isElementAccessExpression(node) && node.argumentExpression && ts.isStringLiteralLike(node.argumentExpression)) {
    return node.argumentExpression.text;
  }
}

function isConsoleLog(node) {
  const member = withoutParentheses(node);
  if (memberName(member) !== 'log') return false;
  const consoleObject = withoutParentheses(member.expression);
  if (ts.isIdentifier(consoleObject)) return consoleObject.text === 'console';
  if (memberName(consoleObject) !== 'console') return false;
  const globalObject = withoutParentheses(consoleObject.expression);
  return ts.isIdentifier(globalObject) && ['window', 'globalThis', 'self'].includes(globalObject.text);
}

function checkCommentDirectives(source, report) {
  // Use the directives recognized by the locked compiler. The fixture below
  // exercises this parser output when TypeScript is upgraded.
  for (const { range } of source.commentDirectives ?? []) {
    const match = /@(ts-ignore|ts-expect-error)/.exec(source.text.slice(range.pos, range.end));
    if (match) report(match[1], range.pos + match.index);
  }

  const scanner = ts.createScanner(ts.ScriptTarget.Latest, false, ts.LanguageVariant.Standard, source.text);
  let previousEnd = 0;

  function visitToken(token) {
    if (ts.isJSDoc(token)) return;
    const children = token.getChildren(source);
    if (children.length) {
      children.forEach(visitToken);
      return;
    }

    // Only scan the trivia between parsed tokens. Regex literals, templates and
    // raw JSX text may otherwise look like JavaScript comments to the scanner.
    const start = ts.isJsxText(token) ? token.pos : token.getStart(source);
    if (start > previousEnd) {
      scanner.setTextPos(previousEnd);
      while (scanner.getTextPos() < start) {
        const kind = scanner.scan();
        if (kind !== ts.SyntaxKind.SingleLineCommentTrivia && kind !== ts.SyntaxKind.MultiLineCommentTrivia) continue;
        const body = scanner.getTokenText().slice(2);
        const value = body.trimStart();
        if (/^eslint-disable(?:-next-line|-line)?(?=\s|\*\/|$)/.test(value)) {
          report('eslint-disable', scanner.getTokenStart() + 2 + body.length - value.length);
        }
      }
    }
    previousEnd = Math.max(previousEnd, token.end);
  }

  visitToken(source);
}

function collectSourceFindings(file, sourceText) {
  const source = ts.createSourceFile(file, sourceText, ts.ScriptTarget.Latest, true);
  const relativePath = toPosix(path.relative(projectRoot, file));
  const lineStarts = source.getLineStarts();
  const findings = [];
  const isAssertion = (node) => ts.isAsExpression(node) || ts.isTypeAssertionExpression(node);

  function report(rule, position) {
    const { line } = source.getLineAndCharacterOfPosition(position);
    const text = sourceText.slice(lineStarts[line], lineStarts[line + 1]).trim();
    findings.push({ rule, file: relativePath, line: line + 1, message: ruleMessages[rule], text });
  }

  function visit(node) {
    if (node.kind === ts.SyntaxKind.AnyKeyword) report('explicit-any', node.getStart(source));
    if (ts.isDebuggerStatement(node)) report('debugger', node.getStart(source));
    if (ts.isCallExpression(node) && isConsoleLog(node.expression)) report('console-log', node.getStart(source));
    if (ts.isNonNullExpression(node)) {
      const target = withoutParentheses(node.expression);
      const rule = guardedNames.get(ts.isIdentifier(target) ? target.text : memberName(target));
      if (rule) report(rule, node.getStart(source));
    }
    if (isAssertion(node)) {
      const inner = withoutParentheses(node.expression);
      if (isAssertion(inner) && withoutParentheses(inner.type).kind === ts.SyntaxKind.UnknownKeyword) {
        report('double-assertion', node.getStart(source));
      }
    }
    ts.forEachChild(node, visit);
  }

  visit(source);
  checkCommentDirectives(source, report);
  return findings.sort((left, right) => left.line - right.line);
}

const hygieneFixture = [
  '/** Ordinary documentation can discuss any, debugger and @ts-ignore. */',
  'export const help = "eslint-disable, @ts-expect-error, console.log(), as unknown as";',
  'export const literal = <p>// @ts-ignore, debugger, any and payload!</p>;',
  'export type Unsafe = any;',
  'export const cast = ((null as unknown) as string);',
  "window.console['log']('synthetic debug output');",
  'debugger;',
  '// @ts-ignore',
  'export const ignored: string = false;',
  '/* @ts-expect-error */',
  'export const expected: number = "wrong";',
  'export const annotation = <p>{/* eslint-disable-next-line */}text</p>;',
  'export const first = payload!.workspace;',
  'export const second = (activeDashboard)!;',
  'export const third = state["pointFilter"]!.field;',
  'export const fourth = state.selectedWidget!.id;',
  '//\u00a0@ts-ignore_suffix',
  'export const unicodePrefix: number = "wrong";',
  '/*',
  ' * @ts-ignore',
  ' * Descriptive text after the mention.',
  ' */',
].join('\n');
assert.deepEqual(
  collectSourceFindings(path.join(frontendSourceRoot, 'hygieneFixture.tsx'), hygieneFixture)
    .map(({ rule, line }) => [rule, line]),
  [['explicit-any', 4], ['double-assertion', 5], ['console-log', 6], ['debugger', 7],
    ['ts-ignore', 8], ['ts-expect-error', 10], ['eslint-disable', 12],
    ['payload-non-null-assertion', 13], ['dashboard-non-null-assertion', 14],
    ['drilldown-point-filter-non-null-assertion', 15], ['selected-widget-non-null-assertion', 16], ['ts-ignore', 17]],
  'Hygiene checks should classify parsed syntax and comment directives without flagging literal text.',
);

function hasRuntimeCode(emitted) {
  return emitted.statements.some((statement) => {
    if (ts.isEmptyStatement(statement)) return false;
    if (ts.isExpressionStatement(statement) && ts.isStringLiteral(statement.expression)
        && statement.expression.text === 'use strict') return false;
    if (ts.isExportDeclaration(statement) && !statement.moduleSpecifier && statement.exportClause
        && ts.isNamedExports(statement.exportClause)) return statement.exportClause.elements.length > 0;
    return true;
  });
}

function buildRuntimeImportGraph(sources) {
  const configFile = path.join(frontendRoot, 'tsconfig.json');
  const { config, error } = ts.readConfigFile(configFile, ts.sys.readFile);
  if (error) throw new Error(ts.flattenDiagnosticMessageText(error.messageText, '\n'));
  const { options, errors } = ts.parseJsonConfigFileContent(config, ts.sys, frontendRoot);
  if (errors.length) throw new Error(ts.flattenDiagnosticMessageText(errors[0].messageText, '\n'));

  function resolveLocalSource(specifier, importer) {
    const { resolvedModule } = ts.resolveModuleName(specifier, importer, options, ts.sys);
    if (!resolvedModule) return undefined;
    const target = path.normalize(resolvedModule.resolvedFileName);
    return sources.has(target) && !target.endsWith('.d.ts') ? target : undefined;
  }

  const graph = new Map();
  const deferred = new Map();
  const runtimeFiles = new Set();
  for (const [file, source] of sources) {
    if (file.endsWith('.d.ts')) continue;
    // Type-only imports disappear from the emitted ESM.
    const { outputText } = ts.transpileModule(source, {
      fileName: file,
      compilerOptions: { ...options, module: ts.ModuleKind.ESNext },
    });
    const emitted = ts.createSourceFile('runtime.js', outputText, ts.ScriptTarget.ESNext);
    if (hasRuntimeCode(emitted)) runtimeFiles.add(file);
    const dependencies = new Set();
    for (const statement of emitted.statements) {
      if (!ts.isImportDeclaration(statement) && !ts.isExportDeclaration(statement)) continue;
      const specifier = statement.moduleSpecifier;
      if (!specifier || !ts.isStringLiteral(specifier)) continue;
      const target = resolveLocalSource(specifier.text, file);
      if (target) dependencies.add(target);
    }
    graph.set(file, dependencies);
    const lazyTargets = new Set();
    const visit = (node) => {
      if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword) {
        const specifier = node.arguments[0];
        if (specifier && ts.isStringLiteralLike(specifier)) {
          const target = resolveLocalSource(specifier.text, file);
          if (target) lazyTargets.add(target);
        }
      }
      ts.forEachChild(node, visit);
    };
    visit(emitted);
    if (lazyTargets.size > 0) deferred.set(file, lazyTargets);
  }
  return { graph, deferred, runtimeFiles };
}

function collectRuntimeImportCycles(graph) {
  const visited = new Set();
  const active = new Map();
  const chain = [];
  const cycles = [];

  function visit(file) {
    if (active.has(file)) {
      cycles.push([...chain.slice(active.get(file)), file].map((item) => toPosix(path.relative(projectRoot, item))));
      return;
    }
    if (visited.has(file)) return;
    visited.add(file);
    active.set(file, chain.length);
    chain.push(file);
    for (const target of graph.get(file)) visit(target);
    chain.pop();
    active.delete(file);
  }

  for (const file of graph.keys()) visit(file);
  return cycles;
}

function frontendModuleEntries(graph) {
  const html = fs.readFileSync(path.join(frontendRoot, 'index.html'), 'utf8');
  const entries = localModuleScriptPaths(html, { skipViteIgnored: true })
    .map((pathname) => path.resolve(frontendRoot, `.${pathname}`))
    .filter((entry) => graph.has(entry));
  if (!entries.length) throw new Error('No local TypeScript module entries found in frontend/index.html.');
  return entries;
}

function collectReachableModules(graph, entries) {
  const visited = new Set();
  const pending = [...entries];
  while (pending.length > 0) {
    const file = pending.pop();
    if (visited.has(file)) continue;
    visited.add(file);
    pending.push(...graph.get(file));
  }
  return visited;
}

const sources = new Map(walkSourceFiles(frontendSourceRoot, extensions).sort().map((file) => [file, fs.readFileSync(file, 'utf8')]));
const findings = [...sources].flatMap(([file, source]) => collectSourceFindings(file, source));

const { graph: runtimeImportGraph, deferred, runtimeFiles } = buildRuntimeImportGraph(sources);
const staticCycles = collectRuntimeImportCycles(runtimeImportGraph);
const combinedImportGraph = new Map(
  [...runtimeImportGraph].map(([file, targets]) => [file, new Set([...targets, ...(deferred.get(file) ?? [])])]),
);
const cycles = staticCycles.length ? staticCycles : collectRuntimeImportCycles(combinedImportGraph);
for (const cycle of cycles) {
  findings.push({
    rule: staticCycles.length ? 'static-runtime-import-cycle' : 'deferred-runtime-import-cycle',
    file: cycle[0],
    message: cycle.join(' -> '),
  });
}

const moduleEntries = frontendModuleEntries(combinedImportGraph);
const reachableModules = collectReachableModules(combinedImportGraph, moduleEntries);
for (const file of runtimeFiles) {
  if (reachableModules.has(file)) continue;
  findings.push({
    rule: 'unreachable-runtime-module',
    file: toPosix(path.relative(projectRoot, file)),
    message: 'Production TypeScript with emitted runtime code must be reachable from a module entry in frontend/index.html.',
  });
}

function importMap(graph) {
  return Object.fromEntries([...graph].map(([file, targets]) => [
    toPosix(path.relative(projectRoot, file)),
    [...targets].map((target) => toPosix(path.relative(projectRoot, target))).sort(),
  ]));
}

const payload = {
  ok: findings.length === 0,
  scannedPath: toPosix(path.relative(projectRoot, frontendSourceRoot)),
  ruleCount: Object.keys(ruleMessages).length + 3,
  runtimeImportGraph: {
    modules: runtimeImportGraph.size,
    ...(showImports && {
      importsByModule: importMap(runtimeImportGraph),
    }),
    edges: Array.from(runtimeImportGraph.values()).reduce((total, targets) => total + targets.size, 0),
    scope: 'Static internal runtime imports and re-exports',
  },
  runtimeReachability: {
    entries: moduleEntries.map((file) => toPosix(path.relative(projectRoot, file))),
    runtimeFiles: runtimeFiles.size,
    reachableModules: reachableModules.size,
  },
  ...(showImports && {
    deferredImportGraph: {
      edges: [...deferred.values()].reduce((total, targets) => total + targets.size, 0),
      importsByModule: importMap(deferred),
    },
  }),
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
