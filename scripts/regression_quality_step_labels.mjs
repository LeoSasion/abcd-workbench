import { deepEqual, throws } from 'node:assert/strict';
import fs from 'fs';
import path from 'path';
import { spawnSync } from 'child_process';
import { fileURLToPath, pathToFileURL } from 'url';
import { assert } from './lib/regression_assertions.mjs';
import { listFrontendApiFiles } from './lib/frontend_api_calls.mjs';
import { walkSourceFiles } from './lib/source_scan.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const pythonResolverPath = 'lib/resolve_check_python.ps1';
const runtimeSetupPath = 'lib/initialize_check_runtime.ps1';
const portListenersPath = 'lib/port_listeners.ps1';
const validationHelpers = [runtimeSetupPath, pythonResolverPath];

function checkLabels(filePath, pattern, label) {
  const text = fs.readFileSync(filePath, 'utf8');
  const matches = Array.from(text.matchAll(pattern)).map((match) => ({
    step: Number(match.groups.step),
    total: Number(match.groups.total),
    text: match[0],
  }));
  assert(matches.length > 0, `${label} has no step labels.`);
  const totals = new Set(matches.map((match) => match.total));
  assert(totals.size === 1, `${label} step labels use mixed totals: ${Array.from(totals).join(', ')}`);
  const [total] = Array.from(totals);
  const steps = Array.from(new Set(matches.map((match) => match.step))).sort((left, right) => left - right);
  assert(total === steps.length, `${label} total says ${total}, but found ${steps.length} unique step numbers.`);
  steps.forEach((step, index) => {
    const expected = index + 1;
    assert(step === expected, `${label} expected step ${expected}/${total}, found step ${step}/${total}`);
  });
  matches.forEach((match) => {
    assert(match.step >= 1 && match.step <= total, `${label} step out of range: ${match.text}`);
  });
  return { label, total, labels: matches.length, uniqueSteps: steps.length };
}

function checkQualityRuntimePipeline(filePath) {
  const text = fs.readFileSync(filePath, 'utf8');
  const orderedMarkers = [
    { key: 'run_regression_checks.ps1', label: 'full regression checks' },
    { key: 'build_frontend.ps1', label: 'fresh deployment build after isolated regression' },
    { key: 'regression_frontend_bundle_budget.mjs', label: 'deployment bundle budget' },
    { key: 'deploy_frontend.ps1")) -SkipBuild', label: 'frontend deploy after local build' },
    { key: 'regression_frontend_deploy_freshness.mjs', label: 'deployed freshness before restarting' },
    { key: 'restart_dashboard_server.ps1")) -PythonPath $Python', label: 'restart with the validated Python interpreter' },
    { key: 'regression_system_status_contract.py --live-base-url $targetUrl', label: 'system status for the selected instance' },
    { key: 'regression_runtime_initial_theme.mjs', label: 'runtime initial theme check' },
    { key: 'regression_runtime_theme_preference_roundtrip.mjs', label: 'runtime theme preference roundtrip' },
    { key: 'visual-check.mjs', label: 'visual audit after runtime checks' },
    { key: 'visual-check-themes.mjs', label: 'theme palette visual audit after visual audit' },
  ];

  let previousIndex = -1;
  orderedMarkers.forEach((marker) => {
    const index = text.indexOf(marker.key);
    assert(index !== -1, `run_quality_checks.ps1 is missing ${marker.label}.`);
    assert(
      index > previousIndex,
      `run_quality_checks.ps1 should run ${marker.label} after the prior quality step.`,
    );
    previousIndex = index;
  });

  assert(
    text.includes('$oldUiAuditUrl = $env:UI_AUDIT_URL') &&
      text.includes('$env:UI_AUDIT_URL = $targetUrl') &&
      text.includes('Remove-Item Env:\\UI_AUDIT_URL -ErrorAction SilentlyContinue') &&
      text.includes('$env:UI_AUDIT_URL = $oldUiAuditUrl'),
    'run_quality_checks.ps1 should temporarily set and restore UI_AUDIT_URL for runtime and visual checks.',
  );
  assert(
    text.indexOf('regression_frontend_deploy_freshness.mjs') < text.indexOf('$env:UI_AUDIT_URL = $targetUrl'),
    'run_quality_checks.ps1 should verify deployed freshness before setting UI_AUDIT_URL for runtime/visual checks.',
  );
  assert(
    text.includes('throw "Deployed frontend does not match frontend/dist. Run scripts\\deploy_frontend.ps1 before visual checks."'),
    'run_quality_checks.ps1 should fail clearly when deployed files are stale before visual checks.',
  );
  assert(
    text.includes('& $Python scripts\\regression_system_status_contract.py --live-base-url $targetUrl'),
    'run_quality_checks.ps1 should check system status using the selected Python and runtime URL.',
  );
  assert(
    text.includes('$regressionParameters = @{ Python = $Python }')
      && text.includes('& (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_regression_checks.ps1")) @regressionParameters')
      && !text.includes('$regressionArgs = @()'),
    'run_quality_checks.ps1 should forward the selected Python with named hashtable splatting.',
  );

  return {
    label: 'run_quality_checks.ps1 runtime pipeline',
    checkedMarkers: orderedMarkers.length,
    uiAuditUrlScoped: true,
  };
}

function checkPreflightParameterForwarding(filePath) {
  const text = fs.readFileSync(filePath, 'utf8');
  assert(
    text.includes('& (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_regression_checks.ps1")) @stepParameters'),
    'run_preflight_checks.ps1 should splat optional parameters into the regression script directly.',
  );
  assert(
    text.includes('& (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_quality_checks.ps1")) @stepParameters'),
    'run_preflight_checks.ps1 should splat optional parameters into the quality script directly.',
  );
  assert(
    !/\$stepArgs\s*=\s*@\(\)/.test(text) && !/@stepArgs\b/.test(text),
    'run_preflight_checks.ps1 must use hashtable splatting, not a positional argument array.',
  );
  assert(!/deploy_frontend|restart_dashboard_server|:8765|bi_cli\.py|\bPublish\b/.test(text),
    'Preflight may never publish, restart, or probe a live workspace.');
  assert(text.includes('run_isolated_regression.ps1') && text.includes('$stepParameters.SkipDeployRestart = $true'),
    'All runtime scopes belong in an isolated tree.');
  const quality = fs.readFileSync(path.join(projectRoot, 'scripts', 'run_quality_checks.ps1'), 'utf8');
  assert(quality.includes('if ($Publish) {') && quality.includes('--verify-receipt $Receipt --check-build')
    && quality.includes('if (-not $Synthetic) { $SkipVisual = $true }'),
    'Quality must require a verified build for publishing and synthetic-only runtime checks.');
  assert(text.includes('$stepParameters = @{}'), 'run_preflight_checks.ps1 should build named parameter hashtables.');
  assert(
    text.includes('\\.agents/skills/.*'),
    'run_preflight_checks.ps1 should retain risk classification for shared skill runtime resources.',
  );
  return {
    label: 'run_preflight_checks.ps1 parameter forwarding',
    directScriptInvocation: true,
  };
}

