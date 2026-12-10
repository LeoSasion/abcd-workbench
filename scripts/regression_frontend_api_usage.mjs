import assert from 'node:assert/strict';
import fs from 'fs';
import path from 'path';
import { createRequire } from 'node:module';
import { frontendApiCalls, frontendApiRouteLiteral, lastObjectProperty, listFrontendApiFiles } from './lib/frontend_api_calls.mjs';
import { frontendSourceRoot as srcRoot, lineNumberAt, projectRoot, toPosix, walkSourceFiles } from './lib/source_scan.mjs';

const apiEntryFile = path.join(srcRoot, 'api.ts');
const apiClientFile = path.join(srcRoot, 'apiClient.ts');
const apiResponseFile = path.join(srcRoot, 'apiResponse.ts');
const apiFunctionFiles = [
  apiEntryFile,
  ...listFrontendApiFiles(srcRoot).filter((file) => file !== apiEntryFile),
];
const apiModuleFiles = new Set([...apiFunctionFiles, apiClientFile, apiResponseFile].map((file) => path.resolve(file)));
const frontendExtensions = new Set(['.ts', '.tsx']);
const forbiddenNetworkPatterns = [
  { name: 'fetch', pattern: /\bfetch\s*\(/ },
  { name: 'Request', pattern: /\b(?:new\s+)?Request\s*\(/ },
  { name: 'XMLHttpRequest', pattern: /\bXMLHttpRequest\b/ },
  { name: 'axios', pattern: /\baxios\b|from\s+['"]axios['"]|require\(['"]axios['"]\)/ },
  { name: 'EventSource', pattern: /\bEventSource\s*\(/ },
  { name: 'WebSocket', pattern: /\bWebSocket\s*\(/ },
  { name: 'sendBeacon', pattern: /\bnavigator\.sendBeacon\s*\(/ },
];

function lineRecords(file) {
  return fs.readFileSync(file, 'utf8').split(/\r?\n/).map((text, index) => ({
    file: toPosix(path.relative(projectRoot, file)),
    line: index + 1,
    text,
  }));
}

const files = walkSourceFiles(srcRoot, frontendExtensions);
for (const file of [apiClientFile, apiResponseFile]) {
  if (!files.includes(file)) throw new Error(`Frontend API module must be a physical file (${file}).`);
}
const apiEntryText = fs.readFileSync(apiEntryFile, 'utf8');
const apiClientText = fs.readFileSync(apiClientFile, 'utf8');
const apiResponseText = fs.readFileSync(apiResponseFile, 'utf8');
const apiFunctionSources = apiFunctionFiles.map((file) => ({ file, text: fs.readFileSync(file, 'utf8') }));
const findings = [];
const domainApiExports = new Map(Object.entries({
  dashboardApi: ['createDashboard', 'fetchDashboardData', 'fetchDashboardVersions', 'restoreDashboardVersion', 'saveDashboardModules', 'updateDashboard'],
  formulaApi: ['deleteCalculatedFormula', 'deleteMetricFormula', 'previewFormula', 'saveCalculatedFormula', 'saveMetricFormula', 'suggestFormula', 'updateCalculatedFields'],
  importApi: ['cancelImportJob', 'commitImportJob', 'createImportJob', 'deleteImportJob', 'fetchImportJob', 'uploadImportFile'],
  relationshipApi: ['deleteRelationship', 'fetchRelationshipValidationHistory', 'previewRelationship', 'queryRelationship', 'saveRelationship'],
  sourceApi: ['createRecommendedIndex', 'createTableView', 'queryTable', 'updateNavigationModule', 'updateTableFields', 'updateTableView'],
  systemApi: ['deleteThemePalette', 'fetchAuditEvents', 'fetchQueryDiagnostics', 'fetchSystemStatus', 'saveThemePalette', 'saveUserPreferences'],
  workspaceApi: ['createUserWorkspace', 'createWorkspace', 'fetchAppBootstrap', 'fetchUserWorkspaceMembers', 'fetchUserWorkspaces', 'fetchWorkspaces', 'saveUserWorkspaceMember', 'updateUserWorkspacePassword', 'updateUserWorkspaceStatus', 'updateWorkspaceStatus', 'verifyUserWorkspace'],
}));
const domainForExport = new Map(Array.from(domainApiExports, ([domain, names]) => names.map((name) => [name, domain])).flat());

for (const domain of domainApiExports.keys()) {
  if (!new RegExp(`export\\s+\\*\\s+from\\s+['"]\\./${domain}['"]`).test(apiEntryText)) {
    findings.push({
      rule: 'missing-domain-api-compatibility-export',
      file: 'frontend/src/api.ts',
      detail: `api.ts should keep the compatibility export for ${domain}.`,
    });
  }
}

for (const file of files) {
  if (path.resolve(file) === path.resolve(apiEntryFile)) continue;
  const text = fs.readFileSync(file, 'utf8');
  for (const match of text.matchAll(/import\s+(?:type\s+)?\{([\s\S]*?)\}\s+from\s+['"]\.\/api['"]/g)) {
    const names = match[1].split(',').map((part) => part.trim().replace(/^type\s+/, '').split(/\s+as\s+/)[0]).filter(Boolean);
    for (const name of names) {
      const domain = domainForExport.get(name);
      if (!domain) continue;
      findings.push({
        rule: 'domain-api-import-via-barrel',
        file: toPosix(path.relative(projectRoot, file)),
        line: lineNumberAt(text, match.index ?? 0),
        functionName: name,
        detail: `Import ${name} directly from ./${domain}; api.ts is compatibility-only for extracted domains.`,
      });
    }
  }
}

for (const file of files) {
  const isApiModule = apiModuleFiles.has(path.resolve(file));
  const isApiClient = path.resolve(file) === path.resolve(apiClientFile);
  for (const record of lineRecords(file)) {
    if (!isApiModule && /\/api\//.test(record.text)) {
      findings.push({
        rule: 'api-path-outside-api-module',
        file: record.file,
        line: record.line,
        text: record.text.trim(),
      });
    }
    for (const item of forbiddenNetworkPatterns) {
      if (!item.pattern.test(record.text)) continue;
      if (isApiClient && item.name === 'fetch') continue;
      if (isApiModule && item.name === 'Request' && !/\/api\//.test(record.text)) continue;
      findings.push({
        rule: 'network-call-outside-api-wrapper',
        networkApi: item.name,
        file: record.file,
        line: record.line,
        text: record.text.trim(),
      });
    }
  }
}

const fetchMatches = apiClientText.match(/\bfetch\s*\(/g) ?? [];
if (fetchMatches.length !== 1) {
  findings.push({
    rule: 'api-module-fetch-count',
    file: 'frontend/src/apiClient.ts',
    detail: `apiClient.ts should contain exactly one fetch() call in the request wrapper, found ${fetchMatches.length}.`,
  });
}
const requestWrapperMatch = apiClientText.match(/export async function request\([^)]*\): Promise<Response> \{[\s\S]*?\n\}/);
const requestWrapperBody = requestWrapperMatch?.[0] ?? '';
if (!/export async function request\([^)]*fallbackLabel\s*=\s*['"]网络请求失败['"]/.test(apiClientText)) {
  findings.push({
    rule: 'missing-request-wrapper',
    file: 'frontend/src/apiClient.ts',
    detail: 'apiClient.ts should keep a single request wrapper with the standard fallback label.',
  });
}
if (!/const headers = new Headers\(init\?\.headers\)/.test(requestWrapperBody)
  || !/\{\s*workspaceScope = ['"]full['"], scope\s*\}:\s*\{\s*workspaceScope\?:/.test(requestWrapperBody)
  || !/if \(workspaceScope !== ['"]none['"]\)[\s\S]*?headers\.set\(['"]X-BI-User-Workspace-Key['"], requestUserWorkspaceKey\)/.test(requestWrapperBody)
  || !/if \(workspaceScope === ['"]full['"]\)[\s\S]*?headers\.set\(['"]X-BI-Workspace-Key['"], workspaceKey\)/.test(requestWrapperBody)
  || !/const prepared = \{ \.\.\.init, headers \};[\s\S]*?input === '\/api\/table-query' \|\| input === '\/api\/relationship-query'[\s\S]*?init\?\.method === 'POST'[\s\S]*?batchTableQuery\(input, prepared, fetch\)[\s\S]*?fetch\(input, prepared\)/.test(requestWrapperBody)) {
  findings.push({
    rule: 'request-wrapper-fetch-shape',
    file: 'frontend/src/apiClient.ts',
    detail: 'request() must capture both scope headers before queueing table/relationship queries and preserve init/signal on the centralized fetch fallback.',
  });
}
if (!/error instanceof DOMException && error\.name === ['"]AbortError['"]/.test(requestWrapperBody)) {
  findings.push({
    rule: 'request-wrapper-abort-error-handling',
    file: 'frontend/src/apiClient.ts',
    detail: 'request() should keep explicit AbortError handling so canceled requests do not look like normal network failures.',
  });
}
if (!/throw new DOMException\([^;]+,\s*['"]AbortError['"]\)/.test(requestWrapperBody)) {
  findings.push({
    rule: 'request-wrapper-preserve-abort-error-name',
    file: 'frontend/src/apiClient.ts',
    detail: 'request() must preserve the AbortError name so callers can suppress expected cancellation feedback.',
  });
}
if (!/请确认本地 BI 服务正在运行，或检查网络连接/.test(requestWrapperBody)) {
  findings.push({
    rule: 'request-wrapper-network-fallback',
    file: 'frontend/src/apiClient.ts',
    detail: 'request() should keep the standard local-service/network fallback message.',
  });
}
if (!/export async function parseJsonResponse<T\s*=\s*unknown>/.test(apiResponseText)
  || !/export\s*\{[^}]*parseJsonResponse[^}]*\}\s*from\s*['"]\.\/apiResponse['"]/.test(apiClientText)) {
  findings.push({
    rule: 'missing-typed-json-parser',
    file: 'frontend/src/apiClient.ts',
    detail: 'apiResponse.ts should define parseJsonResponse<T = unknown> and apiClient.ts should keep its compatibility export.',
  });
}
if (/export\s*\{[^}]*\b(?:request|postJson|parseJsonResponse)\b[^}]*\}\s*from\s*['"]\.\/apiClient['"]/.test(apiEntryText)) {
  findings.push({
    rule: 'request-wrapper-exported',
    file: 'frontend/src/api.ts',
    detail: 'The public api.ts barrel must not expose internal request helpers.',
  });
}

const frontendRoot = path.dirname(srcRoot);
const ts = createRequire(path.join(frontendRoot, 'package.json'))('typescript');
const configFile = path.join(frontendRoot, 'tsconfig.json');
const typeConfig = ts.getParsedCommandLineOfConfigFile(configFile, {}, {
  ...ts.sys,
  onUnRecoverableConfigFileDiagnostic: ({ messageText }) => {
    throw new Error(ts.flattenDiagnosticMessageText(messageText, '\n'));
  },
});
if (typeConfig.errors.length) {
  throw new Error(typeConfig.errors.map(({ messageText }) => ts.flattenDiagnosticMessageText(messageText, '\n')).join('\n'));
}
const fixturePath = path.join(projectRoot, 'tmp', 'frontend-api-signal-fixture.ts');
const fixtureText = `
type Options = { signal?: AbortSignal };
type Scope = import('../frontend/src/workspaceClient').WorkspaceRequestScope;
type ScopedOptions = Options & { requestScope?: Scope };
type ReadOptions = Options & { scope?: Scope };
declare const selectedScope: Scope;
declare const maybeScope: Scope | undefined;
declare const optionalOptions: ScopedOptions;
declare const untypedScope: any;
declare function scopeFixture(options?: ScopedOptions): void;
scopeFixture({ requestScope: selectedScope });
const literalScope = { userWorkspaceKey: "user-main", workspaceKey: "main", marker: "example" } as const;
scopeFixture({ requestScope: literalScope });
scopeFixture({ requestScope: untypedScope });
scopeFixture({});
scopeFixture({ requestScope: maybeScope });
scopeFixture(optionalOptions);
scopeFixture();
declare function request(path: string, options?: Options, label?: string, context?: ReadOptions): Promise<unknown>;
declare function postJson<T>(path: string, payload: unknown, options?: ScopedOptions): Promise<T>;

export async function dropped({ signal }: Options) {
  return request('/api/fixture');
}
export async function commented({ signal }: Options) {
  // request('/api/fixture', { signal });
  return null;
}
export async function payloadOnly({ signal }: Options) {
  return postJson('/api/fixture', { signal }, {});
}
export async function forwarded({ signal: cancellation }: Options) {
  return request('/api/fixture', { signal: cancellation });
}
export async function aliased(options: Options) {
  const signal = options.signal;
  const init = { signal };
  return postJson<{ items: Array<{ key: string }> }>('/api/fixture', {}, init);
}
export async function fetchSystemStatus(options: ScopedOptions) {
  return request('/api/fixture', { signal: options.signal });
}
export async function fetchDashboardVersions(options: ScopedOptions) {
  return request('/api/fixture', { signal: options.signal });
}
export async function saveDashboardModules(options: ScopedOptions) {
  return postJson('/api/fixture', {}, { signal: options.signal });
}
export async function fetchAppBootstrap(options: ReadOptions) {
  return request('/api/fixture', { signal: options.signal });
}
export async function scopedRead({ signal, requestScope: scope }: ScopedOptions) {
  return request('/api/fixture', { signal }, undefined, { scope });
}
export async function scopedPost(options: ScopedOptions) {
  return postJson('/api/fixture', {}, options);
}
export async function requiredScopedPost(options: ScopedOptions & { requestScope: Scope }) {
  return postJson('/api/fixture', {}, options);
}
export async function scopedPostSpread(options: ScopedOptions) {
  return postJson('/api/fixture', {}, { ...options, operationKey: 'fixture' });
}
export async function scopedPostLiteralSpread(options: ScopedOptions) {
  return postJson('/api/fixture', {}, { ...{ requestScope: options.requestScope, signal: options.signal } });
}
export async function scopedPostLiteralOverride(options: ScopedOptions) {
  return postJson('/api/fixture', {}, { ...options, ...{ requestScope: undefined } });
}
export async function scopedPostOverridden(options: ScopedOptions) {
  return postJson('/api/fixture', {}, { ...options, requestScope: undefined, signal: undefined });
}
export async function scopedPostDifferentConstant(options: ScopedOptions) {
  return postJson('/api/fixture', {}, { ...options, ['operationKey']: 'fixture' });
}
export async function scopedPostComputedOverride(options: ScopedOptions) {
  const key = 'requestScope';
  return postJson('/api/fixture', {}, { ...options, [key]: undefined });
}
export async function scopedPostUnknownKey(options: ScopedOptions, key: string) {
  return postJson('/api/fixture', {}, { ...options, [key]: undefined });
}
export async function scopedPostRecoveredAfterComputed(options: ScopedOptions, key: string) {
  return postJson('/api/fixture', {}, { [key]: undefined, ...options });
}
export async function fetchDashboardData(options: ReadOptions) {
  return request('/api/fixture', { signal: options.signal }, undefined, { scope: options.scope });
}
`;
const compilerHost = ts.createCompilerHost(typeConfig.options);
const readSource = compilerHost.getSourceFile.bind(compilerHost);
compilerHost.getSourceFile = (file, languageVersion, ...args) => (
  path.resolve(file) === fixturePath
    ? ts.createSourceFile(file, fixtureText, languageVersion, true)
    : readSource(file, languageVersion, ...args)
);
const program = ts.createProgram([...typeConfig.fileNames, fixturePath], typeConfig.options, compilerHost);
const checker = program.getTypeChecker();
const signalSymbol = checker.resolveName('AbortSignal', undefined, ts.SymbolFlags.Type, false);
if (!signalSymbol) throw new Error('The frontend TypeScript configuration must include AbortSignal.');
const abortSignalType = checker.getDeclaredTypeOfSymbol(signalSymbol);
const scopeSource = program.getSourceFile(path.join(srcRoot, 'workspaceClient.ts'));
const scopeSymbol = checker.getExportsOfModule(checker.getSymbolAtLocation(scopeSource))
  .find((symbol) => symbol.name === 'WorkspaceRequestScope');
if (!scopeSymbol) throw new Error('The workspace client must export its request scope type.');
const workspaceRequestScopeType = checker.getDeclaredTypeOfSymbol(scopeSymbol);

function matchesOptionType(type, expected) {
  const valueType = checker.getNonNullableType(type);
  return !(valueType.flags & (ts.TypeFlags.Any | ts.TypeFlags.Never | ts.TypeFlags.Unknown))
    && checker.isTypeAssignableTo(valueType, expected)
    && checker.isTypeAssignableTo(expected, valueType);
}

function acceptsAbortSignal(parameter) {
  const { name } = parameter;
  const type = checker.getTypeAtLocation(parameter);
  if (ts.isIdentifier(name) && name.text === 'signal') {
    return Boolean(parameter.questionToken || parameter.initializer) && matchesOptionType(type, abortSignalType);
  }
  const acceptsOptions = ts.isObjectBindingPattern(name)
    || (ts.isIdentifier(name) && ['options', 'requestOptions'].includes(name.text));
  if (!acceptsOptions) return false;
  const signal = checker.getPropertyOfType(checker.getNonNullableType(type), 'signal');
  return Boolean(signal && (signal.flags & ts.SymbolFlags.Optional)
    && matchesOptionType(checker.getTypeOfSymbolAtLocation(signal, parameter), abortSignalType));
}

function acceptsRequestScope(parameter, optionName) {
  const type = checker.getNonNullableType(checker.getTypeAtLocation(parameter));
  const scope = checker.getPropertyOfType(type, optionName);
  return Boolean(scope
    && matchesOptionType(checker.getTypeOfSymbolAtLocation(scope, parameter), workspaceRequestScopeType));
}

function isOptionsParameter(symbol, parameters) {
  const declaration = symbol?.valueDeclaration;
  return parameters.includes(declaration) && ts.isIdentifier(declaration.name) && declaration.name.text !== 'signal';
}

function isOptionBinding(symbol, parameters, optionName) {
  const declaration = symbol?.valueDeclaration;
  if (!declaration) return false;
  if (parameters.includes(declaration)) return declaration.name.text === optionName;
  return ts.isBindingElement(declaration) && ts.isObjectBindingPattern(declaration.parent)
    && parameters.includes(declaration.parent.parent) && (declaration.propertyName ?? declaration.name).text === optionName;
}

function constInitializer(symbol) {
  const declaration = symbol?.valueDeclaration;
  return declaration && ts.isVariableDeclaration(declaration) && (declaration.parent.flags & ts.NodeFlags.Const)
    ? declaration.initializer
    : undefined;
}

function resolveConst(expression) {
  const visited = new Set();
  while (expression && ts.isIdentifier(expression) && !visited.has(expression)) {
    const initializer = constInitializer(checker.getSymbolAtLocation(expression));
    if (!initializer) break;
    visited.add(expression);
    expression = initializer;
  }
  return expression;
}

function readsCallerOption(expression, parameters, optionName) {
  const value = resolveConst(expression);
  if (!value) return false;
  if (ts.isIdentifier(value)) return isOptionBinding(checker.getSymbolAtLocation(value), parameters, optionName);
  return ts.isPropertyAccessExpression(value) && value.name.text === optionName
    && isOptionsParameter(checker.getSymbolAtLocation(resolveConst(value.expression)), parameters);
}

function forwardsCallerOption(argument, parameters, sourceName, targetName) {
  const options = resolveConst(argument);
  if (!options) return false;
  if (ts.isIdentifier(options)) {
    return sourceName === targetName && isOptionsParameter(checker.getSymbolAtLocation(options), parameters);
  }
  if (!ts.isObjectLiteralExpression(options)) return false;
  const option = lastObjectProperty(ts, options, targetName, resolveConst);
  if (!option) return false;
  if (ts.isSpreadAssignment(option)) {
    return sourceName === targetName && isOptionsParameter(checker.getSymbolAtLocation(resolveConst(option.expression)), parameters);
  }
  if (ts.isShorthandPropertyAssignment(option)) {
    const symbol = checker.getShorthandAssignmentValueSymbol(option);
    return isOptionBinding(symbol, parameters, sourceName) || readsCallerOption(constInitializer(symbol), parameters, sourceName);
  }
  return ts.isPropertyAssignment(option) && readsCallerOption(option.initializer, parameters, sourceName);
}

const dashboardReadApis = new Set(['fetchAppBootstrap', 'fetchDashboardData']);

function readExportedApiFunctions(source) {
  return source.statements.filter((node) =>
    ts.isFunctionDeclaration(node)
      && node.name
      && node.modifiers?.some((modifier) => modifier.kind === ts.SyntaxKind.ExportKeyword)
      && node.modifiers?.some((modifier) => modifier.kind === ts.SyntaxKind.AsyncKeyword),
  ).map((node) => {
    const name = node.name.text;
    const scopeName = dashboardReadApis.has(name) ? 'scope' : 'requestScope';
    const parameters = node.parameters.filter(acceptsAbortSignal);
    const scopedParameters = parameters.filter((parameter) => acceptsRequestScope(parameter, scopeName));
    const calls = frontendApiCalls(ts, node.body);
    return {
      name,
      line: lineNumberAt(source.text, node.getStart(source)),
      file: toPosix(path.relative(projectRoot, source.fileName)),
      body: node.getText(source),
      hasSignalOption: parameters.length > 0,
      hasScopeOption: scopedParameters.length > 0,
      passesSignal: calls.some((call) => forwardsCallerOption(
        call.arguments[call.expression.text === 'postJson' ? 2 : 1], parameters, 'signal', 'signal',
      )),
      passesScope: calls.some((call) => call.expression.text === 'postJson'
        ? forwardsCallerOption(call.arguments[2], scopedParameters, scopeName, 'requestScope')
        : forwardsCallerOption(call.arguments[3], scopedParameters, scopeName, 'scope')),
      requestCallCount: calls.length,
    };
  });
}

const fixtureFunctions = readExportedApiFunctions(program.getSourceFile(fixturePath));
const signalFixtureResults = [
  ['dropped', true, 1, false],
  ['commented', true, 0, false],
  ['payloadOnly', true, 1, false],
  ['forwarded', true, 1, true],
  ['aliased', true, 1, true],
];
assert.deepEqual(
  fixtureFunctions.slice(0, signalFixtureResults.length).map(({ name, hasSignalOption, requestCallCount, passesSignal }) =>
    [name, hasSignalOption, requestCallCount, passesSignal]),
  signalFixtureResults,
  'The API gate must verify real request calls and forward the caller signal through request options.',
);
assert.deepEqual(
  fixtureFunctions.slice(signalFixtureResults.length).map(({ name, hasScopeOption, passesScope, passesSignal }) =>
    [name, hasScopeOption, passesScope, passesSignal]),
  [
    ['fetchSystemStatus', true, false, true],
    ['fetchDashboardVersions', true, false, true],
    ['saveDashboardModules', true, false, true],
    ['fetchAppBootstrap', true, false, true],
    ['scopedRead', true, true, true],
    ['scopedPost', true, true, true],
    ['requiredScopedPost', true, true, true],
    ['scopedPostSpread', true, true, true],
    ['scopedPostLiteralSpread', true, true, true],
    ['scopedPostLiteralOverride', true, false, true],
    ['scopedPostOverridden', true, false, false],
    ['scopedPostDifferentConstant', true, true, true],
    ['scopedPostComputedOverride', true, false, true],
    ['scopedPostUnknownKey', true, false, false],
    ['scopedPostRecoveredAfterComputed', true, true, true],
    ['fetchDashboardData', true, true, true],
  ],
  'The API gate must verify that scoped wrappers pass the caller scope through request options.',
);

function carriesRequiredRequestScope(argument) {
  if (!argument) return false;
  const options = checker.getTypeAtLocation(argument);
  if (options !== checker.getNonNullableType(options)) return false;
  const scope = checker.getPropertyOfType(options, 'requestScope');
  if (!scope || (scope.flags & ts.SymbolFlags.Optional)) return false;
  const value = checker.getTypeOfSymbolAtLocation(scope, argument);
  return !(value.flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown | ts.TypeFlags.Never))
    && checker.isTypeAssignableTo(value, workspaceRequestScopeType);
}

const scopeFixtureCalls = program.getSourceFile(fixturePath).statements
  .filter((node) => ts.isExpressionStatement(node) && ts.isCallExpression(node.expression)
    && ts.isIdentifier(node.expression.expression) && node.expression.expression.text === 'scopeFixture');
assert.deepEqual(scopeFixtureCalls.map(({ expression }) => carriesRequiredRequestScope(expression.arguments[0])),
  [true, true, false, false, false, false, false], 'Asset writes require a definite scope at the call site.');

const scopedAssetWrites = new Set([
  'syncConnector', 'deleteImportJob', 'deleteRelationship',
  'updateNavigationModule', 'updateTableFields', 'updateTableView',
  'saveTalentMap', 'syncTableTalentMap', 'resolveTalentSyncConflicts', 'cleanupTalentSource',
]);

const exportedApiFunctions = apiFunctionFiles.flatMap((file) => readExportedApiFunctions(program.getSourceFile(file)));
const composedApiFunctions = new Set(['cancelOperationAndWait']);
const scopedApiFunctions = new Set([
  'applyConfig', 'exportConfig', 'saveConnector', 'deleteConnector',
  'createDashboard', 'saveDashboardModules', 'updateDashboard', 'fetchDashboardVersions', 'restoreDashboardVersion',
  'updateCalculatedFields', 'previewFormula', 'suggestFormula', 'saveCalculatedFormula', 'deleteCalculatedFormula',
  'saveMetricFormula', 'deleteMetricFormula',
  'uploadImportFile', 'createImportJob', 'fetchImportJob', 'commitImportJob', 'cancelImportJob',
  'fetchDomainEnhancementImpact', 'fetchSystemStatus', 'queryTable', 'analyzeFieldProfiles', 'analyzeTableDuplicates', 'queryRelationship', 'previewRelationship', 'recommendRelationships',
  'fetchWorkspaceSnapshots', 'createWorkspaceSnapshot', 'verifyWorkspaceSnapshot', 'restoreWorkspaceSnapshot',
  'createWorkspace',
  'updateWorkspaceStatus',
  'createWebAgentRun', 'fetchWebAgentRun', 'cancelWebAgentRun',
  'fetchWebAgentSession', 'saveWebAgentSession', 'clearWebAgentSession',
  'createRecommendedIndex', 'createTableView', 'saveRelationship',
  'fetchBusinessKnowledge', 'writeBusinessKnowledge',
  ...scopedAssetWrites,
  ...dashboardReadApis,
]);
for (const fn of exportedApiFunctions) {
  const requiresScope = scopedApiFunctions.has(fn.name);
  if (!fn.hasSignalOption) {
    findings.push({
      rule: 'exported-api-missing-abort-signal-option',
      file: fn.file,
      line: fn.line,
      functionName: fn.name,
      detail: 'Exported API functions should accept an optional AbortSignal, directly or in request options.',
    });
  }
  if (requiresScope && !fn.hasScopeOption) {
    findings.push({
      rule: 'exported-api-missing-workspace-scope-option',
      file: fn.file,
      line: fn.line,
      functionName: fn.name,
      detail: 'This API must accept the caller scope with both workspace keys.',
    });
  } else if (requiresScope && !fn.passesScope) {
    findings.push({
      rule: 'exported-api-request-missing-workspace-scope',
      file: fn.file,
      line: fn.line,
      functionName: fn.name,
      detail: 'This API must forward the caller scope through the request options.',
    });
  }
  if (!composedApiFunctions.has(fn.name) && fn.requestCallCount !== 1) {
    findings.push({
      rule: 'exported-api-request-count',
      file: fn.file,
      line: fn.line,
      functionName: fn.name,
      detail: `Exported API functions should call request() or postJson() exactly once, found ${fn.requestCallCount}.`,
    });
  }
  const composedPassesSignal = composedApiFunctions.has(fn.name)
    && /requestOperationCancel\([^)]*options\.signal\)/.test(fn.body)
    && /fetchOperationReceipt\([^)]*options\.signal\)/.test(fn.body);
  if (!fn.passesSignal && !composedPassesSignal) {
    findings.push({
      rule: 'exported-api-request-missing-signal',
      file: fn.file,
      line: fn.line,
      functionName: fn.name,
      detail: 'Exported API functions should pass the AbortSignal through to request().',
    });
  }
}

for (const file of files) {
  const source = program.getSourceFile(file);
  if (!source) continue;
  function visit(node) {
    if (ts.isCallExpression(node)) {
      const declaration = checker.getResolvedSignature(node)?.getDeclaration();
      if (declaration && ts.isFunctionDeclaration(declaration) && declaration.name
        && scopedAssetWrites.has(declaration.name.text)
        && apiModuleFiles.has(path.resolve(declaration.getSourceFile().fileName))) {
        const optionsIndex = declaration.parameters.findIndex((parameter) => acceptsRequestScope(parameter, 'requestScope'));
        if (!carriesRequiredRequestScope(node.arguments[optionsIndex])) {
          findings.push({
            rule: 'asset-write-missing-explicit-workspace-scope',
            file: toPosix(path.relative(projectRoot, file)),
            line: lineNumberAt(source.text, node.getStart(source)),
            functionName: declaration.name.text,
            detail: 'Pass both workspace keys captured from the displayed asset through request options.',
          });
        }
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
}

const allApiFunctionText = apiFunctionSources.map(({ text }) => text).join('\n');
const routeRequestCount = apiFunctionFiles.reduce((total, file) => {
  const source = program.getSourceFile(file);
  return total + frontendApiCalls(ts, source)
    .filter((call) => frontendApiRouteLiteral(ts, call.arguments[0], source).startsWith('/api/')).length;
}, 0);
const directApiFetchCount = (allApiFunctionText.match(/\bfetch\(\s*([`'"])\/api\//g) ?? []).length;
if (directApiFetchCount > 0) {
  findings.push({
    rule: 'direct-api-fetch',
    file: 'frontend/src API modules',
    detail: 'Domain API modules should call /api routes through request() or postJson(), not direct fetch().',
  });
}

const payload = {
  ok: findings.length === 0,
  scannedFiles: files.length,
  apiModules: [...apiFunctionFiles, apiClientFile].map((file) => toPosix(path.relative(projectRoot, file))),
  exportedApiFunctionCount: exportedApiFunctions.length,
  routeRequestCount,
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
