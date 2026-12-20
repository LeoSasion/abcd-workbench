import assert from 'node:assert/strict';
import fs from 'fs';
import path from 'path';
import { spawnSync } from 'child_process';
import { createRequire } from 'module';
import { fileURLToPath } from 'url';
import { parseArgs } from 'node:util';
import { assertFiniteBudgets } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const { values: { python } } = parseArgs({ options: { python: { type: 'string' } }, strict: false });
if (python !== undefined && (typeof python !== 'string' || python === '')) {
  throw new Error('--python requires a Python executable');
}
const showImports = process.argv.includes('--show-imports');
const maxUnignoredFileBytes = Number(process.env.BI_MAX_UNIGNORED_FILE_MB || 1.5) * 1024 * 1024;
assertFiniteBudgets({ maxUnignoredFileBytes });
const sourceExtensions = new Set(['.py', '.ts', '.tsx', '.js', '.mjs']);
const javascriptExtensions = new Set(['.ts', '.tsx', '.js', '.mjs']);
const javascriptResolutionExtensions = [
  '.ts',
  '.tsx',
  '.d.ts',
  '.js',
  '.mjs',
  '.jsx',
  '.cjs',
  '.json',
  '.css',
  '.scss',
  '.sass',
  '.less',
];

const requiredIgnoredPaths = [
  'financial_reports.sqlite',
  'financial_reports.sqlite.bak_safety_copy',
  'dashboard_server.combined.log',
  'frontend/preview_server.log',
  'frontend/dist/index.html',
  'frontend/node_modules/.package-lock.json',
  'frontend/tsconfig.tsbuildinfo',
  'dashboard/index.html',
  'dashboard/favicon.svg',
  'dashboard/assets/index-generated.js',
  'tmp/ui-audit/summary.json',
  'exports/relationship_test.sqlite',
  'reports/example/report.html',
  'backups/financial_reports_before_change.sqlite',
  '.report_deps/numpy/__init__.py',
  '.impeccable/live/screenshot.png',
  '__pycache__/bi_cli.cpython-314.pyc',
  'scripts/__pycache__/regression.cpython-314.pyc',
  '源数据-05月/订单.xlsx',
];

const ignoredDirectoryPrefixes = [
  '.git/',
  '.report_deps/',
  '.impeccable/',
  '.vendor/',
  '__pycache__/',
  'backups/',
  'dashboard/',
  'exports/',
  'frontend/dist/',
  'frontend/node_modules/',
  'reports/',
  'tmp/',
  'workspaces/',
  '源数据-03月/',
  '源数据-04月/',
  '源数据-05月/',
];

const allowedLargeUnignoredFiles = new Set([
  'bi_cli.py',
]);

const canonicalArchitecturePaths = [
  'llm_client.py',
  'operation_handlers.py',
  'operation_runtime.py',
  'operation_worker.py',
  '.agents/skills/web-agent/references/web-agent-context.md',
  'docs/architecture/web-agent.md',
  'web_agent/action_catalog.py',
  'web_agent/application_service.py',
  'web_agent/operation_handlers.py',
  'web_agent/runs.py',
  'web_agent/sessions.py',
  'web_agent/workflow.py',
  'frontend/src/businessKnowledgeApi.ts',
  'frontend/src/AiAssistantPanel.tsx',
  'frontend/src/AiAssistantActionHistoryPanel.tsx',
  'frontend/src/AnalysisDefinitionPanel.tsx',
  'frontend/src/AiAssistantAnalysisStatus.tsx',
  'frontend/src/AiAssistantContextEvidence.tsx',
  'frontend/src/AiAssistantDataMatchControl.tsx',
  'frontend/src/AiAssistantMatchSection.tsx',
  'frontend/src/AiAssistantOperationDraftCard.tsx',
  'frontend/src/AiAssistantPlanSections.tsx',
  'frontend/src/AiAssistantPromptComposer.tsx',
  'frontend/src/agentActionModel.ts',
  'frontend/src/aiAssistantState.ts',
  'frontend/src/webAgentApi.ts',
  'frontend/src/useWebAgentRuns.ts',
  'frontend/src/WebAgentFailure.tsx',
  'scripts/regression_web_agent_http.py',
  'scripts/regression_web_agent_runs.py',
  'scripts/regression_web_agent_sessions.py',
  'scripts/regression_web_agent_startup.py',
  'scripts/regression_web_agent_workflow.py',
  'scripts/regression_web_agent_workspace_http.py',
  'scripts/regression_web_agent_formula_metric_actions.py',
  'scripts/regression_web_agent_calculated_field_actions.py',
  'scripts/regression_web_agent_chart_metric_actions.py',
  'scripts/regression_web_agent_chart_capability_actions.py',
  'scripts/regression_web_agent_value_filter_scope.py',
  'scripts/regression_web_agent_record_count_action.py',
  'scripts/regression_web_agent_refund_relationship_actions.py',
  'scripts/regression_ai_assistant_frontend_contract.mjs',
  'scripts/regression_ai_assistant_calculated_field_contract.mjs',
  'scripts/ai-assistant-action-ux-check.mjs',
  'scripts/regression_agent_widget_idempotency.py',
  'scripts/regression_agent_golden_cases.py',
  'tests/agent_golden_cases.json',
  'scripts/regression_operation_runtime.py',
];

