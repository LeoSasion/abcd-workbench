import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { createRequire } from 'module';
import assert from 'node:assert/strict';
import { compileTypeScriptFixture, createHookFixture } from './lib/typescript_fixture.mjs';
import { createPatternForbidder, createPatternRequirement } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend/src/App.tsx');
const assetPanelPath = path.join(projectRoot, 'frontend/src/AssetPanel.tsx');
const apiPath = path.join(projectRoot, 'frontend/src/api.ts');
const relationshipApiPath = path.join(projectRoot, 'frontend/src/relationshipApi.ts');
const dashboardModelPath = path.join(projectRoot, 'frontend/src/dashboardModel.ts');
const dashboardRelationshipWidgetPath = path.join(projectRoot, 'frontend/src/DashboardRelationshipWidgetCard.tsx');
const dashboardWidgetChromePath = path.join(projectRoot, 'frontend/src/DashboardWidgetCardChrome.tsx');
const dashboardWidgetPropertiesPath = path.join(projectRoot, 'frontend/src/DashboardWidgetPropertiesPanel.tsx');
const themeFinalPath = path.join(projectRoot, 'frontend/src/theme-final.css');
const metadataImpactPath = path.join(projectRoot, 'frontend/src/metadataImpact.ts');
const relationshipGraphPath = path.join(projectRoot, 'frontend/src/RelationshipGraphView.tsx');
const relationshipOverviewCanvasPath = path.join(projectRoot, 'frontend/src/RelationshipOverviewCanvas.tsx');
const relationshipModelCanvasPath = path.join(projectRoot, 'frontend/src/RelationshipModelCanvas.tsx');
const relationshipCanvasModelPath = path.join(projectRoot, 'frontend/src/relationshipCanvasModel.ts');
const relationshipWorkspacePath = path.join(projectRoot, 'frontend/src/RelationshipWorkspace.tsx');
const talentRelationshipSectionPath = path.join(projectRoot, 'frontend/src/TalentRelationshipSection.tsx');
const stylesPath = path.join(projectRoot, 'frontend/src/styles.css');
const relationshipControllerPath = path.join(projectRoot, 'frontend/src/useRelationshipWorkbenchController.ts');
const relationshipDraftEditorPath = path.join(projectRoot, 'frontend/src/RelationshipDraftEditor.tsx');
const fieldSemanticsPath = path.join(projectRoot, 'frontend/src/fieldSemantics.ts');
const relationshipAnalysisPanelsPath = path.join(projectRoot, 'frontend/src/RelationshipAnalysisPanels.tsx');
const relationshipWorkbenchStylesPath = path.join(projectRoot, 'frontend/src/styles-relationships.css');
const sourceWorkspacePath = path.join(projectRoot, 'frontend/src/SourceWorkspace.tsx');
const sourceDuplicateDialogPath = path.join(projectRoot, 'frontend/src/SourceDuplicateCheckDialog.tsx');
const sourceQualityWorkbenchPath = path.join(projectRoot, 'frontend/src/SourceQualityWorkbench.tsx');
const sourceQualityStylesPath = path.join(projectRoot, 'frontend/src/styles-source-quality.css');
const sourceApiPath = path.join(projectRoot, 'frontend/src/sourceApi.ts');
const relationshipModelPath = path.join(projectRoot, 'frontend/src/relationshipModel.ts');
const typesPath = path.join(projectRoot, 'frontend/src/types.ts');
const serverPath = path.join(projectRoot, 'dashboard_server.py');
const relationshipServicePath = path.join(projectRoot, 'relationship_service.py');
const dashboardWidgetCatalogPath = path.join(projectRoot, 'dashboard_widget_catalog.py');
const relationshipToolsPath = path.join(projectRoot, 'relationship_tools.py');
const tableQueryToolsPath = path.join(projectRoot, 'table_query_tools.py');
const exportPath = path.join(projectRoot, 'export_dashboard_data.py');
const fieldProfilesPath = path.join(projectRoot, 'field_profiles.py');
const biMetadataPath = path.join(projectRoot, 'bi_metadata.py');
const validationPath = path.join(projectRoot, 'frontend/src/relationshipValidation.ts');
const appText = fs.readFileSync(appPath, 'utf8');
const widgetActionsText = fs.readFileSync(path.join(projectRoot, 'frontend/src/useDashboardWidgetActions.ts'), 'utf8');
const assetPanelText = fs.readFileSync(assetPanelPath, 'utf8');
const apiText = fs.readFileSync(apiPath, 'utf8');
const relationshipApiText = fs.readFileSync(relationshipApiPath, 'utf8');
const dashboardModelText = fs.readFileSync(dashboardModelPath, 'utf8');
const dashboardRelationshipWidgetText = fs.readFileSync(dashboardRelationshipWidgetPath, 'utf8');
const dashboardWidgetChromeText = fs.readFileSync(dashboardWidgetChromePath, 'utf8');
const dashboardWidgetPropertiesText = fs.readFileSync(dashboardWidgetPropertiesPath, 'utf8');
const themeFinalText = fs.readFileSync(themeFinalPath, 'utf8');
const metadataImpactText = fs.readFileSync(metadataImpactPath, 'utf8');
const relationshipGraphText = fs.readFileSync(relationshipGraphPath, 'utf8');
const relationshipOverviewCanvasText = fs.readFileSync(relationshipOverviewCanvasPath, 'utf8');
const relationshipModelCanvasText = fs.readFileSync(relationshipModelCanvasPath, 'utf8');
const relationshipCanvasModelText = fs.readFileSync(relationshipCanvasModelPath, 'utf8');
const relationshipWorkspaceText = fs.readFileSync(relationshipWorkspacePath, 'utf8');
const talentRelationshipSectionText = fs.readFileSync(talentRelationshipSectionPath, 'utf8');
const stylesText = fs.readFileSync(stylesPath, 'utf8');
const relationshipControllerText = fs.readFileSync(relationshipControllerPath, 'utf8');
const relationshipDraftEditorText = fs.readFileSync(relationshipDraftEditorPath, 'utf8');
const fieldSemanticsText = fs.readFileSync(fieldSemanticsPath, 'utf8');
const relationshipAnalysisPanelsText = fs.readFileSync(relationshipAnalysisPanelsPath, 'utf8');
const relationshipWorkbenchStylesText = fs.readFileSync(relationshipWorkbenchStylesPath, 'utf8');
const sourceWorkspaceText = fs.readFileSync(sourceWorkspacePath, 'utf8');
const sourceDuplicateDialogText = fs.readFileSync(sourceDuplicateDialogPath, 'utf8');
const sourceQualityWorkbenchText = fs.readFileSync(sourceQualityWorkbenchPath, 'utf8');
const sourceQualityStylesText = fs.readFileSync(sourceQualityStylesPath, 'utf8');
const sourceApiText = fs.readFileSync(sourceApiPath, 'utf8');
const relationshipModelText = fs.readFileSync(relationshipModelPath, 'utf8');
const typesText = fs.readFileSync(typesPath, 'utf8');
const serverText = fs.readFileSync(serverPath, 'utf8');
const relationshipServiceText = fs.readFileSync(relationshipServicePath, 'utf8');
const dashboardWidgetCatalogText = fs.readFileSync(dashboardWidgetCatalogPath, 'utf8');
const relationshipToolsText = fs.readFileSync(relationshipToolsPath, 'utf8');
const tableQueryToolsText = fs.readFileSync(tableQueryToolsPath, 'utf8');
const exportText = fs.readFileSync(exportPath, 'utf8');
const fieldProfilesText = fs.readFileSync(fieldProfilesPath, 'utf8');
const biMetadataText = fs.readFileSync(biMetadataPath, 'utf8');
const validationText = fs.readFileSync(validationPath, 'utf8');

const findings = [];
const requirePattern = createPatternRequirement(findings);
const forbidPattern = createPatternForbidder(findings);

requirePattern(
  relationshipWorkspaceText,
  /icon=\{<IconRefresh aria-hidden="true" \/>\}[\s\S]*?>\s*\{recommendationsGenerated \? '重新推荐' : '推荐关系'\}/,
  'relationship-recommendation-icon-accessible-name-pollution',
  'The manual relationship recommendation button should expose only its visible action label.',
);
requirePattern(
  sourceWorkspaceText,
  /<IconRefresh aria-hidden="true" \/>分析全部字段<\/button>/,
  'source-analysis-icon-accessible-name-pollution',
  'The manual all-fields analysis button should expose only its visible action label.',
);

requirePattern(apiText, /export (?:\*|\{[^}]*previewRelationship[^}]*queryRelationship[^}]*\}) from '\.\/relationshipApi';/, 'relationship-api-barrel-missing', 'The public API barrel should preserve relationship API imports for compatibility.');

const connectorSection = `${relationshipControllerText}\n${relationshipWorkspaceText}`;

