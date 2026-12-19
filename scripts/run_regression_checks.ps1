param(
    [switch]$DualUi,
    [string]$Python = $env:BI_PYTHON,
    [string]$RuntimeCheck
)

$ErrorActionPreference = "Stop"
$runtimeSetup = Join-Path $PSScriptRoot "lib\initialize_check_runtime.ps1"
if ($PSVersionTable.PSVersion.Major -lt 6) {
    $runtimeSetup = [System.Management.Automation.WildcardPattern]::Escape($runtimeSetup)
}
. $runtimeSetup

$Python = & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "lib\resolve_check_python.ps1")) -Python $Python

if (-not $RuntimeCheck -and ($env:ABCD_ISOLATED_REGRESSION_ROOT -ne $root.Path -or
    (Split-Path -Leaf (Split-Path -Parent $root.Path)) -ne 'tmp')) {
    & (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "run_isolated_regression.ps1")) -Python $Python -DualUi:$DualUi
    return
}

function Invoke-BiJson {
    param([string[]]$Arguments)
    $output = & $Python (Join-Path $regressionProject "bi_cli.py") @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Regression CLI command failed: $($Arguments -join ' ')`n$($output -join [Environment]::NewLine)"
    }
    return (($output | Out-String).Trim() | ConvertFrom-Json)
}

function Assert-Equal {
    param(
        [object]$Actual,
        [object]$Expected,
        [string]$Message
    )
    if ($Actual -ne $Expected) {
        throw "$Message Expected=[$Expected] Actual=[$Actual]"
    }
}

$runtimeChecks = @(
    "validate-config"
    "scripts\regression_performance_safety.py"
    "scripts\regression_query_concurrency.py"
    "scripts\regression_workspace_registry.py"
    "runtime_dependencies.py"
    "scripts\regression_storage_engine.py"
    "scripts\regression_workspace_database.py"
    "scripts\regression_settings_hierarchy.py"
    "scripts\regression_workspace_request_scope.py"
    "scripts\regression_workspace_roles.py"
    "scripts\regression_workspace_http_roles.py"
    "scripts\regression_web_agent_workspace_http.py"
    "scripts\regression_semantic_units.py"
    "scripts\regression_semantic_query_planner.py"
    "scripts\regression_product_hardening.py"
    "scripts\regression_web_agent_workflow.py"
    "scripts\regression_web_agent_runs.py"
    "scripts\regression_operation_runtime.py"
    "scripts\regression_web_agent_startup.py"
    "scripts\regression_web_agent_sessions.py"
    "scripts\regression_business_knowledge.py"
    "scripts\regression_chart_capabilities.py"
    "scripts\regression_chart_query_shapes.py"
)
$selectedRuntimeCheck = if ($RuntimeCheck) {
    $runtimeChecks | Where-Object { (Split-Path -Leaf $_) -eq $RuntimeCheck }
}
if ($RuntimeCheck -and -not $selectedRuntimeCheck) {
    $available = $runtimeChecks | ForEach-Object { Split-Path -Leaf $_ }
    throw "Unknown runtime check '$RuntimeCheck'. Available checks: $($available -join ', ')"
}

$tmpDir = Join-Path $root "tmp"
New-Item -ItemType Directory -Force $tmpDir | Out-Null

$regressionProject = $null
$previousTemp = $env:TEMP
$previousTmp = $env:TMP
$previousTmpDir = $env:TMPDIR
$regressionFailed = $false
try {
    if (-not $selectedRuntimeCheck -or $selectedRuntimeCheck -eq "validate-config") {
        $fixtureId = [guid]::NewGuid().ToString("N").Substring(0, 16)
        $regressionProject = Join-Path $tmpDir "r-$fixtureId"
        $fixtureJson = & $Python -m scripts.lib.regression_fixtures bootstrap $regressionProject
        if ($LASTEXITCODE -ne 0) {
            throw "Synthetic regression fixture setup failed"
        }
        $fixture = ($fixtureJson | Out-String) | ConvertFrom-Json
    }
    $env:TEMP = $tmpDir
    $env:TMP = $tmpDir
    $env:TMPDIR = $tmpDir


if (-not $selectedRuntimeCheck) {
Write-Host "[1/53] Python, Node, and PowerShell script syntax check"
& $Python scripts/regression_python_script_syntax.py
if ($LASTEXITCODE -ne 0) {
    throw "Python syntax check failed"
}
& $Python scripts\regression_sqlite_helpers.py
if ($LASTEXITCODE -ne 0) {
    throw "Shared SQLite helper regression failed"
}
& $Python scripts\regression_tabular_file_utils.py
if ($LASTEXITCODE -ne 0) {
    throw "Shared tabular file helper regression failed"
}
& $Python scripts\regression_shared_schema_owners.py
if ($LASTEXITCODE -ne 0) {
    throw "Shared schema ownership regression failed"
}
node scripts\regression_node_script_syntax.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Node script syntax check failed"
}
node scripts\regression_shared_script_assertions.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Shared script assertion regression failed"
}
powershell -NoProfile -ExecutionPolicy Bypass -Command (Get-WindowsPowerShellCheckCommand (Join-Path $root "scripts\regression_powershell_script_syntax.ps1"))
if ($LASTEXITCODE -ne 0) {
    throw "PowerShell script syntax check failed"
}
}

Write-Host "[2/53] Config and performance safety validation"
for ($runtimeIndex = 0; $runtimeIndex -lt $runtimeChecks.Count; $runtimeIndex++) {
    $runtimeScript = $runtimeChecks[$runtimeIndex]
    if ($selectedRuntimeCheck -and $selectedRuntimeCheck -ne $runtimeScript) {
        continue
    }

    Write-Host "  [runtime $($runtimeIndex + 1)/$($runtimeChecks.Count)] $runtimeScript"
    if ($runtimeScript -eq "validate-config") {
        $config = Invoke-BiJson @("--json", "validate-config")
        if (-not $config.ok) {
            throw "validate-config failed"
        }
    } else {
        & $Python $runtimeScript
        if ($LASTEXITCODE -ne 0) {
            throw "Runtime regression failed: $runtimeScript (exit code $LASTEXITCODE)"
        }
    }
}

if (-not $selectedRuntimeCheck) {
Write-Host "[3/53] Frontend top-level dependency versions should be pinned"
node scripts\regression_frontend_dependency_pins.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend dependency pin regression failed"
}

Write-Host "[4/53] Frontend build configuration should stay strict and deployable"
node scripts\regression_frontend_build_config.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend build configuration regression failed"
}

Write-Host "[5/53] Frontend browser storage contract should stay explicit"
node scripts\regression_frontend_storage_contract.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend browser storage contract regression failed"
}

Write-Host "[6/53] Frontend global effects should clean up listeners and observers"
node scripts\regression_frontend_global_effects.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend global effects regression failed"
}
node scripts\regression_frontend_request_channels.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend shared request channel regression failed"
}
node scripts\regression_frontend_workspace_scope.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend workspace scope regression failed"
}

Write-Host "[7/53] Frontend panel resize should clean drag listeners on unmount"
node scripts\regression_frontend_panel_resize_cleanup.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend panel resize cleanup regression failed"
}

Write-Host "[8/53] Frontend formula requests should ignore stale responses"
node scripts\regression_frontend_formula_requests.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend formula request lifecycle regression failed"
}

Write-Host "[9/53] Frontend relationship requests should ignore stale responses"
node scripts\regression_frontend_relationship_requests.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend relationship request lifecycle regression failed"
}

Write-Host "[10/53] Frontend panel utility requests should abort on close"
node scripts\regression_frontend_panel_requests.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend panel utility request lifecycle regression failed"
}

Write-Host "[11/53] Frontend table queries should clear stale results"
node scripts\regression_frontend_table_query_lifecycle.mjs --python $Python
if ($LASTEXITCODE -ne 0) {
    throw "Frontend table query lifecycle regression failed"
}

Write-Host "[12/53] Frontend talent requests should ignore stale responses"
node scripts\regression_frontend_talent_requests.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend talent request lifecycle regression failed"
}

Write-Host "[13/53] AI assistant frontend contract should preserve request and action lifecycles"
node scripts\regression_ai_assistant_frontend_contract.mjs
if ($LASTEXITCODE -ne 0) {
    throw "AI assistant frontend contract regression failed"
}
& $Python scripts\regression_web_agent_formula_metric_actions.py
if ($LASTEXITCODE -ne 0) {
    throw "WebAgent formula metric action regression failed"
}
& $Python scripts\regression_web_agent_calculated_field_actions.py
if ($LASTEXITCODE -ne 0) {
    throw "WebAgent calculated field action regression failed"
}
node scripts\regression_ai_assistant_calculated_field_contract.mjs
if ($LASTEXITCODE -ne 0) {
    throw "AI assistant calculated-field frontend contract regression failed"
}
& $Python scripts\regression_web_agent_chart_metric_actions.py
if ($LASTEXITCODE -ne 0) {
    throw "WebAgent dimension plus metric chart action regression failed"
}
& $Python scripts\regression_web_agent_chart_capability_actions.py
if ($LASTEXITCODE -ne 0) {
    throw "WebAgent chart capability action regression failed"
}
node scripts\regression_chart_frontend_matrix.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend chart capability matrix regression failed"
}
& $Python scripts\regression_web_agent_http.py
if ($LASTEXITCODE -ne 0) {
    throw "WebAgent HTTP regression failed"
}
& $Python scripts\regression_web_agent_value_filter_scope.py
if ($LASTEXITCODE -ne 0) {
    throw "WebAgent value filter field scope regression failed"
}
& $Python scripts\regression_web_agent_record_count_action.py
if ($LASTEXITCODE -ne 0) {
    throw "WebAgent record count action regression failed"
}
& $Python scripts\regression_agent_widget_idempotency.py
if ($LASTEXITCODE -ne 0) {
    throw "AI assistant widget idempotency regression failed"
}
& $Python scripts\regression_web_agent_refund_relationship_actions.py
if ($LASTEXITCODE -ne 0) {
    throw "WebAgent composite refund relationship regression failed"
}
& $Python scripts\regression_relationship_composite_scope.py
if ($LASTEXITCODE -ne 0) {
    throw "Composite relationship filter and pre-aggregation regression failed"
}
& $Python scripts\regression_agent_golden_cases.py
if ($LASTEXITCODE -ne 0) {
    throw "AI assistant golden case regression failed"
}
& $Python scripts\regression_relationship_auto_revalidation.py
if ($LASTEXITCODE -ne 0) {
    throw "Relationship auto revalidation regression failed"
}

Write-Host "[14/53] Frontend settings requests should ignore stale responses"
node scripts\regression_frontend_settings_requests.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend settings request lifecycle regression failed"
}

Write-Host "[15/53] Frontend dashboard writes should ignore stale responses"
node scripts\regression_frontend_dashboard_requests.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend dashboard write lifecycle regression failed"
}

Write-Host "[16/53] Frontend source and view writes should ignore stale responses"
node scripts\regression_frontend_source_view_requests.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend source/view write lifecycle regression failed"
}
Write-Host "[17/53] Frontend config actions should ignore stale responses"
node scripts\regression_frontend_config_action_requests.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend config action lifecycle regression failed"
}
Write-Host "[18/53] Frontend metadata apply requests should ignore stale responses"
node scripts\regression_frontend_metadata_apply_requests.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend metadata apply request lifecycle regression failed"
}
Write-Host "[19/53] Frontend API usage should stay centralized"
node scripts\regression_frontend_api_usage.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend API usage regression failed"
}

Write-Host "[20/53] Frontend API references should match dashboard server routes"
node scripts\regression_frontend_api_routes.mjs --python $Python
if ($LASTEXITCODE -ne 0) {
    throw "Frontend API route reference regression failed"
}

Write-Host "[21/53] Frontend product follow-ups should keep their interaction contracts"
node scripts\regression_frontend_product_followups.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend product follow-up regression failed"
}

Write-Host "[22/53] Project hygiene should keep generated and bulky files ignored"
node scripts\regression_project_hygiene.mjs --python $Python
if ($LASTEXITCODE -ne 0) {
    throw "Project hygiene regression failed"
}

Write-Host "[23/53] Frontend source size should stay within maintainability budget"
node scripts\regression_frontend_source_budget.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend source size budget regression failed"
}

Write-Host "[24/53] Frontend TypeScript hygiene should guard syntax and module boundaries"
node scripts\regression_frontend_type_hygiene.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend TypeScript hygiene regression failed"
}

Write-Host "[25/53] Frontend should avoid native browser dialogs"
node scripts\regression_frontend_native_dialogs.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend native dialog regression failed"
}

Write-Host "[26/53] Frontend native buttons and tabs should expose type and accessibility semantics"
node scripts\regression_frontend_native_button_a11y.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend native button accessibility regression failed"
}

Write-Host "[27/53] Frontend close icon buttons should be accessible"
node scripts\regression_frontend_close_button_a11y.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend close button accessibility regression failed"
}

Write-Host "[28/53] Frontend dialogs should expose accessibility semantics"
node scripts\regression_frontend_dialog_a11y.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend dialog accessibility regression failed"
}

Write-Host "[29/53] Frontend widget action icon buttons should be accessible"
node scripts\regression_frontend_widget_action_a11y.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend widget action accessibility regression failed"
}

Write-Host "[30/53] Frontend filter delete icon buttons should be accessible"
node scripts\regression_frontend_filter_delete_a11y.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend filter delete accessibility regression failed"
}

Write-Host "[31/53] Frontend self-closing icon buttons should be accessible"
node scripts\regression_frontend_icon_button_a11y.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend icon button accessibility regression failed"
}

Write-Host "[32/53] Frontend hooks should stay before App early returns"
node scripts\regression_frontend_hook_order.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend hook order regression failed"
}

Write-Host "[33/53] Visual checks should report failures and keep scenario coverage"
node scripts\regression_visual_check_reporting.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Visual check failure reporting regression failed"
}
node scripts\regression_visual_scenario_coverage.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Visual check scenario coverage regression failed"
}

Write-Host "[34/53] Theme visual checks should keep hover interaction coverage"
node scripts\regression_theme_visual_interactions.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Theme visual interaction coverage regression failed"
}

Write-Host "[35/53] Quality script step labels should stay sequential"
powershell -NoProfile -ExecutionPolicy Bypass -Command (Get-WindowsPowerShellCheckCommand (Join-Path $root "scripts\regression_restart_dashboard_server.ps1"))
if ($LASTEXITCODE -ne 0) { throw "Restart safety regression failed" }
& $Python scripts\regression_workspace_bootstrap.py
if ($LASTEXITCODE -ne 0) { throw "workspace_bootstrap regression failed" }
& $Python scripts\regression_planning_efficiency.py
if ($LASTEXITCODE -ne 0) { throw "planning_efficiency regression failed" }
& $Python scripts\regression_field_equivalence.py
if ($LASTEXITCODE -ne 0) { throw "field_equivalence regression failed" }
& $Python scripts\regression_grouped_import.py
if ($LASTEXITCODE -ne 0) { throw "grouped_import regression failed" }
& $Python scripts\regression_trade_reconciliation.py
if ($LASTEXITCODE -ne 0) { throw "trade_reconciliation regression failed" }
& $Python scripts\regression_trade_history.py
if ($LASTEXITCODE -ne 0) { throw "trade_history regression failed" }
& $Python scripts\regression_business_templates.py
if ($LASTEXITCODE -ne 0) { throw "business_templates regression failed" }
& $Python scripts\regression_apparel_metrics.py
if ($LASTEXITCODE -ne 0) { throw "apparel_metrics regression failed" }
& $Python scripts\regression_apparel_review_plan.py
if ($LASTEXITCODE -ne 0) { throw "apparel_review_plan regression failed" }
& $Python scripts\regression_validation_receipts.py
if ($LASTEXITCODE -ne 0) { throw "validation_receipts regression failed" }
node scripts\regression_quality_step_labels.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Quality script step label regression failed"
}

Write-Host "[36/53] Documentation references and CLI coverage should stay valid"
node scripts\regression_documented_script_references.mjs --python $Python
if ($LASTEXITCODE -ne 0) {
    throw "Documentation integrity regression failed"
}

Write-Host "[37/53] Frontend initial theme bootstrap should stay deterministic"
node scripts\regression_frontend_theme_bootstrap.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend theme bootstrap regression failed"
}

Write-Host "[38/53] Frontend first-paint theme fallback should avoid white flash"
node scripts\regression_frontend_theme_no_white_bootstrap.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend no-white theme fallback regression failed"
}

Write-Host "[39/53] Theme token mappings should stay in sync"
node scripts\regression_theme_token_mapping.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Theme token mapping regression failed"
}

Write-Host "[40/53] System theme palette defaults should migrate"
& $Python scripts\regression_theme_palettes.py
if ($LASTEXITCODE -ne 0) {
    throw "Theme palette default migration regression failed"
}

Write-Host "[41/53] Theme palette visibility should hide disabled custom themes"
& $Python scripts\regression_theme_palette_visibility.py
if ($LASTEXITCODE -ne 0) {
    throw "Theme palette visibility regression failed"
}

Write-Host "[42/53] Frontend TypeScript and Vite build"
& (Get-CheckScriptInvocationPath (Join-Path $PSScriptRoot "build_frontend.ps1"))
if ($LASTEXITCODE -ne 0) { throw "Frontend build failed" }
node scripts\regression_frontend_interfaces.mjs
if ($LASTEXITCODE -ne 0) { throw "Dual UI bundle regression failed" }

Write-Host "[43/53] Frontend workspace boundaries and bundle size should stay within budget"
node scripts\regression_frontend_workflow_workspace.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend workflow workspace regression failed"
}
node scripts\regression_frontend_view_workspace.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend view workspace regression failed"
}
node scripts\regression_frontend_lazy_workspaces.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend lazy workspace regression failed"
}
node scripts\regression_frontend_bundle_budget.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend bundle budget regression failed"
}

Write-Host "[44/53] Frontend colors should use theme variables"
node scripts\css_duplicate_audit.mjs --check
if ($LASTEXITCODE -ne 0) {
    throw "Frontend duplicate CSS declaration regression failed"
}
node scripts\css_domain_audit.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend CSS domain audit failed"
}
node scripts\audit_hardcoded_colors.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend hardcoded color audit failed"
}

Write-Host "[45/53] Frontend CSS hygiene should keep visual overrides bounded"
node scripts\regression_frontend_css_hygiene.mjs
if ($LASTEXITCODE -ne 0) {
    throw "Frontend CSS hygiene regression failed"
}

Write-Host "[46/53] System status contract should expose top-level ok"
& $Python scripts\regression_system_status_contract.py --fixture-root $regressionProject
if ($LASTEXITCODE -ne 0) {
    throw "System status contract regression failed"
}

Write-Host "[47/53] Config export should redact connector secrets and preserve local values on apply"
& $Python scripts\regression_connector_secrets.py
if ($LASTEXITCODE -ne 0) {
    throw "Connector secret redaction regression failed"
}

Write-Host "[48/53] Frontend/API payloads should not expose local credentials"
& $Python scripts\regression_frontend_secret_leaks.py
if ($LASTEXITCODE -ne 0) {
    throw "Frontend/API secret leak regression failed"
}

Write-Host "[49/53] File connectors should reject paths outside allowed directories"
& $Python scripts\regression_connector_file_paths.py
if ($LASTEXITCODE -ne 0) {
    throw "Connector file path boundary regression failed"
}

Write-Host "[50/53] Import merge regression: partial-empty unique keys still match"
$importDb = $fixture.database
$afterSaleFile = $fixture.workbook
$createResult = Invoke-BiJson @("--db", $importDb, "--json", "import-file", $afterSaleFile, "--mode", "create")
$tableKey = [string]$createResult.importResult.tableKey
Assert-Equal $createResult.importResult.importedRows 401 "after-sale create imported row count mismatch."
Assert-Equal $createResult.importResult.afterRows 401 "after-sale create table row count mismatch."

$createdTable = Invoke-BiJson @("--db", $importDb, "--json", "inspect-table", $tableKey)
$columns = @($createdTable.columns)
$uniqueColumnIndexes = @(0, 2, 1, 37, 39, 38, 40, 23, 21)
$uniqueArgs = @()
foreach ($index in $uniqueColumnIndexes) {
    if ($columns.Count -le $index) {
        throw "Regression source table has fewer columns than expected."
    }
    $uniqueArgs += @("--unique-field", [string]$columns[$index])
}
$mergeBaseArgs = @("--db", $importDb, "--json", "import-file", $afterSaleFile, "--mode", "merge", "--table", $tableKey, "--conflict-rule", "overwrite") + $uniqueArgs
$mergeOnce = Invoke-BiJson $mergeBaseArgs
$mergeTwice = Invoke-BiJson $mergeBaseArgs
Assert-Equal $mergeOnce.importResult.insertedRows 0 "first repeated merge inserted rows."
Assert-Equal $mergeOnce.importResult.overwrittenRows 401 "first repeated merge overwrite count mismatch."
Assert-Equal $mergeOnce.importResult.afterRows 401 "first repeated merge final row count mismatch."
Assert-Equal $mergeOnce.importResult.emptyKeyRows 0 "partial-empty unique keys should not be treated as empty keys."
Assert-Equal $mergeOnce.importResult.partialEmptyKeyRows 244 "first repeated merge partial-empty unique key count mismatch."
Assert-Equal $mergeTwice.importResult.insertedRows 0 "second repeated merge inserted rows."
Assert-Equal $mergeTwice.importResult.overwrittenRows 401 "second repeated merge overwrite count mismatch."
Assert-Equal $mergeTwice.importResult.afterRows 401 "second repeated merge final row count mismatch."
Assert-Equal $mergeTwice.importResult.emptyKeyRows 0 "second repeated merge empty key count mismatch."
Assert-Equal $mergeTwice.importResult.partialEmptyKeyRows 244 "second repeated merge partial-empty unique key count mismatch."

Write-Host "[51/53] Import job log deletion should not touch business rows"
$jobsBeforeDelete = Invoke-BiJson @("--db", $importDb, "--json", "list-import-jobs", "--limit", "1000")
$jobToDelete = @($jobsBeforeDelete.importJobs | Select-Object -First 1)
if ($jobToDelete.Count -eq 0) {
    throw "Expected import job log in temp DB."
}
$tableBeforeJobDelete = Invoke-BiJson @("--db", $importDb, "--json", "inspect-table", $tableKey)
$deleteDryRun = Invoke-BiJson @("--db", $importDb, "--json", "remove-import-job", ([string]$jobToDelete[0].jobKey))
Assert-Equal $deleteDryRun.dryRun $true "remove-import-job should dry-run without --yes."
$deleteResult = Invoke-BiJson @("--db", $importDb, "--json", "remove-import-job", ([string]$jobToDelete[0].jobKey), "--yes")
Assert-Equal $deleteResult.dryRun $false "remove-import-job --yes should execute."
$tableAfterJobDelete = Invoke-BiJson @("--db", $importDb, "--json", "inspect-table", $tableKey)
$jobsAfterDelete = Invoke-BiJson @("--db", $importDb, "--json", "list-import-jobs", "--limit", "1000")
Assert-Equal $tableAfterJobDelete.rows $tableBeforeJobDelete.rows "remove-import-job must not change business row count."
Assert-Equal $jobsAfterDelete.count ($jobsBeforeDelete.count - 1) "remove-import-job should remove exactly one log row."

Write-Host "[52/53] Dashboard starter-widget dedupe regression"
$dashboardKey = "regression-widget-dedupe"
$dashboardResult = Invoke-BiJson @("--db", $importDb, "--json", "add-dashboard", "--id", $dashboardKey, "--name", "回归看板")
Assert-Equal $dashboardResult.addedDashboard $dashboardKey "regression dashboard creation mismatch."
$tables = @(Invoke-BiJson @("--db", $importDb, "--json", "list-tables"))
$sourceTable = @($tables | Select-Object -First 1)
if ($sourceTable.Count -eq 0) {
    throw "Expected at least one table for widget dedupe check."
}
$tableKey = [string]$sourceTable[0].tableKey
$firstAdd = Invoke-BiJson @("--db", $importDb, "--json", "add-recommended-widgets", "--dashboard", $dashboardKey, "--table", $tableKey, "--limit", "4", "--yes")
$secondPlan = Invoke-BiJson @("--db", $importDb, "--json", "add-recommended-widgets", "--dashboard", $dashboardKey, "--table", $tableKey, "--limit", "4")
Assert-Equal $firstAdd.addedCount 4 "first add-recommended-widgets added count mismatch."
Assert-Equal $firstAdd.refreshedPayload $false "temp DB widget write should not refresh frontend payload."
Assert-Equal $secondPlan.plannedCount 0 "second add-recommended-widgets should plan no duplicates."
Assert-Equal $secondPlan.skippedCount 4 "second add-recommended-widgets skipped count mismatch."

Write-Host "[53/53] Temp refresh-data should not update frontend payload"
$refresh = Invoke-BiJson @("--db", $importDb, "--json", "refresh-data")
Assert-Equal @($refresh.refreshed).Count 0 "refresh-data with temp DB should not refresh frontend payload."
}
} catch {
    $regressionFailed = $true
    throw
} finally {
    $env:TEMP = $previousTemp
    $env:TMP = $previousTmp
    $env:TMPDIR = $previousTmpDir
    if ($regressionProject -and -not $env:KEEP_REGRESSION_DB -and (Test-Path -LiteralPath $regressionProject)) {
        try {
            & $Python -m scripts.lib.regression_fixtures cleanup $regressionProject
            if ($LASTEXITCODE -ne 0) {
                throw "Synthetic regression fixture cleanup failed (exit code $LASTEXITCODE)"
            }
        } catch {
            if (-not $regressionFailed) {
                throw
            }
            Write-Warning -WarningAction Continue "$($_.Exception.Message) (fixture: $regressionProject)"
        }
    }
}

if ($selectedRuntimeCheck) {
    Write-Host "Runtime regression check passed: $RuntimeCheck"
} else {
    Write-Host "Regression checks passed."
}