const retiredArchitecturePaths = [
  'llm_runtime.py',
  'agent_action_catalog.py',
  'agent_application_service.py',
  'agent_runs.py',
  'agent_sessions.py',
  'agent_worker.py',
  'agent_workflow.py',
  'frontend/src/agentRuntimeApi.ts',
  'frontend/src/useAgentRuntime.ts',
  'frontend/src/AgentRuntimeFailure.tsx',
  'frontend/src/AgentAssistantPanel.tsx',
  'frontend/src/AgentActionHistoryPanel.tsx',
  'frontend/src/AgentAnalysisDefinitionPanel.tsx',
  'frontend/src/AiAssistantAnalysisDefinitionPanel.tsx',
  'frontend/src/AgentAnalysisStatus.tsx',
  'frontend/src/AgentContextEvidence.tsx',
  'frontend/src/AgentDataMatchControl.tsx',
  'frontend/src/AgentMatchSection.tsx',
  'frontend/src/AgentOperationDraftCard.tsx',
  'frontend/src/AgentPlanSections.tsx',
  'frontend/src/AgentPromptComposer.tsx',
  'frontend/src/agentAssistant.ts',
  'scripts/regression_agent_runtime_http.py',
  'scripts/regression_agent_runtime_startup.py',
  'scripts/regression_agent_runtime_workspace_http.py',
  'scripts/regression_agent_runs.py',
  'scripts/regression_agent_sessions.py',
  'scripts/regression_agent_workflow.py',
  'scripts/regression_agent_formula_metric_actions.py',
  'scripts/regression_agent_calculated_field_actions.py',
  'scripts/regression_agent_chart_metric_actions.py',
  'scripts/regression_agent_chart_capability_actions.py',
  'scripts/regression_agent_value_filter_scope.py',
  'scripts/regression_agent_record_count_action.py',
  'scripts/regression_agent_refund_relationship_actions.py',
  'scripts/regression_frontend_agent_requests.mjs',
  'scripts/regression_frontend_agent_calculated_field_requests.mjs',
  'scripts/agent-action-ux-check.mjs',
  '.agents/skills/web-agent/references/runtime-context.md',
  'docs/architecture/operation-runtime-integrations.md',
];

