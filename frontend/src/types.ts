import type { OperationReceiptStatus } from './operationStatus';
import type { WorkspaceRequestScope } from './workspaceClient';

export type OperationStatus = 'idle' | 'stopped-locally' | 'cancel-accepted' | OperationReceiptStatus;
export interface OperationReceipt {
  schema?: 'abcd-operation-receipt/v1' | string;
  operationKey: string;
  userWorkspaceKey: string;
  workspaceKey: string;
  scope?: { userWorkspaceKey: string; workspaceKey: string };
  kind: string;
  status: OperationReceiptStatus;
  stage: string;
  progress: number | null;
  message: string;
  queuedAt?: string;
  startedAt: string;
  finishedAt: string | null;
  queueMs?: number;
  durationMs: number;
  totalMs?: number;
  timeoutSeconds: number;
  requestId?: string;
  cancelRequested: boolean;
  cancelable: boolean;
  error: {
    code: string;
    message: string;
    retryable?: boolean;
    requiresReview?: boolean;
    details?: Record<string, unknown>;
  } | null;
  result: Record<string, unknown>;
}
export type RequestOptions = { signal?: AbortSignal; operationKey?: string };
export type ScopedRequestOptions = RequestOptions & { requestScope?: WorkspaceRequestScope };
export interface QueryReceipt {
  requestId: string;
  serverDurationMs: number;
  cacheHit: boolean;
  inputRows: number;
  filteredRows: number;
  outputRows: number;
  canceled: boolean;
  timedOut: boolean;
  queryShape: {
    kind: 'table' | 'relationship';
    mode: 'detail' | 'aggregate';
    filterCount: number;
    filterOperators: Record<string, number>;
    groupCount: number;
    sortCount: number;
    measureCount: number;
    hasSearch: boolean;
    aggregation?: string;
    mappingCount?: number;
    relationFilterCount?: number;
    hasPreAggregation?: boolean;
  };
}
export type ModuleType = 'dashboard' | 'table' | string;
export interface NavigationModule {
  sourceRevision?: string;
  formulaRevision?: string;
  id: number;
  moduleKey: string;
  name: string;
  type: ModuleType;
  tableKey: string;
  sort: number;
  createdBy?: 'manual' | 'agent' | string;
  agentManaged?: boolean;
}
export interface ReferenceSourceConfig {
  sourceKey: string;
  tableKey: string;
  name: string;
  kind: 'system-reference' | string;
  pluginKey: string;
  pluginEnabled: boolean;
  exists: boolean;
  columns: string[];
  relationshipKeyFields: string[];
  rowCount: number;
  hasData: boolean;
  usage: { relationships: number; widgets: number; total: number };
  deletionPolicy: { mode: string; allowed: false; protected: boolean; reasons: string[] };
}
export type AnalysisViewType = 'detail' | 'pivot';
export interface DomainEnhancementSource {
  schemaVersion: 1;
  packKey: string;
  packName?: string;
  packVersion?: string;
  packDigest?: string;
  resourceDigest?: string;
  resourceType?: string;
  recipeKey?: string;
  capability?: string;
  state?: 'active' | 'modified';
  appliedAt?: string;
  modifiedAt?: string;
  lastModifiedBy?: 'manual' | 'agent' | 'system' | string;
}
export interface WebAgentContextReceipt {
  schema: 'abcd-web-agent-context/v1' | string;
  agentIdentity: 'web-agent' | string;
  contextDigest: string;
  scope: {
    userWorkspaceKey: string;
    workspaceKey: string;
  };
  coreSemantics: {
    sourceKey?: string;
    sourceType?: string;
    readOnly?: boolean;
    version?: number | string;
    resourceDigest?: string;
  } | null;
  domainPack: {
    snapshotSchema?: 'abcd-web-agent-domain-pack/v1' | string;
    providerKey?: string;
    packKey?: string;
    name?: string;
    version?: string;
    manifestDigest?: string;
    resourceDigest?: string;
    packDigest?: string;
    capabilities?: string[];
    sourceType?: 'builtin' | 'workspace' | string;
    readOnly?: boolean;
    revision?: number | string;
    scope?: {
      userWorkspaceKey: string;
      workspaceKey: string;
    };
    scopeDigest?: string;
  } | null;
}
export interface TableViewConfig {
  viewRevision?: string;
  id: number;
  viewKey: string;
  moduleKey: string;
  name: string;
  tagName: string;
  tableKey: string;
  config: Record<string, unknown>;
  sort: number;
  createdBy?: 'manual' | 'agent' | string;
  agentManaged?: boolean;
  domainEnhancementSource?: DomainEnhancementSource;
}
export interface TableFieldConfig {
  tableKey: string;
  name: string;
  label: string;
  type: string;
  filterable: boolean;
  sortable: boolean;
  defaultVisible: boolean;
  width: number | string | null;
  sort: number;
}
export interface FieldProfileConfig {
  analysisKind?: NonNullable<FieldProfileConfig['analysis']>['kind'];
  analysis?: {
    kind: 'number' | 'time' | 'identifier' | 'category' | 'text';
    label: string;
    stats: Array<{ label: string; value: string; hint: string }>;
    distribution: { title: string; basis: string; items: Array<{ label: string; count: number }> };
    details: { title: string; basis: string; items: Array<{ label: string; value: string }> };
    advice: string[];
  };
  tableKey: string;
  field: string;
  rowCount: number;
  nonEmptyCount: number;
  emptyCount: number;
  emptyRate: number;
  distinctCount: number;
  truncated?: boolean;
  groupable: boolean;
  numericRatio: number;
  valueType: 'number' | 'text' | string;
  values: Array<{ value: string; count: number }>;
  samples?: string[];
  updatedAt?: string;
}
export interface CalculatedFieldConfig {
  fieldKey: string;
  tableKey: string;
  name: string;
  label: string;
  formulaType: string;
  formulaText?: string;
  formulaAst?: Record<string, unknown>;
  valueType?: 'number' | 'text' | 'date' | 'boolean' | string;
  dependencies: Record<string, unknown>;
  format: Record<string, unknown>;
  enabled: boolean;
  createdBy?: 'manual' | 'agent' | string;
  agentManaged?: boolean;
  domainEnhancementSource?: DomainEnhancementSource;
  createdAt?: string;
  updatedAt?: string;
}
export interface FieldSemanticConfig {
  tableKey: string;
  tableName: string;
  field: string;
  label: string;
  role: 'time' | 'measure' | 'dimension' | 'identifier' | 'status' | 'text' | string;
  tags: string[];
  usage: Record<string, unknown>;
  confidence: number;
  source: string;
  note: string;
  updatedAt: string;
}
export interface MetricDefinitionConfig {
  metricKey: string;
  metricRevision?: string;
  name: string;
  tableKey: string;
  tableName: string;
  metricType?: 'basic' | 'formula' | string;
  field: string;
  aggregation: 'count' | 'count-distinct' | 'sum' | 'avg' | 'min' | 'max' | string;
  timeField: string;
  formulaText?: string;
  formulaAst?: Record<string, unknown>;
  dependencies?: Record<string, unknown>;
  filters: DashboardFilterRule[];
  format: Record<string, unknown>;
  description: string;
  enabled: boolean;
  source: string;
  agentManaged?: boolean;
  domainEnhancementSource?: DomainEnhancementSource;
  updatedAt: string;
}
export interface IndexRecommendation {
  tableKey: string;
  field: string;
  score: number;
  reasons: string[];
  indexName: string;
}
export interface RelationshipRecommendation {
  leftTableKey: string;
  leftTableName: string;
  rightTableKey: string;
  rightTableName: string;
  fieldMappings: Array<{ leftField: string; rightField: string }>;
  joinType: DataRelationshipJoinType | string;
  score: number;
  relevanceScore?: number;
  confidence: number;
  evidenceStatus?: 'unverified' | 'no-overlap' | 'weak-overlap' | 'review-required' | 'supported' | 'strong';
  evidenceSource?: 'sample' | 'field-equivalence';
  coverage?: [number, number];
  distinct?: [number, number];
  shared?: number;
  sampled?: boolean;
  autoPlannable?: boolean;
  requiresPreview?: boolean;
  overlapRatio: number;
  existing: boolean;
  reasons: string[];
  previewCommand: string;
  createCommand: string;
}
export interface LlmStatusConfig {
  configured: boolean;
  provider: string;
  baseUrl: string;
  model: string;
  matchModel?: string;
  modelVariant?: 'flash' | 'pro';
  thinking: boolean;
  reasoningEffort: string;
  apiKeyLength: number;
  updatedAt: string;
}
export interface AgentRecommendedCommand {
  purpose: string;
  command: string;
  writes: boolean;
  destructive: boolean;
  requiresConfirmation: boolean;
  risk?: 'normal' | 'warning' | 'danger';
  executable?: boolean;
  executionMode?: 'client-navigation' | 'guarded-navigation' | 'controlled-api' | 'manual-command' | string;
  action?: Record<string, unknown>;
}
export interface AgentSemanticQueryPlan {
  schema: string;
  status: 'ready' | 'needs-clarification' | 'needs-relationship' | 'needs-validation' | 'needs-executor';
  autoExecutable: boolean;
  fieldResolution?: {
    bindings?: Array<Record<string, unknown>>;
    unresolved?: Array<Record<string, unknown>>;
  };
  joinPlan?: {
    rootTable?: string;
    requiredTables?: string[];
    targets?: Array<Record<string, unknown>>;
    maxHops?: number;
    maxExecutableHops?: number;
  };
  executionBoundary?: string;
  executionGate?: { blockedActionCount?: number; resumeAfterActionKinds?: string[] };
}
export interface AgentAnalysisDefinition {
  schema: 'abcd-analysis-definition/v1' | string;
  definitionKey: string;
  definitionDigest: string;
  question: string;
  status: 'candidate' | 'ready' | 'blocked' | string;
  scope: {
    userWorkspaceKey?: string;
    workspaceKey?: string;
    tables?: Array<{ tableKey: string; name: string }>;
    dashboard?: { key?: string; name?: string };
    grain?: string;
  };
  metrics: Array<{
    label: string;
    aggregation: string;
    readableFormula: string;
    normalizedFormula: string;
    unit: string;
    unitLabel?: string;
    valueFormat?: string;
    sourceFields?: Array<{ tableKey: string; field: string; source?: string }>;
    unitValidation?: { ok?: boolean; unit?: string; unitLabel?: string; errors?: string[] };
  }>;
  conditions: Array<{
    tableKey?: string;
    field?: string;
    leftField?: string;
    rightField?: string;
    operator: string;
    inputValue?: unknown;
    normalizedValue?: unknown;
    displayValue?: string;
    unit?: string;
    stage: string;
  }>;
  relationships: Array<Record<string, unknown>>;
  policies: Record<string, string>;
  confidence: { level?: string; score?: number; reasons?: string[] };
  blockingReasons: string[];
}
export interface AgentAnalysisReceipt {
  schema: 'abcd-analysis-receipt/v1' | string;
  receiptKey: string;
  definitionDigest: string;
  status: 'pending' | 'validated' | 'executed' | 'failed' | 'stale' | string;
  verificationLevel?: 'definition-validated' | 'numeric-reconciled' | string;
  queryShape?: string;
  checks?: Array<{ name: string; status: string; detail?: string }>;
  rowCounts?: { input?: number; matched?: number; output?: number };
  reconciliation?: { status?: string; expected?: number; actual?: number; difference?: number | null };
  assets?: Array<{ type: string; key: string; dashboardKey?: string }>;
  provenance?: {
    webAgentContextDigest?: string;
    domainEnhancementSource?: DomainEnhancementSource | null;
    [key: string]: unknown;
  };
  error?: string;
}
export interface AgentActionVerificationReceipt {
  schema?: string;
  status: 'verified' | 'failed' | string;
  actionKind?: string;
  evidenceMode?: string;
  assets?: Array<Record<string, unknown>>;
  reason?: string;
  verifiedAt?: string;
  audit?: Record<string, unknown>;
}
export interface AgentActionExecutionRecord {
  status?: 'completed' | 'failed' | string;
  actionKind?: string;
  result?: Record<string, unknown>;
  message?: string;
  analysisReceipt?: AgentAnalysisReceipt;
  verificationReceipt?: AgentActionVerificationReceipt;
  updatedAt?: string;
}
export interface AgentAskResponse {
  efficiency?: {
    elapsedMs: number;
    groupedColumns: number;
    profileColumns: number;
    calls: { stage: 'brief' | 'plan' | 'match'; ok: boolean; inputChars: number; ms: number;
      inputTokens?: number; outputTokens?: number; cacheHits?: number }[];
  };
  question: string;
  intent: string;
  matched: {
    table?: Record<string, unknown>;
    dashboard?: Record<string, unknown>;
    selectionConfidence?: string;
    tableSelectionConfidence?: string;
    dashboardSelectionConfidence?: string;
    allTables?: boolean;
    referencedFields?: string[];
    dashboardCandidates?: Array<Record<string, unknown>>;
    tableCandidates?: Array<Record<string, unknown>>;
    fieldCandidates?: Array<Record<string, unknown>>;
    profileMatches?: Array<Record<string, unknown>>;
    selectedBusinessScope?: Record<string, unknown>;
    businessScopeCandidates?: Array<Record<string, unknown>>;
    metricRequests?: Array<Record<string, unknown>>;
    semanticMatch?: Record<string, unknown>;
    relationshipMatch?: Record<string, unknown>;
  };
  recommendedCommands: AgentRecommendedCommand[];
  notes: string[];
  requiresConfirmation: boolean;
  availableTables?: Array<Record<string, unknown>>;
  semanticQueryPlan?: AgentSemanticQueryPlan;
  analysisDefinition?: AgentAnalysisDefinition | null;
  analysisReceipt?: AgentAnalysisReceipt | null;
  llmPlan?: {
    enabled: boolean;
    ok: boolean;
    provider?: string;
    model?: string;
    error?: string;
    plan?: {
      summary?: string;
      analysisPlan?: string[];
      suggestedCharts?: Array<{ title?: string; why?: string }>;
      safeCommands?: string[];
      needsClarification?: boolean;
      risks?: string[];
    };
    usage?: Record<string, unknown>;
  };
  workflow?: WebAgentWorkflowState;
  actionExecutions?: Record<string, AgentActionExecutionRecord>;
  businessContextReceipt?: AgentBusinessContextReceipt;
  chartRecommendationReceipt?: AgentChartRecommendationReceipt;
  webAgentContextReceipt?: WebAgentContextReceipt;
}
export type WebAgentWorkflowStage =
  | 'understanding'
  | 'awaiting_match_confirmation'
  | 'planning'
  | 'awaiting_action_confirmation'
  | 'executing'
  | 'verifying'
  | 'completed'
  | 'failed'
  | 'canceled';