function checkPreflightAutoScope(filePath) {
  const text = fs.readFileSync(filePath, 'utf8');
  const functionStart = text.indexOf('function Resolve-AutoScope {');
  const functionEnd = text.indexOf('\nfunction Invoke-External {', functionStart);
  assert(functionStart !== -1 && functionEnd !== -1, 'run_preflight_checks.ps1 should define Resolve-AutoScope before Invoke-External.');
  const functionSource = text.slice(functionStart, functionEnd).trim();
  const cases = [
    { name: 'backend-risk-only', paths: ['bi_cli.py'], expected: 'risky' },
    { name: 'visual-only', paths: ['frontend/src/styles-dashboard-editor.css'], expected: 'visual' },
    { name: 'widget-actions', paths: ['frontend/src/useDashboardWidgetActions.ts'], expected: 'visual' },
    { name: 'dual-ui-script', paths: ['scripts/check_dual_ui.py'], expected: 'visual' },
    { name: 'keyboard', paths: ['scripts/accessibility-keyboard-check.mjs'], expected: 'visual' },
    { name: 'move-from-query', paths: ['table_query_tools.py', 'docs/notes.md'], expected: 'risky' },
    { name: 'frontend-only', paths: ['frontend/src/Foo.tsx'], expected: 'frontend' },
    { name: 'code-only', paths: ['query_observability.py'], expected: 'code' },
    ...['bi_metadata.py', 'scripts/initialize_workspace.py', 'calculated_fields.py'].flatMap(file => [
      { name: file, paths: [file], expected: 'risky' },
      { name: file + '-frontend', paths: [file, 'frontend/src/TablePanel.tsx'], expected: 'full' },
    ]),
    { name: 'trades', paths: ['trade_history.py'], expected: 'risky' },
    ...[
      'field_equivalence_worker.py', 'field_equivalence_store.py', 'relationship_effect.py',
      'config_validation.py', 'system_status_service.py', 'settings_registry.py',
      'cli_arguments.py', 'import_job_plan.py', 'relationship_service.py', 'settings_service.py', 'web_agent/run_submission.py',
      'dashboard_save.py', 'browser_runtime.py', 'douyin_bridge.py',
      'dashboard_filters.py', 'dashboard_pages.py', 'dashboard_widget_config.py', 'local_http.py', 'talent_sync_service.py',
      'relationship_tools.py', 'semantic_query_planner.py', 'import_dashboard_data.py',
      'import_job_runtime.py', 'source_lifecycle.py', 'dashboard_templates.py', 'product_hardening.py',
      'operation_worker.py', 'operation_runtime.py', 'storage_migration.py', 'runtime_dependencies.py',
      'field_profile_analysis.py', 'field_checks.py', 'semantic_vocabulary.py', 'equivalence_templates.py',
      'table_query_tools.py', 'query_admission.py', 'query_cache.py', 'view_edits.py', 'formula_engine.py',
      'tabular_file_utils.py', 'multipart_stream.py', 'connector_sync.py',
      'scripts/build_frontend.ps1', 'scripts/lib/fixture_url.mjs', 'scripts/restart_dashboard_server.ps1',
    ].map(file => ({ name: file, paths: [file], expected: 'risky' })),
    { name: 'new-plan', paths: ['analysis_planner.py', 'frontend/src/App.tsx'], expected: 'full' },
    { name: 'checks', paths: ['scripts/run_preflight_checks.ps1'], expected: 'risky' },
    { name: 'no-changes', paths: [], expected: 'docs' },
    { name: 'documentation-only', paths: ['docs/quality/checks.md'], expected: 'docs' },
    { name: 'root-instructions', paths: ['AGENTS.md'], expected: 'docs' },
    { name: 'local-instructions', paths: ['frontend/AGENTS.md'], expected: 'docs' },
    { name: 'skill-route', paths: ['.agents/skills/cli-agent/SKILL.md'], expected: 'docs' },
    { name: 'skill-reference', paths: ['.agents/skills/cli-agent/references/operations.md'], expected: 'docs' },
    { name: 'skill-ui-metadata', paths: ['.agents/skills/coding-agent/agents/openai.yaml'], expected: 'docs' },
    { name: 'runtime-guidance', paths: ['.agents/skills/web-agent/assets/domain-packs/apparel-ecommerce/guidance.md'], expected: 'risky' },
    { name: 'runtime-json', paths: ['.agents/skills/web-agent/assets/core/semantic_vocabulary.json'], expected: 'risky' },
    { name: 'skill-script', paths: ['.agents/skills/coding-agent/scripts/check.py'], expected: 'risky' },
    { name: 'backend-plus-visual', paths: ['bi_cli.py', 'frontend/src/styles.css'], expected: 'full' },
    { name: 'backend-plus-frontend', paths: ['dashboard_server.py', 'frontend/src/Foo.tsx'], expected: 'full' },
    { name: 'skill-plus-frontend', paths: ['.agents/skills/web-agent/SKILL.md', 'frontend/src/Foo.tsx'], expected: 'frontend' },
    { name: 'asset-plus-frontend', paths: ['.agents/skills/web-agent/assets/core/semantic_vocabulary.json', 'frontend/src/Foo.tsx'], expected: 'full' },
    { name: 'docs-plus-backend', paths: ['docs/quality/checks.md', 'dashboard_server.py'], expected: 'risky' },
  ];
  // Pass the matrix via stdin so new paths cannot exhaust the Windows command-line limit.
  const script = `
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
${functionSource}
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
$cases = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
$results = foreach ($case in @($cases)) {
    [pscustomobject]@{
        name = [string]$case.name
        expected = [string]$case.expected
        actual = Resolve-AutoScope -Paths ([string[]]@($case.paths))
    }
}
ConvertTo-Json -InputObject @($results) -Compress
`;
  const encodedCommand = Buffer.from(script, 'utf16le').toString('base64');
  const executable = process.platform === 'win32' ? 'powershell' : 'pwsh';
  const execution = spawnSync(
    executable,
    ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encodedCommand],
    { cwd: projectRoot, encoding: 'utf8', input: JSON.stringify(cases) },
  );
  assert(
    execution.status === 0,
    `Resolve-AutoScope regression subprocess failed: ${execution.stderr || execution.stdout || execution.error?.message || 'unknown error'}`,
  );
  const results = JSON.parse(execution.stdout.trim());
  assert(results.length === cases.length, 'Resolve-AutoScope did not return every requested case.');
  results.forEach((result) => {
    assert(
      result.actual === result.expected,
      `Resolve-AutoScope ${result.name} expected ${result.expected}, received ${result.actual}.`,
    );
  });
  return {
    label: 'run_preflight_checks.ps1 auto scope matrix',
    cases: results.length,
    mixedRiskScopes: results.filter((result) => result.expected === 'full').length,
  };
}

function checkPreflightConfigScope(filePath) {
  const executable = process.platform === 'win32' ? 'powershell' : 'pwsh';
  const cases = [
    ['readonly', '-Scope readonly'],
    ['code', '-Scope code'],
    ['frontend', '-Scope frontend'],
  ];
  for (const [scope, expected] of cases) {
    const result = spawnSync(executable, [
      '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', filePath, '-Scope', scope, '-PlanOnly',
    ], { cwd: projectRoot, encoding: 'utf8' });
    assert(result.status === 0, `Preflight ${scope} plan failed: ${result.stderr || result.stdout}`);
    const commands = result.stdout.split(/\r?\n/).filter((line) => line.includes('run_isolated_regression.ps1 -Scope'));
    assert(commands.length === 1 && commands[0].includes(expected), `Unexpected ${scope} config validation: ${commands}`);
  }
  return { label: 'run_preflight_checks.ps1 config validation scope', cases: cases.length };
}

function createTemporaryFixture(prefix) {
  const temporaryRoot = path.join(fs.realpathSync(projectRoot), 'tmp');
  fs.mkdirSync(temporaryRoot, { recursive: true });
  assert(fs.realpathSync(temporaryRoot) === temporaryRoot, 'Quality fixture root must be inside the repository.');
  const fixture = fs.realpathSync(fs.mkdtempSync(path.join(temporaryRoot, prefix)));
  assert(path.dirname(fixture) === temporaryRoot, 'Quality fixture must be inside tmp.');
  return fixture;
}