const namingSourceContracts = [
  {
    path: 'web_agent/runs.py',
    required: [
      'class WebAgentRunError',
      'class WebAgentRunCanceled',
      'class WebAgentRunStore',
      'class WebAgentRunOperationContext',
      'def ensure_web_agent_run_tables',
    ],
    forbidden: [
      'class AgentRunError',
      'class AgentRunCanceled',
      'class AgentRunStore',
      'class AgentRunOperationContext',
      'def ensure_agent_run_tables',
    ],
  },
  {
    path: 'web_agent/action_catalog.py',
    required: [
      'class WebAgentActionCatalogError',
      'class WebAgentActionPolicy',
      'WEB_AGENT_ACTION_CATALOG',
      'def validate_web_agent_action',
    ],
    forbidden: [
      'class AgentActionCatalogError',
      'class AgentActionPolicy',
      '\nAGENT_ACTION_CATALOG',
      'def validate_agent_action',
    ],
  },
  {
    path: 'llm_client.py',
    required: ['This is an ABCD LLM connection check. Reply only with OK.'],
    forbidden: ['You are a concise BI assistant.', 'llm_runtime'],
  },
  {
    path: 'operation_handlers.py',
    required: ['def operation_echo', 'def operation_wait', 'def operation_fail', '"operation-echo"', '"operation-wait"', '"operation-fail"'],
    forbidden: ['def runtime_echo', 'def runtime_wait', 'def runtime_fail', '"runtime-echo"', '"runtime-wait"', '"runtime-fail"'],
  },
  {
    path: 'product_hardening.py',
    required: ['SYSTEM_EVENT_TABLE', 'def record_system_event', 'def system_event_summary'],
    forbidden: ['RUNTIME_EVENT_TABLE', 'def record_runtime_event', 'def runtime_summary', 'def query_diagnostic_summary'],
  },
  {
    path: 'query_observability.py',
    required: ['def query_diagnostic_summary'],
    forbidden: [],
  },
  {
    path: 'dashboard_server.py',
    required: ['def write_system_event_safely', 'route == "/api/query-diagnostics"', 'def send_query_diagnostics'],
    forbidden: ['def write_runtime_event', '"/api/runtime-events"', 'def send_runtime_events'],
  },
  {
    path: 'system_status_service.py',
    required: ['"queryDiagnostics": query_diagnostic_summary'],
    forbidden: ['"runtime": query_diagnostic_summary'],
  },
  {
    path: 'frontend/src/systemApi.ts',
    required: ['fetchQueryDiagnostics', "'/api/query-diagnostics'"],
    forbidden: ['fetchRuntimeEvents', "'/api/runtime-events'"],
  },
  {
    path: 'bi_cli.py',
    required: ['def command_system_events', '"system-events": command_system_events', 'return build_cli_parser('],
    forbidden: ['def command_runtime_events', 'add_parser("runtime-events"', '方便 agent 读取'],
  },
  {
    path: 'cli_arguments.py',
    required: ['add_parser("system-events"', '方便 CLIAgent 或外部 harness 读取'],
    forbidden: ['def command_runtime_events', 'add_parser("runtime-events"', '方便 agent 读取'],
  },
  {
    path: '.agents/skills/web-agent/references/web-agent-context.md',
    required: ['# WebAgent 上下文与执行边界'],
    forbidden: ['# Agent Runtime', '# AI 助手运行时'],
  },
  {
    path: 'frontend/src/types.ts',
    required: ['export interface WebAgentSessionRecord'],
    forbidden: ['export interface AgentSessionRecord'],
  },
  {
    path: 'frontend/src/webAgentApi.ts',
    required: ['/api/web-agent/runs', '/api/web-agent/session'],
    forbidden: ['/api/business-knowledge', 'fetchBusinessKnowledge', 'writeBusinessKnowledge'],
  },
  {
    path: 'frontend/src/businessKnowledgeApi.ts',
    required: ['/api/business-knowledge', 'fetchBusinessKnowledge', 'writeBusinessKnowledge'],
    forbidden: ['/api/web-agent'],
  },
  {
    path: 'frontend/src/AiAssistantPanel.tsx',
    required: ['export type AiAssistantPreset', 'export function AiAssistantPanel'],
    forbidden: ['AgentAssistantPanel', 'AgentAskPreset', "from './agentAssistant'"],
  },
  {
    path: 'frontend/src/AiAssistantActionHistoryPanel.tsx',
    required: ['export function AiAssistantActionHistoryPanel'],
    forbidden: ['export function AgentActionHistoryPanel'],
  },
  {
    path: 'frontend/src/AnalysisDefinitionPanel.tsx',
    required: ['export default function AnalysisDefinitionPanel'],
    forbidden: ['export default function AgentAnalysisDefinitionPanel', 'export default function AiAssistantAnalysisDefinitionPanel'],
  },
  {
    path: 'frontend/src/AiAssistantAnalysisStatus.tsx',
    required: ["from './agentActionModel'", 'phase: AiAssistantPhase', 'export function AiAssistantAnalysisStatus'],
    forbidden: ['export type AiAssistantPhase', 'export type AgentPhase', 'export function AgentAnalysisStatus'],
  },
  {
    path: 'frontend/src/AiAssistantContextEvidence.tsx',
    required: ['export default function AiAssistantContextEvidence'],
    forbidden: ['export default function AgentContextEvidence'],
  },
  {
    path: 'frontend/src/AiAssistantDataMatchControl.tsx',
    required: ['export function AiAssistantDataMatchControl'],
    forbidden: ['export function AgentDataMatchControl'],
  },
  {
    path: 'frontend/src/AiAssistantMatchSection.tsx',
    required: ['export function AiAssistantMatchSection', "from './AiAssistantDataMatchControl'"],
    forbidden: ['export function AgentMatchSection', "from './AgentDataMatchControl'"],
  },
  {
    path: 'frontend/src/AiAssistantOperationDraftCard.tsx',
    required: ['export function AiAssistantOperationDraftCard'],
    forbidden: ['export function AgentOperationDraftCard'],
  },
  {
    path: 'frontend/src/AiAssistantPlanSections.tsx',
    required: ['export function AiAssistantPlanSections', "from './AiAssistantOperationDraftCard'"],
    forbidden: ['export function AgentPlanSections', "from './AgentOperationDraftCard'"],
  },
  {
    path: 'frontend/src/AiAssistantPromptComposer.tsx',
    required: ['export function AiAssistantPromptComposer'],
    forbidden: ['export function AgentPromptComposer'],
  },
  {
    path: 'frontend/src/agentActionModel.ts',
    required: ['export type AgentCommandAction', 'export function buildAgentCommandCards', 'export type AiAssistantPhase', 'export function describeAssistantPlan'],
    forbidden: ['readWorkspaceStorage', 'writeWorkspaceStorage', 'biAgentAskKeepSession', 'biAgentActionLog'],
  },
  {
    path: 'frontend/src/aiAssistantState.ts',
    required: ['biAgentAskKeepSession', 'biAgentActionLog', "from './agentActionModel'"],
    forbidden: ['buildAgentCommandCards', 'normalizeAgentWidgetType'],
  },
  {
    path: 'scripts/regression_agent_widget_idempotency.py',
    required: ['Shared Agent Action contract'],
    forbidden: ['WebAgent-only contract', 'AI Assistant-only contract'],
  },
  {
    path: 'scripts/regression_agent_golden_cases.py',
    required: ['Shared Agent analysis contract across WebAgent planning and AI Assistant consumption'],
    forbidden: ['WebAgent-only contract', 'AI Assistant-only contract'],
  },
  {
    path: 'tests/agent_golden_cases.json',
    required: ['"contractScope": "shared-agent-analysis: WebAgent planning to AI Assistant consumption"'],
    forbidden: ['"contractScope": "web-agent-only"', '"contractScope": "ai-assistant-only"'],
  },
  {
    path: 'scripts/run_regression_checks.ps1',
    required: [
      'regression_web_agent_formula_metric_actions.py',
      'regression_web_agent_calculated_field_actions.py',
      'regression_web_agent_chart_metric_actions.py',
      'regression_web_agent_chart_capability_actions.py',
      'regression_web_agent_value_filter_scope.py',
      'regression_web_agent_record_count_action.py',
      'regression_web_agent_refund_relationship_actions.py',
      'regression_ai_assistant_frontend_contract.mjs',
      'regression_ai_assistant_calculated_field_contract.mjs',
    ],
    forbidden: [
      'regression_agent_formula_metric_actions.py',
      'regression_agent_calculated_field_actions.py',
      'regression_agent_chart_metric_actions.py',
      'regression_agent_chart_capability_actions.py',
      'regression_agent_value_filter_scope.py',
      'regression_agent_record_count_action.py',
      'regression_agent_refund_relationship_actions.py',
      'regression_frontend_agent_requests.mjs',
      'regression_frontend_agent_calculated_field_requests.mjs',
    ],
  },
  {
    path: 'docs/quality/checks.md',
    required: ['node scripts\\ai-assistant-action-ux-check.mjs'],
    forbidden: ['node scripts\\agent-action-ux-check.mjs'],
  },
];