export interface WebAgentWorkflowState {
  workflowKey: string;
  workflowVersion: number;
  stage: WebAgentWorkflowStage;
  stageLabel: string;
  requiresUserInput: boolean;
  allowedCapabilities: string[];
  selectionDigest: string;
  planRevision: number;
  planDigest: string;
  analysisDefinitionDigest?: string;
  actionDigests?: string[];
  completedActionDigests?: string[];
  actionCount?: number;
  completedActionCount?: number;
  transitionReason: string;
  createdAt: string;
  updatedAt: string;
}
export type AgentRunStatus = OperationReceiptStatus;
export interface AgentRunEvent {
  runKey: string;
  sequence: number;
  type: string;
  level: 'info' | 'warning' | 'error' | string;
  stage: string;
  progress: number | null;
  message: string;
  data: Record<string, unknown>;
  createdAt: string;
}
export interface AgentRunRecord {
  runKey: string;
  operationKey?: string;
  userWorkspaceKey: string;
  workspaceKey: string;
  sessionKey: string;
  workflowKey: string;
  requestId: string;
  kind: string;
  status: AgentRunStatus;
  stage: string;
  progress: number | null;
  title: string;
  currentStep: string;
  request: Record<string, unknown>;
  taskSpec?: Record<string, unknown>;
  timeoutSeconds?: number;
  result: {
    agentAsk?: AgentAskResponse;
    workflow?: WebAgentWorkflowState;
    actionExecutions?: Record<string, AgentActionExecutionRecord>;
    businessContextReceipt?: AgentBusinessContextReceipt;
    chartRecommendationReceipt?: AgentChartRecommendationReceipt;
    analysisReceipt?: AgentAnalysisReceipt;
    webAgentContextReceipt?: WebAgentContextReceipt;
  };
  error: { code?: string; message?: string; retryable?: boolean; requiresReview?: boolean };
  cancelRequested: boolean;
  lastSequence: number;
  createdAt: string;
  startedAt: string;
  updatedAt: string;
  finishedAt: string;
}
export interface WebAgentSessionRecord {
  schema: 'abcd-web-agent-session/v1' | string;
  sessionKey: string;
  userWorkspaceKey: string;
  workspaceKey: string;
  scope: {
    userWorkspaceKey: string;
    workspaceKey: string;
  };
  keep: boolean;
  version: number;
  workflowKey: string;
  currentRunKey: string;
  restoreAnchorRunKey?: string;
  snapshot: Record<string, unknown>;
  contextSummary: Record<string, unknown>;
  originalSize: number;
  compactSize: number;
  createdAt: string;
  updatedAt: string;
}
export interface AgentBusinessContextReceipt {
  matchedCount: number;
  omittedCount: number;
  characterBudget: number;
  characterUsed: number;
  knowledgeKeys: string[];
  references?: Array<{
    sourceType: string;
    knowledgeKey?: string;
    kind?: 'business-rule' | 'analysis-note' | string;
    name: string;
  }>;
  generatedAt: string;
}
export interface AgentChartRecommendationReceipt {
  schema: string;
  capabilityVersion: number;
  recommendations: Array<Record<string, unknown>>;
  rejected: Array<Record<string, unknown>>;
  preferredTypeRejection?: Record<string, unknown> | null;
  action?: {
    requestedType?: string;
    effectiveType?: string;
    fallback?: Record<string, unknown>;
    categoryCount?: number | null;
    seriesCount?: number | null;
  };
}
export interface BusinessKnowledgeEntry {
  knowledgeKey: string;
  kind: 'business-rule' | 'analysis-note';
  name: string;
  body: string;
  structure: Record<string, unknown>;
  bindings: {
    tables: string[];
    fields: Array<{ tableKey: string; field: string }>;
    metrics: string[];
    relationships: string[];
    dashboards: string[];
  };
  source: 'manual' | 'agent' | 'imported';
  status: 'draft' | 'active' | 'archived';
  enabled: boolean;
  priority: number;
  effectiveAt: string;
  expiresAt: string;
  version: number;
  createdBy: string;
  updatedBy: string;
  createdAt: string;
  updatedAt: string;
}
export interface ChartCapabilityRegistry {
  schema: 'chart-capabilities/v1';
  version: number;
  capabilities: Array<{
    type: string;
    label: string;
    roles: Record<string, unknown>;
    constraints: Record<string, unknown>;
    defaults: Record<string, unknown>;
    intents: string[];
    fallbackType: string;
  }>;
}
export interface DouyinAuthStatus {
  enabled: boolean;
  updatedAt: string;
  cookieLength: number;
}
export interface DouyinBridgeStatus {
  running: boolean;
  authenticated: boolean;
  qrDataUrl?: string;
  qrSource?: string;
  qrElement?: string;
  loginState?: {
    needsPhone?: boolean;
    needsSms?: boolean;
    hasQr?: boolean;
    needsIdentityVerification?: boolean;
    smsInputVisible?: boolean;
    canReceiveSms?: boolean;
    canResendSms?: boolean;
    canVerifyPassword?: boolean;
  };
  browserVisible?: boolean;
  url: string;
  message: string;
  updatedAt: string;
  cookieLength: number;
  douyinAuth?: DouyinAuthStatus;
}
export type ImportMode = 'create' | 'created' | 'merge' | 'append' | 'replace';
export type ImportConflictRule = 'overwrite' | 'keepExisting' | 'fillEmpty' | 'abort';
export interface TableImportPolicy {
  tableKey: string;
  uniqueFields: string[];
  conflictRule: ImportConflictRule;
  updatedAt?: string;
}
export interface ImportUniqueKeyProfile {
  totalRows: number;
  uniqueFields: string[];
  validKeyRows: number;
  emptyKeyRows: number;
  partialEmptyKeyRows: number;
  distinctKeys: number;
  duplicateKeyCount: number;
  duplicateRowsInFile: number;
}
export interface ImportShopCheck {
  shopField: string;
  identityFields?: string[];
  labelFields?: string[];
  conflictFields?: string[];
  conflictingIds?: boolean;
  platformOnly?: boolean;
  blocked?: boolean;
  collisionGroups?: number;
  affectedFileRows?: number;
  affectedTargetRows?: number;
  collisionRows: number | null;
  fileCollisionGroups: number;
  targetCollisionGroups: number;
  missingFileRows: number;
  missingTargetRows: number;
  remainingDuplicateRows: number;
  remainingTargetDuplicates: number;
  suggestedFields: string[];
}
export interface ImportMergePlan {
  operation: 'merge' | string;
  conflictRule: ImportConflictRule | string;
  canEstimate: boolean;
  reason?: string;
  beforeRows: number;
  afterRows: number;
  importedRows: number;
  dedupedRows?: number;
  insertedRows: number;
  overwrittenRows: number;
  updatedRows: number;
  skippedRows: number;
  duplicateRowsInFile: number;
  emptyKeyRows: number;
  existingConflictRows?: number;
  willAbort: boolean;
  recoveryRequired?: boolean;
  review?: {
    sampleRows: number[];
    shopCheck: ImportShopCheck | null;
    shopIdentity?: { identityFields: string[]; labelFields: string[]; byId: boolean };
  };
}
export interface ModuleImportMatch {
  tableKey: string;
  moduleKey: string;
  tableName: string;
  matchType: 'exactOrder' | 'exactFields' | string;
  fieldCount: number;
  matchedFieldCount: number;
  score: number;
  missing: string[];
  extra: string[];
  policy?: TableImportPolicy;
  policyQuality?: ImportUniqueKeyProfile | null;
  policyMergePlan?: ImportMergePlan | null;
}
export interface ModuleImportPreview {
  filename: string;
  fieldCount: number;
  rowCount: number | null;
  rowCountExact: boolean;
  headers: string[];
  matches: ModuleImportMatch[];
  customRulePreview?: {
    tableKey: string;
    beforeRows?: number;
    afterRows?: number;
    insertedRows?: number;
    overwrittenRows?: number;
    importedRows?: number;
    skippedRows?: number;
    uniqueFields: string[];
    conflictRule: ImportConflictRule;
    quality?: ImportUniqueKeyProfile | null;
    mergePlan?: ImportMergePlan | null;
  } | null;
  requiresChoice: boolean;
  operation?: OperationReceipt;
}
export interface ModuleImportResult {
  jobKey?: string;
  action: ImportMode;
  tableKey: string;
  moduleKey: string;
  tableName: string;
  filename: string;
  importedRows: number;
  insertedRows?: number;
  overwrittenRows: number;
  updatedRows?: number;
  skippedRows?: number;
  rejectedRows?: number;
  duplicateRowsInFile?: number;
  emptyKeyRows?: number;
  partialEmptyKeyRows?: number;
  existingConflictRows?: number;
  uniqueKeyProfile?: ImportUniqueKeyProfile | null;
  beforeRows: number;
  afterRows: number;
  uniqueFields?: string[];
  conflictRule?: ImportConflictRule;
  policy?: TableImportPolicy;
  postImportRecommendations?: {
    semanticFieldsUpdated: number;
    metricsUpdated: number;
    semanticFields: number;
    metrics: number;
    calculatedFieldDrafts?: Array<{
      kind: 'calculated-field' | string;
      fieldKey: string;
      tableKey: string;
      name: string;
      label: string;
      formulaText: string;
      valueType: string;
      dependencies: string[];
      format: Record<string, unknown>;
      reason: string;
    }>;
    indexRecommendations: IndexRecommendation[];
    relationshipRecommendations: RelationshipRecommendation[];
    nextCommands: string[];
  };
}
export interface ImportJobLog {
  id: number;
  jobKey: string;
  requestScope?: WorkspaceRequestScope;
  jobType: string;
  source: string;
  status: 'success' | 'failed' | string;
  execution?: 'direct' | 'preview';
  stage?: string;
  progress?: number | null;
  planDigest?: string;
  operationKey?: string;
  uploadToken?: string;
  message?: string;
  error?: { code?: string; message?: string; details?: Record<string, unknown> } | null;
  expiresAt?: string;
  filename: string;
  action: ImportMode | string;
  tableKey: string;
  moduleKey: string;
  tableName: string;
  importedRows: number;
  insertedRows: number;
  overwrittenRows: number;
  updatedRows: number;
  skippedRows: number;
  duplicateRowsInFile: number;
  emptyKeyRows: number;
  partialEmptyKeyRows: number;
  legacyUniqueKeyStats?: boolean;
  beforeRows: number;
  afterRows: number;
  uniqueFields: string[];
  conflictRule: ImportConflictRule | string;
  result: Record<string, unknown>;
  errorMessage: string;
  createdAt: string;
  committedAt?: string;
  updatedAt: string;
}
export interface WorkspaceSummary {
  tables: number;
  dashboards: number;
  views: number;
  widgets: number;
  health: 'ready' | 'error' | 'missing' | string;
}
export interface WorkspaceInfo {
  key: string;
  name: string;
  type: 'workspace' | string;
  userWorkspaceKey: string;
  status: 'active' | 'archived' | string;
  databasePath: string;
  createdFrom?: string;
  creationMode?: 'blank' | 'clone' | string;
  createdAt?: string;
  updatedAt?: string;
  archivedAt?: string | null;
  purgeAfter?: string | null;
  summary?: WorkspaceSummary;
}
export type WorkspaceMemberRole = 'owner' | 'editor' | 'viewer';
export interface WorkspaceMemberInfo {
  memberKey: string;
  displayName: string;
  role: WorkspaceMemberRole;
  enabled: boolean;
  passwordConfigured: boolean;
  createdAt: string;
  updatedAt: string;
}
export interface UserWorkspaceInfo {
  key: string;
  name: string;
  status: 'active' | 'archived' | string;
  defaultWorkspaceKey: string;
  passwordRequired: boolean;
  passwordUpdatedAt?: string | null;
  archivedAt?: string | null;
  purgeAfter?: string | null;
  workspaceCount?: number;
  memberCount?: number;
  createdAt?: string;
  updatedAt?: string;
}
export interface WorkspaceRegistryResponse {
  workspaces: WorkspaceInfo[];
  activeWorkspaceKey: string;
  defaultWorkspaceKey: string;
  activeUserWorkspaceKey: string;
}
export interface UserWorkspaceRegistryResponse {
  userWorkspaces: UserWorkspaceInfo[];
  activeUserWorkspaceKey: string;
  defaultUserWorkspaceKey: string;
}
export interface AppBootstrapResponse {
  userWorkspaceRegistry: UserWorkspaceRegistryResponse;
  workspaceRegistry: WorkspaceRegistryResponse;
  session: {
    memberKey: string;
    role: WorkspaceMemberRole;
  };
  dashboardData: DashboardDataPayload;
}
export interface SystemStatusReport {
  ok: boolean;
  generatedAt: string;
  dbPath: string;
  workspace?: WorkspaceInfo;
  health: {
    ok: boolean;
    errors: string[];
    warnings: string[];
    errorCount: number;
    warningCount: number;
  };
  summary: {
    tables: number;
    totalRows: number;
    totalColumns: number;
    views: number;
    dashboards: number;
    widgets: number;
    dashboardFilters: number;
    savedRelationships: number;
    relationshipWidgets: number;
    viewWidgets: number;
    connectors: number;
    importJobs: number;
    failedImportJobs: number;
    pendingRepairs?: number | null;
    semanticFields?: number;
    metrics?: number;
    indexRecommendations?: number;
    relationshipRecommendations?: number;
    llmConfigured?: boolean;
    agentRuns?: number;
    activeAgentRuns?: number;
    failedAgentRuns?: number;
  };
  tables: Array<{
    name: string;
    moduleKey: string;
    tableKey: string;
    exists: boolean;
    rows: number;
    columns: number;
  }>;
  dashboards: Array<{
    key: string;
    name: string;
    sourceCount: number;
    sourceNames: string[];
    widgets: number;
    filters: number;
    updatedAt: string;
  }>;
  widgets: {
    byType: Record<string, number>;
    byDataMode: Record<string, number>;
  };
  imports: {
    total: number;
    failed: number;
    byStatus: Record<string, number>;
    latest: Record<string, unknown> | null;
  };
  connectors: {
    total: number;
    byType: Record<string, number>;
    byStatus: Record<string, number>;
    executableTypes: string[];
    pausedHistoricalTypes: string[];
  };
  relationships: {
    saved: number;
    widgets: number;
    recommendations?: RelationshipRecommendation[];
  };
  semanticLayer?: {
    fields: number;
    byRole: Record<string, number>;
  };
  metricsLayer?: {
    metrics: number;
    byTable: Record<string, number>;
  };
  performance?: {
    indexRecommendations: IndexRecommendation[];
  };
  llm?: LlmStatusConfig;
  queryDiagnostics?: QueryDiagnosticSummary;
  agentRuns?: AgentRunSummary;
  audit?: { recent: AuditEvent[] };
  notes: string[];
  recommendedCommands: string[];
}
export interface QueryDiagnosticEvent {
  id: number;
  type: string;
  status: string;
  durationMs: number;
  objectType: string;
  objectKey: string;
  details: Record<string, unknown>;
  createdAt: string;
}
export interface QueryDiagnosticSummary {
  total: number;
  failed: number;
  slow: number;
  canceled?: number;
  timedOut?: number;
  byType: Record<string, number>;
  recent: QueryDiagnosticEvent[];
}
export interface AgentRunSummary {
  total: number;
  active: number;
  failed: number;
  succeeded: number;
  canceled: number;
  timedOut?: number;
  byStatus: Record<string, number>;
  longestRun: {
    runKey: string;
    kind: string;
    status: AgentRunStatus;
    stage: string;
    title: string;
    durationMs: number;
    updatedAt: string;
  } | null;
  recentFailedStage: string;
  recentFailures: Array<{
    runKey: string;
    kind: string;
    stage: string;
    errorCode: string;
    message: string;
    retryable: boolean;
    requiresReview: boolean;
    updatedAt: string;
  }>;
}
export interface AuditEvent {
  id: number;
  eventKey?: string;
  requestKey?: string;
  userWorkspaceKey: string;
  workspaceKey: string;
  actor: string;
  role: WorkspaceMemberRole | string;
  source: string;
  objectType: string;
  objectKey: string;
  action: string;
  status: string;
  details: Record<string, unknown>;
  createdAt: string;
  updatedAt?: string;
}
export interface DashboardRestorePreview {
  dashboardKey: string;
  currentName: string;
  targetName: string;
  sourceChanged: boolean;
  settingsChanged: boolean;
  versionId: number;
  version: number;
  currentSignature: string;
  currentCount: number;
  targetCount: number;
  currentFilterCount: number;
  targetFilterCount: number;
  filtersChanged: boolean;
  layoutChanged: boolean;
  hasRecoveryMetadata: boolean;
  added: string[];
  removed: string[];
  changed: string[];
  addedCount: number;
  removedCount: number;
  changedCount: number;
}
export interface DashboardVersionInfo {
  id: number;
  version: number;
  signature: string;
  source: 'human' | 'ai' | 'system' | string;
  actor: string;
  actionLogKey: string;
  summary: string;
  createdAt: string;
}
export interface RelationshipValidationHistoryEntry {
  id: number;
  relationKey: string;
  status: 'draft' | 'validated' | string;
  trigger: string;
  sourceJobKey: string;
  validation: DataRelationshipValidation;
  createdAt: string;
}
export interface DashboardModuleConfig {
  dashboardKey?: string;
  moduleKey: string;
  title: string;
  chartType: string;
  sourceKey: string;
  config: Record<string, unknown>;
  sort: number;
  domainEnhancementSource?: DomainEnhancementSource;
}
export interface DataRelationshipFieldMapping {
  leftField: string;
  rightField: string;
}
export interface DataRelationshipFilterRule {
  side: 'right';
  field: string;
  operator: DashboardFilterOperator;
  value: string;
  enabled: boolean;
}
export interface DataRelationshipPreAggregationMeasure {
  field: string;
  aggregation: 'none' | Exclude<RelationshipAggregation, 'count-distinct' | 'match-rate'>;
  outputField: string;
}
export interface DataRelationshipPreAggregation {
  enabled: boolean;
  side: 'right';
  groupFields: string[];
  measures: DataRelationshipPreAggregationMeasure[];
  fillUnmatchedWith: number;
}
export type DataRelationshipJoinType = 'left' | 'inner' | 'lookup';
export interface DataRelationshipReconciliation {
  field: string;
  aggregation: string;
  sourceTotal: number;
  matchableSourceTotal: number;
  preAggregatedTotal: number;
  matchedRightTotal: number;
  joinedTotal: number;
  excludedEmptyKeyTotal: number;
  unmatchedRightTotal: number;
  preAggregationDifference: number;
  joinedDifference: number;
  duplicateAttributionGroups?: number;
  duplicateAttributionTotal?: number;
}
export interface DataRelationshipPreviewMetrics {
  leftRows: number;
  rightRows: number;
  scopedRightRows: number;
  preAggregatedRightRows: number;
  matchedLeftRows: number;
  unmatchedLeftRows: number;
  joinedRows: number;
  matchRate: number;
  leftEmptyKeyRows: number;
  rightEmptyKeyRows: number;
  leftDuplicateKeyGroups: number;
  rightDuplicateKeyGroups: number;
  passthroughMeasureCount?: number;
  passthroughDuplicateMatchedKeyGroups?: number;
  rowInflationRate: number;
  refundReconciliation: DataRelationshipReconciliation[];
}
export interface DataRelationshipValidation {
  status: 'draft' | 'validated';
  validatedAt?: string;
  metrics?: DataRelationshipPreviewMetrics;
}
export interface TalentRelationshipSyncConfig {
  fieldBindings: Array<{
    targetField: '达人昵称' | '视频账号';
    sourceField: string;
  }>;
  timeField?: string;
}
export type DependentView = { viewKey: string; name: string; revision: string; fields: string[] };
export type RelationshipSaveDraft = {
  relationKey?: string;
  expectedRelationshipRevision?: string;
  confirmedViews?: DependentView[];
  confirmedWidgets?: { dashboardKey: string; moduleKey: string; revision?: string }[];
  name: string;
  leftTableKey: string;
  rightTableKey: string;
  fieldMappings: DataRelationshipFieldMapping[];
  relationFilters: DataRelationshipFilterRule[];
  preAggregation?: DataRelationshipConfig['preAggregation'];
  validation?: DataRelationshipConfig['validation'];
  talentSync?: DataRelationshipConfig['talentSync'];
  joinType: DataRelationshipJoinType;
  enabled: boolean;
  force?: boolean;
  migrateWidgets?: boolean;
};