function checkPreflightGitPaths(filePath) {
  const fixture = createTemporaryFixture('preflight-git-[fixture]-');
  const env = {
    ...Object.fromEntries(Object.entries(process.env).filter(([key]) => !/^GIT_/i.test(key))),
    GIT_CONFIG_NOSYSTEM: '1',
    GIT_CONFIG_GLOBAL: path.join(fixture, 'global.gitconfig'),
  };
  const options = { cwd: fixture, encoding: 'utf8', env };
  const git = (...args) => {
    const result = spawnSync('git', args, options);
    assert(result.status === 0, `Fixture git ${args[0]} failed: ${result.stderr || result.stdout}`);
  };
  const write = (relative, contents) => {
    const target = path.join(fixture, relative);
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, contents);
  };
  const executable = process.platform === 'win32' ? 'powershell' : 'pwsh';
  const checkPlan = (scope, paths, { requested = 'auto', steps } = {}) => {
    const result = spawnSync(executable, [
      '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', path.join(fixture, 'scripts', path.basename(filePath)),
      '-Scope', requested, '-PlanOnly',
    ], options);
    assert(result.status === 0, `Fixture preflight plan failed: ${result.stderr || result.stdout}`);
    const lines = result.stdout.split(/\r?\n/);
    assert(lines.includes(`Preflight scope: requested=${requested} effective=${scope} changedPaths=${paths.length}`), result.stdout);
    if (steps) {
      const actual = lines.flatMap((line) => line.match(/^\[preflight \d+\/\d+\] (.*)$/u)?.[1] ?? []);
      assert(JSON.stringify(actual) === JSON.stringify(steps), `Unexpected ${scope} steps.\n${result.stdout}`);
    }
    for (const relative of paths) {
      assert(lines.includes(`  - ${relative}`), `Preflight did not report ${relative}.\n${result.stdout}`);
    }
  };
  try {
    write('scripts/run_preflight_checks.ps1', fs.readFileSync(filePath));
    for (const helper of validationHelpers) {
      write(`scripts/${helper}`, fs.readFileSync(path.join(path.dirname(filePath), helper)));
    }
    write('dashboard_server.py', '# Synthetic fixture only\n');
    git('init', '--quiet', '--template=');
    git('config', 'core.quotePath', 'true');
    git('config', 'status.renames', 'true');
    git('add', '--', 'scripts/run_preflight_checks.ps1', ...validationHelpers.map((helper) => `scripts/${helper}`), 'dashboard_server.py');
    git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false', 'commit', '--quiet', '-m', 'Fixture');
    checkPlan('docs', []);

    const documentationPath = 'docs/研究 数据.md';
    write(documentationPath, '# Synthetic fixture only\n');
    checkPlan('docs', [documentationPath]);

    const guidancePath = '.agents/skills/web-agent/assets/domain-packs/新 包/guidance.md';
    write(guidancePath, '# Synthetic fixture only\n');
    checkPlan('risky', [documentationPath, guidancePath]);
    fs.unlinkSync(path.join(fixture, guidancePath));

    const owner = 'product_hardening.py';
    const frontend = 'frontend/src/Foo.tsx';
    const visual = 'frontend/src/styles.css';
    const nonOwners = ['storage_engine_notes.py', 'tools/workspace_recovery.py'];
    const synthetic = 'Full fixed regression suite';
    const full = 'Full handoff quality checks';
    for (const nonOwner of nonOwners) write(nonOwner, '# Synthetic non-owner change only\n');
    checkPlan('code', [documentationPath, ...nonOwners], { steps: ['Isolated code checks'] });
    for (const nonOwner of nonOwners) fs.unlinkSync(path.join(fixture, nonOwner));

    const lifecycleOwners = [
      'web_agent/workspace_recovery.py', 'workspace_registry.py', 'workspace_control_store.py', 'workspace_snapshot.py',
      'workspace_snapshot_artifacts.py', 'workspace_snapshot_lifecycle.py', 'workspace_recovery.py',
      'source_lifecycle.py', 'import_dashboard_data.py',
    ];
    for (const lifecycleOwner of lifecycleOwners) {
      write(lifecycleOwner, '# Synthetic lifecycle contract change only\n');
      checkPlan('risky', [documentationPath, lifecycleOwner], { steps: [synthetic] });
      fs.unlinkSync(path.join(fixture, lifecycleOwner));
    }

    write(owner, '# Synthetic storage contract change only\n');
    checkPlan('risky', [documentationPath, owner], { steps: [synthetic] });

    write(frontend, '// Synthetic frontend source change only\n');
    checkPlan('full', [documentationPath, owner, frontend], { steps: [full] });
    checkPlan('frontend', [documentationPath, owner, frontend], {
      requested: 'frontend', steps: ['Isolated frontend checks'],
    });
    const originalServer = fs.readFileSync(path.join(fixture, 'dashboard_server.py'));
    write('dashboard_server.py', '# Synthetic pre-existing high-risk change\n');
    checkPlan('full', [documentationPath, 'dashboard_server.py', owner, frontend], { steps: ['Full handoff quality checks'] });
    write('dashboard_server.py', originalServer);
    fs.unlinkSync(path.join(fixture, frontend));

    write(visual, '/* Synthetic visual source change only */\n');
    checkPlan('full', [documentationPath, owner, visual], { steps: [full] });
    checkPlan('visual', [documentationPath, owner, visual], {
      requested: 'visual', steps: ['Isolated visual checks'],
    });
    fs.unlinkSync(path.join(fixture, visual));
    fs.unlinkSync(path.join(fixture, owner));

    git('mv', '--', 'dashboard_server.py', 'docs/server.md');
    checkPlan('risky', ['dashboard_server.py', 'docs/server.md', documentationPath]);
  } finally {
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label: 'run_preflight_checks.ps1 git path integration', cases: 20 };
}

function checkRuntimeRegressionSelection(filePath) {
  const fixture = createTemporaryFixture('runtime-check-[fixture]-');
  const runner = path.join(fixture, 'scripts', path.basename(filePath));
  const fakePython = path.join(fixture, 'fake-python.ps1');
  const executable = process.platform === 'win32' ? 'powershell' : 'pwsh';
  const selected = 'regression_operation_runtime.py';
  try {
    for (const helper of validationHelpers) {
      const target = path.join(path.dirname(runner), helper);
      fs.mkdirSync(path.dirname(target), { recursive: true });
      fs.copyFileSync(path.join(path.dirname(filePath), helper), target);
    }
    fs.copyFileSync(filePath, runner);
    fs.writeFileSync(fakePython, `
$ErrorActionPreference = "Stop"
if ($args[0] -eq '-m' -and $args[1] -eq 'scripts.lib.regression_fixtures') {
    if ($args[2] -eq 'bootstrap') {
        if ($env:ABCD_TEST_RUNTIME_BOOTSTRAP_FAILURE -eq '1') { exit 31 }
        New-Item -ItemType Directory -Path $args[3] | Out-Null
        if ($env:ABCD_TEST_RUNTIME_BOOTSTRAP_FAILURE -eq 'partial') { exit 31 }
        Write-Output '{}'
    } elseif ($args[2] -eq 'cleanup' -and (Split-Path -Leaf $args[3]) -match '^r-[0-9a-f]{16}$') {
        if ($env:ABCD_TEST_RUNTIME_CLEANUP_FAILURE) { exit 29 }
        Remove-Item -LiteralPath $args[3]
    } else { throw 'Unexpected fixture operation' }
    exit 0
}
if ($env:TEMP -ne (Join-Path (Get-Location) 'tmp') -or $env:TMP -ne $env:TEMP -or $env:TMPDIR -ne $env:TEMP) {
    throw 'Regression temporary paths must use repository tmp'
}
if ((Split-Path -Leaf $args[0]) -eq 'regression_python_script_syntax.py') {
    $projects = @(Get-ChildItem -LiteralPath $env:TEMP -Directory | Where-Object { $_.Name -match '^r-[0-9a-f]{16}$' })
    if ($projects.Count -ne 1) { throw 'Full regression must bootstrap exactly one fixture before syntax checks' }
    Write-Output 'Synthetic full run reached syntax with one fixture'
    exit 27
}
if ((Split-Path -Leaf $args[0]) -eq 'bi_cli.py') {
    $cliProject = Split-Path -Parent $args[0]
    if ((Split-Path -Parent $cliProject) -ne $env:TEMP -or (Split-Path -Leaf $cliProject) -notmatch '^r-[0-9a-f]{16}$' -or -not (Test-Path -LiteralPath $cliProject)) {
        throw 'Config validation must use the disposable CLI project'
    }
    if ($args[1] -ne '--json' -or $args[2] -ne 'validate-config') { throw 'Unexpected CLI arguments' }
    if ($env:ABCD_TEST_RUNTIME_FAILURE) {
        Write-Output 'Synthetic config validation failed'
        exit 17
    }
    Write-Output '{"ok":true}'
    exit 0
}
if ((Split-Path -Leaf $args[0]) -ne '${selected}') { throw 'Unexpected regression command' }
if ($env:ABCD_TEST_RUNTIME_FAILURE) { exit 17 }
Write-Output 'Synthetic selected check ran'
exit 0
`);
    const run = (selection, failure = '', cleanupFailure = '', bootstrapFailure = '') => spawnSync(executable, [
      '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', runner,
      '-Python', fakePython, ...(selection ? ['-RuntimeCheck', selection] : []),
    ], {
      cwd: fixture,
      encoding: 'utf8',
      env: {
        ...process.env,
        ABCD_ISOLATED_REGRESSION_ROOT: fixture,
        KEEP_REGRESSION_DB: '',
        ABCD_TEST_RUNTIME_FAILURE: failure,
        ABCD_TEST_RUNTIME_CLEANUP_FAILURE: cleanupFailure,
        ABCD_TEST_RUNTIME_BOOTSTRAP_FAILURE: bootstrapFailure,
      },
    });
    const invalid = run('unknown-fixture.py');
    assert(invalid.status === 1 && invalid.stderr.includes('Unknown runtime check'), invalid.stderr);
    assert(!fs.existsSync(path.join(fixture, 'tmp')), 'An unknown check must fail before fixture setup.');

    const success = run(selected, '', '', '1');
    assert(success.status === 0 && success.stdout.includes('Synthetic selected check ran'), success.stderr || success.stdout);
    assert(success.stdout.includes('Runtime regression check passed:'), success.stdout);
    const selectedSteps = Array.from(success.stdout.matchAll(/^\[(\d+)\/\d+\]/gm), ([, step]) => Number(step));
    assert(selectedSteps.length === 1 && selectedSteps[0] === 2, success.stdout);
    assert(fs.readdirSync(path.join(fixture, 'tmp')).length === 0, 'A selected runtime script must not create the shared CLI fixture.');

    const failed = run(selected, '1', '', '1');
    assert(failed.status === 1 && /exit code\s+17/u.test(failed.stderr), failed.stderr);
    assert(!failed.stdout.includes('check passed:'), failed.stdout);
    assert(fs.readdirSync(path.join(fixture, 'tmp')).length === 0, 'A failing selected runtime script must not create the shared CLI fixture.');

    const validate = 'validate-config';
    const configSuccess = run(validate);
    assert(configSuccess.status === 0 && configSuccess.stdout.includes('Runtime regression check passed:'), configSuccess.stderr || configSuccess.stdout);
    assert(fs.readdirSync(path.join(fixture, 'tmp')).length === 0, 'Config validation success must remove the shared fixture.');

    const configFailure = run(validate, '1');
    assert(configFailure.status === 1 && configFailure.stderr.includes('Synthetic config validation failed'), configFailure.stderr);
    assert(fs.readdirSync(path.join(fixture, 'tmp')).length === 0, 'Config validation failure must remove the shared fixture.');

    const partial = run(validate, '', '', 'partial');
    assert(partial.status === 1 && partial.stderr.includes('Synthetic regression fixture setup failed'), partial.stderr);
    assert(fs.readdirSync(path.join(fixture, 'tmp')).length === 0, 'Partial bootstrap failure must remove the shared fixture.');

    const fullSyntax = run('');
    assert(fullSyntax.status === 1 && fullSyntax.stdout.includes('Synthetic full run reached syntax with one fixture'), fullSyntax.stderr || fullSyntax.stdout);
    assert(fullSyntax.stderr.includes('Python syntax check failed'), fullSyntax.stderr);
    assert(fs.readdirSync(path.join(fixture, 'tmp')).length === 0, 'Full regression failure must remove the shared fixture.');

    const bothFailed = run(validate, '1', '1');
    assert(bothFailed.status === 1 && bothFailed.stderr.includes('Synthetic config validation failed'), bothFailed.stderr);
    assert(bothFailed.stdout.includes('WARNING: Synthetic regression fixture cleanup failed (exit code 29)'), bothFailed.stdout);
    assert(!bothFailed.stdout.includes('check passed:'), bothFailed.stdout);

    const cleanupFailed = run(validate, '', '1');
    assert(cleanupFailed.status === 1 && /fixture cleanup failed \(exit code 29\)/u.test(cleanupFailed.stderr), cleanupFailed.stderr);
    assert(!cleanupFailed.stdout.includes('check passed:'), cleanupFailed.stdout);
  } finally {
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label: 'run_regression_checks.ps1 focused runtime selection', cases: 9 };
}