requirePattern(relationshipControllerText, /const relationshipRequest = useMetadataActionChannel\(resetActiveRequest\)/, 'connector-relationship-request-channel-missing', 'The relationship workbench should use the scoped metadata lifecycle for preview and analysis.');
requirePattern(relationshipControllerText, /relationshipRequest\.cancel\(\)/, 'connector-relationship-missing-cancel-helper', 'The relationship workbench should cancel obsolete reads on input changes.');
requirePattern(relationshipControllerText, /relationshipRequest\.run\(getPayloadRequestScope\(payload\), execute,/, 'connector-relationship-missing-original-scope', 'The workbench should execute and publish requests only for the rendered workspace.');
for (const [action, api] of [['preview', 'previewRelationship'], ['analysis', 'queryRelationship'], ['widget', 'queryRelationship']]) {
  requirePattern(relationshipControllerText, new RegExp("runRequest\\('" + action + "',\\s*\\(options\\) => " + api + "\\(\\{[^;]*?\\}, options\\)"),
    'connector-relationship-' + action + '-missing-options', 'Relationship workbench reads should forward both workspace keys and the active AbortSignal.');
}
requirePattern(typesText, /export type RelationshipSaveDraft = \{[\s\S]*?talentSync\?: DataRelationshipConfig\['talentSync'\]/, 'relationship-save-draft-drops-talent-sync', 'The shared relationship save type must preserve talent-specific sync bindings.');
requirePattern(relationshipControllerText, /relationshipRequest\.cancel\(\);[\s\S]*?setPreview\(null\);[\s\S]*?setAnalysisResult\(null\);[\s\S]*?\}, \[draft\.leftTableKey, draft\.rightTableKey, draft\.fieldMappings, draft\.relationFilters, draft\.preAggregationEnabled, draft\.preAggregationMeasures, draft\.joinType, relationshipRequest\.cancel\]\)/, 'relationship-draft-change-not-clearing-results', 'Changing relationship scope should cancel active work and clear preview and analysis results.');
requirePattern(relationshipControllerText, /relationshipRequest\.cancel\(\);[\s\S]*?setAnalysisResult\(null\);[\s\S]*?\}, \[analysis\.dimensionSide, analysis\.dimensionField, analysis\.measureSide, analysis\.measureField, analysis\.aggregation, relationshipRequest\.cancel\]\)/, 'relationship-analysis-change-not-clearing-results', 'Changing relationship analysis fields should cancel active work and clear stale analysis results.');
requirePattern(connectorSection, /onAddAnalysisWidget\(createRelationshipAnalysisWidget\([\s\S]*?createRelationshipAnalysisWidget\(/, 'relationship-widget-builder-not-delegated', 'RelationshipWorkspace should delegate both relationship result-to-widget conversions to the shared model.');
requirePattern(dashboardModelText, /export function createRelationshipAnalysisWidget[\s\S]*?fieldMappings: source\.fieldMappings[\s\S]*?relationFilters: source\.relationFilters[\s\S]*?preAggregation: source\.preAggregation[\s\S]*?groupFields: result\.groups\.map[\s\S]*?dataMode: 'relationship'[\s\S]*?crossFilter: true/, 'relationship-widget-builder-incomplete', 'The shared relationship widget builder should preserve query scope and apply the canonical dashboard defaults.');
requirePattern(dashboardModelText, /export function getDashboardWidgetConfigurationIssue[\s\S]*?dataMode !== 'relationship'\) return null[\s\S]*?RELATIONSHIP_AGGREGATIONS\.has\(aggregation\)[\s\S]*?groupFields[\s\S]*?relationship\.measure/, 'relationship-widget-health-check-missing', 'Relationship widgets should share a pure configuration health check while ordinary widgets remain unaffected.');
requirePattern(dashboardModelText, /rightGroupFields[\s\S]*?rightMeasureFields[\s\S]*?validateAnalysisField\(relationship\.measure, '指标字段', rightMeasureFields\)/, 'relationship-widget-pre-aggregation-fields-conflated', 'Relationship widget health checks must keep pre-aggregation dimension outputs separate from measure outputs.');
requirePattern(dashboardRelationshipWidgetText, /getDashboardWidgetConfigurationIssue[\s\S]*?relationshipQueryBlocked[\s\S]*?useWorkspaceQueryResult\(payload, relationshipQueryBlocked \|\| !relationship \? null : \{[\s\S]*?queryRelationship/, 'relationship-widget-invalid-query-not-blocked', 'Invalid relationship widgets must be diagnosed before the request and must not send a misleading fallback query.');
requirePattern(dashboardRelationshipWidgetText, /error: relationshipQueryBlocked \|\| Boolean\(relationshipError\)[\s\S]*?aria-invalid="true"[\s\S]*?WidgetConfigurationIssueNotice/, 'relationship-widget-error-state-missing', 'Invalid relationship widgets should expose a unified visual and accessible error state on the canvas.');
requirePattern(dashboardWidgetPropertiesText, /getDashboardWidgetConfigurationIssue[\s\S]*?configurationIssue[\s\S]*?WidgetConfigurationIssueNotice issue=\{configurationIssue\} context="inspector"/, 'relationship-widget-inspector-diagnostic-missing', 'The widget properties panel should show the same configuration diagnosis and replacement guidance as the canvas.');
requirePattern(dashboardWidgetChromeText, /state\.error \? 'widget-error'[\s\S]*?function WidgetConfigurationIssueNotice[\s\S]*?配置失效[\s\S]*?issue\.guidance/, 'relationship-widget-shared-error-chrome-missing', 'Dashboard card chrome should provide the shared error class and visible diagnostic notice.');
requirePattern(themeFinalText, /widget-card\.widget-error[\s\S]*?widget-card\.widget-error:hover[\s\S]*?widget-card\.widget-error\.selected[\s\S]*?border-color: var\(--bi-danger\) !important/, 'relationship-widget-error-border-not-final', 'The final theme layer must keep invalid widgets red during hover and selection in every theme.');
if (/dataMode:\s*'relationship'/.test(connectorSection)) findings.push({ rule: 'relationship-widget-defaults-reinlined', detail: 'RelationshipWorkspace should not re-inline relationship widget presentation defaults.' });

const graphSection = relationshipGraphText;

requirePattern(sourceWorkspaceText, /SourceQualityWorkbench[\s\S]*?fieldProfileItems=\{fieldProfileItems\}[\s\S]*?fieldConfigMap=\{fieldConfigMap\}/, 'source-field-profile-workbench-missing', 'SourceWorkspace should pass field profiles and semantic configuration to the dedicated quality workbench.');
const inspectorText = fs.readFileSync(path.join(projectRoot, 'frontend/src/SourceFieldInspector.tsx'), 'utf8');
const checkResultsText = fs.readFileSync(path.join(projectRoot, 'frontend/src/SourceCheckResults.tsx'), 'utf8');
requirePattern(sourceQualityWorkbenchText, /selectedFieldItem[\s\S]*?<SourceFieldInspector key=/, 'source-field-inspector-missing', 'Changing columns must dispose the old check request.');
requirePattern(checkResultsText, /readFieldHistory[\s\S]*?analysis\.stats/, 'source-field-profile-detail-missing', 'Historical analysis must remain available on demand.');
requirePattern(`${relationshipWorkspaceText}\n${graphSection}`, /relationshipEdgeFilter[\s\S]*?visibleRelationshipEdges[\s\S]*?<RelationshipNavigator[\s\S]*?搜索关系列表[\s\S]*?visibleEdges/, 'relationship-graph-missing-search-filter', 'The workspace asset navigator should filter relationships and pass the same visible edge model to the canvas.');
requirePattern(assetPanelText, /area !== 'connectors'[\s\S]*?relationship-asset-navigator-host[\s\S]*?aria-label="当前工作区关系列表"/, 'relationship-asset-sidebar-host-missing', 'The relationship area should replace its generic asset search and singleton graph item with the workspace relationship navigator host.');
if (/<strong>关联图<\/strong>/.test(assetPanelText)) findings.push({ rule: 'relationship-singleton-asset-returned', detail: 'The unique workspace graph must not be represented as a redundant asset-list item.' });
requirePattern(graphSection, /aria-pressed=\{active\}/, 'relationship-navigator-active-state-missing', 'Relationship navigation must expose the active relationship to assistive technology.');
for (const iconName of ['IconTickCircle', 'IconInfoCircle', 'IconAlertCircle']) requirePattern(graphSection, new RegExp(`<${iconName}\\s`), `relationship-status-icon-${iconName}-missing`, 'Relationship navigation must preserve distinct validated, system-reference, and pending status icons.');
requirePattern(appText, /relationshipNavigatorHostRef=\{setRelationshipNavigatorHost\}[\s\S]*?relationshipNavigatorHost=\{relationshipNavigatorHost\}/, 'relationship-sidebar-host-not-shared', 'The application should connect the asset navigation host to the relationship workspace.');
if (/relationshipModelMode|onFocusModeChange/.test(`${appText}\n${relationshipWorkspaceText}`)) findings.push({ rule: 'relationship-navigation-auto-collapsed', detail: 'Entering the relationship model canvas must not automatically hide the workspace relationship list.' });
requirePattern(`${relationshipWorkspaceText}\n${graphSection}`, /useState<RelationshipEdgeFilter>\('priority'\)[\s\S]*?filter === 'priority'[\s\S]*?!systemReference[\s\S]*?!edge\.saved[\s\S]*?!edge\.usedWidgets\.length[\s\S]*?relationshipQualityClass\(edge\) !== 'strong'/, 'relationship-weak-candidates-visible-by-default', 'Relationship overview should hide weak, unused recommendations until the user selects the all-candidates filter.');
requirePattern(graphSection, /RelationshipOverviewCanvas[\s\S]*?RelationshipModelCanvas[\s\S]*?tableViews[\s\S]*?visibleEdges/, 'relationship-graph-missing-shared-dual-view', 'Overview and model canvases should switch over the same filtered table and edge model.');
requirePattern(graphSection, /aria-label="关系画布模式"[\s\S]*?概览[\s\S]*?建模/, 'relationship-graph-missing-mode-switch', 'Relationship graph should expose an accessible overview/model mode switch.');
requirePattern(relationshipWorkspaceText, /function openCanvasRelationshipEdge[\s\S]*?loadRelationshipEdge\(edge\)[\s\S]*?onLoadEdge=\{openCanvasRelationshipEdge\}[\s\S]*?onSaveEdge=\{openCanvasRelationshipEdge\}/, 'relationship-graph-save-route-not-editor', 'Both graph load and preview-save actions should route ordinary edges to the shared editor and reference edges to their dedicated builder.');
requirePattern(graphSection, /onSaveEdge: \(edge: RelationshipGraphEdge\) => void;[\s\S]*?onClick=\{\(\) => onSaveEdge\(selectedEdge\)\}/, 'relationship-graph-save-callback-not-void', 'The graph preview-save action should be a synchronous editor-opening callback rather than a persistence promise.');
if (/saveRelationshipEdge/.test(connectorSection)) findings.push({ rule: 'relationship-graph-save-wrapper-returned', detail: 'Relationship graph actions must not restore the removed saveRelationshipEdge wrapper.' });
requirePattern(relationshipOverviewCanvasText, /tableViews[\s\S]*?edges\.map[\s\S]*?onSelectEdge/, 'relationship-overview-canvas-missing-shared-state', 'Overview canvas should render shared nodes and edges and report edge selection upward.');
requirePattern(relationshipModelCanvasText, /Handle[\s\S]*?onConnectFields[\s\S]*?onNodesChange=\{onNodesChange\}[\s\S]*?onNodeDragStop=\{\(_, node\) => writeStoredLayout/, 'relationship-model-canvas-incomplete', 'Model canvas should support field handles, draft connections, and persistent node layout.');
requirePattern(relationshipCanvasModelText, /buildRelationshipTableViews[\s\S]*?edgeStateByField[\s\S]*?tableModules\.map/, 'relationship-canvas-model-not-shared', 'Both canvases should derive table nodes from one shared presentation model.');
requirePattern(relationshipDraftEditorText, /全部字段同时满足[\s\S]*?添加映射[\s\S]*?fieldMappings\.map[\s\S]*?删除字段映射/, 'relationship-multi-mapping-editor-missing', 'Relationship draft editor should add, remove, and edit every composite-key field mapping.');
requirePattern(relationshipDraftEditorText, /来源表限定[\s\S]*?relationFilters\.map[\s\S]*?补充哪些字段[\s\S]*?preAggregationMeasures\.map/, 'relationship-scope-editor-missing', 'Relationship draft editor should edit relation-level right filters and pre-aggregation measures.');
requirePattern(typesText, /DataRelationshipPreAggregationMeasure[\s\S]*?aggregation:\s*'none'\s*\|\s*Exclude<RelationshipAggregation/, 'relationship-passthrough-type-missing', 'No-calculation passthrough must remain a pre-aggregation-only mode instead of leaking into ordinary chart aggregations.');
requirePattern(relationshipDraftEditorText, /<option value="none">不计算（唯一匹配）<\/option>[\s\S]*?每个左表行最多匹配 1 条右表记录/, 'relationship-passthrough-editor-missing', 'The relationship editor should expose and explain no-calculation unique-match passthrough.');
requirePattern(fieldSemanticsText, /RELATIONSHIP_NUMERIC_CONFIGURED_TYPES = new Set\(\['number', 'numeric', 'currency', 'percent'\]\)[\s\S]*?relationshipPreAggregationFieldCapabilities[\s\S]*?!RELATIONSHIP_NUMERIC_CONFIGURED_TYPES\.has\(configuredType\)[\s\S]*?blockedRoleLabels[\s\S]*?profile\.numericRatio === 1[\s\S]*?samples\.every\(isStrictNumericSample\)/, 'relationship-strict-field-capability-missing', 'Pre-aggregation field capability must accept every supported numeric configured type while still respecting semantic roles and requiring every sampled value to be numeric.');
requirePattern(relationshipControllerText, /normalizePreAggregationMeasureForField[\s\S]*?aggregation: 'none'[\s\S]*?adjustedMeasureCount[\s\S]*?aggregation: 'none', outputField: field[\s\S]*?function updatePreAggregationMeasure[\s\S]*?normalizePreAggregationMeasureForField/, 'relationship-pre-aggregation-state-invariant-missing', 'The relationship controller must normalize old drafts, field switches, and newly added nonnumeric measures to passthrough.');
requirePattern(relationshipDraftEditorText, /numericAggregationOptions[\s\S]*?<option value="sum">[\s\S]*?<option value="max">[\s\S]*?rightPreAggregationFieldCapabilities[\s\S]*?capability\.numeric && numericAggregationOptions[\s\S]*?文本、日期、编号、状态和混合字段只提供/, 'relationship-pre-aggregation-options-not-type-gated', 'Nonnumeric fields must only render no-calculation passthrough while numeric fields retain aggregate choices.');
requirePattern(relationshipAnalysisPanelsText, /passthroughMeasureCount[\s\S]*?原值唯一匹配[\s\S]*?passthroughDuplicateMatchedKeyGroups/, 'relationship-passthrough-preview-evidence-missing', 'The preview should show whether original-value passthrough passed its unique-match check.');
requirePattern(relationshipModelCanvasText, /edges\.flatMap[\s\S]*?edge\.fieldMappings\.map[\s\S]*?同时满足 · \$\{edge\.fieldMappings\.length\} 字段/, 'relationship-model-composite-lines-missing', 'Full model canvas should render every field mapping in a composite relationship.');
requirePattern(relationshipOverviewCanvasText, /edge\.fieldMappings\.length > 1[\s\S]*?同时满足[\s\S]*?字段/, 'relationship-overview-composite-label-missing', 'Overview canvas should label composite relationships as a group of fields that must all match.');
requirePattern(graphSection, /relationship-composite-mappings[\s\S]*?selectedEdge\.fieldMappings\.map[\s\S]*?右表限定[\s\S]*?关联前预聚合/, 'relationship-detail-composite-scope-missing', 'Relationship detail should show all mappings, right-side scope, and pre-aggregation.');
requirePattern(graphSection, /relationship-field-evidence[\s\S]*?showFieldEvidence && selectedFieldProfiles/, 'relationship-field-profile-not-progressive', 'Relationship field evidence should stay behind the advanced analysis disclosure.');
requirePattern(graphSection, /relationship-impact-summary[\s\S]*?使用看板[\s\S]*?依赖组件/, 'relationship-impact-summary-missing', 'Relationship detail should summarize downstream impact.');
requirePattern(typesText, /interface DataRelationshipValidation[\s\S]*?status:\s*'draft' \| 'validated'[\s\S]*?validation\?: DataRelationshipValidation/, 'relationship-validation-contract-missing', 'Relationship metadata should distinguish saved drafts from validated relationships.');
requirePattern(relationshipServiceText, /validation = effective\.get\("validation"\)[\s\S]*?已验证关系必须包含验证时间和预览指标[\s\S]*?persist_relationship\(\s*target, relation,/, 'relationship-validation-server-roundtrip-missing', 'The server should validate relationship preview credentials and call the shared persistence owner.');
requirePattern(relationshipToolsText, /def persist_relationship\([\s\S]*?"validation": relation\["validation"\][\s\S]*?json\.dumps\(scope,/, 'relationship-validation-persistence-missing', 'The shared persistence owner should store the validated relationship scope.');
requirePattern(relationshipServiceText, /preview = build_relationship_preview[\s\S]*?relationship_validation_issues\(metrics\)[\s\S]*?关系预览未通过复用验证/, 'relationship-validation-server-gate-missing', 'The server should recompute preview metrics before accepting a validated relationship.');
requirePattern(relationshipToolsText, /def relationship_validation_issues[\s\S]*?rowInflationRate[\s\S]*?refundReconciliation[\s\S]*?preAggregationDifference[\s\S]*?joinedDifference/, 'relationship-validation-backend-helper-missing', 'Backend relationship validation should share the inflation and safe reconciliation gate.');
requirePattern(relationshipToolsText, /VALID_PRE_AGGREGATIONS[\s\S]*?"none"[\s\S]*?def matched_right_duplicate_key_group_count[\s\S]*?right_scoped[\s\S]*?HAVING COUNT\(\*\) > 1[\s\S]*?def passthrough_unique_match_conflicts/, 'relationship-passthrough-backend-contract-missing', 'Passthrough must validate matched right-key row counts after relation filters and before grouping.');
requirePattern(relationshipToolsText, /def build_relationship_query[\s\S]*?passthrough_unique_match_conflicts[\s\S]*?连接会使左表行数膨胀/, 'relationship-passthrough-runtime-guard-missing', 'Every relationship query must re-check passthrough uniqueness after data changes.');
requirePattern(relationshipToolsText, /def relationship_field_calculation_capabilities[\s\S]*?TABLE_FIELD_TABLE[\s\S]*?NUMERIC_RELATIONSHIP_FIELD_TYPES[\s\S]*?NON_NUMERIC_RELATIONSHIP_ROLES[\s\S]*?NULLIF\(TRIM\(CAST\([\s\S]*?try_cast\(REPLACE\([\s\S]*?AS DOUBLE\)[\s\S]*?COUNT\(\*\) FILTER[\s\S]*?isfinite\([\s\S]*?invalid_count[\s\S]*?def require_pre_aggregation_field_types/, 'relationship-backend-field-type-capability-missing', 'Backend pre-aggregation must accept supported numeric configured types, reject semantic nonnumeric fields, and validate every nonempty value with DuckDB finite-decimal coercion.');
forbidPattern(relationshipToolsText, /SQL_REAL_LITERAL_PATTERN|is_finite_sql_real_literal|abcd_is_finite_sql_real|create_function\(/, 'relationship-sqlite-numeric-compatibility-returned', 'DuckDB-only relationship capability checks must not restore the SQLite UDF compatibility path.');
requirePattern(relationshipServiceText, /pre_aggregation = normalize_pre_aggregation[\s\S]*?require_pre_aggregation_field_types\(connection, right_table_key, pre_aggregation\)/, 'relationship-save-field-type-gate-missing', 'Relationship save, preview, and query normalization must enforce backend field type capability.');
requirePattern(tableQueryToolsText, /passthrough_conflicts = passthrough_unique_match_conflicts\([\s\S]*?passthrough_capabilities = relationship_field_calculation_capabilities\([\s\S]*?right_measure_sql\(relation_alias, match_field, measure\)[\s\S]*?measure\["aggregation"\] != "none" or passthrough_capabilities\[measure\["field"\]\]\["numeric"\][\s\S]*?numeric_external_fields\.add\(output_field\)/, 'relationship-passthrough-detail-guard-missing', 'Detail enrichment must re-check unique matches and apply the shared projection and numeric sorting rules.');
requirePattern(relationshipToolsText, /def right_measure_sql[\s\S]*?measure\["aggregation"\] == "none":\s+return column[\s\S]*?qualified\(alias, match_field\)\} IS NULL THEN 0 ELSE \{column\}/, 'relationship-unmatched-vs-null-missing', 'Passthrough must preserve null. Only an unmatched aggregate receives zero.');
requirePattern(tableQueryToolsText, /def build_external_detail_source[\s\S]*?require_pre_aggregation_field_types[\s\S]*?def build_detail_query[\s\S]*?raw_columns = payload\.get\("columns"\)[\s\S]*?normalize_columns\(native_analysis_columns, None\)/, 'relationship-legacy-invalid-external-field-isolation-missing', 'Invalid legacy external aggregates must not break default native detail queries and must fail when explicitly used.');
requirePattern(relationshipToolsText, /matchableSourceTotal[\s\S]*?matchedRightTotal[\s\S]*?excludedEmptyKeyTotal[\s\S]*?unmatchedRightTotal[\s\S]*?preAggregationDifference[\s\S]*?joinedDifference/, 'relationship-safe-reconciliation-baselines-missing', 'Relationship reconciliation should distinguish safe preservation from empty-key and unmatched-right amounts.');
requirePattern(relationshipToolsText, /left_sample_columns = list\(dict\.fromkeys\(left_mapping_fields\)\)[\s\S]*?right_sample_columns = list\(dict\.fromkeys\(\[\*right_mapping_fields, \*aggregated_output_fields\]\)\)/, 'relationship-preview-columns-not-scoped', 'Relationship previews should return only selected mapping fields and pre-aggregation outputs.');
requirePattern(validationText, /rowInflationRate > 1\)[\s\S]*?preAggregationDifference[\s\S]*?joinedDifference[\s\S]*?status: 'validated'/, 'relationship-validation-client-gate-missing', 'The frontend should only promote previews without inflation or reconciliation differences.');
requirePattern(validationText, /passthroughDuplicateMatchedKeyGroups[\s\S]*?唯一匹配[\s\S]*?passthroughConflicts === 0 && metrics\.rowInflationRate/, 'relationship-passthrough-client-gate-missing', 'The frontend validation gate should explain unique-match conflicts without replacing backend enforcement.');
requirePattern(metadataImpactText, /getRelationshipValidationState[\s\S]*?importedAt > validatedAt[\s\S]*?validationState/, 'relationship-validation-expiry-missing', 'A source refresh after validation should downgrade the relationship to stale.');
requirePattern(relationshipModelText, /待验证草案/, 'relationship-validation-draft-language-missing', 'Relationship status copy should explain saved drafts.');
requirePattern(relationshipModelText, /需重新验证[\s\S]*?验证已过期|验证已过期[\s\S]*?需重新验证/, 'relationship-validation-stale-language-missing', 'Relationship status copy should explain stale validation states.');
requirePattern(relationshipControllerText, /const preservedRelationship = draft\.editingKey[\s\S]*?!relationshipSignatureChanged \? originalEditingEdge\?\.relationship : undefined[\s\S]*?: savedMatch;[\s\S]*?const preservedValidation = preservedRelationship[\s\S]*?getRelationshipValidationState\(payload, preservedRelationship\) === 'validated'[\s\S]*?preservedRelationship\.validation : undefined;[\s\S]*?async function submitRelationship\(\)[\s\S]*?validation: preview \? createRelationshipValidation\(preview\) : preservedValidation \?\? \{ status: 'draft' \}/, 'relationship-preserved-validation-missing', 'Submitting an unchanged currently validated relationship should preserve its credential, while stale validation must fall back to a draft.');
requirePattern(relationshipWorkspaceText, /const \[showRelationshipTrial, setShowRelationshipTrial\][\s\S]*?function openRelationshipTrialWorkspace\([\s\S]*?setShowRelationshipTrial\(true\);[\s\S]*?<RelationshipGraphView[\s\S]*?onAnalyze=\{openRelationshipTrialWorkspace\}[\s\S]*?\{showRelationshipTrial && canBuildAnalyticalRelationship && \([\s\S]*?relationship-trial-workspace[\s\S]*?返回关联概览/, 'relationship-trial-disclosure-missing', 'The first-level relationship inspector should open validated relationships in a dedicated trial surface.');
if (/showRelationshipWorkbench|setShowRelationshipWorkbench|relationship-workbench-launcher|relationship-layout|>手动新建<|>打开工作台<|>关系工作台<|专注编辑/.test(relationshipWorkspaceText)) {
  findings.push({ rule: 'relationship-duplicate-workbench-returned', detail: 'RelationshipWorkspace must not restore the duplicate workbench editor or its manual-create entry.' });
}
requirePattern(relationshipControllerText, /const hasActiveRelationshipDraft = hasRelationshipDraft;[\s\S]*?relationKey:\s*draft\.editingKey \|\| savedMatch\?\.relationKey \|\| undefined[\s\S]*?\(name: string\) => patchDraft\(\{ name \}\),/, 'relationship-manual-draft-save-missing', 'A complete manual draft should be actionable, reuse a matching key, and treat name edits as draft changes.');
requirePattern(relationshipWorkspaceText, /function openRelationshipCreateDialog\(\)[\s\S]*?resetDraft\(\);[\s\S]*?setShowRelationshipTrial\(false\);[\s\S]*?setShowRelationshipCreateDialog\(true\);[\s\S]*?<AppDialogFrame[\s\S]*?ariaLabel=\{relationshipDialogTitle\}[\s\S]*?modalClassName=\{`relationship-create-dialog/, 'relationship-centered-create-modal-missing', 'Manual relationship creation should open the shared centered editor dialog over the overview.');
requirePattern(relationshipWorkspaceText, /const relationshipSaveLockRef = useRef\(false\);[\s\S]*?async function runRelationshipSave\(operation: \(\) => Promise<boolean>\) \{[\s\S]*?if \(relationshipSaveLockRef\.current\) return;[\s\S]*?relationshipSaveLockRef\.current = true;[\s\S]*?setRelationshipCreateSaving\(true\);[\s\S]*?if \(await operation\(\)\) \{[\s\S]*?setShowRelationshipCreateDialog\(false\);[\s\S]*?resetDraft\(\);[\s\S]*?\} finally \{[\s\S]*?relationshipSaveLockRef\.current = false;[\s\S]*?setRelationshipCreateSaving\(false\);[\s\S]*?const saveRelationshipEditorDraft = \(\) => runRelationshipSave\(submitRelationship\);[\s\S]*?const saveRelationshipEditorAsNew = \(\) => runRelationshipSave\(saveRelationshipAsNew\);[\s\S]*?const saveRelationshipEditorMigration = \(\) => runRelationshipSave\(migrateRelationshipWidgets\);/, 'relationship-save-lock-boundary-missing', 'Draft save, save-as-new, and migration should share one re-entry lock and close the dialog only after a confirmed successful save.');
requirePattern(relationshipWorkspaceText, /busy=\{previewLoading \|\| relationshipCreateSaving\}[\s\S]*?onSaveAsNew=\{\(\) => void saveRelationshipEditorAsNew\(\)\}[\s\S]*?onMigrateWidgets=\{\(\) => void saveRelationshipEditorMigration\(\)\}/, 'relationship-save-alternatives-busy-wiring-missing', 'The editor should receive the shared busy state and route both alternative saves through the locked wrappers.');
requirePattern(relationshipDraftEditorText, /busy: boolean[\s\S]*?loading=\{busy\} disabled=\{busy\} onClick=\{onSaveAsNew\}[\s\S]*?disabled=\{!migrationReady \|\| busy\}[\s\S]*?onClick=\{onMigrateWidgets\}/, 'relationship-save-alternatives-busy-controls-missing', 'Save-as-new and migration controls should stay disabled while any relationship save is active.');
requirePattern(relationshipDraftEditorText, /<fieldset className="relationship-editor-fieldset" disabled=\{busy\} aria-busy=\{busy\}>[\s\S]*?<\/fieldset>/, 'relationship-editor-busy-boundary-missing', 'The entire relationship form should become inert while preview or persistence is active so later edits cannot be lost.');
requirePattern(relationshipControllerText, /async function saveRelationshipAsNew\(\)[\s\S]*?return onSave\([\s\S]*?async function migrateRelationshipWidgets\(\)[\s\S]*?return false;[\s\S]*?return onSave\(/, 'relationship-save-alternatives-result-missing', 'Save-as-new and migration should return their persistence result so the shared runner closes only on success.');
requirePattern(relationshipWorkspaceText, /function closeRelationshipCreateDialog\(\)[\s\S]*?setShowRelationshipCreateDialog\(false\); resetDraft\(\);[\s\S]*?onClose=\{closeRelationshipCreateDialog\}[\s\S]*?onClick=\{closeRelationshipCreateDialog\}>取消/, 'relationship-create-cancel-reset-missing', 'Closing or cancelling the relationship editor should discard its unsaved draft before another editor opens.');
requirePattern(relationshipWorkspaceText, /const relationshipAnalysisReady = enabled && matchingSavedRelationship\?\.enabled !== false[\s\S]*?getRelationshipValidationState\(analyticalPayload, matchingSavedRelationship\) === 'validated'[\s\S]*?ready=\{relationshipAnalysisReady\}/, 'relationship-analysis-validation-gate-missing', 'Relationship trial should stay ready only while the relation is enabled and currently validated.');
requirePattern(relationshipWorkspaceText, /canBuildAnalyticalRelationship = tableModules\.length >= 2[\s\S]*?canBuildTalentRelationship = tableModules\.length >= 1[\s\S]*?配置达人关联/, 'relationship-single-table-talent-entry-missing', 'One business table should still allow the dedicated talent reference relationship even when generic cross-table modeling is unavailable.');
requirePattern(typesText, /export interface ReferenceSourceConfig[\s\S]*?kind:\s*'system-reference'(?:\s*\|\s*string)?[\s\S]*?relationshipKeyFields:\s*string\[\][\s\S]*?deletionPolicy[\s\S]*?referenceSources\?:\s*ReferenceSourceConfig\[\]/, 'relationship-reference-source-payload-missing', 'The dashboard payload should describe system reference sources and their explicit join keys separately from ordinary navigation tables.');
requirePattern(relationshipWorkspaceText, /const referenceSources[\s\S]*?payload\.config\.referenceSources[\s\S]*?source\.exists[\s\S]*?buildWorkspaceRelationshipGraphs\(payload, analyticalPayload, referenceSources\)[\s\S]*?<RelationshipGraphView[\s\S]*?referenceSources=\{referenceSources\}[\s\S]*?referenceEdgeKeys=\{referenceEdgeKeys\}/, 'relationship-system-reference-wiring-missing', 'Relationship modeling should wire existing system reference sources and their saved edges into the graph.');
requirePattern(relationshipWorkspaceText, /setSelectedRelationshipEdgeKey\(''\);[\s\S]*?setRelationshipEdgeSearch\(''\);[\s\S]*?setRelationshipEdgeFilter\('priority'\);[\s\S]*?recommendationRequest\.abandon\(\);[\s\S]*?\}, \[workspaceScopeKey, recommendationRequest\.abandon\]\);/, 'relationship-workspace-reset-missing', 'Relationship navigation selection, search, and filter should reset when the active workspace changes.');
requirePattern(relationshipCanvasModelText, /RelationshipTableView[\s\S]*?connectableFields:\s*string\[\][\s\S]*?kind:\s*'table'\s*\|\s*'system-reference'[\s\S]*?locked:\s*boolean[\s\S]*?relationshipKeyFields:\s*source\.pluginEnabled \? source\.relationshipKeyFields : \[\][\s\S]*?connectableFields:\s*source\.relationshipKeyFields\.filter/, 'relationship-system-reference-table-model-missing', 'The shared canvas model should preserve system-reference protection, expose declared relationship keys only while the plugin is enabled, and render no dead drag handles for a disabled reference source.');
requirePattern(relationshipOverviewCanvasText, /system-reference[\s\S]*?系统引用|系统引用[\s\S]*?system-reference/, 'relationship-overview-system-reference-style-missing', 'The overview canvas should identify system-reference nodes with both a class and visible text.');
requirePattern(relationshipModelCanvasText, /system-reference[\s\S]*?系统引用|系统引用[\s\S]*?system-reference/, 'relationship-model-system-reference-style-missing', 'The model canvas should identify system-reference nodes with both a class and visible text.');
requirePattern(relationshipModelCanvasText, /const fieldConnectable = isConnectable && data\.connectableFields\.includes\(field\.name\)[\s\S]*?isConnectable=\{fieldConnectable\}[\s\S]*?isConnectableStart=\{fieldConnectable\}[\s\S]*?isConnectableEnd=\{fieldConnectable\}[\s\S]*?connectableFieldsByTable\.get\(connection\.source\)\?\.has\(sourceField\)[\s\S]*?connectableFieldsByTable\.get\(connection\.target\)\?\.has\(targetField\)/, 'relationship-system-reference-key-drag-missing', 'Both canvas handles should admit only fields explicitly allowed by the table model, including the talent reference unique key.');
requirePattern(`${relationshipCanvasModelText}\n${relationshipWorkspaceText}`, /function resolveCanvasReference[\s\S]*?referenceSource\.relationshipKeyFields\.includes\(referenceField\)[\s\S]*?sourceField:[\s\S]*?setTalentDraftConnection\(target\)[\s\S]*?setShowTalentRelationshipBuilder\(true\)[\s\S]*?draftConnection=\{talentDraftConnection \?\? undefined\}[\s\S]*?onCreateDraftConnection=\{openCanvasDraftConnection\}/, 'relationship-system-reference-special-builder-missing', 'Dragging to the talent reference key should prefill the dedicated talent builder instead of entering the generic relationship editor.');
requirePattern(talentRelationshipSectionText, /draftConnection\?: \{ tableKey: string; sourceField: string \}[\s\S]*?requestedTableKey = currentTableKey \?\? draftConnection\?\.tableKey[\s\S]*?!open \|\| !requestedTableKey[\s\S]*?setTableKey\(requestedTableKey\)[\s\S]*?field: currentTableKey \? currentSourceField : draftConnection\?\.sourceField/, 'relationship-talent-drag-prefill-missing', 'The dedicated talent builder should consume the canvas table and field prefill without saving automatically.');
requirePattern(relationshipControllerText, /const reverse = target !== pair.leftTableKey[\s\S]*?mappings.findIndex[\s\S]*?selectedMapping: index/, 'relationship-symmetric-draft-missing', 'Drawing either direction must focus an existing mapping or append to the same draft.');
requirePattern(relationshipWorkspaceText, /resolveCanvasReference\(connection, referenceSources, referenceGraphEdges\)[\s\S]*?openCanvasRelationshipEdge\(target.existing\)/, 'relationship-reference-reuse-missing', 'An existing system reference must open its dedicated editor.');
requirePattern(relationshipModelCanvasText, /biRelationshipModelLayout:v2[\s\S]*?NodeResizeControl[\s\S]*?onResizeEnd[\s\S]*?writeStoredLayout[\s\S]*?aria-expanded=\{hiddenFieldCount === 0\}[\s\S]*?展开更多字段[\s\S]*?收起字段/, 'relationship-node-resize-expand-missing', 'Model nodes should persist mouse resizing and provide an accessible incremental field expand/collapse control.');
requirePattern(stylesText, /relationship-model-canvas \.react-flow__node \{ width: 288px; min-width: 288px; \}[\s\S]*?relationship-table-fields \{ min-height: 0; overflow: hidden; \}[\s\S]*?relationship-table-node-footer[\s\S]*?relationship-node-resize-control/, 'relationship-node-scrollbar-free-layout-missing', 'Model nodes should use the wider scrollbar-free field viewport with visible footer and resize affordance.');
requirePattern(graphSection, /const selectedIsReference[\s\S]*?RelationshipStatusLabel status=\{relationshipDisplayStatus\(selectedEdge, selectedIsReference\)\}[\s\S]*?selectedIsReference \? '只读关系'[\s\S]*?\{!selectedIsReference && \([\s\S]*?relationship-edge-actions/, 'relationship-system-reference-selection-boundary-missing', 'Reference edges may be inspected from the left navigator but must keep all generic write actions behind the read-only guard.');
requirePattern(`${relationshipOverviewCanvasText}\n${relationshipModelCanvasText}`, /const reference = isReference\(edge\)[\s\S]*?if \(!reference\) onSelectEdge[\s\S]*?data:\s*\{ relationshipKey: edge\.key, readOnly:[\s\S]*?onEdgeClick=\{\(_, edge\) => \{ if \(!edge\.data\?\.readOnly\) onSelectEdge/, 'relationship-system-reference-edge-readonly-missing', 'Saved talent reference edges should be visible while both canvases suppress generic edge selection for them.');
requirePattern(relationshipWorkspaceText, /relationshipRecommendations:[\s\S]*?recommendation\.leftTableKey !== '达人映射' && recommendation\.rightTableKey !== '达人映射'/, 'relationship-reference-recommendation-isolation-missing', 'System reference sources must stay out of ordinary relationship recommendations even though saved reference edges remain visible.');
requirePattern(relationshipWorkspaceText, /const relationshipEditor = \([\s\S]*?<RelationshipDraftEditor[\s\S]*?onUpdateFieldMapping=\{updateFieldMapping\}[\s\S]*?onUpdateRelationFilter=\{updateRelationFilter\}[\s\S]*?\{showRelationshipCreateDialog && \([\s\S]*?<AppDialogFrame[\s\S]*?\{relationshipEditor\}/, 'relationship-dialog-editor-not-delegated', 'The centered relationship dialog should delegate its mapping form while retaining draft state and request ownership.');
requirePattern(relationshipDraftEditorText, /relationship-impact-card[\s\S]*?impactItems\.map[\s\S]*?editingUsageItems\.slice[\s\S]*?onClick=\{onSaveAsNew\}[\s\S]*?onClick=\{onMigrateWidgets\}/, 'relationship-draft-impact-incomplete', 'RelationshipDraftEditor should keep scope impact, usage navigation, and safe migration alternatives together.');
if (/className="relationship-mapping-editor"/.test(connectorSection)) findings.push({ rule: 'relationship-draft-editor-reinlined', detail: 'RelationshipWorkspace should not re-inline the extracted mapping editor markup.' });
requirePattern(`${assetPanelText}\n${relationshipWorkspaceText}\n${graphSection}`, /relationship-asset-navigator-host[\s\S]*?createPortal\([\s\S]*?<RelationshipNavigator[\s\S]*?relationship-two-pane-workbench[\s\S]*?RelationshipOverviewCanvas[\s\S]*?relationship-inspector[\s\S]*?onLoadEdge\(selectedEdge\)[\s\S]*?onAnalyze\(selectedEdge\.relationship\)/, 'relationship-model-library-not-top-level', 'The workspace asset sidebar should own relationship navigation while the unique graph keeps canvas, inspector, edit, and validated trial actions.');
requirePattern(relationshipWorkspaceText, /\{showRelationshipTrial && canBuildAnalyticalRelationship && \([\s\S]*?relationship-trial-workspace[\s\S]*?<RelationshipAnalysisPanel[\s\S]*?ready=\{relationshipAnalysisReady\}/, 'relationship-trial-panel-not-delegated', 'Validated relationship trial controls should render in their own focused surface instead of beside the editor.');
requirePattern(relationshipAnalysisPanelsText, /ready,[\s\S]*?<strong>关系试算<\/strong>[\s\S]*?disabled=\{!ready\}[\s\S]*?运行试算[\s\S]*?加入仪表盘[\s\S]*?result\.rows\.map/, 'relationship-analysis-panel-incomplete', 'The relationship trial child should enforce validation while keeping controls, results, and dashboard insertion visible.');
requirePattern(relationshipAnalysisPanelsText, /关联预览[\s\S]*?复合键匹配率[\s\S]*?行数膨胀率[\s\S]*?关联指标对账[\s\S]*?preview\.rows\.slice\(0, 20\)/, 'relationship-preview-panel-incomplete', 'The relationship preview child should keep validation metrics, reconciliation, and sample rows visible.');
requirePattern(relationshipAnalysisPanelsText, /有效键[\s\S]*?可归因[\s\S]*?空键排除[\s\S]*?未归因[\s\S]*?安全差额/, 'relationship-reconciliation-ui-ambiguous', 'The preview should separate safe reconciliation differences from intentionally unattributed amounts.');
requirePattern(graphSection, /relationship-mini-preview[\s\S]*?selectedPreview\.leftTable[\s\S]*?relationshipJoinTypeLabel\(selectedEdge\.joinType\)[\s\S]*?selectedPreview\.rightTable[\s\S]*?selectedEdge\.fieldMappings\.map/, 'relationship-inspector-preview-incomplete', 'The selected relationship inspector should keep its independent two-node preview and every field mapping synchronized with the active edge.');
requirePattern(graphSection, /RelationshipValidationHistory[\s\S]*?disabled=\{!selectedEdge\.enabled \|\| selectedEdge\.validationState !== 'validated'\}[\s\S]*?onAnalyze\(selectedEdge\.relationship\)/, 'relationship-unavailable-trial-enabled', 'The inspector should disable trial for stopped, draft, or stale relationships.');
requirePattern(relationshipControllerText, /async function createRelationshipWidget\(model[\s\S]*?if \(!model\.enabled \|\| getRelationshipValidationState[\s\S]*?Toast\.warning\(model\.enabled \?/, 'relationship-disabled-widget-guard-missing', 'Widget execution must reject a stopped relationship even if a caller bypasses the disabled inspector control.');
requirePattern(relationshipControllerText, /async function runRelationshipAnalysis\(\)[\s\S]*?!draft\.enabled \|\| savedMatch\?\.enabled === false[\s\S]*?queryRelationship/, 'relationship-disabled-analysis-guard-missing', 'Relationship analysis must re-check the current enabled state immediately before querying.');
requirePattern(relationshipWorkbenchStylesText, /relationship-asset-navigator-host[\s\S]*?relationship-two-pane-workbench[\s\S]*?grid-template-columns:\s*minmax\(300px,1fr\) var\(--relationship-inspector-width, 360px\)[\s\S]*?relationship-mini-preview-stage[\s\S]*?max-width: 840px[\s\S]*?max-width: 860px[\s\S]*?min-height: 40px/, 'relationship-two-pane-style-missing', 'The stylesheet should place navigation in the asset panel and preserve a responsive canvas-plus-inspector workbench with touch-sized compact controls.');
requirePattern(relationshipWorkbenchStylesText, /data-bi-theme-mode=(?:"dark"|dark)[\s\S]*?relationship-status-label\.validated[\s\S]*?#6ee7b7[\s\S]*?relationship-status-label\.pending[\s\S]*?#fdba74[\s\S]*?relationship-status-label\.system-reference[\s\S]*?#c4b5fd/, 'relationship-dark-status-contrast-missing', 'Dark themes should retain distinct high-contrast validated, pending, and system-reference status colors.');
if (/edges\.slice\(0,\s*12\)/.test(graphSection)) findings.push({ rule: 'relationship-graph-still-truncated', detail: 'Relationship graph should not silently truncate candidates.' });
requirePattern(metadataImpactText, /recommendation\.fieldMappings[\s\S]*?saved:\s*false,[\s\S]*?recommendation\s*\}\);/, 'relationship-recommendation-counted-as-saved', 'Only persisted relationships should be counted as formal relationships; recommendation.existing must not promote a candidate edge.');
requirePattern(metadataImpactText, /buildRelationshipWidgetMigrationPlan[\s\S]*?groupFields[\s\S]*?relationship\.measure[\s\S]*?module\.config\.filters[\s\S]*?compatible:/, 'relationship-widget-migration-plan-incomplete', 'Relationship changes should evaluate every dependent widget dimension, measure, and local filter before migration.');
requirePattern(relationshipControllerText, /saveRelationshipAsNew[\s\S]*?relationKey:\s*undefined[\s\S]*?migrateRelationshipWidgets[\s\S]*?force:\s*true[\s\S]*?migrateWidgets:\s*true/, 'relationship-change-alternatives-missing', 'Used relationships should offer an independent save-as-new path and an explicit widget migration path.');
requirePattern(relationshipDraftEditorText, /选择处理方式[\s\S]*?migrationItems\.map[\s\S]*?另存为新关系[\s\S]*?更新并迁移/, 'relationship-impact-alternatives-ui-missing', 'The impact card should expose migration compatibility and both safe alternatives.');
requirePattern([typesText, relationshipApiText].join('\n'), /export type RelationshipSaveDraft = \{[\s\S]*?confirmedWidgets\?:[\s\S]*?force\?: boolean;[\s\S]*?migrateWidgets\?: boolean;[\s\S]*?function saveRelationship\(payload: Omit<RelationshipSaveDraft, 'relationFilters'>[\s\S]*?relationshipMigrationReceipt[\s\S]*?postJson\('\/api\/relationships', payload, options\)/, 'relationship-migration-api-contract-missing', 'The relationship save API should carry explicit migration intent and return a migration receipt.');
requirePattern(dashboardWidgetCatalogText, /^def build_relationship_widget_migration_plan\([\s\S]*?^def migrate_relationship_widgets\(/m, 'relationship-widget-migration-owner-missing', 'The widget catalog should own migration planning and application.');
forbidPattern(serverText + "\n" + relationshipServiceText, /^def (?:build_relationship_widget_migration_plan|migrate_relationship_widgets)\(/m, 'relationship-widget-migration-redeclared', 'The HTTP server should use the catalog functions.');
requirePattern(relationshipServiceText, /from dashboard_widget_catalog import \([\s\S]*?build_relationship_widget_migration_plan,[\s\S]*?migrate_relationship_widgets,[\s\S]*?def _migration_plan\([\s\S]*?plan = build_relationship_widget_migration_plan\(connection,[\s\S]*?"migrateWidgets"[\s\S]*?if incompatible:[\s\S]*?def apply\(self, target:[\s\S]*?persist_relationship\([\s\S]*?self\._migrate_widgets\(target,[\s\S]*?migrate_relationship_widgets\(target,[\s\S]*?relationshipMigrationReceipt/, 'relationship-service-atomic-migration-missing', 'Relationship saving should reject incompatible widgets and migrate compatible widgets with the same transaction.');
requirePattern(serverText, /from relationship_service import \([\s\S]*?prepare_relationship_save,[\s\S]*?def save_relationship\(self\)[\s\S]*?save = prepare_relationship_save\(connection,[\s\S]*?self\.commit_audited_mutation\(\s*connection,\s*audit_spec,\s*lambda target: save\.apply\(target, audit_spec, started_at\)[\s\S]*?save\.receipt\(connection, outcome\)/, 'relationship-server-atomic-migration-missing', 'The server should commit the reviewed save plan and return its migration receipt.');
requirePattern(relationshipToolsText, /RELATIONSHIP_REFERENCE_SOURCES\s*=\s*\{\s*TALENT_MAP_TABLE:\s*\{\s*"keyFields":\s*\("达人ID",\)[\s\S]*?RELATIONSHIP_REFERENCE_TABLES\s*=\s*frozenset\(RELATIONSHIP_REFERENCE_SOURCES\)[\s\S]*?def relationship_table_keys[\s\S]*?RELATIONSHIP_REFERENCE_TABLES[\s\S]*?table_exists[\s\S]*?def relationship_reference_mapping_error/, 'relationship-reference-source-registry-missing', 'Relationship-only reference tables and their allowed join keys should be admitted through one shared registry.');
requirePattern(relationshipServiceText, /endpoints_error = relationship_endpoints_error\(connection, left_table_key, right_table_key\)[\s\S]*?raise ValueError\(endpoints_error\)/, 'relationship-server-source-allowlist-missing', 'The server should reject arbitrary hidden SQLite tables as relationship endpoints.');
requirePattern(relationshipToolsText, /def relationship_endpoints_error\([\s\S]*?allowed_table_keys = relationship_table_keys\(connection\)[\s\S]*?不存在或不是可关联来源/, 'relationship-endpoints-allowlist-missing', 'Relationship endpoints should be restricted to available sources.');
requirePattern(relationshipApiText, /export async function recommendRelationships\([\s\S]*?\/api\/relationship-recommendations[\s\S]*?operation: OperationReceipt/, 'manual-relationship-recommendation-api-missing', 'Relationship candidates should have an explicit operation-backed API.');
requirePattern(relationshipWorkspaceText, /useOperationRequest\('relationship-recommendation'\)[\s\S]*?async function runRelationshipRecommendation\(\)[\s\S]*?recommendRelationships\([\s\S]*?推荐关系/, 'manual-relationship-recommendation-ui-missing', 'Relationship candidates should be generated only from the explicit toolbar action.');
requirePattern(serverText, /route == "\/api\/relationship-recommendations"[\s\S]*?def recommend_relationship_candidates\(self\)[\s\S]*?recommend_relationships\(connection, limit=limit\)/, 'manual-relationship-recommendation-route-missing', 'The server should expose explicit relationship recommendation without payload-time calculation.');
requirePattern(biMetadataText, /if signature in seen or signature in saved_signatures:[\s\S]*?continue[\s\S]*?sampled_values\(left_table, left_field\)/, 'saved-relationship-candidate-dedupe-missing', 'Saved field mappings should be excluded before candidate value sampling.');
requirePattern(biMetadataText, /exact-field-name[\s\S]*?for left_field_item, right_field_item in candidate_pairs/, 'exact-shared-field-candidate-missing', 'Manual recommendations should consider exact shared non-id field names even before semantic profiles exist.');
requirePattern(relationshipControllerText, /function preferredRelationshipMapping[\s\S]*?rightByExactName\.has\(field\)[\s\S]*?leftField: sharedField[\s\S]*?rightField: sharedField/, 'relationship-shared-field-default-missing', 'A new relationship draft should prefer an exact shared non-id field instead of unrelated first columns.');
requirePattern(exportText, /config\["relationshipRecommendations"\] = \[\][\s\S]*?load_cached_field_profiles_for_tables\([\s\S]*?"relationshipRecommendations": 0/, 'automatic-derived-analysis-still-in-payload', 'Payload construction should expose cached profiles and no automatic relationship candidates.');
if (/recommend_relationships\(/.test(exportText) || /load_or_refresh_field_profiles\(/.test(exportText)) {
  findings.push({ rule: 'automatic-derived-analysis-call-remains', detail: 'Payload construction must not call field analysis or relationship recommendation.' });
}
forbidPattern(fs.readFileSync(path.join(projectRoot, 'analysis_planner.py'), 'utf8'), /\brecommend_relationships\b/, 'automatic-ai-relationship-recommendations', 'Ordinary AI planning must not compute relationship recommendations.');

// Execute the graph model with stale candidates that may outlive a save or an in-flight request.
const require = createRequire(path.join(projectRoot, 'frontend/package.json'));
const ts = require('typescript');
// Exercise the actual transport boundary, including the version check after the response.
{
  const controller = new AbortController();
  const requestScope = { userWorkspaceKey: 'owner-test', workspaceKey: 'sandbox-test' };
  const options = { signal: controller.signal, requestScope, operationKey: 'read-test' };
  const payload = { leftTableKey: 'left', rightTableKey: 'right' };
  const operation = { ...requestScope, operationKey: options.operationKey, kind: 'relationship-query', status: 'succeeded' };
  const versions = { left: 'a'.repeat(64), right: 'b'.repeat(64) };
  const query = { ...payload, sourceVersions: versions, queryReceipt: { requestId: options.operationKey } };
  const calls = [];
  let reply;
  const api = compileTypeScriptFixture(ts, relationshipApiText, 'relationshipApi.ts')({
    './apiClient': { async postJson(url, body, received) {
      calls.push(url);
      assert.equal(received.signal, controller.signal);
      assert.deepEqual(received.requestScope, requestScope);
      assert.equal(received.operationKey, options.operationKey);
      assert.equal(body.leftTableKey, payload.leftTableKey);
      assert.equal(body.rightTableKey, payload.rightTableKey);
      if (url === '/api/relationship-query') assert.equal(body.versioned, true);
      return reply;
    } },
  });
  reply = { relationshipPreview: {} };
  assert.equal(await api.previewRelationship(payload, options), reply);
  const read = () => api.queryRelationship({ ...payload, versioned: true }, options);
  reply = { relationshipQuery: query, operation };
  assert.equal(await read(), reply);
  assert.deepEqual(calls, ['/api/relationship-preview', '/api/relationship-query']);
  for (const mismatch of [{ workspaceKey: 'another' }, { userWorkspaceKey: 'another' }, { operationKey: 'stale' }]) {
    reply = { relationshipQuery: query, operation: { ...operation, ...mismatch } };
    await assert.rejects(read(), /跨表来源版本或回执不匹配/);
  }
  reply = { operation, relationshipQuery: { ...query, sourceVersions: { left: versions.left } } };
  await assert.rejects(read(), /跨表来源版本或回执不匹配/);
}
const workspaceNavigation = compileTypeScriptFixture(ts,
  fs.readFileSync(path.join(projectRoot, 'frontend/src/workspaceNavigation.ts'), 'utf8'), 'workspaceNavigation.ts')({});
function assertTalentRelationshipFieldDraft() {
  const { react, render, reset } = createHookFixture();
  const jsx = (type, props) => ({ type, props });
  const { TalentRelationshipSection } = compileTypeScriptFixture(ts, talentRelationshipSectionText, 'TalentRelationshipSection.tsx')({
    react,
    'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
    '@douyinfe/semi-ui/lib/es/toast': {},
    '@douyinfe/semi-icons': {},
    './workspaceClient': { getPayloadRequestScopeKey: () => 'synthetic-parent:synthetic-sandbox' },
    './talent-management.css': {},
    './workspaceNavigation': workspaceNavigation,
    './Button': 'button',
  });
  const existing = {
    relationKey: 'current', name: 'Current', leftTableKey: '达人映射', rightTableKey: 'other',
    fieldMappings: [{ leftField: '达人ID', rightField: '主ID' }], relationFilters: [],
    validation: { status: 'validated' }, preAggregation: { side: 'right' }, enabled: false, joinType: 'lookup',
    talentSync: { fieldBindings: [{ sourceField: '昵称', targetField: '达人昵称' }, { sourceField: '账号', targetField: '视频账号' }], timeField: '日期' },
  };
  const writes = [];
  const props = {
    open: true, editingRelationKey: existing.relationKey,
    onSaveRelationship: (relationship) => { writes.push(relationship); return false; },
    payload: {
      workspace: { userWorkspaceKey: 'synthetic-parent', key: 'synthetic-sandbox' },
      tableColumns: { first: ['首ID', '达人昵称'], other: ['主ID', '备用ID', '昵称', '账号'] },
      config: { navigation: [{ type: 'table', tableKey: 'first' }, { type: 'table', tableKey: 'other' }], relationships: [existing] },
    },
  };
  const descendants = (tree) => Array.isArray(tree) ? tree.flatMap(descendants) : tree?.props ? [tree, ...descendants(tree.props.children)] : [];
  function fields() {
    const view = () => render(() => TalentRelationshipSection(props));
    view();
    view();
    return descendants(view()).filter((item) => item.type === 'select').map((item) => item.props);
  }
  const values = () => fields().map((field) => field.value);
  const select = (index, value) => fields()[index].onChange({ currentTarget: { value } });
  assert.deepEqual(values(), ['other', '主ID', '昵称', '账号'], 'The saved relationship owns the business source even without a prior list click.');
  select(2, '');
  select(3, '');
  select(1, '备用ID');
  props.payload = structuredClone(props.payload);
  props.payload.tableColumns.other.reverse();
  assert.deepEqual(values(), ['other', '备用ID', '', ''], 'Changing the ID and refreshing an equivalent payload must retain explicit clears.');
  const form = render(() => TalentRelationshipSection(props));
  descendants(form).find((item) => item.type === 'button' && item.props.children === '更新关联').props.onClick();
  assert.deepEqual(writes, [{ ...existing, expectedRelationshipRevision: existing.templateRevision, fieldMappings: [{ leftField: '达人ID', rightField: '备用ID' }], validation: { status: 'draft' }, preAggregation: null, talentSync: { fieldBindings: [], timeField: '日期' } }]);

  reset();
  props.editingRelationKey = undefined;
  props.draftConnection = { tableKey: 'other', sourceField: '备用ID' };
  assert.deepEqual(values(), ['other', '备用ID', '昵称', ''], 'A new canvas draft must prefill the connected field and infer its ordinary nickname default.');
  assert.equal(writes.length, 1, 'Opening a canvas draft never saves automatically.');
}

assertTalentRelationshipFieldDraft();

const storedCanvasLayouts = new Map();
let canvasLayoutReads = 0;
const canvasStorage = {
  getItem: (key) => {
    if (key.startsWith('biRelationshipModelLayout:')) canvasLayoutReads++;
    return storedCanvasLayouts.get(key) ?? null;
  },
};
const newCanvasClient = () => compileTypeScriptFixture(ts,
  fs.readFileSync(path.join(projectRoot, 'frontend/src/workspaceClient.ts'), 'utf8'))(
  {}, { window: { localStorage: canvasStorage } },
);
const canvasWorkspaceClient = newCanvasClient();
const canvasHooks = createHookFixture();
const { applyNodeChanges } = require('@xyflow/react');
const canvasJsx = (type, props) => type === 'react-flow-fixture' ? props : props.children;
const loadCanvas = (client) => compileTypeScriptFixture(ts, `${relationshipModelCanvasText}\nexport { createNodes };`, 'RelationshipModelCanvas.tsx')({
  react: canvasHooks.react, 'react/jsx-runtime': { jsx: canvasJsx, jsxs: canvasJsx }, '@douyinfe/semi-icons': {},
  '@xyflow/react': { ReactFlow: 'react-flow-fixture', applyNodeChanges, ConnectionMode: { Loose: 'loose' }, BackgroundVariant: { Dots: 'dots' } },
  '@xyflow/react/dist/style.css': {}, './fieldSemantics': {}, './relationshipModel': {},
  './workspaceClient': client,
});
const { createNodes, RelationshipModelCanvas } = loadCanvas(canvasWorkspaceClient);
const modelTable = [{ tableKey: 'orders', fields: [] }];
const layoutKey = (version) => `biRelationshipModelLayout:${version}:user-main:main`;
const positionV1 = { x: 22, y: 44 };
const layoutV2 = { x: 88, y: 120, width: 416, height: 130 };
const initialNode = createNodes(modelTable)[0];
storedCanvasLayouts.set(layoutKey('v1'), JSON.stringify({ orders: positionV1 }));
storedCanvasLayouts.set(layoutKey('v2'), JSON.stringify({ orders: layoutV2 }));
const restoredNode = createNodes(modelTable)[0];
assert.deepEqual(restoredNode.position, { x: 88, y: 120 });
assert.equal(restoredNode.width, 416);
assert.equal(restoredNode.height, 130);
for (const invalid of ['null', '{invalid', '[]', '{"orders":{"x":1e999,"y":8,"width":416}}']) {
  storedCanvasLayouts.set(layoutKey('v2'), invalid);
  assert.deepEqual(createNodes(modelTable)[0], { ...initialNode, position: positionV1 });
}
storedCanvasLayouts.set(layoutKey('v1'), 'null');
assert.deepEqual(createNodes(modelTable)[0], initialNode);
storedCanvasLayouts.set(layoutKey('v2'), JSON.stringify({ orders: layoutV2 }));
storedCanvasLayouts.set('biActiveWorkspaceKey', 'other-sandbox');
assert.deepEqual(createNodes(modelTable)[0], restoredNode, 'Another tab cannot retarget this canvas.');
assert.deepEqual(loadCanvas(newCanvasClient()).createNodes(modelTable)[0], initialNode);
storedCanvasLayouts.set('biActiveWorkspaceKey', 'main');
const renderCanvas = (tableViews, selectedEdgeKey) => canvasHooks.render(() => (
  RelationshipModelCanvas({ tableViews, selectedEdgeKey, edges: [] })
));
canvasLayoutReads = 0;
renderCanvas(modelTable, '');
const mountReads = canvasLayoutReads;
assert.ok(mountReads > 0);
const mountedCanvas = renderCanvas(modelTable, 'different-edge');
assert.equal(canvasLayoutReads, mountReads, 'Selection alone must not reread the canvas layouts.');
const draggedPosition = { x: 94, y: 117 };
mountedCanvas.onNodesChange([{ type: 'position', id: 'orders', position: draggedPosition }]);
assert.deepEqual(renderCanvas(modelTable, 'different-edge').nodes[0].position, draggedPosition);
assert.equal(canvasLayoutReads, mountReads, 'XYFlow-controlled position changes must not reread storage.');
const newTables = [...modelTable, { tableKey: 'refunds', fields: [] }];
storedCanvasLayouts.set(layoutKey('v2'), JSON.stringify({ orders: layoutV2, refunds: { ...layoutV2, ...positionV1 } }));
renderCanvas(newTables, 'different-edge');
assert.equal(canvasLayoutReads - mountReads, 2, 'New table topology must read each scoped layout only once.');
assert.deepEqual(renderCanvas(newTables, 'different-edge').nodes.map(({ position }) => position), [draggedPosition, positionV1]);

function modelExports(source, load) {
  const module = { exports: {} };
  new Function('module', 'exports', 'require', ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
  }).outputText)(module, module.exports, load);
  return module.exports;
}
const { createRelationshipValidation, getRelationshipValidationIssues } = modelExports(validationText);
const totals = { field: '金额', joinedDifference: 0, preAggregationDifference: 0 };
const metrics = { leftRows: 4, matchedLeftRows: 4, rowInflationRate: 1, refundReconciliation: [totals] };
assert.equal(createRelationshipValidation({metrics}).status, 'validated');
for (const field of ['joinedDifference', 'preAggregationDifference']) {
  const mismatch = { ...metrics, refundReconciliation: [{ ...totals, [field]: -1 }] };
  assert.equal(createRelationshipValidation({ metrics: mismatch }).status, 'draft', field);
}
const expanded = { ...metrics, leftRows: 1_000_000, matchedLeftRows: 1_000_000, joinedRows: 1_000_001, rowInflationRate: 1.000001 };
assert.equal(createRelationshipValidation({ metrics: expanded }).status, 'draft');
assert.match(getRelationshipValidationIssues(expanded).join(), /1\.000001/);
Object.assign(totals, { duplicateAttributionGroups: 2, duplicateAttributionTotal: 200 });
assert.equal(createRelationshipValidation({metrics}).status, 'draft');
assert.match(getRelationshipValidationIssues(metrics).join(), /2 组键重复归因.*200/);
{
const { relationshipQualityClass, relationshipQualityLabel } = modelExports(relationshipModelText);
for (const [evidenceStatus, tone, label] of [['unverified','unverified','待核验'], ['review-required','review-required','需复核'], ['strong','strong','高置信']]) {
  const edge = { confidence: .96, overlapRatio: 1, recommendation: { evidenceStatus } };
  assert.equal(relationshipQualityClass(edge), tone);
  assert.equal(relationshipQualityLabel(edge), label);
}
}
const dashboard = modelExports(dashboardModelText, () => ({}));
const graphModule = { exports: modelExports(metadataImpactText, () => dashboard) };
const mapping = { leftField: '订单号', rightField: '订单编号' };
const candidate = { leftTableKey: 'orders', rightTableKey: 'refunds', fieldMappings: [mapping], joinType: 'left', confidence: 0.9, reasons: ['候选理由'] };
{
  const { getDashboardWidgetConfigurationIssue } = dashboard;
  const data = { tableColumns: { orders: ['订单号'], refunds: ['订单编号', '金额', '类型'] }, config: { relationships: [] } };
  const preAggregation = { enabled: true, groupFields: ['订单编号'], measures: [
    { field: '金额', aggregation: 'sum', outputField: '退款总额' },
    { field: '类型', aggregation: 'none', outputField: '退款类型' },
  ] };
  const right = field => ({ side: 'right', field });
  const issue = (group, metric) => getDashboardWidgetConfigurationIssue(data, {
    type: 'bar', dataMode: 'relationship', relationship: { ...candidate, preAggregation,
      aggregation: 'sum', groupFields: [right(group)], measure: right(metric) },
  });
  assert.equal(issue('退款类型', '退款总额'), null);
  assert.equal(issue('订单编号', '金额'), null, 'existing widgets may refer to the unique original measure');
  assert.ok(issue('类型', '退款总额'), 'grouping requires the projected name');
  assert.ok(issue('退款类型', '订单编号'), 'a grouping key is not a projected measure');
  const canMigrate = (group, metric, joinType = 'left', aggregation = metric ? 'sum' : 'match-rate', capabilities = {}) => {
    const relationship = { ...candidate, preAggregation, groupFields: [right(group)],
      aggregation, measure: metric && right(metric) };
    const module = { moduleKey: 'chart', config: { relationship } };
    return graphModule.exports.buildRelationshipWidgetMigrationPlan(
      { ...data, config: { dashboardModules: [module] } }, [{ moduleKey: 'chart' }], { ...relationship, joinType }, capabilities)[0].compatible;
  };
  for (const join of ['left', 'inner', 'lookup']) assert.equal(canMigrate('退款类型', null, join), join === 'left');
  assert.ok(canMigrate('退款类型', '退款总额'));
  assert.ok(canMigrate('退款类型', '金额'));
  const text = { 类型: { numeric: false, typeLabel: '文本字段' } };
  for (const aggregation of ['sum', 'avg', 'min', 'max', 'count-distinct', 'count']) {
    assert.equal(canMigrate('订单编号', '退款类型', 'left', aggregation, text), aggregation.startsWith('count'));
  }
  assert.equal(canMigrate('订单编号', '类型', 'left', 'avg', text), false);
  assert.ok(canMigrate('订单编号', '退款类型'));
  assert.ok(canMigrate('订单编号', '退款类型', 'left', 'sum', { 类型: { numeric: false, typeLabel: '空字段' } }));
  assert.ok(canMigrate('订单编号', '退款类型', 'left', 'sum', { 类型: { numeric: true } }));
  assert.equal(canMigrate('类型', '退款总额'), false);
  preAggregation.measures.push({ field: '金额', aggregation: 'avg', outputField: '平均退款' });
  assert.equal(canMigrate('退款类型', '金额'), false);
  assert.ok(issue('退款类型', '金额'), 'ambiguous source fields require an output name');
  assert.equal(issue('退款类型', '平均退款'), null);
  data.tableColumns.refunds = ['订单编号', '类型'];
  assert.match(issue('退款类型', '退款总额').description, /金额/);

  const model = modelExports(fs.readFileSync(path.join(projectRoot, 'frontend/src/dashboardWidgetModel.ts'), 'utf8'),
    name => name === './dashboardModel' ? dashboard :
      { createFilterRule: field => ({ field, id: 'new' }), uniqueFieldNames: fields => [...new Set(fields)] });
  const relation = { ...candidate, preAggregation, groupFields: [right('退款类型')] };
  const widget = { id: 'refunds-by-type', type: 'bar', dataMode: 'relationship', relationship: relation };
  const link = field => model.getDashboardFilterSourceTableKey(data, widget, field);
  assert.equal(link(), '', 'a renamed output cannot create a source filter');
  data.tableColumns.refunds.push('退款类型', '金额', '门店');
  assert.equal(link('退款类型'), '', 'a same-named raw column does not identify a projected alias');
  const raw = { enabled: true, field: '退款类型', sourceTableKey: 'refunds' };
  assert.deepEqual(model.getDashboardApplicableFilters(data, widget, [raw]), []);
  assert.deepEqual(model.getRelationshipApplicableFilters(relation, data, [raw]), []);
  for (const field of ['门店', '金额']) {
    const incompatible = { ...raw, field };
    assert.deepEqual(model.getDashboardApplicableFilters(data, widget, [incompatible]), [],
      'an absent or ambiguous projection must not receive a source filter');
    assert.deepEqual(model.getRelationshipApplicableFilters(relation, data, [incompatible]), []);
  }
  assert.equal(model.getRelationshipApplicableFilters(relation, data, [{ ...raw, field: '类型' }])[0].side, 'right',
    'a unique source field resolves to its renamed measure');
  preAggregation.measures.push({ field: '门店', aggregation: 'none', outputField: '门店' });
  relation.groupFields = [right('门店')];
  assert.equal(link(), 'refunds');
  assert.equal(link('门店'), 'refunds');
  data.tableColumns.orders.push('门店');
  const other = { ...raw, field: '门店', sourceTableKey: 'orders', origin: 'interactive-filter' };
  const rules = model.upsertDashboardFieldControlFilter(data, widget, [other], '门店', 'equals', '分店');
  assert.deepEqual(rules.map(rule => rule.sourceTableKey), ['orders', 'refunds']);
  assert.deepEqual(model.getRelationshipApplicableFilters(relation, data, rules).map(rule => rule.side), ['left', 'right']);
  preAggregation.measures[0].outputField = '金额';
  relation.groupFields = [right('金额')];
  assert.equal(link('金额'), '', 'a grouped sum is not a raw amount');
  relation.groupFields = [right('订单编号')];
  assert.equal(link('订单编号'), 'refunds');
  relation.groupFields = [{ side: 'left', field: '门店' }];
  assert.equal(link('门店'), 'orders');
}
const saved = { ...candidate, relationKey: 'saved', enabled: false, joinType: 'inner', fieldMappings: [mapping, { leftField: 'sku', rightField: '商品编号' }], relationFilters: [{ field: '状态', operator: 'equals', value: '有效' }] };
const graphPayload = (relationships, recommendations) => ({ config: { relationships, relationshipRecommendations: recommendations, dashboardModules: [], dashboards: [], importJobs: [] } });
const validated = { ...saved, validation: { status: 'validated', validatedAt: '2026-05-01T12:00:00' } };
const stateForJobs = (...importJobs) => graphModule.exports.getRelationshipValidationState(
  { config: { importJobs } }, validated,
);
const latePreview = { tableKey: 'orders', status: 'preview-ready', createdAt: '2026-05-01T12:00:02' };
const sealedImport = { ...latePreview, status: 'succeeded', createdAt: '2026-05-01T11:59:59', updatedAt: '2026-05-01T12:01:00' };
for (const status of ['staging', 'planning', 'preview-ready']) {
  assert.equal(stateForJobs({ ...latePreview, status }), 'validated', status);
  assert.equal(stateForJobs({ ...latePreview, status, committedAt: latePreview.createdAt }), 'stale', status);
}
assert.equal(stateForJobs({ ...sealedImport, committedAt: '2026-05-01T11:59:59' }), 'validated', 'later receipt maintenance cannot age validation');
assert.equal(stateForJobs({ ...sealedImport, committedAt: '2026-05-01T12:00:00' }), 'validated', 'equal historical timestamps retain validation');
assert.equal(stateForJobs({ ...sealedImport, committedAt: '2026-05-01T12:00:01' }), 'stale', 'a later sealed commit ages validation');
assert.equal(stateForJobs({ ...sealedImport, status: 'failed', committedAt: '2026-05-01T12:00:01' }), 'stale', 'a proven business commit survives its task status');
assert.equal(stateForJobs({ ...sealedImport, tableKey: 'unrelated', committedAt: '2026-05-01T12:00:01' }), 'validated');
assert.equal(stateForJobs(sealedImport), 'validated', 'older durable snapshots fall back to creation time');
assert.equal(stateForJobs({ ...sealedImport, committedAt: 'invalid' }), 'validated', 'malformed projected times fall back to creation time');
assert.equal(stateForJobs({ ...sealedImport, createdAt: latePreview.createdAt, committedAt: 'invalid' }), 'stale');
for (const status of ['success', 'succeeded', 'failed', 'canceled', 'preview-stale', 'committing']) {
  assert.equal(stateForJobs(latePreview, { ...latePreview, createdAt: '2026-05-01T12:00:01', status }), 'stale', status);
}
assert.equal(stateForJobs({ tableKey: 'orders', status: 'success', updatedAt: latePreview.createdAt }), 'validated', 'legacy only-update time is not a commit');
const reverse = { ...candidate, leftTableKey: 'refunds', rightTableKey: 'orders', fieldMappings: [{ leftField: '订单编号', rightField: '订单号' }] };
const partial = { ...candidate, fieldMappings: [saved.fieldMappings[1]] };
const unrelated = { ...candidate, rightTableKey: 'other' };
const edges = graphModule.exports.buildRelationshipGraphEdges(graphPayload([saved], [candidate, reverse, partial, unrelated]));
assert.equal(edges.length, 2);
assert.equal(edges.filter((edge) => !edge.saved).length, 1);
assert.equal(edges.find((edge) => !edge.saved).rightTableKey, 'other');
assert.equal(edges.find((edge) => edge.saved).recommendation, undefined);
assert.equal(graphModule.exports.buildRelationshipGraphEdges(graphPayload([], [candidate])).length, 1);
assert.equal(graphModule.exports.buildRelationshipGraphEdges(graphPayload([saved], [])).length, 1);

// An enriched compound rule and an independent saved single-key draft both remain visible.
const draft = { ...candidate, relationKey: 'draft', enabled: true };
assert.equal(graphModule.exports.buildRelationshipGraphEdges(graphPayload([saved, draft], [])).length, 2);
assert.doesNotMatch(relationshipWorkspaceText, /coveredDraftKeys/);

// Bind existing identities first and use definitions for orphan or legacy widgets. Preserve source order.
const usageQuery = { ...saved, joinType: 'inner' };
const usageWidgets = [
  { relationKey: 'different', ...candidate },
  { ...usageQuery, relationKey: 'definition-only' },
  { ...candidate, relationKey: saved.relationKey },
  usageQuery,
  { ...usageQuery, relationKey: '', relationFilters: [] },
  { ...usageQuery, relationKey: '', preAggregation: { enabled: true, groupFields: ['sku'], measures: [] } },
];
const usagePayload = graphPayload([saved], []);
usagePayload.config.dashboards = [{ key: 'known', name: '已命名看板' }];
usagePayload.config.dashboardModules = usageWidgets.map((relationship, index) => ({
  moduleKey: index < 3 ? 'repeated' : `widget-${index}`, title: '', chartType: 'table',
  dashboardKey: index % 2 ? 'known' : undefined,
  config: { relationship, ...(index % 2 ? { dataMode: 'relationship' } : {}) },
}));
usagePayload.config.dashboardModules.push(
  { ...usagePayload.config.dashboardModules[3], config: { relationship: usageQuery, dataMode: 'table' } },
  { moduleKey: 'unrelated', config: {} },
);
const usageEdge = graphModule.exports.buildRelationshipGraphEdges(usagePayload)[0];
assert.deepEqual(usageEdge.usedWidgets.map((item) => item.moduleKey), ['repeated', 'repeated', 'widget-3']);
assert.deepEqual(usageEdge.usedDashboardNames, ['已命名看板', 'default']);
assert.equal(usageEdge.usedWidgets[0].title, '未命名组件');
const usageReader = graphModule.exports.buildWorkspaceRelationshipGraphs(usagePayload, usagePayload, []).readUsage;
const usageSignature = graphModule.exports.querySignature(usageEdge.relationship);
assert.deepEqual(usageReader(usageSignature, usageEdge.relationship.relationKey), usageEdge.usedWidgets);
assert.deepEqual(usageReader(usageSignature), [usageEdge.usedWidgets[0]], 'a named widget cannot be reassigned by a matching definition');
assert.deepEqual(usageReader('other-definition', usageEdge.relationship.relationKey), usageEdge.usedWidgets.slice(1));
const noUsagePayload = graphPayload([], []);
assert.deepEqual(graphModule.exports.buildWorkspaceRelationshipGraphs(noUsagePayload, noUsagePayload, [])
  .readUsage(usageSignature, usageEdge.relationship.relationKey), []);
assert.equal(graphModule.exports.findSavedRelationshipForQuery(usagePayload, { ...usageQuery, relationKey: '' }), saved);
assert.equal(graphModule.exports.findSavedRelationshipForQuery(usagePayload, { ...usageQuery, relationFilters: [] }), undefined);
assert.equal(graphModule.exports.findSavedRelationshipForQuery(usagePayload, { ...usageQuery, fieldMappings: [] }), undefined);

// A conflict copy can share a definition with a model referenced by an existing dashboard.
const copy = { ...saved, relationKey: 'test-copy', name: 'copy' };
const copies = graphPayload([saved, copy], []);
copies.config.dashboardModules = [{ dashboardKey: 'shop', moduleKey: 'k', chartType: 'table',
  config: { dataMode: 'relationship', relationship: usageQuery } }];
copies.config.dashboards = [{ key: 'shop', templateRevision: 'reviewed' }];
const copyEdges = graphModule.exports.buildRelationshipGraphEdges(copies);
assert.equal(copyEdges.length, 2);
assert.notEqual(copyEdges[0].key, copyEdges[1].key);
assert.deepEqual(copyEdges.map(e => e.usedWidgets.length), [1, 0]);
assert.equal(graphModule.exports.findSavedRelationshipForQuery(copies, copy), copy);
assert.equal(graphModule.exports.findSavedRelationshipForQuery(copies, { ...copy, relationKey: '' }), undefined);
assert.deepEqual(graphModule.exports.confirmedRelationshipWidgets(copies, copyEdges[0].usedWidgets),
  [{ dashboardKey: 'shop', moduleKey: 'k', revision: 'reviewed' }]);

let usageDefinitionReads = 0;
const indexedPayload = graphPayload(Array.from({ length: 150 }, (_, index) => ({
  ...saved, relationKey: `relation-${index}`, leftTableKey: `table-${index}`,
})), []);
indexedPayload.config.dashboardModules = Array.from({ length: 600 }, (_, index) => ({
  moduleKey: `widget-${index}`, chartType: 'table', config: { relationship: {
    ...indexedPayload.config.relationships[index % 150], relationKey: '',
    get relationFilters() { usageDefinitionReads++; return saved.relationFilters; },
  } },
}));
const indexedEdges = graphModule.exports.buildRelationshipGraphEdges(indexedPayload);
assert.equal(indexedEdges.length, 150);
assert.ok(indexedEdges.every((edge) => edge.usedWidgets.length === 4));
assert.equal(usageDefinitionReads, 600, 'each component definition should be inspected once, not once per edge');
const emptyGraphPayload = { ...indexedPayload, config: { ...indexedPayload.config, relationships: [] } };
assert.deepEqual(graphModule.exports.buildRelationshipGraphEdges(emptyGraphPayload), []);
assert.equal(usageDefinitionReads, 600, 'an empty graph must not inspect component definitions');
// Reusing the same payload after an update must not retain a cross-workspace or stale global index.
indexedPayload.config.dashboardModules = [];
assert.ok(graphModule.exports.buildRelationshipGraphEdges(indexedPayload).every((edge) => !edge.usedWidgets.length));

const referenceTable = '达人映射';
const ordinaryCollision = { ...saved, leftTableKey: 'orders', rightTableKey: `legacy::${referenceTable}` };
const referenceCollision = { ...saved, leftTableKey: 'orders::legacy', rightTableKey: referenceTable };
const referenceRelationship = { ...saved, leftTableKey: 'reference', rightTableKey: 'orders', relationKey: 'reference-relation' };
const duplicateRelationKey = { ...saved, rightTableKey: 'ordinary' };
const workspaceGraph = graphPayload(
  [ordinaryCollision, referenceCollision, referenceRelationship, duplicateRelationKey],
  [{ ...unrelated, rightTableKey: 'reference', existing: true }],
);
workspaceGraph.config.dashboards = usagePayload.config.dashboards;
let workspaceDefinitionReads = 0;
workspaceGraph.config.dashboardModules = usagePayload.config.dashboardModules.map((module) => ({
  ...module, config: { ...module.config, ...(module.config.relationship && { relationship: {
    ...module.config.relationship,
    get relationFilters() { workspaceDefinitionReads++; return module.config.relationship.relationFilters; },
  } }) },
}));
const analyticalGraph = { config: {
  ...workspaceGraph.config, relationships: [ordinaryCollision, referenceRelationship, duplicateRelationKey],
} };
const referenceSources = [{ tableKey: referenceTable }, { tableKey: 'reference' }];
const { buildRelationshipGraphEdges, buildWorkspaceRelationshipGraphs } = graphModule.exports;
const fieldCollision = [
  { ...saved, relationKey: 'equals-left', fieldMappings: [{ leftField: 'a=b', rightField: 'c' }] },
  { ...saved, relationKey: 'equals-right', fieldMappings: [{ leftField: 'a', rightField: 'b=c' }] },
];
for (const distinct of [[ordinaryCollision, referenceCollision], fieldCollision]) {
  const edges = buildRelationshipGraphEdges(graphPayload(distinct, []));
  assert.deepEqual(edges.map((edge) => edge.relationship), distinct, 'Distinct table or field names must remain separate edges.');
}
const expectedWorkspaceEdges = {
  relationshipGraphEdges: buildRelationshipGraphEdges(analyticalGraph),
  referenceGraphEdges: buildRelationshipGraphEdges(workspaceGraph).filter((edge) => (
    edge.saved && referenceSources.some((source) => source.tableKey === edge.leftTableKey || source.tableKey === edge.rightTableKey)
  )),
};
const twoIndexes = workspaceDefinitionReads;
assert.ok(twoIndexes > 0);
workspaceDefinitionReads = 0;
const { relationshipGraphEdges, referenceGraphEdges, readUsage } = buildWorkspaceRelationshipGraphs(workspaceGraph, analyticalGraph, referenceSources);
assert.deepEqual({ relationshipGraphEdges, referenceGraphEdges }, expectedWorkspaceEdges);
assert.equal(workspaceDefinitionReads * 2, twoIndexes, 'Analytical and reference graphs should read each widget definition once together.');
assert.ok(expectedWorkspaceEdges.relationshipGraphEdges.some((edge) => edge.relationship === ordinaryCollision));
assert.ok(expectedWorkspaceEdges.referenceGraphEdges.some((edge) => edge.relationship === referenceCollision));
assert.ok(expectedWorkspaceEdges.referenceGraphEdges.some((edge) => edge.relationship === referenceRelationship));
assert.ok(!expectedWorkspaceEdges.referenceGraphEdges.some((edge) => !edge.saved));
const inspectedDefinitions = workspaceDefinitionReads;
for (const edge of relationshipGraphEdges.filter((candidate) => candidate.saved)) {
  assert.deepEqual(readUsage(graphModule.exports.querySignature(edge.relationship), edge.relationship.relationKey), edge.usedWidgets);
}
assert.equal(workspaceDefinitionReads, inspectedDefinitions, 'Draft usage lookups should reuse the graph index.');
workspaceDefinitionReads = 0;
assert.deepEqual(buildWorkspaceRelationshipGraphs(workspaceGraph, analyticalGraph, []).referenceGraphEdges, []);
assert.equal(workspaceDefinitionReads * 2, twoIndexes, 'A missing reference source list should leave only the analytical index build.');
const emptyProjections = buildWorkspaceRelationshipGraphs(emptyGraphPayload, emptyGraphPayload, referenceSources);
assert.deepEqual(emptyProjections.relationshipGraphEdges, []);
assert.deepEqual(emptyProjections.referenceGraphEdges, []);
assert.equal(usageDefinitionReads, 600, 'Empty projections together must not inspect component definitions.');

const canvasFieldSemantics = compileTypeScriptFixture(ts, fieldSemanticsText, 'fieldSemantics.ts')({ './dashboardModel': {} });
const { buildRelationshipTableViews } = compileTypeScriptFixture(ts, relationshipCanvasModelText, 'relationshipCanvasModel.ts')({
  './fieldSemantics': canvasFieldSemantics,
});
const canvasPayload = {
  config: { fieldSemantics: [] },
  summary: { tableCounts: { orders: 3, clients: 2 } },
  tableColumns: { orders: ['order_id', 'client_id'], clients: ['client_id'] },
};
const canvasTables = [{ tableKey: 'orders', name: 'Orders' }, { tableKey: 'clients', name: 'Clients' }];
const canvasReferences = [{
  tableKey: referenceTable, name: 'Talent', columns: ['talent_id'], rowCount: 1, exists: true,
  pluginEnabled: true, relationshipKeyFields: ['talent_id'],
}];
const canvasEdge = (leftTableKey, leftField, rightTableKey, rightField, saved) => ({
  leftTableKey, rightTableKey, saved, fieldMappings: [{ leftField, rightField }],
});
const ordinaryCanvasEdge = canvasEdge('orders', 'client_id', 'clients', 'client_id', false);
const referenceCanvasEdge = canvasEdge('orders', 'order_id', referenceTable, 'talent_id', true);
const selfCanvasEdge = canvasEdge('orders', 'client_id', 'orders', 'client_id', true);
const interleavedCanvasEdges = [ordinaryCanvasEdge, referenceCanvasEdge, selfCanvasEdge, ordinaryCanvasEdge];
const projectedCanvas = buildRelationshipTableViews(canvasPayload, canvasTables, interleavedCanvasEdges, canvasReferences);
assert.deepEqual(projectedCanvas, buildRelationshipTableViews(canvasPayload, canvasTables, [
  ordinaryCanvasEdge, selfCanvasEdge, ordinaryCanvasEdge, referenceCanvasEdge,
], canvasReferences));
assert.deepEqual(projectedCanvas.map(({ tableKey, relationshipCount, locked, fields }) => [
  tableKey, relationshipCount, locked, fields.map(({ name, relationshipCount, saved }) => [name, relationshipCount, saved]),
]), [
  ['orders', 4, false, [['client_id', 4, true], ['order_id', 1, true]]],
  ['clients', 2, false, [['client_id', 2, false]]],
  [referenceTable, 1, true, [['talent_id', 1, true]]],
]);

const relationshipModel = { exports: {} };
new Function('module', 'exports', ts.transpileModule(relationshipModelText, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
}).outputText)(relationshipModel, relationshipModel.exports);
const { relationshipQualityClass, relationshipQualityLabel, relationshipRecommendationSummary } = relationshipModel.exports;
for (const [edge, quality, label, summary] of [
  [{ saved: true, validationState: 'validated', usedWidgets: [{}] }, 'validated', '已验证', /被 1 个看板组件复用/],
  [{ saved: true, validationState: 'stale', confidence: 1 }, 'stale', '需重新验证', /曾完成验证/],
  [{ saved: true, confidence: 1 }, 'draft', '待验证草案', /尚未通过样本预览/],
  [{ confidence: 0.95, overlapRatio: 0.8, recommendation: { evidenceStatus: 'strong' } }, 'strong', '高置信', /覆盖较好/],
  [{ confidence: 0.85, overlapRatio: 0.2, recommendation: { evidenceStatus: 'supported' } }, 'medium', '待确认', /仍需预览确认/],
  [{ confidence: 0.85, overlapRatio: 0.1999, recommendation: { evidenceStatus: 'review-required' } }, 'review-required', '需复核', /业务粒度/],
  [{ confidence: 0.7, overlapRatio: 0, recommendation: { evidenceStatus: 'no-overlap' } }, 'weak', '低置信', /样本值暂未重合/],
  [{ confidence: 0.6999, overlapRatio: 0.1, recommendation: { evidenceStatus: 'weak-overlap' } }, 'weak', '低置信', /推荐信号较弱/],
  [{ confidence: 0.95, overlapRatio: 1 }, 'unverified', '待核验', /初步样本/],
  [{}, 'unverified', '待核验', /初步样本/],
]) {
  assert.equal(relationshipQualityClass(edge), quality);
  assert.equal(relationshipQualityLabel(edge), label);
  assert.match(relationshipRecommendationSummary(edge), summary);
}

requirePattern(sourceApiText, /export async function analyzeFieldProfiles\([\s\S]*?fieldProfiles: FieldProfileConfig\[\][\s\S]*?\/api\/field-profiles\/analyze/, 'manual-field-profile-api-missing', 'Field profiles should have an explicit operation-backed analysis API.');
requirePattern(sourceWorkspaceText, /useOperationRequest\('field-profile-analysis'\)[\s\S]*?analyzeFieldProfiles\([\s\S]*?分析全部字段[\s\S]*?onAnalyzeField/, 'manual-field-profile-actions-missing', 'Data sources should offer whole-table and single-field manual analysis actions.');
requirePattern(inspectorText, /useOperationRequest\('field-check'\)[\s\S]*?if \(!confirming \|\| !available[\s\S]*?checkSourceField[\s\S]*?request.isCurrent\(lease\)/, 'source-check-consent-missing', 'Full checks require confirmation and scoped cancellation.');
requirePattern(fs.readFileSync(path.join(projectRoot, 'frontend/src/fieldCheckApi.ts'), 'utf8'), /!field \|\| !checks.length[\s\S]*?\/api\/field-checks[\s\S]*?\/api\/field-profiles\/history/, 'source-check-api-missing', 'Partial checks and history must use separate endpoints.');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const control = (props) => React.createElement('span', null, props.children);
const modules = {
  './Button': { __esModule: true, default: control },
  '@douyinfe/semi-icons': new Proxy({}, { get: () => control }),
  './dashboardModel': { isDateLikeColumn: () => false, isIdentifierColumn: () => false },
  './displayFormat': { formatLocalTimestamp: String },
  './tableFieldModel': { getFieldLabel: (_map, field) => field },
  './metadataImpact': { getSourceAssets: () => ({ relationships: [], views: [], widgets: [] }) },
  './useOperationRequest': { useOperationRequest: () => ({ status: 'idle' }) },
  './OperationFeedback': { OperationFeedback: () => null },
  './fieldCheckApi': new Proxy({}, { get: () => () => { throw new Error('unexpected automatic request'); } }),
};
function qualityComponent(source) {
  const mod = { exports: {} };
  new Function('require', 'module', 'exports', ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText)(key => modules[key] ?? require(key), mod, mod.exports);
  return mod.exports;
}
for (const name of ['fieldChecks', 'fieldSemantics']) {
  modules['./' + name] = qualityComponent(fs.readFileSync(path.join(projectRoot, 'frontend/src/' + name + '.ts'), 'utf8'));
}
modules['./SourceFieldInspector'] = qualityComponent(inspectorText);
const { SourceQualityWorkbench } = qualityComponent(sourceQualityWorkbenchText);
const Results = qualityComponent(checkResultsText).default;
const { checkSample, suggestedChecks } = modules['./fieldChecks'];
let sampleReads = 0;
const sampleRows = [100, 200].map(value => ({ get amount() { sampleReads++; return value; } }));
const profile = { field: 'amount', tableKey: 'orders', rowCount: 2, nonEmptyCount: 2, emptyCount: 0,
  emptyRate: 0, distinctCount: 2, numericRatio: 1, values: [], samples: [],
  analysis: { kind: 'number', label: '数值字段', stats: [{ label: '中位数', value: '150', hint: '前 2 个非空值' }],
    distribution: { title: '数值分布', basis: '非随机样本', items: [] },
    details: { title: '数值范围与分位数', basis: '非随机样本', items: [{ label: 'P75', value: '175' }] }, advice: [] } };
const qualityProps = {
  payload: { tableData: { orders: sampleRows } }, module: { tableKey: 'orders' }, fieldConfigMap: new Map(),
  totalRows: 2, preview: { tab: 'fields', selected: 'amount' },
  fieldProfileItems: [{ column: 'amount', semantic: { role: 'measure' }, index: 0, cachedProfile: profile },
    { column: 'order', semantic: { role: 'identifier' }, index: 1 }],
};
const renderQuality = (patch = {}) => renderToStaticMarkup(React.createElement(SourceQualityWorkbench, { ...qualityProps, ...patch }));
const defaults = renderQuality();
for (const label of ['字段用途', '编号', '数值', '查看上次结果', '检查样本', '零值和短横线', '完整分析此字段']) assert.ok(defaults.includes(label));
assert.doesNotMatch(defaults, /已查看字段评分|健康字段|数值范围与分位数|P75/);
assert.doesNotMatch(renderQuality({ readOnly: true }), /完整分析此字段/);
assert.match(renderQuality({ preview: { tab: 'fields', selected: 'order' } }), /重复编号/);
const channel = (source) => renderQuality({ fieldProfileItems: [{ column: '销售渠道', index: 0, semantic: { source, role: 'text' } }] });
assert.match(channel('auto'), /有多少种取值/);
assert.match(channel('manual'), /首尾空格/);
assert.equal(sampleReads, 0, 'opening the field catalog and cached summaries must not read sample cells');
const history = renderToStaticMarkup(React.createElement(Results, { result: 'profile', cachedProfile: profile, totalRows: 3 }));
assert.match(history, /数值范围与分位数/);
assert.match(history, /记录数已变化/);
const shares = renderToStaticMarkup(React.createElement(Results, {
  result: { scope: 'sample', checks: ['top'], field: '销售渠道', checkedAt: 'now',
    stats: { rows: 10, nonEmpty: 8, top: [{ value: '店铺', count: 3 }] } }, totalRows: 12,
}));
assert.match(shares, /width:37\.5%/, 'Bars show the actual share of occupied rows, even for the largest group');
assert.match(shares, /3 行 · 37\.5%/);
assert.equal(sampleReads, 0, 'history is separate from current sample data');
assert.deepEqual(checkSample(sampleRows, 'amount', ['blank']), { rows: 2, blank: 0 });
assert.equal(sampleReads, 2, 'explicit sample checks read only the requested column once');
assert.throws(() => checkSample(sampleRows, 'amount', []));
assert.throws(() => checkSample(sampleRows, 'missing', ['blank']));
const check = (values, checks) => checkSample(values.map(value => ({ value })), 'value', checks);
assert.deepEqual(check(['0001', '1', ' 1 ', '', null], ['duplicates', 'blank']), { rows: 5, blank: 2, duplicates: 1 });
assert.deepEqual(check(['-', '', ' ', 0, '￥1,000', '20%', 'n/a', '1,2'], ['zeroDash', 'numberFormat', 'median']),
  { rows: 8, dash: 1, zero: 1, numbers: 3, invalidNumbers: 2, median: .2 });
const zeros = ['0000,000', '0000', '0,000', '¥00,000.00', '-.0%', '0,0', '-'];
assert.deepEqual(check(zeros, ['zeroDash']), { rows: 7, zero: 4, dash: 1 });
assert.deepEqual(check(zeros, ['zeroDash', 'numberFormat']), { rows: 7, zero: 4, dash: 1, numbers: 4, invalidNumbers: 2 });
assert.deepEqual(check(['2024/2/29', '2025-02-29', '2026-04-30 18:20', '-', ''], ['dateFormat', 'dateRange']),
  { rows: 5, dash: 1, dates: 2, invalidDates: 1, earliest: '2024-02-29 00:00:00', latest: '2026-04-30 18:20:00' });
assert.deepEqual(check(['A', 'B', 'B', ' '], ['top']), { rows: 4, nonEmpty: 3, top: [{ value: 'B', count: 2 }, { value: 'A', count: 1 }] });
assert.deepEqual(check(['', '　测 试 ', '😄'], ['spaces', 'length']), { rows: 3, spaces: 1, shortest: 1, longest: 3 });
assert.deepEqual(check([-1, 0, .5, 1, 10, 100, 1000, 10000], ['distribution']).distribution, Array(8).fill(1));
assert.deepEqual(suggestedChecks('identifier', '订单号').initial, ['blank', 'duplicates']);
assert.deepEqual(suggestedChecks('measure', '收入').initial, ['blank', 'zeroDash']);
requirePattern(sourceApiText, /export type TableDuplicateReport[\s\S]*?duplicateGroupCount:\s*number[\s\S]*?duplicateRowCount:\s*number[\s\S]*?excessDuplicateRows:\s*number[\s\S]*?\/api\/table-duplicates\/analyze/, 'table-duplicate-api-contract-missing', 'Whole-table duplicate analysis should expose distinct group, involved-row, and excess-row counts.');
requirePattern(sourceWorkspaceText, /打开数据源更多操作[\s\S]*?整表查重<\/button>[\s\S]*?分析全部字段/, 'table-duplicate-toolbar-order-missing', 'The whole-table duplicate health check should appear immediately before all-field analysis.');
requirePattern(sourceDuplicateDialogText, /useOperationRequest\('table-duplicate-analysis'\)[\s\S]*?将所选字段组合视为唯一键[\s\S]*?全选[\s\S]*?清空[\s\S]*?重复组合[\s\S]*?涉及记录[\s\S]*?多余重复/, 'table-duplicate-dialog-contract-missing', 'The duplicate dialog should default to a composite key workflow and keep unambiguous result counts.');
requirePattern(sourceDuplicateDialogText, /useState<string\[\]>\(\(\) => \[\.\.\.availableFields\]\)[\s\S]*?analyzeTableDuplicates\([\s\S]*?sampledGroups/, 'table-duplicate-default-all-missing', 'All raw fields should be selected by default and duplicate samples should render from the explicit request.');
requirePattern(serverText, /"\/api\/table-duplicates\/analyze"[\s\S]*?def analyze_table_duplicates\(self\)[\s\S]*?build_table_duplicate_report/, 'table-duplicate-server-route-missing', 'The server should expose an operation-backed read-only whole-table duplicate route.');
requirePattern(tableQueryToolsText, /def build_table_duplicate_report\([\s\S]*?GROUP BY[\s\S]*?__abcd_duplicate_group_count[\s\S]*?__abcd_excess_duplicate_rows/, 'table-duplicate-set-query-missing', 'Duplicate analysis should use one set-based grouped query instead of per-row lookups.');
requirePattern(widgetActionsText, /const rowCountPreset = preset\.aggregation === 'count' && !preset\.measure;[\s\S]*?rowCountPreset \? undefined : numericColumns\[0\]/, 'record-count-recommendation-inherits-measure', 'A record-count recommendation must execute COUNT(*) instead of inheriting the first numeric measure.');
if (/getFieldValueProfile\(/.test(sourceWorkspaceText)) {
  findings.push({ rule: 'frontend-sample-profile-fallback-remains', detail: 'The data-source screen must not silently synthesize an analysis profile from sample rows.' });
}
if (/font-size:\s*(?:\d(?:\.\d+)?|1[01](?:\.\d+)?)px/.test(sourceQualityStylesText)) {
  findings.push({ rule: 'source-quality-text-below-12px', detail: 'Source analysis labels and data values must remain legible at 12px or larger.' });
}


requirePattern(relationshipWorkspaceText,
  /const requestScope = getPayloadRequestScope\(payload\);[\s\S]*?isCurrentWorkspaceRequestScope\(requestScope\)[\s\S]*?recommendationRequest\.begin\(requestScope\)[\s\S]*?recommendRelationships\([\s\S]*?operationKey: lease\.operationKey, requestScope[\s\S]*?recommendationRequest\.canPublish\(lease\)/,
  'recommendation-scope-ownership-missing',
  'Relationship recommendations should capture the visible workspace for dispatch and publication.');

const appAst = ts.createSourceFile('App.tsx', appText, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
let recommendationPublisher;
function findRecommendationPublisher(node) {
  if (ts.isJsxAttribute(node) && node.name.getText(appAst) === 'onRecommendations') {
    recommendationPublisher = node.initializer?.expression;
  }
  ts.forEachChild(node, findRecommendationPublisher);
}
findRecommendationPublisher(appAst);
assert.ok(recommendationPublisher);
const workspaceClientSource = fs.readFileSync(path.join(projectRoot, 'frontend/src/workspaceClient.ts'), 'utf8');
const workspaceClient = compileTypeScriptFixture(ts, workspaceClientSource)({});
const originScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
const recommended = [{ leftTableKey: 'sales', rightTableKey: 'customers' }];
for (const keys of [originScope, { ...originScope, workspaceKey: 'sandbox-b' }, { ...originScope, userWorkspaceKey: 'user-b' }, undefined]) {
  const initial = { config: { preferenceSettings: { context: keys }, relationshipRecommendations: [] }, summary: { relationshipRecommendations: 0 } };
  let current = initial;
  const { publish } = compileTypeScriptFixture(ts, 'export const publish = ' + recommendationPublisher.getText(appAst))({}, {
    ...workspaceClient,
    setPayload: (update) => { current = update(current); },
  });
  publish(originScope, recommended);
  if (keys === originScope) {
    assert.equal(current.config.relationshipRecommendations, recommended);
    assert.equal(current.summary.relationshipRecommendations, 1);
  } else assert.equal(current, initial, 'An outside-scope receipt must not rewrite the current payload.');
}


const workspaceAst = ts.createSourceFile('RelationshipWorkspace.tsx', relationshipWorkspaceText, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
{
  const { react, render, reset } = createHookFixture();
  const cancel = () => {};
  const { useRelationshipWorkbenchController } = compileTypeScriptFixture(ts, relationshipControllerText)({
    react, './workspaceNavigation': workspaceNavigation, './workspaceClient': workspaceClient,
    '@douyinfe/semi-ui/lib/es/toast': {}, './metadataImpact': graphModule.exports,
    './dashboardModel': { inferDimensionColumns: () => [], inferMeasureColumns: () => [] },
    './fieldSemantics': { relationshipPreAggregationFieldCapabilities: () => ({}) },
    './relationshipModel': relationshipModel.exports, './relationshipApi': {}, './relationshipValidation': {},
    './useMetadataActionChannel': { useMetadataActionChannel: () => ({ cancel }) },
  });
  const analyticalPayload = {
    ...usagePayload, tableColumns: {}, tableData: {},
    config: { ...usagePayload.config, navigation: [], dashboardModules: workspaceGraph.config.dashboardModules },
  };
  const graphs = buildWorkspaceRelationshipGraphs(analyticalPayload, analyticalPayload, []);
  const workspace = workspaceAst.statements.find((node) => ts.isFunctionDeclaration(node) && node.name?.text === 'RelationshipWorkspace');
  const binding = workspace.body.statements.find((node) => ts.isVariableStatement(node)
    && node.declarationList.declarations.some(({ initializer }) => initializer && ts.isCallExpression(initializer)
      && ts.isIdentifier(initializer.expression) && initializer.expression.text === 'useRelationshipWorkbenchController'));
  assert.ok(binding, 'The workspace must wire its actual relationship controller.');
  const { draw } = compileTypeScriptFixture(ts, `export function draw() {
    ${binding.getText(workspaceAst)}
    return { draftUsageItems, editRelationship, setName, updateFieldMapping };
  }`)({}, {
    ...graphs, analyticalPayload, useRelationshipWorkbenchController,
    workspaceScopeKey: 'fixture:main', onSave: cancel, onAddAnalysisWidget: cancel, openRelationshipEditor: cancel,
  });
  const readsBeforeEditing = workspaceDefinitionReads;
  render(draw).editRelationship({ ...saved, name: 'Saved relationship' }, false);
  assert.deepEqual(render(draw).draftUsageItems, usageEdge.usedWidgets);
  render(draw).setName('Renamed relationship');
  assert.deepEqual(render(draw).draftUsageItems, usageEdge.usedWidgets);
  render(draw).updateFieldMapping(0, { rightField: 'different target field' });
  assert.deepEqual(render(draw).draftUsageItems, []);
  assert.equal(workspaceDefinitionReads, readsBeforeEditing, 'Draft edits must reuse the current graph usage index.');

  reset();
  const jsx = (type, props) => ({ type, props });
  const jsxRuntime = { jsx, jsxs: jsx, Fragment: 'fragment' };
  const descendants = (tree) => Array.isArray(tree) ? tree.flatMap(descendants) : tree?.props ? [tree, ...descendants(tree.props.children)] : [];
  const graphHooks = createHookFixture();
  const overviewCanvas = Symbol('overview');
  const modelCanvas = Symbol('model');
  const modelInputs = [];
  const classic = {
    './InterfaceMode': { useStudio: () => false },
    './dashboardMetricValue': { dashboardDataRevision: () => 'fixture' },
  };
  const graph = compileTypeScriptFixture(ts, relationshipGraphText, 'RelationshipGraphView.tsx')({
    ...classic, './RelationshipEffectButton': {},
    react: { ...graphHooks.react, lazy: (factory) => String(factory).includes('RelationshipModelCanvas') ? modelCanvas : Symbol('studio'), Suspense: 'suspense' },
    'react/jsx-runtime': jsxRuntime,
    './Button': 'button',
    '@douyinfe/semi-ui/lib/es/input': {},
    '@douyinfe/semi-icons': {},
    './dashboardModel': { formatCompactNumber: String },
    './displayFormat': {},
    './useHorizontalPanelResize': { useHorizontalPanelResize: () => cancel },
    './fieldSemantics': canvasFieldSemantics,
    './RelationshipOverviewCanvas': { RelationshipOverviewCanvas: overviewCanvas },
    './RelationshipValidationHistory': {},
    './relationshipModel': relationshipModel.exports,
    './relationshipCanvasModel': {
      buildRelationshipTableViews(...inputs) {
        modelInputs.push(inputs);
        return buildRelationshipTableViews(...inputs);
      },
    },
  });
  const { RelationshipWorkspace } = compileTypeScriptFixture(ts, relationshipWorkspaceText, 'RelationshipWorkspace.tsx')({
    ...classic, './DependentViews': {}, './studio/PreviewComparison': {}, './relationshipCanvasModel': { resolveCanvasReference: () => undefined },
    react: { ...react, lazy: () => Symbol('lazy'), Suspense: 'suspense' }, 'react/jsx-runtime': jsxRuntime, 'react-dom': { createPortal: (child) => child },
    './workspaceNavigation': workspaceNavigation, './workspaceClient': workspaceClient,
    './Button': 'button', '@douyinfe/semi-ui/lib/es/tag': {}, '@douyinfe/semi-ui/lib/es/toast': {}, '@douyinfe/semi-icons': {},
    './dashboardModel': {}, './AppDialogFrame': {}, './RelationshipAnalysisPanels': {}, './RelationshipDraftEditor': {},
    './metadataImpact': graphModule.exports, './RelationshipGraphView': graph, './TalentRelationshipSection': {},
    './relationshipModel': relationshipModel.exports, './relationshipApi': {}, './WorkspaceContextStrip': {},
    './operationStatus': { isActiveOperationStatus: () => false },
    './useOperationRequest': { useOperationRequest: () => ({ abandon: cancel }) },
    './useRelationshipWorkbenchController': { useRelationshipWorkbenchController },
  });
  const projectionPayload = {
    ...canvasPayload, tableData: {},
    config: {
      ...analyticalPayload.config,
      navigation: canvasTables.map((table) => ({ ...table, type: 'table' })),
      referenceSources: canvasReferences,
      relationships: [
        { ...saved, ...ordinaryCanvasEdge, relationKey: 'ordinary' },
        { ...saved, ...referenceCanvasEdge, relationKey: 'reference' },
      ],
      relationshipRecommendations: [],
    },
  };
  const drawWorkspace = () => descendants(render(() => RelationshipWorkspace({
    payload: projectionPayload, relationshipNavigatorHost: {},
  })));
  const drawGraph = (props) => descendants(graphHooks.render(() => graph.RelationshipGraphView(props)));
  const findProps = (tree, type) => tree.find((node) => node.type === type)?.props;
  const initialWorkspace = drawWorkspace();
  const navigator = findProps(initialWorkspace, graph.RelationshipNavigator);
  const graphProps = findProps(initialWorkspace, graph.RelationshipGraphView);
  assert.equal(navigator.edges.length, 2);
  assert.equal(graphProps.referenceEdgeKeys, navigator.referenceEdgeKeys, 'The graph and navigator share one reference membership set.');
  assert.equal(graphProps.visibleEdges, navigator.edges, 'The graph and navigator share one visible edge stream.');
  const referenceEdge = navigator.edges.find((edge) => navigator.referenceEdgeKeys.has(edge.key));
  const ordinaryEdge = navigator.edges.find((edge) => !navigator.referenceEdgeKeys.has(edge.key));
  assert.ok(referenceEdge && ordinaryEdge);
  navigator.onSelectEdge(referenceEdge.key);
  const selected = drawWorkspace();
  const selectedNavigator = findProps(selected, graph.RelationshipNavigator);
  const selectedGraph = findProps(selected, graph.RelationshipGraphView);
  assert.equal(selectedNavigator.selectedEdgeKey, referenceEdge.key);
  assert.equal(selectedGraph.selectedEdge, referenceEdge);
  assert.equal(selectedGraph.visibleEdges, navigator.edges, 'Selecting an edge must retain the current projection.');
  const overview = drawGraph(selectedGraph);
  const overviewProps = findProps(overview, overviewCanvas);
  assert.ok(modelInputs[0]?.includes(navigator.edges), 'The table model consumes the visible stream without repartitioning it.');
  assert.equal(overviewProps.edges, navigator.edges);
  overview.find((node) => node.type === 'button' && Array.isArray(node.props.children)
    && node.props.children.includes('建模')).props.onClick();
  const modelProps = findProps(drawGraph(selectedGraph), modelCanvas);
  assert.equal(modelProps.edges, overviewProps.edges);
  assert.equal(modelProps.tableViews, overviewProps.tableViews);
  assert.equal(modelInputs.length, 1, 'Changing the canvas mode must retain the current table model.');
  navigator.onSearchChange('clients');
  const filtered = drawWorkspace();
  const filteredNavigator = findProps(filtered, graph.RelationshipNavigator);
  const filteredGraph = findProps(filtered, graph.RelationshipGraphView);
  assert.deepEqual(filteredNavigator.edges, [ordinaryEdge]);
  assert.equal(filteredGraph.visibleEdges, filteredNavigator.edges);
  assert.equal(filteredGraph.selectedEdge, ordinaryEdge);
  const filteredModel = findProps(drawGraph(filteredGraph), modelCanvas);
  assert.equal(filteredModel.edges, filteredNavigator.edges);
  assert.ok(modelInputs[1]?.includes(filteredNavigator.edges), 'Filtering must update the same edge stream in the table model.');
}

const countExpressions = new Map();
function findRecommendationCounts(node) {
  if (ts.isObjectLiteralExpression(node)) {
    const label = node.properties.find((item) => ts.isPropertyAssignment(item) && item.name.getText(workspaceAst) === 'label');
    if (label && ts.isStringLiteral(label.initializer) && ['待评估', '优先确认'].includes(label.initializer.text)) {
      const value = node.properties.find((item) => ts.isPropertyAssignment(item) && item.name.getText(workspaceAst) === 'value');
      countExpressions.set(label.initializer.text, value.initializer.getText(workspaceAst));
    }
  }
  ts.forEachChild(node, findRecommendationCounts);
}
findRecommendationCounts(workspaceAst);
assert.equal(countExpressions.size, 2);
const countSource = 'export const counts = [' + [...countExpressions.values()].join(', ') + '];';
const loadCounts = compileTypeScriptFixture(ts, countSource);
let recommendationScans = 0;
const fixtureEdges = [{ saved: true, strength: 'strong' }, { saved: false, strength: 'strong' }, { saved: false, strength: 'weak' }];
const countedEdges = { filter: (predicate) => {
  recommendationScans++;
  return fixtureEdges.filter(predicate);
} };
const countGlobals = { relationshipGraphEdges: countedEdges, relationshipQualityClass: (edge) => edge.strength };
assert.deepEqual(loadCounts({}, { ...countGlobals, recommendationsGenerated: false }).counts, ['未运行', '—']);
assert.equal(recommendationScans, 0, 'Unpublished recommendation counts should not scan the graph.');
assert.deepEqual(loadCounts({}, { ...countGlobals, recommendationsGenerated: true }).counts, [2, 1]);
assert.equal(recommendationScans, 2);


for (const [surface, request, api] of [
  [sourceWorkspaceText, 'analysisRequest', 'analyzeFieldProfiles'],
  [sourceDuplicateDialogText, 'duplicateRequest', 'analyzeTableDuplicates'],
]) {
  requirePattern(surface, new RegExp('runSourceHealthOperation\\(\\s*' + request
    + ', requestScope, \\(options\\) => ' + api + '\\('),
    api + '-source-scope-owner-missing', 'Source health actions should share one scoped operation lifecycle.');
}

const sourceHealth = compileTypeScriptFixture(ts, fs.readFileSync(path.join(projectRoot, 'frontend/src/sourceHealthOperations.ts'), 'utf8'));
const capturedScope = { userWorkspaceKey: 'user-a', workspaceKey: 'sandbox-a' };
const testController = new AbortController();
const healthReceipt = { operationKey: 'health-a', status: 'succeeded' };
const lease = { controller: testController, operationKey: healthReceipt.operationKey };
const healthResponse = { operation: healthReceipt, fieldProfiles: [] };
for (const mode of ['publish-error', 'current', 'foreign', 'stale-success', 'current-error', 'stale-error']) {
  const events = [];
  let active = false;
  let finish;
  const receipt = new Promise((resolve, reject) => {
    finish = () => mode === 'current-error' || mode === 'stale-error'
      ? reject(new Error('Fixture failure')) : resolve(healthResponse);
  });
  const { runSourceHealthOperation } = sourceHealth({
    './workspaceClient': { isCurrentWorkspaceRequestScope: (scope) => scope === capturedScope && mode !== 'foreign' },
    '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: { error: (message) => events.push(['toast', message]) } },
  });
  const request = {
    begin: (scope) => { assert.equal(scope, capturedScope); active = true; events.push('begin'); return lease; },
    canPublish: (value) => { assert.equal(value, lease); return active && !mode.startsWith('stale'); },
    complete: (value, operation) => {
      assert.equal(value, lease);
      assert.equal(operation, healthReceipt);
      active = false;
      events.push('complete');
    },
    fail: (value, error, failure) => {
      assert.equal(value, lease);
      assert.equal(error.message, mode === 'publish-error' ? 'Fixture publication failure' : 'Fixture failure');
      assert.equal(failure, 'Source health fallback');
      active = false;
      events.push('fail');
    },
  };
  const pending = runSourceHealthOperation(request, capturedScope, (options) => {
    assert.deepEqual(options, { signal: testController.signal, operationKey: healthReceipt.operationKey, requestScope: capturedScope });
    events.push('query');
    return receipt;
  }, (result, scope) => {
    assert.equal(result, healthResponse);
    assert.equal(scope, capturedScope);
    events.push('publish');
    if (mode === 'publish-error') throw new Error('Fixture publication failure');
  }, 'Source health fallback');
  finish();
  await pending;
  if (mode === 'foreign') assert.deepEqual(events, []);
  else if (mode.startsWith('stale')) assert.deepEqual(events, ['begin', 'query']);
  else if (mode === 'publish-error') assert.deepEqual(events, ['begin', 'query', 'publish', 'fail', ['toast', 'Fixture publication failure']]);
  else if (mode.endsWith('error')) assert.deepEqual(events, ['begin', 'query', 'fail', ['toast', 'Fixture failure']]);
  else assert.deepEqual(events, ['begin', 'query', 'publish', 'complete']);
}

let sourceProfilePublisher;
function findSourceProfilePublisher(node) {
  if (ts.isJsxAttribute(node) && node.name.getText(appAst) === 'onProfilesAnalyzed') {
    sourceProfilePublisher = node.initializer?.expression;
  }
  ts.forEachChild(node, findSourceProfilePublisher);
}
findSourceProfilePublisher(appAst);
assert.ok(sourceProfilePublisher);
const newProfiles = [{ field: 'amount', tableKey: 'sales' }];
const otherProfiles = [{ field: 'quantity', tableKey: 'items' }];
for (const scope of [capturedScope, { ...capturedScope, userWorkspaceKey: 'user-b' }, { ...capturedScope, workspaceKey: 'sandbox-b' }, undefined]) {
  const initial = { config: { preferenceSettings: { context: scope } }, fieldProfiles: { items: otherProfiles } };
  let current = initial;
  const { publish } = compileTypeScriptFixture(ts, 'export const publish = ' + sourceProfilePublisher.getText(appAst))({}, {
    ...workspaceClient,
    setPayload: (update) => { current = update(current); },
  });
  publish(capturedScope, 'sales', newProfiles);
  if (scope === capturedScope) {
    assert.equal(current.fieldProfiles.sales, newProfiles);
    assert.equal(current.fieldProfiles.items, otherProfiles);
  } else assert.equal(current, initial, 'An outside-scope profile receipt must not rewrite the current payload.');
}

const payload = {
  ok: findings.length === 0,
  checked: {
    api: 'frontend/src/api.ts',
    relationshipApi: 'frontend/src/relationshipApi.ts',
    sourceApi: 'frontend/src/sourceApi.ts',
    dashboardModel: 'frontend/src/dashboardModel.ts',
    dashboardRelationshipWidget: 'frontend/src/DashboardRelationshipWidgetCard.tsx',
    dashboardWidgetChrome: 'frontend/src/DashboardWidgetCardChrome.tsx',
    dashboardWidgetProperties: 'frontend/src/DashboardWidgetPropertiesPanel.tsx',
    themeFinal: 'frontend/src/theme-final.css',
    app: 'frontend/src/App.tsx',
    widgetActions: 'frontend/src/useDashboardWidgetActions.ts',
    assetPanel: 'frontend/src/AssetPanel.tsx',
    metadataImpact: 'frontend/src/metadataImpact.ts',
    relationshipGraph: 'frontend/src/RelationshipGraphView.tsx',
    relationshipOverviewCanvas: 'frontend/src/RelationshipOverviewCanvas.tsx',
    relationshipModelCanvas: 'frontend/src/RelationshipModelCanvas.tsx',
    relationshipCanvasModel: 'frontend/src/relationshipCanvasModel.ts',
    relationshipWorkspace: 'frontend/src/RelationshipWorkspace.tsx',
    relationshipController: 'frontend/src/useRelationshipWorkbenchController.ts',
    relationshipDraftEditor: 'frontend/src/RelationshipDraftEditor.tsx',
    fieldSemantics: 'frontend/src/fieldSemantics.ts',
    relationshipAnalysisPanels: 'frontend/src/RelationshipAnalysisPanels.tsx',
    relationshipWorkbenchStyles: 'frontend/src/styles-relationships.css',
    sourceWorkspace: 'frontend/src/SourceWorkspace.tsx',
    sourceDuplicateDialog: 'frontend/src/SourceDuplicateCheckDialog.tsx',
    sourceQualityWorkbench: 'frontend/src/SourceQualityWorkbench.tsx',
    sourceQualityStyles: 'frontend/src/styles-source-quality.css',
    relationshipModel: 'frontend/src/relationshipModel.ts',
    types: 'frontend/src/types.ts',
    server: 'dashboard_server.py',
    dashboardWidgetCatalog: 'dashboard_widget_catalog.py',
    tableQueryTools: 'table_query_tools.py',
    export: 'export_dashboard_data.py',
    fieldProfiles: 'field_profiles.py',
    biMetadata: 'bi_metadata.py',
    validation: 'frontend/src/relationshipValidation.ts',
  },
  signalApiFunctions: ['previewRelationship', 'queryRelationship'],
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
