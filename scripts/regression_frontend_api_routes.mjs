import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'fs';
import { createRequire } from 'node:module';
import path from 'path';
import { parseArgs } from 'node:util';
import { frontendApiCalls, frontendApiRouteLiteral, lastObjectProperty, listFrontendApiFiles } from './lib/frontend_api_calls.mjs';
import { frontendSourceRoot, projectRoot, toPosix } from './lib/source_scan.mjs';

const apiPaths = listFrontendApiFiles(frontendSourceRoot);
const frontendRoot = path.dirname(frontendSourceRoot);
const ts = createRequire(path.join(frontendRoot, 'package.json'))('typescript');
const serverPath = path.join(projectRoot, 'dashboard_server.py');

function frontendRouteFromLiteral(literal, line, method) {
  const pathname = literal.split('?', 1)[0];
  const interpolationIndex = pathname.indexOf('${');
  if (interpolationIndex === -1) {
    return { kind: 'exact', method, path: pathname, line };
  }
  const prefix = pathname.slice(0, interpolationIndex);
  const suffix = pathname.slice(pathname.lastIndexOf('}') + 1);
  const singleKey = interpolationIndex === pathname.lastIndexOf('${');
  return { kind: 'dynamic', method, path: pathname, prefix, suffix, line, singleKey };
}

function bindGlobalUndefined(source) {
  const options = { noLib: true, noResolve: true, types: [] };
  const host = ts.createCompilerHost(options);
  const sourcePath = path.resolve(source.fileName);
  host.getSourceFile = (file) => path.resolve(file) === sourcePath ? source : undefined;
  const checker = ts.createProgram([source.fileName], options, host).getTypeChecker();
  const builtin = checker.resolveName('undefined', undefined, ts.SymbolFlags.Value, false);
  return (value) => Boolean(builtin && !builtin.declarations?.length
    && checker.getSymbolAtLocation(value) === builtin);
}

function requestMethod(call, isUndefined) {
  if (call.expression.text === 'postJson') return 'POST';
  const argument = call.arguments[1];
  if (!argument) return 'GET';
  const options = ts.skipOuterExpressions(argument);
  if (isUndefined(options)) return 'GET';
  if (!ts.isObjectLiteralExpression(options)) return null;
  const property = lastObjectProperty(ts, options, 'method');
  if (property === undefined) return 'GET';
  if (!property || !ts.isPropertyAssignment(property)) return null;
  const method = ts.skipOuterExpressions(property.initializer);
  if (isUndefined(method)) return 'GET';
  if (!ts.isStringLiteralLike(method)) return null;
  try {
    return new Request('http://frontend.invalid/', { method: method.text }).method;
  } catch {
    return null;
  }
}

function extractFrontendRoutes(text, file) {
  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
  let isGlobalUndefined;
  const isUndefined = (value) => ts.isVoidExpression(value)
    || (ts.isIdentifier(value) && value.text === 'undefined' && (isGlobalUndefined ??= bindGlobalUndefined(source))(value));
  const routes = [];
  for (const call of frontendApiCalls(ts, source)) {
    const route = frontendApiRouteLiteral(ts, call.arguments[0], source);
    if (route.startsWith('/api/')) {
      const line = source.getLineAndCharacterOfPosition(call.expression.getStart(source)).line + 1;
      routes.push(frontendRouteFromLiteral(route, line, requestMethod(call, isUndefined)));
    }
  }
  return routes;
}

function extractServerRoutes(sources) {
  const { values: { python } } = parseArgs({ options: { python: { type: 'string' } }, strict: false });
  const pythonExecutable = python ?? (process.env.ABCD_PYTHON || process.env.PYTHON_EXECUTABLE || 'python');
  const extractor = path.join(projectRoot, 'scripts/lib/frontend_server_routes.py');
  const parsed = JSON.parse(execFileSync(pythonExecutable, ['-B', '-X', 'utf8', extractor], {
    cwd: projectRoot, input: JSON.stringify(sources), encoding: 'utf8',
  }));
  return parsed.map((server) => Object.fromEntries(Object.entries(server).map(([method, routes]) => (
    [method, { ...routes, exact: new Set(routes.exact) }]
  ))));
}