function checkNodePythonForwarding() {
  const checks = [
    ['run_regression_checks.ps1', 'regression_project_hygiene.mjs'],
    ['run_regression_checks.ps1', 'regression_frontend_api_routes.mjs'],
    ['run_regression_checks.ps1', 'regression_frontend_table_query_lifecycle.mjs'],
    ['run_regression_checks.ps1', 'regression_documented_script_references.mjs'],
    ['release_check.ps1', 'regression_project_hygiene.mjs'],
    ['release_check.ps1', 'regression_documented_script_references.mjs --require-git-snapshot'],
    ['run_preflight_checks.ps1', 'regression_documented_script_references.mjs'],
  ];
  for (const [runner, command] of checks) {
    const source = fs.readFileSync(path.join(projectRoot, 'scripts', runner), 'utf8').replaceAll('\\', '/');
    assert(
      source.includes(`node scripts/${command} --python $Python`),
      `${runner} must forward its selected Python to ${command}.`,
    );
  }
  return { label: 'Node check interpreter forwarding', checks: checks.length };
}

function checkSharedPythonResolution() {
  const runners = ['run_regression_checks.ps1', 'run_quality_checks.ps1', 'run_preflight_checks.ps1', 'release_check.ps1'];
  for (const runner of runners) {
    const source = fs.readFileSync(path.join(projectRoot, 'scripts', runner), 'utf8').replaceAll('\\', '/');
    assert(
      source.includes(`$Python = & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "${pythonResolverPath}")) -Python $Python`),
      `${runner} must use the shared validation Python resolver.`,
    );
    assert(
      source.includes(`$runtimeSetup = Join-Path $PSScriptRoot "${runtimeSetupPath}"`)
        && source.includes('[System.Management.Automation.WildcardPattern]::Escape($runtimeSetup)')
        && source.includes('. $runtimeSetup'),
      `${runner} must dot-source the shared validation runtime setup.`,
    );
  }
  return { label: 'Shared validation Python resolution', runners: runners.length, runtimeSetup: true };
}

function checkPythonResolverFallback() {
  const label = 'Bundled Python file and explicit interpreter';
  if (process.platform !== 'win32') return { label, cases: 0 };
  const fixture = createTemporaryFixture('python-resolver-');
  const helper = path.join(fixture, 'checkout [x]', pythonResolverPath);
  let cases = 0;
  try {
    fs.mkdirSync(path.dirname(helper), { recursive: true });
    fs.copyFileSync(path.join(projectRoot, 'scripts', pythonResolverPath), helper);
    const suffix = path.join('.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'python', 'python.exe');
    const bundledFile = path.join(fixture, 'file-profile', suffix);
    fs.mkdirSync(path.dirname(bundledFile), { recursive: true });
    fs.writeFileSync(bundledFile, 'fixture interpreter marker');
    fs.mkdirSync(path.join(fixture, 'directory-profile', suffix), { recursive: true });
    const command = `
$ErrorActionPreference = 'Stop'
$entry = $env:ABCD_TEST_PYTHON_RESOLVER
if ($PSVersionTable.PSVersion.Major -lt 6) { $entry = [WildcardPattern]::Escape($entry) }
& $entry -Python $env:ABCD_TEST_PYTHON_EXPLICIT
`;
    const explicitPath = path.join(fixture, 'explicit [interpreter]', 'python.exe');
    for (const engine of ['powershell', 'pwsh']) {
      for (const [profile, explicit, expected] of [
        ['file-profile', '', bundledFile],
        ['directory-profile', '', 'python'],
        ['missing-profile', '', 'python'],
        ['directory-profile', explicitPath, explicitPath],
      ]) {
        const result = spawnSync(engine, ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', command], {
          cwd: fixture, encoding: 'utf8', timeout: 10000, windowsHide: true,
          env: { ...process.env, USERPROFILE: path.join(fixture, profile),
            ABCD_TEST_PYTHON_RESOLVER: helper, ABCD_TEST_PYTHON_EXPLICIT: explicit },
        });
        if (engine === 'pwsh' && result.error?.code === 'ENOENT') break;
        assert(result.status === 0 && result.stdout.trim() === expected, result.stderr || result.stdout || String(result.error));
        cases += 1;
      }
    }
  } finally {
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label, cases };
}

function checkPowerShellSyntaxCoverage() {
  const fixture = createTemporaryFixture('powershell-syntax-[fixture]-');
  const scripts = path.join(fixture, 'scripts');
  const scriptName = 'regression_powershell_script_syntax.ps1';
  const helper = path.join(scripts, 'lib', 'fixture-helper.ps1');
  const executable = process.platform === 'win32' ? 'powershell' : 'pwsh';
  try {
    fs.mkdirSync(path.dirname(helper), { recursive: true });
    fs.copyFileSync(path.join(projectRoot, 'scripts', scriptName), path.join(scripts, scriptName));
    const run = (source) => {
      fs.writeFileSync(helper, source);
      return spawnSync(executable, [
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', path.join(scripts, scriptName),
      ], { cwd: fixture, encoding: 'utf8' });
    };
    const valid = run('param([string]$Name = "fixture")');
    assert(valid.status === 0, `PowerShell must scan a project path containing brackets. ${valid.stderr || valid.stdout}`);
    const success = JSON.parse(valid.stdout);
    assert(success.ok && success.checkedCount === 2 && success.findings.length === 0, valid.stdout);

    const invalid = run('param(');
    assert(invalid.status === 1, `Nested syntax errors must fail the PowerShell scan. ${invalid.stderr || invalid.stdout}`);
    const failure = JSON.parse(invalid.stdout);
    assert(
      !failure.ok && failure.findings.some(({ file, rule, line }) =>
        file === 'scripts/lib/fixture-helper.ps1' && rule === 'powershell-script-syntax' && line === 1),
      invalid.stdout,
    );
  } finally {
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label: 'PowerShell syntax coverage under scripts', cases: 2 };
}