export interface DataRelationshipConfig {
  relationshipRevision?: string;
  dependentViews?: DependentView[];
  relationKey: string;
  name: string;
  leftTableKey: string;
  rightTableKey: string;
  fieldMappings: DataRelationshipFieldMapping[];
  relationFilters: DataRelationshipFilterRule[];
  preAggregation?: DataRelationshipPreAggregation | null;
  validation?: DataRelationshipValidation | null;
  talentSync?: TalentRelationshipSyncConfig | null;
  joinType: DataRelationshipJoinType;
  enabled: boolean;
  sort: number;
  createdAt?: string;
  updatedAt?: string;
  domainEnhancementSource?: DomainEnhancementSource;
}
export type DataConnectorType = 'file' | 'api' | 'erp' | 'database';
export type DataConnectorStatus = 'draft' | 'active' | 'paused';
export interface DataConnectorCapabilities {
  configurable: boolean;
  executable: boolean;
  scheduling: boolean;
  code: string;
  reason: string;
}
export interface DataConnectorConfig {
  id: number;
  connectorKey: string;
  name: string;
  type: DataConnectorType | string;
  provider: string;
  status: DataConnectorStatus | string;
  config: Record<string, unknown>;
  schedule: Record<string, unknown>;
  lastSyncAt: string;
  sort: number;
  createdAt?: string;
  updatedAt?: string;
  capabilities: DataConnectorCapabilities;
}
export interface JushuitanRpaJob {
  key: string;
  name: string;
  url?: string;
  manualOnly?: boolean;
  hasDownload?: boolean;
}
export interface JushuitanRpaRunStatus {
  runId?: string;
  status?: 'starting' | 'running' | 'waiting_manual' | 'completed' | 'failed' | 'unknown' | string;
  token?: string;
  stepIndex?: number;
  message?: string;
  receiptPath?: string;
  updatedAt?: string;
}
export interface JushuitanRpaRunSummary {
  runId: string;
  updatedAt: string;
  status: string;
  message?: string;
}
export interface JushuitanRpaStatus {
  configured: boolean;
  usingSample: boolean;
  configPath: string;
  config: Record<string, unknown>;
  jobs: JushuitanRpaJob[];
  nodeAvailable: boolean;
  playwrightAvailable: boolean;
  scriptAvailable: boolean;
  activeRunId: string;
  running: boolean;
  exitCode: number | null;
  status: JushuitanRpaRunStatus;
  stdoutTail: string;
  stderrTail: string;
  receipt?: Record<string, unknown> | null;
  runs: JushuitanRpaRunSummary[];
}
export interface JushuitanRpaDryRunResult {
  ok: boolean;
  exitCode: number;
  plan?: Record<string, unknown> | null;
  stdout: string;
  stderr: string;
}
export interface DataRelationshipPreview {
  leftTableKey: string;
  rightTableKey: string;
  joinType: DataRelationshipJoinType;
  fieldMappings: DataRelationshipFieldMapping[];
  metrics: DataRelationshipPreviewMetrics;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  sqlShape: Record<string, unknown>;
}
export type RelationshipAggregation = 'count' | 'count-distinct' | 'sum' | 'avg' | 'min' | 'max' | 'match-rate';
export interface DataRelationshipQueryField {
  side: 'left' | 'right';
  field: string;
}
export interface DataRelationshipQueryResult {
  sourceVersions?: Record<string, string>;
  leftTableKey: string;
  rightTableKey: string;
  joinType: DataRelationshipJoinType;
  fieldMappings: DataRelationshipFieldMapping[];
  groups: Array<DataRelationshipQueryField & { outputName: string }>;
  measure: (DataRelationshipQueryField & { outputName: string }) | null;
  aggregation: RelationshipAggregation;
  minimumGroupCount?: number;
  filters?: Array<DataRelationshipQueryField & { operator: DashboardFilterOperator; value: unknown }>;
  relationFilters?: DataRelationshipFilterRule[];
  preAggregation?: DataRelationshipPreAggregation | null;
  metricName: string;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  inputRows: number;
  filteredRows: number;
  sqlShape: Record<string, unknown>;
  queryReceipt?: QueryReceipt;
}
export interface DashboardWidgetRelationshipQuery {
  relationKey?: string;
  leftTableKey: string;
  rightTableKey: string;
  fieldMappings: DataRelationshipFieldMapping[];
  relationFilters?: DataRelationshipFilterRule[];
  preAggregation?: DataRelationshipPreAggregation | null;
  joinType: DataRelationshipJoinType;
  groupFields: DataRelationshipQueryField[];
  measure?: DataRelationshipQueryField | null;
  aggregation: RelationshipAggregation;
  minimumGroupCount?: number;
}
export interface DashboardWidgetLayout {
  i: string;
  x: number;
  y: number;
  w: number;
  h: number;
  minW?: number;
  minH?: number;
  maxW?: number;
  maxH?: number;
}
export type DashboardFilterOperator = import('./filterOperators').DashboardFilterOperator;
export type DashboardValueFormat = 'auto' | 'plain' | 'compact' | 'currency' | 'percent';
export type DashboardSlicerDisplay = 'list' | 'dropdown' | 'range';
export type DashboardColorPalette = 'default' | 'fresh' | 'warm' | 'contrast' | 'mono';
export type DashboardBarOrientation = 'vertical' | 'horizontal';
export type DashboardPieShape = 'donut' | 'pie';
export interface DashboardFilterRule {
  id: string;
  rollingDays?: 1 | 7 | 30;
  field: string;
  operator: DashboardFilterOperator;
  value: string;
  enabled: boolean;
  sourceTableKey?: string;
  sourceWidgetId?: string;
  origin?: 'filter-center' | 'interactive-filter';
  targetMode?: 'compatible' | 'selected';
  targetWidgetIds?: string[];
  side?: 'left' | 'right';
}
export type TableQueryAggregation = 'count' | 'count-distinct' | 'sum' | 'avg' | 'min' | 'max' | 'formula';
export type TableQueryMode = 'detail' | 'aggregate';
export type TableQueryTimeGrain = 'day' | 'month' | 'quarter' | 'year';
export interface TableQuerySortRule {
  field: string;
  direction: 'asc' | 'desc';
}
export interface TableQueryGroupField {
  field: string;
  timeGrain?: TableQueryTimeGrain;
  alias?: string;
  outputName?: string;
}
export type PivotValueAggregation = Exclude<TableQueryAggregation, 'formula'>;
export interface PivotViewValue {
  id: string;
  field: string;
  aggregation: PivotValueAggregation;
  label: string;
  labelMode?: 'auto' | 'manual';
  valueFormat: DashboardValueFormat;
  decimalPlaces: number;
}
export interface PivotViewDefinition {
  rows: TableQueryGroupField[];
  columns: TableQueryGroupField[];
  values: PivotViewValue[];
  sortDirection: 'asc' | 'desc';
  showRowTotals: boolean;
  showColumnTotals: boolean;
}
export interface TableQueryRequest {
  mode?: TableQueryMode;
  tableKey: string;
  columns?: string[];
  previewColumns?: string[];
  expectedSourceVersion?: string;
  expectedQueryVersion?: string;
  filters?: DashboardFilterRule[];
  search?: string;
  searchTerms?: string[];
  searchColumns?: string[];
  sort?: TableQuerySortRule[];
  offset?: number;
  limit?: number;
  groupFields?: Array<string | TableQueryGroupField>;
  measure?: string;
  aggregation?: TableQueryAggregation;
  metricKey?: string;
  metricFormulaText?: string;
  metricFormulaName?: string;
  measures?: Array<{
    field?: string;
    aggregation: Exclude<TableQueryAggregation, 'formula'>;
    alias?: string;
  }>;
  histogram?: { field: string; bins?: number };
}
export interface TableQueryResult {
  sourceVersions?: Record<string, string>;
  mode: TableQueryMode;
  tableKey: string;
  sourceVersion?: string;
  queryVersion?: string;
  rangeVersion?: string;
  aggregateVersion?: string;
  rows: Array<Record<string, unknown>>;
  totalRows: number;
  filteredRows: number;
  limit: number;
  offset?: number;
  columns?: string[];
  filters: Array<Pick<DashboardFilterRule, 'field' | 'operator'> & { value: unknown }>;
  search?: string;
  searchTerms?: string[];
  sort: TableQuerySortRule[];
  groups?: TableQueryGroupField[];
  measure?: string;
  aggregation?: TableQueryAggregation;
  metricKey?: string;
  metricFormulaText?: string;
  metricFormulaName?: string;
  metricName?: string;
  metricNames?: string[];
  measures?: Array<{ field: string; aggregation: Exclude<TableQueryAggregation, 'formula'>; outputName: string }>;
  histogram?: { field: string; bins: number; minimum: number; maximum: number };
  metricDefinition?: MetricDefinitionConfig;
  cache?: { hit: boolean; ttlSeconds: number };
  queryReceipt?: QueryReceipt;
}
export interface DashboardStateConfig {
  schemaVersion?: number;
  name?: string;
  sort?: number;
  canvasWidthMode?: 'stretch' | 'center' | string;
  filters?: DashboardFilterRule[];
}
export interface UserPreferencesConfig {
  requireDeleteNameConfirmation: boolean;
  autoSaveDashboardOnSwitch: boolean;
  agentCanManageGeneratedAssets: boolean;
  agentCanManageManualAssets: boolean;
  talentPluginEnabled: boolean;
  domainEnhancementPackKey: string;
  themeKey: string;
}
export type SettingsScope = 'global' | 'user' | 'workspace';
export type UserPreferencesOverride = Partial<UserPreferencesConfig>;
export interface PreferenceSettingsState {
  effective: UserPreferencesConfig;
  overrides: Record<SettingsScope, UserPreferencesOverride>;
  sources: Record<keyof UserPreferencesConfig, SettingsScope | 'default'>;
  context: {
    userWorkspaceKey: string;
    userWorkspaceName: string;
    workspaceKey: string;
    workspaceName: string;
  };
}
export interface WorkspaceCreationSettingsReceipt {
  preferenceSettings: PreferenceSettingsState;
  effectiveDomainEnhancementPackKey: string;
}
export interface ThemePaletteConfig {
  themeKey: string;
  name: string;
  mode: 'light' | 'dark' | string;
  tokens: Record<string, string>;
  enabled: boolean;
  sort: number;
  createdBy?: string;
  createdAt?: string;
  updatedAt?: string;
}
export interface DomainEnhancementPackConfig {
  snapshotSchema: 'abcd-web-agent-domain-pack/v1' | string;
  packKey: string;
  name: string;
  version: string;
  description: string;
  capabilities: string[];
  sort: number;
  manifestDigest: string;
  resourceDigest: string;
  packDigest: string;
  providerKey: string;
  sourceType: 'builtin' | 'workspace' | string;
  readOnly: boolean;
  revision: number | string;
  scope: {
    userWorkspaceKey: string;
    workspaceKey: string;
  };
  scopeDigest: string;
}
export interface DomainEnhancementImpactAsset {
  assetType: 'relationship' | 'calculated-field' | 'metric' | 'table-view' | 'dashboard' | 'dashboard-widget' | string;
  assetKey: string;
  name: string;
  tableKey: string;
  status: 'current' | 'inactive' | 'upgrade-available' | 'missing' | string;
  modified: boolean;
  source: DomainEnhancementSource;
}
export interface DomainEnhancementImpact {
  packKey: string;
  targetPackKey: string;
  transition: 'unchanged' | 'disable' | 'switch' | 'upgrade' | 'missing' | string;
  installedPack: Pick<DomainEnhancementPackConfig, 'packKey' | 'name' | 'version'> & { resourceDigest: string } | null;
  summary: {
    total: number;
    modified: number;
    byStatus: Record<string, number>;
    byAssetType: Record<string, number>;
  };
  assets: DomainEnhancementImpactAsset[];
  warnings: string[];
  automaticMigration: boolean;
  backupRequiredBeforeUpgrade: boolean;
}
export interface DashboardTemplateIntent {
  mode: 'create' | 'overwrite';
  userWorkspaceKey: string;
  workspaceKey: string;
  revision: string;
  sources: Array<{ id: number; moduleKey: string; tableKey: string; name: string; columns: string[]; formulaRevision?: string }>;
}