function isCovered(route, serverRoutes) {
  const methodRoutes = serverRoutes[route.method] ?? { exact: new Set(), dynamic: [] };
  if (route.kind === 'exact') {
    if (methodRoutes.exact.has(route.path)) return true;
    return methodRoutes.dynamic.some(({ prefix, suffix, pathSegments }) => {
      if (!route.path.startsWith(prefix)) return false;
      if (pathSegments === undefined) return !suffix || route.path.endsWith(suffix);
      const segments = route.path.slice(prefix.length).split('/').filter(Boolean);
      return segments.length === pathSegments && (!suffix || '/' + segments.at(-1) === suffix);
    });
  }
  if (!route.suffix && methodRoutes.exact.has(route.prefix)) {
    return true;
  }
  return methodRoutes.dynamic.some(({ prefix, suffix, pathSegments }) => {
    if (route.prefix !== prefix) return false;
    return pathSegments === undefined ? !suffix || route.suffix === suffix : route.singleKey && route.suffix === suffix;
  });
}

const routingFixture = `class DashboardHandler:
    def do_GET(self):
        if "/api/fixture-read" == route:
            return
        if route in {"/api/direct-read", "/api/second-read"}:
            return
        self._dispatch_workspace_GET(route, {})
    def _dispatch_workspace_GET(self, route, query):
        if route == "/api/delegated-read":
            return
        if route.startswith("/api/fixture-family/"):
            return
    def do_HEAD(self):
        if route == "/api/head-only":
            return
    def do_POST(self):
        if route == "/api/wrapper-only":
            self._dispatch_POST()
            return
        self._dispatch_POST()
    def _dispatch_POST(self):
        if route == "/api/fixture-write":
            return
        if route.endswith("/commit") and route.startswith("/api/fixture-family/"):
            return
        if route.startswith("/api/fixture-split/"):
            relative_route = route.removeprefix("/api/fixture-split/")
            parts = [unquote(part) for part in relative_route.split("/") if part]
            if len(parts) == 2 and parts[1] == "commit":
                return
            if len(parts) == 1:
                return
            self.send_json({}, status=404)
            return
        if route.startswith("/api/fixture-split/"):
            return
        # if route == "/api/fixture-missing":
        if other == "/api/not-the-route":
            return
        note = 'if route == "/api/doc-string":'
    def _dispatch_unused(self):
        if route == "/api/disconnected":
            return

class Unrelated:
    def do_POST(self):
        if route == "/api/unrelated":
            return
`;