function checkFrontendDeploymentPaths() {
  const fixture = createTemporaryFixture('frontend-deploy-');
  const scriptName = 'deploy_frontend.ps1';
  const marker = 'dashboard/index.html';
  const asset = 'assets/entry [fixture].js';
  const built = '<main>new frontend</main>';
  const windows = process.platform === 'win32';
  const executables = windows ? ['powershell', 'pwsh'] : ['pwsh'];
  const driver = path.join(fixture, 'scripts', 'deploy-fixture.ps1');
  const deploy = (executable, root, escaped = false) => {
    const script = path.join(root, 'scripts', scriptName);
    const invocation = escaped ? ['-File', driver, '-DeployScript', script] : ['-File', script, '-SkipBuild'];
    return spawnSync(executable, ['-NoProfile', '-ExecutionPolicy', 'Bypass', ...invocation], {
      cwd: path.dirname(root), encoding: 'utf8',
    });
  };
  let cases = 0;
  try {
    const setup = path.join(path.dirname(driver), runtimeSetupPath);
    fs.mkdirSync(path.dirname(setup), { recursive: true });
    fs.copyFileSync(path.join(projectRoot, 'scripts', runtimeSetupPath), setup);
    fs.writeFileSync(driver, `param([string]$DeployScript)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '${runtimeSetupPath}')
$command = Get-WindowsPowerShellCheckCommand $DeployScript -SkipBuild
powershell -NoProfile -ExecutionPolicy Bypass -Command $command
exit $LASTEXITCODE
`);
    for (const executable of executables) {
      let plain;
      for (const [name, checkout, hasSibling] of [
        ['plain', 'checkout', false],
        ['literal-only', 'checkout [x]', false],
        ['matching-sibling', 'checkout [x]', true],
      ]) {
        const parent = path.join(fixture, executable, name);
        const intended = path.join(parent, checkout);
        const sibling = path.join(parent, 'checkout x');
        for (const root of [intended, ...(hasSibling ? [sibling] : [])]) {
          const dist = path.join(root, 'frontend', 'dist');
          fs.mkdirSync(path.join(dist, 'assets'), { recursive: true });
          fs.mkdirSync(path.join(root, 'scripts'));
          fs.mkdirSync(path.join(root, 'dashboard'));
          const target = path.join(root, 'dashboard');
          assert(fs.realpathSync(target) === target && target.startsWith(fixture + path.sep),
            'Synthetic deployment target must be a physical child of the fixture.');
          fs.writeFileSync(path.join(root, marker), root === intended ? 'prior frontend' : 'prior sibling');
          fs.writeFileSync(path.join(dist, 'index.html'), root === intended ? built : 'different sibling build');
          for (const dir of [dist, target]) {
            fs.mkdirSync(path.join(dir, 'assets'), { recursive: true });
            fs.writeFileSync(path.join(dir, 'favicon.svg'), '<svg/>');
          }
          for (const check of ['interfaces', 'bundle_budget']) {
            fs.writeFileSync(path.join(root, 'scripts', 'regression_frontend_' + check + '.mjs'), 'process.exit(0);');
          }
          fs.writeFileSync(path.join(dist, asset), 'export const fixture = true;');
          fs.copyFileSync(path.join(projectRoot, 'scripts', scriptName), path.join(root, 'scripts', scriptName));
        }
        let result = deploy(executable, intended);
        if (windows && executable === 'pwsh' && result.error?.code === 'ENOENT') break;
        if (windows && executable === 'powershell' && hasSibling) {
          assert(result.status === 1 && result.stderr.includes('PowerShell selected a different deployment script than requested'),
            result.stderr || result.stdout);
          assert(fs.readFileSync(path.join(intended, marker), 'utf8') === 'prior frontend'
            && fs.readFileSync(path.join(sibling, marker), 'utf8') === 'prior sibling',
          'A mismatched Windows PowerShell command must fail before either checkout changes.');
          cases += 1;
          result = deploy(executable, intended, true);
        }
        assert(result.status === 0, `Frontend deploy fixture failed: ${result.stderr || result.stdout || result.error}`);
        assert(fs.readFileSync(path.join(intended, marker), 'utf8') === built, 'Deploy must update the selected checkout.');
        assert(fs.readFileSync(path.join(intended, 'dashboard', asset), 'utf8') === 'export const fixture = true;',
          'Deploy must copy assets with literal file names.');
        if (hasSibling) assert(fs.readFileSync(path.join(sibling, marker), 'utf8') === 'prior sibling',
          'Deploy must preserve a sibling checkout that matches the original wildcard spelling.');
        if (name === 'plain') plain = intended;
        cases += 1;
      }
      if (!plain) continue;
      for (const [name, relativeDir, linked] of [
        ['missing-dist', 'frontend/dist', false],
        ['linked-dist', 'frontend/dist', true],
        ['linked-target', 'dashboard', true],
      ]) {
        const root = path.join(fixture, executable, name, 'checkout');
        const excluded = path.join(plain, relativeDir);
        fs.cpSync(plain, root, { recursive: true, filter: (source) => source !== excluded });
        if (linked) {
          const peer = path.join(path.dirname(root), 'peer');
          fs.mkdirSync(peer);
          fs.writeFileSync(path.join(peer, 'index.html'), 'peer sentinel');
          fs.symlinkSync(peer, path.join(root, relativeDir), windows ? 'junction' : 'dir');
        }
        const result = deploy(executable, root);
        const expected = linked ? 'Refusing to use linked deployment path' : 'frontend/dist does not exist';
        assert(result.status === 1 && result.stderr.includes(expected), result.stderr || result.stdout);
        const sentinel = relativeDir === 'dashboard' ? 'peer sentinel' : built;
        assert(fs.readFileSync(path.join(root, marker), 'utf8') === sentinel,
          'Deploy must preserve the existing frontend when a deployment directory is missing or linked.');
        cases += 1;
      }
    }
  } finally {
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label: 'Frontend deployment path ownership', cases };
}

function checkReleaseBackupPaths() {
  const label = 'Release backup path ownership';
  if (process.platform !== 'win32') return { label, cases: 0 };
  const fixture = createTemporaryFixture('release-backup-');
  const driver = path.join(fixture, 'driver.ps1');
  const python = path.join(fixture, "fixture Python 'owner'.ps1");
  const trace = path.join(fixture, 'trace.txt');
  const netstat = path.join(fixture, 'netstat.cmd');
  const envPathKey = Object.keys(process.env).find((key) => key.toLowerCase() === 'path') ?? 'Path';
  const windowsPowerShell = path.join(process.env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  const backup = 'verify_local_backup.ps1';
  let cases = 0;
  try {
    fs.writeFileSync(netstat, '@echo off\r\necho TCP 127.0.0.1:8765 0.0.0.0:0 LISTENING 424242\r\nexit /b 7\r\n');
    fs.writeFileSync(python, `
if ($args[0] -eq '-c') {
    Add-Content -LiteralPath $env:ABCD_TEST_RELEASE_TRACE -Value "backup-source:$($args[3])"
    exit 31
}
$global:LASTEXITCODE = 0
`);
    fs.writeFileSync(driver, `
$ErrorActionPreference = 'Stop'
function global:npm { $global:LASTEXITCODE = 0 }
function global:node { $global:LASTEXITCODE = 0 }
function global:git { 'fixture-revision'; $global:LASTEXITCODE = 0 }
if ($env:ABCD_TEST_RELEASE_MODE -eq 'skip-drill') {
    if ((Get-Command netstat).Source -ne $env:ABCD_TEST_RELEASE_NETSTAT) { throw 'Refusing to use the host netstat' }
} else {
    function global:netstat {
        if ($env:ABCD_TEST_RELEASE_MODE -ne 'backup') { throw 'fixture listener boundary' }
    }
}
function global:Invoke-WebRequest { throw 'fixture HTTP is disabled' }
function global:powershell {
    & $env:ABCD_TEST_RELEASE_WINDOWS_PS @args
    Write-Host "fixture-child-exit:$LASTEXITCODE"
}
$entry = $env:ABCD_TEST_RELEASE_ENTRY
if ($PSVersionTable.PSVersion.Major -lt 6) { $entry = [WildcardPattern]::Escape($entry) }
if ($env:ABCD_TEST_RELEASE_MODE -eq 'backup') {
    & $entry -Python $env:ABCD_TEST_RELEASE_PYTHON
} else {
    & $entry -Python $env:ABCD_TEST_RELEASE_PYTHON -Publish -Receipt fixture.json -AllowRestoreDrill -SkipGitCleanCheck -SkipVisual -SkipRestoreDrill:($env:ABCD_TEST_RELEASE_MODE -eq 'skip-drill')
}
`);
    for (const engine of [windowsPowerShell, 'pwsh']) {
      const parent = path.join(fixture, path.basename(engine));
      const intended = path.join(parent, 'checkout [x]');
      const sibling = path.join(parent, 'checkout x');
      const copyScript = (root, file) => {
        fs.copyFileSync(path.join(projectRoot, 'scripts', file), path.join(root, 'scripts', file));
      };
      for (const [root, owner] of [[intended, 'intended'], [sibling, 'sibling']]) {
        const scripts = path.join(root, 'scripts');
        fs.mkdirSync(path.join(scripts, 'lib'), { recursive: true });
        for (const file of [...validationHelpers, portListenersPath, 'release_check.ps1', 'create_local_backup.ps1']) copyScript(root, file);
        for (const file of ['regression_powershell_script_syntax.ps1', 'deploy_frontend.ps1', 'build_frontend.ps1']) {
          fs.writeFileSync(path.join(scripts, file), 'exit 0');
        }
        fs.writeFileSync(path.join(scripts, 'restart_dashboard_server.ps1'), `param([switch]$StopOnly, [string]$PythonPath)
if (-not $StopOnly -and $PythonPath -cne $env:ABCD_TEST_RELEASE_PYTHON) { throw 'Wrong restart interpreter' }
$action = if ($StopOnly) { 'stop' } else { 'restart' }
cmd.exe /d /c exit 17
Add-Content -LiteralPath $env:ABCD_TEST_RELEASE_TRACE -Value "$action=${owner}"
`);
        fs.writeFileSync(path.join(scripts, backup), `param([string]$Python)
if ($Python -cne $env:ABCD_TEST_RELEASE_PYTHON) { throw 'Wrong backup interpreter' }
Add-Content -LiteralPath $env:ABCD_TEST_RELEASE_TRACE -Value 'verify=${owner}'
exit 23
`);
      }
      for (const [mode, actions, expected] of [
        ['failed-drill', ['stop=intended', 'verify=intended', 'restart=intended'], 'Full workspace backup restore drill failed'],
        ['skip-drill', ['restart=intended'], 'Could not read TCP listeners (netstat exit code 7)'],
        ['backup', [`backup-source:${intended}`], 'Full workspace backup staging failed'],
      ]) {
        if (mode === 'backup') for (const root of [intended, sibling]) copyScript(root, backup);
        const entry = path.join(intended, 'scripts', mode === 'backup' ? backup : 'release_check.ps1');
        fs.writeFileSync(trace, '');
        const command = '& $(if ($PSVersionTable.PSVersion.Major -lt 6) { [WildcardPattern]::Escape($env:ABCD_TEST_RELEASE_DRIVER) } else { $env:ABCD_TEST_RELEASE_DRIVER })';
        const result = spawnSync(engine, ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', command], {
          cwd: parent, encoding: 'utf8', timeout: 20000,
          env: { ...process.env, [envPathKey]: fixture + path.delimiter + process.env[envPathKey],
            ABCD_TEST_RELEASE_NETSTAT: netstat, ABCD_TEST_RELEASE_ENTRY: entry, ABCD_TEST_RELEASE_DRIVER: driver,
            ABCD_TEST_RELEASE_MODE: mode, ABCD_TEST_RELEASE_TRACE: trace, ABCD_TEST_RELEASE_PYTHON: python,
            ABCD_TEST_RELEASE_WINDOWS_PS: windowsPowerShell },
        });
        if (engine === 'pwsh' && result.error?.code === 'ENOENT') break;
        const output = result.stdout + result.stderr;
        assert(result.status === 1 && output.includes(expected), output || String(result.error));
        if (mode === 'failed-drill') assert(output.includes('fixture-child-exit:23'), output);
        deepEqual(fs.readFileSync(trace, 'utf8').trim().split(/\r?\n/), actions, output);
        cases += 1;
      }
    }
  } finally {
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label, cases };
}