export interface DashboardCopyIntent {
  mode: 'draft' | 'saved';
  userWorkspaceKey: string;
  workspaceKey: string;
  sourceKey: string;
  revision: string;
}

export interface DashboardPageConfig {
  key: string;
  templateRevision?: string;
  templateWidgetCount?: number;
  name: string;
  sort: number;
  canvasWidthMode?: 'stretch' | 'center' | string;
  filters?: DashboardFilterRule[];
  createdAt?: string;
  updatedAt?: string;
  createdBy?: 'manual' | 'agent' | string;
  agentManaged?: boolean;
  domainEnhancementSource?: DomainEnhancementSource;
}
export type PreferenceSaveReceipt = (
  DashboardDataPayload | { config: { preferences: UserPreferencesConfig; preferenceSettings: PreferenceSettingsState } }
) & { savedPreferences?: UserPreferencesConfig; warnings?: string[] };

export interface DashboardDataPayload {
  generatedAt: string;
  workspace?: WorkspaceInfo;
  summary: {
    tableCounts: Record<string, number>;
    tableSampleRows?: Record<string, number>;
    tableSampleLimit?: number;
    relationshipRecommendations?: number;
  };
  tableData: Record<string, Array<Record<string, unknown>>>;
  tableColumns: Record<string, string[]>;
  detailFieldSources?: Record<string, Record<string, string>>;
  fieldProfiles?: Record<string, FieldProfileConfig[]>;
  calculatedFields?: Record<string, string[]>;
  chartCapabilities?: ChartCapabilityRegistry;
  config: {
    navigation: NavigationModule[];
    referenceSources?: ReferenceSourceConfig[];
    tableViews: TableViewConfig[];
    dashboards: DashboardPageConfig[];
    dashboardModules: DashboardModuleConfig[];
    dashboardState: DashboardStateConfig;
    tableFields: TableFieldConfig[];
    tableImportPolicies: TableImportPolicy[];
    relationships: DataRelationshipConfig[];
    connectors: DataConnectorConfig[];
    importJobs: ImportJobLog[];
    fieldSemantics?: FieldSemanticConfig[];
    metricDefinitions?: MetricDefinitionConfig[];
    calculatedFields?: CalculatedFieldConfig[];
    llmStatus?: LlmStatusConfig;
    indexRecommendations?: IndexRecommendation[];
    relationshipRecommendations?: RelationshipRecommendation[];
    preferences?: UserPreferencesConfig;
    preferenceSettings?: PreferenceSettingsState;
    themePalettes?: ThemePaletteConfig[];
    domainEnhancementPacks?: DomainEnhancementPackConfig[];
    domainEnhancementPackDiagnostics?: Array<{ path: string; error: string }>;
  };
}
export interface DashboardWidget {
  id: string;
  type: 'metric' | 'bar' | 'line' | 'pie' | 'table' | 'pivot' | 'text' | 'slicer'
    | 'stacked-bar' | 'scatter' | 'heatmap' | 'waterfall' | 'treemap' | 'histogram';
  title: string;
  subtitle?: string;
  textContent?: string;
  tableKey?: string;
  viewKey?: string;
  dataMode?: 'table' | 'view' | 'relationship';
  relationship?: DashboardWidgetRelationshipQuery;
  dimension?: string;
  secondaryDimension?: string;
  timeGrain?: TableQueryTimeGrain;
  measure?: string;
  secondaryMeasure?: string;
  secondaryAggregation?: Exclude<TableQueryAggregation, 'formula'>;
  histogramBins?: number;
  metricKey?: string;
  metricName?: string;
  metricFormulaText?: string;
  metricFormulaName?: string;
  metricFormulaDraftPrompt?: string;
  aggregation?: Exclude<TableQueryAggregation, 'formula'>;
  sortBy?: 'metric' | 'dimension';
  sortDirection?: 'asc' | 'desc';
  topN?: number;
  valueFormat?: DashboardValueFormat;
  decimalPlaces?: number;
  tableColumnLimit?: number;
  slicerDisplay?: DashboardSlicerDisplay;
  slicerMultiSelect?: boolean;
  slicerSearchable?: boolean;
  filters?: DashboardFilterRule[];
  showLegend?: boolean;
  showAxis?: boolean;
  showDataLabel?: boolean;
  rankingMode?: 'standard' | 'ranked';
  xAxisTitle?: string;
  yAxisTitle?: string;
  legendTitle?: string;
  colorPalette?: DashboardColorPalette;
  barOrientation?: DashboardBarOrientation;
  lineSmooth?: boolean;
  areaFill?: boolean;
  pieShape?: DashboardPieShape;
  crossFilter?: boolean;
  drillDown?: boolean;
  globalFilterTarget?: boolean;
  capabilityWarning?: string;
  analysisDefinition?: AgentAnalysisDefinition;
  analysisDefinitionDigest?: string;
  analysisReceipt?: AgentAnalysisReceipt;
  analysisReceiptKey?: string;
  analysisSemanticKey?: string;
  domainEnhancementSource?: DomainEnhancementSource;
}