function checkTypedRouteFixture(handlers, withoutPostDispatch) {
  const fixture = [
    "// postJson('/api/fixture-comment', {});",
    "request<{ ok: boolean }>('/api/fixture-read', {});",
    "postJson<{ items: Array<{ name: string }> }>('/api/fixture-write', {});",
    "postJson<{ items: Array<{ name: string }> }>('/api/fixture-missing', {});",
    "request<{ ok: boolean }>('/api/fixture-read', { 'method': 'POST' });",
  ].join('\n');
  const routes = extractFrontendRoutes(fixture, 'fixtureApi.ts');
  assert.deepEqual([...handlers.GET.exact], ['/api/fixture-read', '/api/direct-read', '/api/second-read', '/api/delegated-read']);
  assert.deepEqual([...handlers.POST.exact], ['/api/fixture-write']);
  assert.deepEqual(handlers.GET.dynamic, [{ prefix: '/api/fixture-family/', suffix: '' }]);
  assert.deepEqual(handlers.POST.dynamic, [
    { prefix: '/api/fixture-family/', suffix: '/commit' },
    { prefix: '/api/fixture-split/', suffix: '/commit', pathSegments: 2 },
    { prefix: '/api/fixture-split/', suffix: '', pathSegments: 1 },
  ]);
  for (const [tail, covered] of [
    ['${key}', true], ['${key}/commit', true], ['${key}/unknown', false], ['${key}/extra/commit', false],
    ['${key}/${other}/commit', false], ['literal-key/commit', true], ['literal-key/unknown', false],
  ]) {
    const route = frontendRouteFromLiteral('/api/fixture-split/' + tail, 0, 'POST');
    assert.equal(isCovered(route, handlers), covered, tail);
  }
  assert.deepEqual([...withoutPostDispatch.POST.exact], [], 'A disconnected dispatcher cannot supply routes.');
  assert.deepEqual(withoutPostDispatch.POST.dynamic, []);
  assert.equal(routes.length, 4, 'The route gate must count typed calls and ignore comments.');
  const missing = routes.filter((route) => !isCovered(route, handlers));
  assert.deepEqual(
    missing.map(({ line, method, path: route }) => [line, method, route]),
    [[4, 'POST', '/api/fixture-missing'], [5, 'POST', '/api/fixture-read']],
    'The route gate must report both a missing typed route and an incorrect request method.',
  );
  const methodShapes = [
    ["'/api/fixture-read', { ...{ method: 'put' } }", 'PUT', false],
    ["'/api/fixture-read', { ['method']: 'put' }", 'PUT', false],
    ["'/api/fixture-write', { method: ('post' as const) }", 'POST', true],
    ["'/api/fixture-read', { ...{ method: 'PUT' }, method: 'GET' }", 'GET', true],
    ["'/api/fixture-read', { method: 'GET', ...options }", null, false],
    ["'/api/fixture-read', { method: 'GET', [key]: 'PUT' }", null, false],
    ["'/api/fixture-read', { ...options, method: 'GET' }", 'GET', true],
    ["'/api/fixture-read', { ...{ headers: {} } }", 'GET', true],
    ["'/api/fixture-read', options", null, false],
    ["'/api/fixture-read'", 'GET', true],
    ["'/api/fixture-read', { method: 'invalid method' }", null, false],
    ["'/api/fixture-read', (void 0), 'fixture'", 'GET', true],
    ["'/api/fixture-read', { method: void 0 }", 'GET', true],
  ];
  for (const [args, method, covered] of methodShapes) {
    const [route] = extractFrontendRoutes(`request(${args});`, 'fixtureApi.ts');
    assert.deepEqual([route.method, isCovered(route, handlers)], [method, covered], args);
  }
  const explicitUndefined = extractFrontendRoutes(`
    request('/api/fixture-read', undefined, 'fixture');
    function shadow(undefined: RequestInit) {
      request('/api/fixture-read', undefined, 'fixture');
    }
    {
      const undefined = 'PUT';
      request('/api/fixture-read', { method: undefined });
    }
    request('/api/fixture-read', { method: undefined });
  `, 'fixtureApi.ts');
  assert.deepEqual(explicitUndefined.map((route) => [route.method, isCovered(route, handlers)]),
    [['GET', true], [null, false], [null, false], ['GET', true]],
    'Only the built-in undefined proves default GET when a request supplies explicit options.');
}

const serverText = fs.readFileSync(serverPath, 'utf8');
const [serverRoutes, fixtureRoutes, disconnectedFixtureRoutes] = extractServerRoutes([
  serverText, routingFixture, routingFixture.replaceAll('self._dispatch_POST()', 'return'),
]);
checkTypedRouteFixture(fixtureRoutes, disconnectedFixtureRoutes);
const frontendRoutes = apiPaths.flatMap((apiPath) => (
  extractFrontendRoutes(fs.readFileSync(apiPath, 'utf8'), apiPath).map((route) => ({
    ...route,
    file: toPosix(path.relative(projectRoot, apiPath)),
  }))
));
const missing = frontendRoutes
  .filter((route) => !isCovered(route, serverRoutes))
  .map((route) => ({
    file: route.file,
    line: route.line,
    method: route.method,
    ...(route.method === null && { reason: 'unresolved-http-method' }),
    route: route.path,
    kind: route.kind,
    prefix: route.prefix,
    suffix: route.suffix,
  }));

const uniqueFrontendRoutes = Array.from(new Set(frontendRoutes.map((route) => route.path))).sort();
const frontendMethodCounts = frontendRoutes.reduce((counts, route) => {
  counts[route.method] = (counts[route.method] ?? 0) + 1;
  return counts;
}, {});
const payload = {
  ok: missing.length === 0,
  frontendRouteCount: frontendRoutes.length,
  frontendMethodCounts,
  uniqueFrontendRouteCount: uniqueFrontendRoutes.length,
  serverRouteCounts: Object.fromEntries(Object.entries(serverRoutes).map(([method, routes]) => [
    method,
    {
      exact: routes.exact.size,
      dynamic: routes.dynamic.length,
    },
  ])),
  uniqueFrontendRoutes,
  frontendApiModules: apiPaths.map((apiPath) => toPosix(path.relative(projectRoot, apiPath))),
  serverDynamicRoutes: Object.fromEntries(Object.entries(serverRoutes).map(([method, routes]) => [method, routes.dynamic])),
  missing,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