function toPosix(relativePath) {
  return relativePath.replace(/\\/g, '/');
}

function runGitCheckIgnore(relativePath) {
  const result = spawnSync('git', ['check-ignore', '--no-index', '--quiet', relativePath], {
    cwd: projectRoot,
    encoding: 'utf8',
  });
  return result.status === 0;
}

function runGit(args) {
  const result = spawnSync('git', args, {
    cwd: projectRoot,
    encoding: 'utf8',
    maxBuffer: 16 * 1024 * 1024,
  });
  if (result.status !== 0) {
    throw new Error(`git ${args.join(' ')} failed: ${(result.stderr || result.stdout || '').trim()}`);
  }
  return result.stdout;
}

function isInsideProject(fullPath) {
  const relativePath = path.relative(projectRoot, fullPath);
  return relativePath === '' || (!relativePath.startsWith('..') && !path.isAbsolute(relativePath));
}

function candidateState(relativePath, trackedPaths) {
  const normalized = toPosix(path.normalize(relativePath));
  const fullPath = path.join(projectRoot, normalized);
  const exists = fs.existsSync(fullPath) && fs.statSync(fullPath).isFile();
  const tracked = trackedPaths.has(normalized);
  return { path: normalized, exists, tracked };
}

function buildNamingGovernanceReport() {
  const missingCanonicalPaths = canonicalArchitecturePaths
    .filter((relativePath) => !fs.existsSync(path.join(projectRoot, relativePath)));
  const retiredPathsPresent = retiredArchitecturePaths
    .filter((relativePath) => fs.existsSync(path.join(projectRoot, relativePath)));
  const sourceContractFailures = [];
  for (const contract of namingSourceContracts) {
    const fullPath = path.join(projectRoot, contract.path);
    if (!fs.existsSync(fullPath)) continue;
    const source = fs.readFileSync(fullPath, 'utf8');
    for (const token of contract.required) {
      if (!source.includes(token)) {
        sourceContractFailures.push({
          path: contract.path,
          kind: 'missing-required-token',
          token,
        });
      }
    }
    for (const token of contract.forbidden) {
      if (source.includes(token)) {
        sourceContractFailures.push({
          path: contract.path,
          kind: 'retired-token-present',
          token,
        });
      }
    }
  }
  return {
    ok: missingCanonicalPaths.length === 0
      && retiredPathsPresent.length === 0
      && sourceContractFailures.length === 0,
    missingCanonicalPaths,
    retiredPathsPresent,
    sourceContractFailures,
  };
}

function resolveCandidates(candidates, trackedPaths) {
  const states = [...new Set(candidates.map((candidate) => toPosix(path.normalize(candidate))))]
    .map((candidate) => candidateState(candidate, trackedPaths));
  return {
    states,
    resolved: states.find((candidate) => candidate.exists || candidate.tracked) || null,
  };
}