function checkPortListenerDiscovery() {
  const label = 'Shared TCP listener discovery';
  if (process.platform !== 'win32') return { label, cases: 0 };
  const fixture = createTemporaryFixture('port-discovery-');
  const scripts = path.join(fixture, 'checkout [x]', 'scripts');
  const netstat = path.join(fixture, 'netstat.cmd');
  const envPathKey = Object.keys(process.env).find((key) => key.toLowerCase() === 'path') ?? 'Path';
  let cases = 0;
  try {
    fs.mkdirSync(path.join(scripts, 'lib'), { recursive: true });
    for (const file of [...validationHelpers, portListenersPath, 'restart_dashboard_server.ps1', 'create_local_backup.ps1', 'start_douyin_bridge.ps1']) {
      fs.copyFileSync(path.join(projectRoot, 'scripts', file), path.join(scripts, file));
    }
    fs.writeFileSync(netstat, [
      '@echo off',
      'echo   TCP   0.0.0.0:49167      0.0.0.0:0         LISTENING       29',
      'echo   TCP   [::]:49167         [::]:0            LISTENING       17',
      'echo   TCP   127.0.0.1:49167    0.0.0.0:0         LISTENING       29',
      'echo   TCP   127.0.0.1:49167    0.0.0.0:0         LISTENING       0',
      'echo   TCP   127.0.0.1:49167    127.0.0.1:30000   ESTABLISHED     1',
      'echo   TCP   127.0.0.1:49168    127.0.0.1:49167   LISTENING       2',
      'echo   UDP   127.0.0.1:49167    *:*                              3',
      'exit /b %ABCD_TEST_NETSTAT_EXIT%',
    ].join('\r\n'));
    const command = `
$ErrorActionPreference = 'Stop'
if ((Get-Command netstat).Source -ne $env:ABCD_TEST_NETSTAT) { throw 'Refusing to use the host netstat' }
function global:Stop-Process { throw 'Refusing to stop any process' }
function global:Start-Process { throw 'Refusing to launch any process' }
$entry = $env:ABCD_TEST_PORT_ENTRY
if ($PSVersionTable.PSVersion.Major -lt 6) { $entry = [WildcardPattern]::Escape($entry) }
switch ($env:ABCD_TEST_PORT_MODE) {
    'bridge' { & $entry -Port 49167 -NodePath $env:ABCD_TEST_PORT_NODE }
    'restart' {
        Remove-Item -LiteralPath Env:USERPROFILE -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath Env:PYTHON -ErrorAction SilentlyContinue
        & $entry -Port 49167 -StopOnly
    }
    'backup' { & $entry -ServicePort 49167 }
}
`;
    for (const engine of ['powershell', 'pwsh']) {
      for (const [mode, entry, exit, expected] of [
        ['bridge', 'start_douyin_bridge.ps1', '0', null],
        ['backup', 'create_local_backup.ps1', '0', '17, 29'],
        ['restart', 'restart_dashboard_server.ps1', '7', 'Could not read TCP listeners (netstat exit code 7)'],
        ['backup', 'create_local_backup.ps1', '7', 'Could not read TCP listeners (netstat exit code 7)'],
        ['bridge', 'start_douyin_bridge.ps1', '7', 'Could not read TCP listeners (netstat exit code 7)'],
      ]) {
        const result = spawnSync(engine, ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', command], {
          cwd: fixture, encoding: 'utf8', timeout: 15000, windowsHide: true,
          env: { ...process.env, [envPathKey]: fixture + path.delimiter + process.env[envPathKey],
            ABCD_TEST_NETSTAT: netstat, ABCD_TEST_NETSTAT_EXIT: exit, ABCD_TEST_PORT_MODE: mode,
            ABCD_TEST_PORT_ENTRY: path.join(scripts, entry), ABCD_TEST_PORT_NODE: process.execPath },
        });
        if (engine === 'pwsh' && result.error?.code === 'ENOENT') break;
        if (expected) {
          assert(result.status === 1 && result.stderr.includes(expected), result.stderr || result.stdout || String(result.error));
        } else {
          assert(result.status === 0, result.stderr || String(result.error));
          deepEqual(JSON.parse(result.stdout), {
            port: 49167, pid: 17, status: 'already-running', url: 'http://127.0.0.1:49167/status',
          });
        }
        cases += 1;
      }
    }
  } finally {
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label, cases };
}