function javascriptModuleCandidates(importer, specifier) {
  const cleanSpecifier = specifier.replace(/[?#].*$/, '');
  const basePath = path.resolve(projectRoot, path.dirname(importer), cleanSpecifier);
  if (!isInsideProject(basePath)) return [];
  const relativeBase = path.relative(projectRoot, basePath);
  if (toPosix(relativeBase).split('/').includes('node_modules')) return [];
  const extension = path.extname(cleanSpecifier);
  if (extension) {
    const candidates = [relativeBase];
    if (extension === '.js' || extension === '.jsx') {
      const withoutExtension = relativeBase.slice(0, -extension.length);
      candidates.push(`${withoutExtension}.ts`, `${withoutExtension}.tsx`, `${withoutExtension}.d.ts`);
    }
    return candidates;
  }
  return [
    ...javascriptResolutionExtensions.map((candidateExtension) => `${relativeBase}${candidateExtension}`),
    ...javascriptResolutionExtensions.map((candidateExtension) => path.join(relativeBase, `index${candidateExtension}`)),
  ];
}

function pythonModuleCandidates(importer, moduleName, level) {
  const moduleParts = String(moduleName || '').split('.').filter(Boolean);
  const roots = [];
  if (level > 0) {
    let relativeRoot = path.dirname(importer);
    for (let depth = 1; depth < level; depth += 1) {
      relativeRoot = path.dirname(relativeRoot);
    }
    roots.push(relativeRoot);
  } else {
    roots.push('');
    const importerDirectory = path.dirname(importer);
    if (importerDirectory !== '.') roots.push(importerDirectory);
  }
  const candidates = [];
  for (const root of roots) {
    const modulePath = path.join(root, ...moduleParts);
    candidates.push(`${modulePath}.py`, path.join(modulePath, '__init__.py'));
  }
  return candidates;
}

function pythonImportIsLocal(moduleName, level, candidates, trackedPaths) {
  if (level > 0) return true;
  const topLevelName = String(moduleName || '').split('.')[0];
  if (!topLevelName) return false;
  if (candidates.some((candidate) => {
    const state = candidateState(candidate, trackedPaths);
    return state.exists || state.tracked;
  })) {
    return true;
  }
  const topLevelDirectory = `${topLevelName}/`;
  const topLevelFile = `${topLevelName}.py`;
  return trackedPaths.has(topLevelFile)
    || [...trackedPaths].some((trackedPath) => trackedPath.startsWith(topLevelDirectory))
    || fs.existsSync(path.join(projectRoot, topLevelFile))
    || fs.existsSync(path.join(projectRoot, topLevelName));
}

function extractJavascriptImports(source, typescript) {
  return [...new Set(
    typescript.preProcessFile(source, true, true).importedFiles.map((reference) => reference.fileName),
  )];
}

const pythonImportScanner = String.raw`
import ast
import json
import pathlib
import sys

request = json.load(sys.stdin)
root = pathlib.Path(request["root"])
imports = []
failures = []
serializer_violations = []
compact_json_call = ast.parse('json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))', mode="eval").body
compact_json_keywords = {keyword.arg: ast.dump(keyword.value) for keyword in compact_json_call.keywords}
compact_json_policy_keywords = {
    "default": ast.dump(ast.parse("str", mode="eval").body),
    "allow_nan": ast.dump(ast.Constant(value=False)),
}
supported_compact_json_keywords = compact_json_keywords | compact_json_policy_keywords
compact_stored_json_call = ast.parse('json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)', mode="eval").body
compact_stored_json_keywords = {keyword.arg: ast.dump(keyword.value) for keyword in compact_stored_json_call.keywords}
# These owners share a persisted format. Identical options can serve other protocols and keys elsewhere.
compact_storage_writers = {"business_knowledge.py", "web_agent/runs.py", "web_agent/sessions.py"}
for relative_path in request["files"]:
    source_path = root / relative_path
    try:
        source = source_path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source, filename=relative_path)
    except Exception as exc:
        failures.append({"importer": relative_path, "parser": "python-ast", "detail": str(exc)})
        continue
    nodes = list(ast.walk(tree))
    check_json = relative_path != "deterministic_json.py" and not relative_path.startswith((".", "scripts/", "tests/", "data/"))
    json_bindings = [
        (node in tree.body and isinstance(node, ast.Import), alias.name)
        for node in nodes if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names if (alias.asname or alias.name) == "json"
    ]
    check_json = check_json and json_bindings == [(True, "json")] and not any(
        isinstance(node, ast.Name) and node.id == "json" and not isinstance(node.ctx, ast.Load)
        or isinstance(node, ast.arg) and node.arg == "json"
        or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == "json"
        for node in nodes
    )
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append({"importer": relative_path, "module": alias.name, "level": 0})
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.append({
                    "importer": relative_path, "module": node.module, "level": node.level,
                    "members": [alias.name for alias in node.names if alias.name != "*"],
                })
            else:
                for alias in node.names:
                    if alias.name != "*":
                        imports.append({"importer": relative_path, "module": alias.name, "level": node.level})
        elif (check_json and isinstance(node, ast.Call) and len(node.args) == 1 and not isinstance(node.args[0], ast.Starred)
              and ast.unparse(node.func) == "json.dumps"):
            keywords = {keyword.arg: ast.dump(keyword.value) for keyword in node.keywords}
            if compact_json_keywords.items() <= keywords.items() <= supported_compact_json_keywords.items():
                expected = "deterministic_json.compact_sorted_json"
            elif relative_path in compact_storage_writers and keywords == compact_stored_json_keywords:
                expected = "stored_json.encode_compact_stored_json"
            else:
                continue
            serializer_violations.append({"path": relative_path, "line": node.lineno, "expected": expected})
json.dump({"imports": imports, "failures": failures, "serializerViolations": serializer_violations}, sys.stdout, ensure_ascii=False)
`;

function scanPythonImports(pythonFiles) {
  const pythonCommands = python === undefined ? [...new Set([
    process.env.BI_PYTHON,
    process.env.PYTHON,
    'python',
  ].filter(Boolean))] : [python];
  const input = JSON.stringify({ root: projectRoot, files: pythonFiles });
  let lastFailure = '';
  for (const command of pythonCommands) {
    const result = spawnSync(command, ['-X', 'utf8', '-c', pythonImportScanner], {
      cwd: projectRoot,
      encoding: 'utf8',
      input,
      maxBuffer: 16 * 1024 * 1024,
    });
    if (result.error?.code === 'ENOENT') {
      lastFailure = `${command}: command not found`;
      continue;
    }
    if (result.status !== 0) {
      lastFailure = `${command}: ${(result.stderr || result.stdout || `exit ${result.status}`).trim()}`;
      continue;
    }
    try {
      return JSON.parse(result.stdout);
    } catch (error) {
      lastFailure = `${command}: invalid scanner output (${error.message})`;
    }
  }
  return {
    imports: [],
    serializerViolations: [],
    failures: [{ importer: '<python sources>', parser: 'python-ast', detail: lastFailure || 'Python is unavailable.' }],
  };
}

function findAgentEntrypointImportViolations(imports, references, trackedPaths) {
  const maintenance = new Set([
    'scripts/coding_agent_manage_user_workspace_password.py',
    'scripts/coding_agent_migrate_workspace_storage.py',
  ]);
  const dependencies = buildPythonDependencyGraph(
    [...trackedPaths].filter((file) => file.endsWith('.py')),
    references.filter(({ resolved }) => resolved?.tracked && resolved.exists),
  );
  // A from-import can name a maintenance submodule of the scripts namespace.
  for (const { importer, module, level, members = [] } of imports) {
    if (module !== 'scripts') continue;
    for (const member of members) {
      const candidates = pythonModuleCandidates(importer, `${module}.${member}`, level).map(toPosix);
      if (!candidates.some((target) => maintenance.has(target))) continue;
      const target = resolveCandidates(candidates, trackedPaths).resolved?.path;
      if (maintenance.has(target)) dependencies.get(importer)?.add(target);
    }
  }
  const violations = [];
  for (const importer of dependencies.keys()) {
    const webAgent = importer.startsWith('web_agent/');
    if (!webAgent && importer !== 'bi_cli.py') continue;
    const visited = new Set([importer]);
    const pending = [[importer]];
    for (const chain of pending) {
      for (const target of dependencies.get(chain.at(-1)) ?? []) {
        if (visited.has(target)) continue;
        visited.add(target);
        const next = [...chain, target];
        if (maintenance.has(target) || (webAgent && target === 'bi_cli.py')) {
          violations.push({ importer, target, dependency: next.join(' -> ') });
        }
        pending.push(next);
      }
    }
  }
  return violations.sort((left, right) => left.dependency.localeCompare(right.dependency));
}

function checkAgentEntrypointFixture() {
  const edges = [
    ['web_agent/fixture.py', 'fixture_package/query.py'],
    ['fixture_package/__init__.py', 'bi_cli.py'],
    ['bi_cli.py', 'web_agent/support.py'],
    ['scripts/coding_agent_migrate_workspace_storage.py', 'bi_cli.py'],
    ['bi_cli.py', 'dashboard_server.py'],
    ['scripts/fixture.py', 'dashboard_server.py'],
  ];
  const references = edges.map(([importer, target]) => ({
    importer, resolved: { path: target, tracked: true, exists: true },
  }));
  const files = new Set(edges.flat());
  const imports = buildPythonImportCycleReport([...files], references);
  assert.deepEqual(imports.entrypointImports, [
    'bi_cli.py -> dashboard_server.py',
    'fixture_package/__init__.py -> bi_cli.py',
  ], 'Production code must share modules without importing either application entry point');
  const violations = findAgentEntrypointImportViolations([], references, files);
  assert.deepEqual(violations.map(({ dependency }) => dependency), [
    'web_agent/fixture.py -> fixture_package/__init__.py -> bi_cli.py',
  ], 'An Agent import must follow package initializers and respect each caller layer');
}

function buildLocalModuleDependencyReport(trackedPaths) {
  const trackedSources = [...trackedPaths]
    .filter((relativePath) => sourceExtensions.has(path.extname(relativePath)))
    .sort();
  const parserFailures = [];
  const localReferences = [];
  const javascriptFiles = trackedSources.filter((relativePath) => javascriptExtensions.has(path.extname(relativePath)));
  const typescriptModulePath = path.join(projectRoot, 'frontend', 'node_modules', 'typescript', 'lib', 'typescript.js');
  let typescript = null;
  try {
    const require = createRequire(import.meta.url);
    typescript = require(typescriptModulePath);
  } catch (error) {
    parserFailures.push({
      importer: '<javascript/typescript sources>',
      parser: 'typescript',
      detail: `Unable to load ${toPosix(path.relative(projectRoot, typescriptModulePath))}: ${error.message}`,
    });
  }

  if (typescript) {
    for (const importer of javascriptFiles) {
      const fullPath = path.join(projectRoot, importer);
      if (!fs.existsSync(fullPath)) {
        parserFailures.push({ importer, parser: 'typescript', detail: 'Tracked source file is missing from the working tree.' });
        continue;
      }
      const source = fs.readFileSync(fullPath, 'utf8');
      for (const specifier of extractJavascriptImports(source, typescript)) {
        if (!specifier.startsWith('.')) continue;
        const candidates = javascriptModuleCandidates(importer, specifier);
        if (candidates.length === 0) continue;
        const resolution = resolveCandidates(candidates, trackedPaths);
        localReferences.push({ importer, specifier, ...resolution });
      }
    }
  }

  const pythonFiles = trackedSources.filter((relativePath) => path.extname(relativePath) === '.py');
  const pythonScan = scanPythonImports(pythonFiles);
  parserFailures.push(...pythonScan.failures);
  const seenPythonImports = new Set();
  const pythonReferences = [];
  for (const importRecord of pythonScan.imports) {
    const referenceKey = `${importRecord.importer}\0${importRecord.level}\0${importRecord.module}`;
    const candidates = pythonModuleCandidates(importRecord.importer, importRecord.module, importRecord.level);
    if (!pythonImportIsLocal(importRecord.module, importRecord.level, candidates, trackedPaths)) continue;
    const resolution = resolveCandidates(candidates, trackedPaths);
    const specifier = `${'.'.repeat(importRecord.level)}${importRecord.module}`;
    if (!seenPythonImports.has(referenceKey)) {
      seenPythonImports.add(referenceKey);
      pythonReferences.push({ importer: importRecord.importer, specifier, ...resolution });
    }
    // A from-import can name submodules of a package as well as its attributes.
    if (!resolution.resolved?.path.endsWith('/__init__.py')) continue;
    for (const member of importRecord.members ?? []) {
      const memberKey = `${referenceKey}\0${member}`;
      if (seenPythonImports.has(memberKey)) continue;
      seenPythonImports.add(memberKey);
      const memberPath = path.posix.join(path.posix.dirname(resolution.resolved.path), member);
      const memberResolution = resolveCandidates(
        [`${memberPath}.py`, `${memberPath}/__init__.py`], trackedPaths,
      );
      if (memberResolution.resolved) {
        pythonReferences.push({ importer: importRecord.importer, specifier: `${specifier}.${member}`, ...memberResolution });
      }
    }
  }
  localReferences.push(...pythonReferences);

  const failures = localReferences
    .filter((reference) => !reference.resolved || !reference.resolved.exists || !reference.resolved.tracked)
    .map((reference) => {
      const target = reference.resolved?.path || reference.states[0]?.path || '<unresolved>';
      const reason = !reference.resolved
        ? 'missing'
        : !reference.resolved.exists
          ? 'missing-from-working-tree'
          : 'untracked';
      return {
        importer: reference.importer,
        specifier: reference.specifier,
        target,
        reason,
        dependency: `${reference.importer} -> ${target}`,
      };
    })
    .sort((left, right) => left.dependency.localeCompare(right.dependency));

  return {
    trackedSourceCount: trackedSources.length,
    localModuleReferenceCount: localReferences.length,
    pythonImportCycles: buildPythonImportCycleReport(pythonFiles, pythonReferences),
    pythonJsonSerializerViolations: pythonScan.serializerViolations,
    pythonAgentEntrypointImportViolations: findAgentEntrypointImportViolations(pythonScan.imports, pythonReferences, trackedPaths),
    parserFailures,
    failures,
  };
}

function buildPythonDependencyGraph(files, references) {
  const graph = new Map(files.map((file) => [file, new Set()]));
  for (const { importer, resolved } of references) {
    if (!graph.has(importer) || !graph.has(resolved?.path)) continue;
    if (importer === resolved.path && importer.endsWith('/__init__.py')) continue;
    const dependencies = graph.get(importer);
    dependencies.add(resolved.path);
    for (let directory = path.posix.dirname(resolved.path); directory !== '.'; directory = path.posix.dirname(directory)) {
      const initializer = `${directory}/__init__.py`;
      // The caller's own packages are already initializing or loaded.
      if (!importer.startsWith(`${directory}/`) && graph.has(initializer)) dependencies.add(initializer);
    }
  }
  return graph;
}

function buildPythonImportCycleReport(pythonFiles, references) {
  const toolingDirectories = new Set(['scripts', 'tests', 'data']);
  const graph = buildPythonDependencyGraph(pythonFiles.filter((file) => {
    const topLevel = file.split('/')[0];
    return !topLevel.startsWith('.') && !toolingDirectories.has(topLevel);
  }), references);

  function reachableFrom(start) {
    const visited = new Set([start]);
    const pending = [start];
    while (pending.length) {
      for (const dependency of graph.get(pending.pop())) {
        if (visited.has(dependency)) continue;
        visited.add(dependency);
        pending.push(dependency);
      }
    }
    return visited;
  }

  const reachable = new Map([...graph.keys()].map((file) => [file, reachableFrom(file)]));
  const cycleEdges = new Set();
  const entrypointImports = [];
  const entrypoints = new Set(['bi_cli.py', 'dashboard_server.py']);
  const components = [];
  for (const [file, dependencies] of graph) {
    for (const dependency of dependencies) {
      if (entrypoints.has(dependency)) entrypointImports.push(`${file} -> ${dependency}`);
      if (reachable.get(dependency).has(file)) cycleEdges.add(`${file} -> ${dependency}`);
    }
    const component = [...reachable.get(file)]
      .filter((dependency) => reachable.get(dependency).has(file))
      .sort();
    if (component[0] === file && (component.length > 1 || dependencies.has(file))) components.push(component);
  }

  return {
    ok: cycleEdges.size === 0,
    modules: graph.size,
    ...(showImports && {
      importsByModule: Object.fromEntries([...graph].map(([file, targets]) => [file, [...targets].sort()])),
    }),
    edges: [...graph.values()].reduce((total, dependencies) => total + dependencies.size, 0),
    components,
    cyclicEdges: [...cycleEdges].sort(),
    entrypointImports: entrypointImports.sort(),
  };
}

function walk(dir, result = []) {
  const entries = fs.readdirSync(dir, { withFileTypes: true });
  for (const entry of entries) {
    const fullPath = path.join(dir, entry.name);
    const rel = toPosix(path.relative(projectRoot, fullPath));
    if (entry.isDirectory()) {
      const prefix = `${rel}/`;
      if (ignoredDirectoryPrefixes.some((ignored) => prefix === ignored || prefix.startsWith(ignored))) {
        continue;
      }
      walk(fullPath, result);
    } else if (entry.isFile()) {
      result.push({ fullPath, rel, size: fs.statSync(fullPath).size });
    }
  }
  return result;
}

checkAgentEntrypointFixture();

const ignoreFailures = requiredIgnoredPaths.filter((relativePath) => !runGitCheckIgnore(relativePath));
const trackedPaths = new Set(runGit(['ls-files', '-z', '--cached']).split('\0').filter(Boolean).map(toPosix));
const localModuleDependencies = buildLocalModuleDependencyReport(trackedPaths);
const namingGovernance = buildNamingGovernanceReport();

const suspiciousLargeFiles = walk(projectRoot)
  .filter((file) => file.size > maxUnignoredFileBytes)
  .filter((file) => !allowedLargeUnignoredFiles.has(file.rel))
  .filter((file) => !runGitCheckIgnore(file.rel))
  .map((file) => ({
    path: file.rel,
    mb: Number((file.size / 1024 / 1024).toFixed(2)),
  }));

const ok = ignoreFailures.length === 0
  && suspiciousLargeFiles.length === 0
  && localModuleDependencies.parserFailures.length === 0
  && localModuleDependencies.failures.length === 0
  && localModuleDependencies.pythonImportCycles.ok
  && localModuleDependencies.pythonImportCycles.entrypointImports.length === 0
  && localModuleDependencies.pythonJsonSerializerViolations.length === 0
  && localModuleDependencies.pythonAgentEntrypointImportViolations.length === 0
  && namingGovernance.ok;
const payload = {
  ok,
  requiredIgnoredCount: requiredIgnoredPaths.length,
  ignoredDirectoryPrefixCount: ignoredDirectoryPrefixes.length,
  maxUnignoredFileMB: Number((maxUnignoredFileBytes / 1024 / 1024).toFixed(2)),
  ignoreFailures,
  suspiciousLargeFiles,
  localModuleDependencies,
  namingGovernance,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(ok ? 0 : 1);