function checkDashboardRestartInvocation() {
  const label = 'Dashboard restart process arguments and directory';
  if (process.platform !== 'win32') return { label, cases: 0 };
  const fixture = createTemporaryFixture('restart-arguments-');
  const root = path.join(fixture, "checkout [x] 'owner'");
  const sibling = path.join(fixture, "checkout x 'owner'");
  const scriptName = 'restart_dashboard_server.ps1';
  const entry = path.join(root, 'scripts', scriptName);
  const dashboard = path.join(root, 'dashboard_server.py');
  const marker = path.join(fixture, 'argv.json');
  const probe = path.join(fixture, 'interpreter.txt');
  const nodeDirectory = fs.realpathSync(path.dirname(process.execPath));
  const interpreterDirectories = ['interpreter [x]', 'interpreter x'].map((name) => path.join(fixture, name));
  const interpreter = path.join(interpreterDirectories[0], path.basename(process.execPath));
  const stderr = path.join(fixture, 'child.err');
  let cases = 0;
  try {
    fs.mkdirSync(path.dirname(entry), { recursive: true });
    fs.mkdirSync(path.join(sibling, 'scripts'), { recursive: true });
    fs.copyFileSync(path.join(projectRoot, 'scripts', scriptName), entry);
    fs.mkdirSync(path.join(root, 'scripts', 'lib'));
    for (const file of [portListenersPath, pythonResolverPath]) {
      fs.copyFileSync(path.join(projectRoot, 'scripts', file), path.join(root, 'scripts', file));
    }
    fs.writeFileSync(path.join(sibling, 'scripts', scriptName), "throw 'Unexpected sibling restart'");
    fs.writeFileSync(path.join(root, 'package.json'), '{"type":"commonjs"}');
    // Both junctions point at the same Node installation, but process.execPath identifies the launch path.
    for (const directory of interpreterDirectories) fs.symlinkSync(nodeDirectory, directory, 'junction');
    fs.writeFileSync(path.join(root, 'runtime_dependencies.py'),
      "require('node:fs').writeFileSync(process.env.ABCD_TEST_RESTART_PROBE, process.execPath);");
    fs.writeFileSync(dashboard, `require('node:fs').writeFileSync(process.env.ABCD_TEST_RESTART_MARKER,
      JSON.stringify({ argv: process.argv.slice(1), cwd: process.cwd(), pid: process.pid, execPath: process.execPath }));`);
    const command = `
$ErrorActionPreference = 'Stop'
$global:listenerScans = 0
function global:netstat {
    if ($env:ABCD_TEST_RESTART_MODE -eq 'stale' -or $env:ABCD_TEST_RESTART_MODE -like 'old-*') {
        $global:listenerScans++
        $listener = if ($env:ABCD_TEST_RESTART_MODE -eq 'old-replaced' -and $global:listenerScans -gt 1) { 424243 } else { 424242 }
        "TCP 127.0.0.1:49167 0.0.0.0:0 LISTENING $listener"
        if ($env:ABCD_TEST_RESTART_MODE -eq 'old-mixed') { "TCP [::]:49167 [::]:0 LISTENING 424243" }
        return
    }
    if (Test-Path -LiteralPath $env:ABCD_TEST_RESTART_MARKER) {
        $marker = Get-Content -LiteralPath $env:ABCD_TEST_RESTART_MARKER -Raw | ConvertFrom-Json
        $listener = if ($env:ABCD_TEST_RESTART_MODE -eq 'foreign') { 424241 } else { $marker.pid }
        "TCP 127.0.0.1:49167 0.0.0.0:0 LISTENING $listener"
    }
}
function global:Stop-Process {
    param($InputObject,[switch]$Force,$ErrorAction)
    if ($env:ABCD_TEST_RESTART_MODE -eq 'stale' -and @($InputObject).Count -eq 1 -and @($InputObject)[0].Id -eq 424242) { return }
    throw 'Refusing to stop any process'
}
function global:Get-Process {
    param([int[]]$Id,$ErrorAction)
    foreach ($syntheticPid in $Id) {
        if ($syntheticPid -notin @(424242, 424243)) { throw 'Unexpected old listener process' }
        [pscustomobject]@{ Id = $syntheticPid; Handle = 1; HasExited = $false } |
            Add-Member ScriptMethod Dispose {} -PassThru
    }
}
function global:Get-CimInstance {
    param($ClassName,$Filter)
    if ($ClassName -ne 'Win32_Process') { throw 'Unexpected listener provider' }
    if ($Filter -in @('ProcessId = 424242', 'ProcessId = 424243')) {
        $entry = Join-Path $env:ABCD_TEST_RESTART_ROOT 'dashboard_server.py'
        if ($Filter -eq 'ProcessId = 424243') { $entry = $env:ABCD_TEST_RESTART_SIBLING }
        if ($env:ABCD_TEST_RESTART_MODE -eq 'old-relative') { $entry = '.\\dashboard_server.py' }
        $arguments = if ($env:ABCD_TEST_RESTART_MODE -eq 'old-option') { '-c pass "{0}"' -f $entry } else { '"{0}"' -f $entry }
        return [pscustomobject]@{ ProcessId = [int]($Filter -replace '^ProcessId = ', ''); Name = 'python.exe'; CommandLine = '"C:\\Fixture Python\\python.exe" ' + $arguments + ' --port 49167' }
    }
    $marker = Get-Content -LiteralPath $env:ABCD_TEST_RESTART_MARKER -Raw | ConvertFrom-Json
    if ($env:ABCD_TEST_RESTART_MODE -eq 'foreign' -and $Filter -eq 'ProcessId = 424241') {
        return [pscustomobject]@{ ParentProcessId = 424239 }
    }
    if ($Filter -eq "ProcessId = $($marker.pid)") {
        if ($env:ABCD_TEST_RESTART_MODE -eq 'venv') { return [pscustomobject]@{ ParentProcessId = 424240 } }
        if ($env:ABCD_TEST_RESTART_MODE -eq 'query-denied') { throw 'fixture process query denied' }
    }
    throw 'Unexpected listener process query'
}
function global:Invoke-WebRequest {
    if ($env:ABCD_TEST_RESTART_MODE -notin @('stale', 'old-replaced')) { throw 'Unexpected probe' }
    return [pscustomobject]@{ StatusCode=200; Headers=@{'X-ABCD-Restart-State'='idle'} }
}
function global:Start-Sleep {}
function global:Start-Process {
    param($FilePath,$ArgumentList,$WorkingDirectory,$WindowStyle,[switch]$PassThru)
    $root = $env:ABCD_TEST_RESTART_ROOT
    if ($FilePath.Trim('"') -ne $env:ABCD_TEST_RESTART_NODE -or $ArgumentList[0].Trim('"') -ne (Join-Path $root 'dashboard_server.py') -or
        $WorkingDirectory -notin @($root, [WildcardPattern]::Escape($root)) -or $WindowStyle -ne 'Hidden') {
        throw 'Refusing to launch outside the restart fixture'
    }
    $child = Microsoft.PowerShell.Management\\Start-Process -FilePath $FilePath -ArgumentList $ArgumentList -WorkingDirectory $WorkingDirectory -WindowStyle Hidden -PassThru -Wait -RedirectStandardError $env:ABCD_TEST_RESTART_STDERR
    $launcher = if ($env:ABCD_TEST_RESTART_MODE -in @('venv', 'query-denied')) { 424240 } else { $child.Id }
    [pscustomobject]@{ Id = $launcher; HasExited = $env:ABCD_TEST_RESTART_MODE -eq 'exited' }
}
$entry = $env:ABCD_TEST_RESTART_ENTRY
if ($PSVersionTable.PSVersion.Major -lt 6) { $entry = [WildcardPattern]::Escape($entry) }
if ($env:ABCD_TEST_RESTART_MODE -eq 'environment') {
    $env:PYTHON = $env:ABCD_TEST_RESTART_NODE
    $env:BI_PYTHON = 'Refusing to use BI_PYTHON for runtime startup'
    & $entry -Port 49167 -SkipHttpCheck
} else {
    & $entry -PythonPath $env:ABCD_TEST_RESTART_NODE -Port 49167 -SkipHttpCheck
}
`;
    for (const executable of ['powershell', 'pwsh']) {
      fs.rmSync(marker, { force: true });
      fs.rmSync(probe, { force: true });
      const run = (mode) => {
        fs.rmSync(marker, { force: true });
        return spawnSync(executable, ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', command], {
          cwd: fixture, encoding: 'utf8', timeout: 15000, windowsHide: true,
          env: { ...process.env, ABCD_TEST_RESTART_NODE: interpreter, ABCD_TEST_RESTART_ROOT: root,
            ABCD_TEST_RESTART_ENTRY: entry, ABCD_TEST_RESTART_MARKER: marker,
            ABCD_TEST_RESTART_PROBE: probe, ABCD_TEST_RESTART_STDERR: stderr, ABCD_TEST_RESTART_MODE: mode,
            ABCD_TEST_RESTART_SIBLING: path.join(sibling, 'dashboard_server.py') },
        });
      };
      const result = run('direct');
      if (executable === 'pwsh' && result.error?.code === 'ENOENT') break;
      const childError = fs.existsSync(stderr) ? fs.readFileSync(stderr, 'utf8') : '';
      assert(result.status === 0, result.stderr + childError || String(result.error));
      const child = JSON.parse(fs.readFileSync(marker, 'utf8'));
      deepEqual(child.argv, [dashboard, '--host', '127.0.0.1', '--port', '49167']);
      deepEqual(child.cwd, root);
      deepEqual(fs.readFileSync(probe, 'utf8'), interpreter, 'Dependency probe must use the selected interpreter.');
      deepEqual(child.execPath, interpreter, 'Dashboard process must use the selected interpreter.');
      deepEqual(JSON.parse(result.stdout).pid, child.pid);
      const fromEnvironment = run('environment');
      assert(fromEnvironment.status === 0, fromEnvironment.stderr || String(fromEnvironment.error));
      deepEqual(fs.readFileSync(probe, 'utf8'), interpreter);
      deepEqual(JSON.parse(fs.readFileSync(marker, 'utf8')).execPath, interpreter);
      const blocked = run('stale');
      assert(blocked.status === 1 && blocked.stderr.includes('Expected port 49167 to be stopped, found listeners: 424242')
        && !fs.existsSync(marker), blocked.stderr || blocked.stdout || String(blocked.error));
      const venv = run('venv');
      assert(venv.status === 0, venv.stderr || String(venv.error));
      const venvReceipt = JSON.parse(venv.stdout);
      deepEqual(venvReceipt.pid, JSON.parse(fs.readFileSync(marker, 'utf8')).pid);
      deepEqual(venvReceipt.startedProcessId, 424240);
      for (const [mode, message] of [
        ['foreign', 'Listener PID 424241 on port 49167 is not the dashboard process'],
        ['exited', 'exited before its listener on port 49167 was confirmed'],
        ['query-denied', 'fixture process query denied'],
      ]) {
        const rejected = run(mode);
        assert(rejected.status === 1 && rejected.stderr.includes(message), rejected.stderr || rejected.stdout || String(rejected.error));
      }
      for (const [mode, message] of [
        ['old-mixed', 'Refusing to stop PID 424243'],
        ['old-relative', 'Refusing to stop PID 424242'],
        ['old-option', 'Refusing to stop PID 424242'],
        ['old-replaced', 'Listener changed during the restart check'],
      ]) {
        const rejected = run(mode);
        assert(rejected.status === 1 && rejected.stderr.includes(message) && !fs.existsSync(marker),
          rejected.stderr || rejected.stdout || String(rejected.error));
      }
      cases += 11;
    }
  } finally {
    for (const directory of interpreterDirectories) {
      if (fs.lstatSync(directory, { throwIfNoEntry: false })?.isSymbolicLink()) fs.unlinkSync(directory);
    }
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label, cases };
}

function checkNodeSyntaxCoverage() {
  const fixture = createTemporaryFixture('node-syntax-');
  const scripts = path.join(fixture, 'scripts');
  const helper = path.join(scripts, 'lib', 'fixture-helper.mjs');
  const outside = path.join(fixture, 'outside-scripts');
  const scriptName = 'regression_node_script_syntax.mjs';
  const runner = path.join(scripts, scriptName);
  try {
    fs.mkdirSync(path.dirname(helper), { recursive: true });
    fs.mkdirSync(outside);
    fs.copyFileSync(path.join(projectRoot, 'scripts', scriptName), runner);
    fs.copyFileSync(path.join(projectRoot, 'scripts', 'lib', 'source_scan.mjs'), path.join(scripts, 'lib', 'source_scan.mjs'));
    fs.writeFileSync(path.join(scripts, '.mjs'), 'const valid = true;');
    fs.writeFileSync(path.join(scripts, 'ignored.MJS'), 'export const invalid = ;');
    fs.writeFileSync(path.join(outside, 'ignored.mjs'), 'export const invalid = ;');
    fs.symlinkSync(outside, path.join(scripts, 'linked-directory'), process.platform === 'win32' ? 'junction' : 'dir');
    const run = (source) => {
      fs.writeFileSync(helper, source);
      return spawnSync(process.execPath, [runner], { cwd: fixture, encoding: 'utf8' });
    };

    const valid = run('export const valid = true;');
    assert(valid.status === 0, `Node syntax checks must skip linked directories. ${valid.stdout || valid.stderr}`);
    const success = JSON.parse(valid.stdout);
    assert(success.ok && success.checkedCount === 4 && success.findings.length === 0, valid.stdout);

    const invalid = run('export const invalid = ;');
    assert(invalid.status === 1, invalid.stdout || invalid.stderr);
    const failure = JSON.parse(invalid.stdout);
    assert(
      !failure.ok && failure.findings.length === 1 && failure.findings[0].file === 'scripts/lib/fixture-helper.mjs' &&
        failure.findings[0].rule === 'node-script-syntax',
      invalid.stdout,
    );

    // Keep the module URL at its real file while simulating a single-file alias in argv.
    const aliased = spawnSync(process.execPath, [
      '--input-type=module', '--eval', 'await import(process.argv[2]);', '--',
      path.join(outside, 'syntax-alias.mjs'), pathToFileURL(runner).href,
    ], { cwd: outside, encoding: 'utf8' });
    assert(aliased.status === 1, aliased.stdout || aliased.stderr);
    deepEqual(JSON.parse(aliased.stdout), failure);

    fs.writeFileSync(helper, 'export const valid = true;');
    const linkedCheckout = path.join(fixture, 'linked-checkout');
    fs.mkdirSync(linkedCheckout);
    const linkedScripts = path.join(linkedCheckout, 'scripts');
    fs.symlinkSync(scripts, linkedScripts, process.platform === 'win32' ? 'junction' : 'dir');
    const linked = spawnSync(process.execPath, [path.join(linkedScripts, scriptName)], { cwd: fixture, encoding: 'utf8' });
    assert(linked.status === 1 && linked.stderr.includes('Source inventory root must be a physical directory'),
      linked.stdout || linked.stderr);
  } finally {
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label: 'Node syntax coverage under scripts', cases: 4 };
}

function checkFrontendSourceInventory() {
  const fixture = createTemporaryFixture('frontend-source-scan-');
  const source = path.join(fixture, 'frontend', 'src');
  const peer = path.join(fixture, 'peer');
  const localFile = path.join(source, 'nested', 'Local.TSX');
  const extensions = new Set(['.tsx']);
  const runApiGate = (checkout, gate, expectedError) => {
    const scripts = path.join(checkout, 'scripts');
    fs.mkdirSync(path.join(scripts, 'lib'), { recursive: true });
    for (const file of ['lib/source_scan.mjs', 'lib/frontend_api_calls.mjs', gate]) {
      fs.copyFileSync(path.join(projectRoot, 'scripts', file), path.join(scripts, file));
    }
    const result = spawnSync(process.execPath, [path.join(scripts, gate)], { cwd: fixture, encoding: 'utf8' });
    assert(result.status === 1 && expectedError.test(result.stderr), result.stdout || result.stderr);
  };
  try {
    throws(() => walkSourceFiles(source, extensions), { code: 'ENOENT' }, 'A missing source directory must fail the inventory.');
    fs.mkdirSync(path.dirname(localFile), { recursive: true });
    fs.mkdirSync(peer);
    fs.writeFileSync(localFile, 'export const Local = <button type="button">Local</button>;');
    fs.writeFileSync(path.join(peer, 'Peer.tsx'), 'export const Outside = <button>Peer</button>;');
    fs.symlinkSync(peer, path.join(source, 'linked-peer'), process.platform === 'win32' ? 'junction' : 'dir');
    deepEqual(walkSourceFiles(source, extensions), [localFile], 'Only physical files in the source tree are inventoried.');
    const apiFile = path.join(source, 'api.ts');
    const domainFile = path.join(source, 'fixtureApi.ts');
    runApiGate(fixture, 'regression_frontend_api_routes.mjs', /Frontend API module must be a physical file.*api\.ts/);
    for (const file of [apiFile, domainFile, path.join(source, 'nested', 'nestedApi.ts')]) {
      fs.writeFileSync(file, 'export {};');
    }
    deepEqual(listFrontendApiFiles(source), [apiFile, domainFile], 'Only physical top-level API module names are selected.');
    runApiGate(fixture, 'regression_frontend_api_usage.mjs', /Frontend API module must be a physical file.*apiClient\.ts/);
    fs.writeFileSync(path.join(source, 'apiClient.ts'), 'export {};');
    deepEqual(listFrontendApiFiles(source), [apiFile, domainFile], 'API infrastructure stays out of the route inventory.');
    runApiGate(fixture, 'regression_frontend_api_usage.mjs', /Frontend API module must be a physical file.*apiResponse\.ts/);

    const invalidApi = path.join(source, 'invalidApi.ts');
    fs.mkdirSync(invalidApi);
    throws(() => listFrontendApiFiles(source), /Frontend API module must be a physical file/);

    const linkedCheckout = path.join(fixture, 'linked-checkout');
    const linkedRoot = path.join(linkedCheckout, 'frontend', 'src');
    fs.mkdirSync(path.dirname(linkedRoot), { recursive: true });
    fs.symlinkSync(peer, linkedRoot, process.platform === 'win32' ? 'junction' : 'dir');
    const rootError = /Source inventory root must be a physical directory/;
    throws(() => walkSourceFiles(linkedRoot, extensions), rootError);
    for (const gate of ['regression_frontend_api_routes.mjs', 'regression_frontend_api_usage.mjs']) {
      runApiGate(linkedCheckout, gate, rootError);
    }
  } finally {
    fs.rmSync(fixture, { recursive: true, force: true });
  }
  return { label: 'Frontend source inventory ownership', cases: 10 };
}

const regressionPath = path.join(projectRoot, 'scripts', 'run_regression_checks.ps1');
import { fixtureUrl } from './lib/fixture_url.mjs';

for (const target of ['', 'http://localhost:8765', 'http://127.0.0.1:8765/', 'http://127.0.0.1:70000',
  'http://127.0.0.1:24560/dashboard', 'http://example.com:21000']) {
  let rejected = false;
  try { fixtureUrl(target); } catch { rejected = true; }
  assert(rejected, 'Unexpected UI regression target accepted');
}
assert(fixtureUrl('http://127.0.0.1:21000') === 'http://127.0.0.1:21000/', 'Synthetic port required');
const regression = checkLabels(
  regressionPath,
  /Write-Host "\[(?<step>\d+)\/(?<total>\d+)\][^"]*"/g,
  'run_regression_checks.ps1',
);

const qualityPath = path.join(projectRoot, 'scripts', 'run_quality_checks.ps1');
const quality = checkLabels(
  qualityPath,
  /Write-Host "\[quality (?<step>\d+)\/(?<total>\d+)\][^"]*"/g,
  'run_quality_checks.ps1',
);
const qualityRuntimePipeline = checkQualityRuntimePipeline(qualityPath);
const preflightPath = path.join(projectRoot, 'scripts', 'run_preflight_checks.ps1');
const preflightParameterForwarding = checkPreflightParameterForwarding(preflightPath);
const preflightAutoScope = checkPreflightAutoScope(preflightPath);
const preflightConfigScope = checkPreflightConfigScope(preflightPath);
const preflightGitPaths = checkPreflightGitPaths(preflightPath);

console.log(JSON.stringify({
  ok: true,
  checked: [regression, quality, qualityRuntimePipeline, preflightParameterForwarding, preflightAutoScope, preflightConfigScope, preflightGitPaths, checkSharedPythonResolution(), checkPythonResolverFallback(), checkNodePythonForwarding(), checkRuntimeRegressionSelection(regressionPath), checkPowerShellSyntaxCoverage(), checkFrontendDeploymentPaths(), checkReleaseBackupPaths(), checkPortListenerDiscovery(), checkDashboardRestartInvocation(), checkNodeSyntaxCoverage(), checkFrontendSourceInventory()],
}, null, 2));
