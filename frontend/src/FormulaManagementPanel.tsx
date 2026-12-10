import { isWorkspaceTableModule } from './workspaceNavigation';
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconPlus } from '@douyinfe/semi-icons';

import {
  deleteCalculatedFormula,
  deleteMetricFormula,
  previewFormula,
  saveCalculatedFormula,
  saveMetricFormula,
  updateCalculatedFields,
} from './formulaApi';
import type { FormulaPreviewResult } from './formulaApi';
import { isDateLikeColumn } from './dashboardModel';
import { getFormulaMetrics } from './dashboardWidgetModel';
import { FormulaMetricList, FormulaRowFieldList } from './FormulaCatalogLists';
import { FormulaEditorDialog } from './FormulaEditorDialog';
import type { FormulaEditorDraft, FormulaEditorMode, FormulaEditorScope, FormulaTemplateKey } from './FormulaEditorDialog';
import { calculatedDependencyEntries, FORMULA_MANAGEMENT_COPY, isLegacyTalentLookupField, missingCalculatedDependencies, resolveFormulaCatalogTable } from './formulaManagementModel';
import { buildFormulaUsageIndex, getCalculatedFieldUsage, getMetricFormulaUsage } from './formulaUsageIndex';
import { renderTabList } from './renderTabList';
import { calculatedFieldChanged, useFormulaCatalogDraft } from './useFormulaCatalogDraft';
import { useLatestRequest, type LatestRequestLease } from './useLatestRequest';
import { getPayloadRequestScopeKey, getWorkspaceRequestScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';
import type {
  CalculatedFieldConfig,
  DashboardDataPayload,
  MetricDefinitionConfig,
  WorkspaceMemberRole,
} from './types';

type ExtensionTab = 'row' | 'metric';
type ManagementTab = 'metric-scope' | 'business-rule' | 'analysis-note';
type OpenFormula = FormulaEditorDraft & { tableKey: string; requestScope: WorkspaceRequestScope };
const BusinessKnowledgePanel = lazy(() => import('./BusinessKnowledgePanel'));

export default function FormulaManagementPanel({
  payload,
  memberRole,
  activeTableKey,
  contextTableKey,
  onCalculatedFieldsSaved,
}: {
  payload: DashboardDataPayload;
  memberRole: WorkspaceMemberRole;
  activeTableKey?: string;
  contextTableKey: string;
  onCalculatedFieldsSaved: (data: DashboardDataPayload) => void;
}) {
  const [calculatedTableKey, setCalculatedTableKey] = useState(activeTableKey || contextTableKey);
  const [calculatedSearch, setCalculatedSearch] = useState('');
  const [extensionTab, setExtensionTab] = useState<ExtensionTab>('row');
  const [managementTab, setManagementTab] = useState<ManagementTab>('metric-scope');
  const [formulaEditor, setFormulaEditor] = useState<OpenFormula | null>(null);
  const [formulaPreview, setFormulaPreview] = useState<FormulaPreviewResult | null>(null);
  const [activeFormulaAction, setActiveFormulaAction] = useState<'catalog' | 'formula' | null>(null);
  const calculatedSaving = activeFormulaAction === 'catalog';
  const formulaRequest = useLatestRequest();
  const { begin, cancel, finish, isCurrent } = formulaRequest;
  const tableModules = useMemo(() => payload.config.navigation.filter(isWorkspaceTableModule), [payload.config.navigation]);
  const usageIndex = useMemo(() => buildFormulaUsageIndex(payload), [payload]);
  const requestScope = payload.config.preferenceSettings?.context ?? getWorkspaceRequestScope(payload.workspace);
  const { userWorkspaceKey, workspaceKey } = requestScope;
  const navigationKey = JSON.stringify([userWorkspaceKey, workspaceKey, activeTableKey]);
  const lastNavigation = useRef(navigationKey);
  const catalogDraft = useFormulaCatalogDraft(payload.config.calculatedFields, `${navigationKey}:${contextTableKey}`, calculatedSaving);
  const { fields: calculatedDraft, originalFields } = catalogDraft;
  const listFields = (tableKey: string) => calculatedDraft.filter((field) => field.tableKey === tableKey);
  useEffect(() => {
    setActiveFormulaAction(null); setFormulaEditor(null); setFormulaPreview(null);
    return cancel;
  }, [userWorkspaceKey, workspaceKey, cancel]);

  useEffect(() => {
    const followNavigation = lastNavigation.current !== navigationKey;
    lastNavigation.current = navigationKey;
    setCalculatedSearch('');
    setCalculatedTableKey((current) => resolveFormulaCatalogTable(
      tableModules, originalFields, [current, activeTableKey, contextTableKey], followNavigation,
    ));
  }, [activeTableKey, contextTableKey, navigationKey, originalFields, tableModules]);

  async function submitCalculatedFields() {
    if (!calculatedTableKey) {
      Toast.warning('请选择数据源');
      return;
    }
    if (!isCurrentWorkspaceRequestScope(requestScope)) return;
    const lease = begin();
    setActiveFormulaAction('catalog');
    try {
      const nextPayload = await updateCalculatedFields(calculatedTableKey, allCurrentFields, requestOptions(lease));
      if (!canPublish(lease)) return;
      catalogDraft.acceptReceipt(nextPayload.config.calculatedFields, allCurrentFields);
      onCalculatedFieldsSaved(nextPayload);
      Toast.success('口径配置已保存');
    } catch (error) {
      if (!canPublish(lease)) return;
      Toast.error(error instanceof Error ? error.message : '保存口径配置失败');
    } finally {
      finishFormulaRequest(lease);
    }
  }
  function buildFormulaTemplate(template: FormulaTemplateKey, columns: string[]): string {
    const amount = columns.find((column) => /动账金额|金额|费用|GMV|成交|收入|支出/.test(column)) ?? columns[0] ?? '';
    const direction = columns.find((column) => /动账方向|方向|收支/.test(column)) ?? columns[0] ?? '';
    const first = columns.find((column) => column !== amount && column !== direction) ?? columns[0] ?? '';
    const second = columns.find((column) => column !== first && column !== amount && column !== direction) ?? columns[1] ?? first;
    if (template === 'signedAmount') return `IF([${direction}]="出账",-ABS([${amount}]),IF([${direction}]="入账",ABS([${amount}]),[${amount}]))`;
    if (template === 'arithmetic') return `[${amount}] + [${second || amount}]`;
    if (template === 'conditional') return `IF([${first || amount}]="条件","结果","其他")`;
    if (template === 'concat') return `CONCAT([${first || amount}],"-",[${second || first || amount}])`;
    if (template === 'datePart') return `[${columns.find(isDateLikeColumn) ?? first ?? amount}]`;
    return '';
  }
  function openFormulaEditor(scope: FormulaEditorScope, mode: FormulaEditorMode, source?: CalculatedFieldConfig | MetricDefinitionConfig) {
    cancelFormulaRequest();
    const sourceColumns = payload.tableColumns[calculatedTableKey] ?? [];
    const isMetric = scope === 'metric';
    const metricSource = isMetric ? source as MetricDefinitionConfig | undefined : undefined;
    const fieldSource = !isMetric ? source as CalculatedFieldConfig | undefined : undefined;
    const copySuffix = mode === 'copy' ? ' 副本' : '';
    setFormulaPreview(null);
    setFormulaEditor({
      scope,
      mode,
      tableKey: calculatedTableKey,
      requestScope,
      fieldKey: mode === 'edit' ? fieldSource?.fieldKey : undefined,
      metricKey: mode === 'edit' ? metricSource?.metricKey : undefined,
      name: `${isMetric ? metricSource?.name ?? '新公式计算' : fieldSource?.name ?? '新附加字段'}${copySuffix}`,
      label: `${fieldSource?.label ?? fieldSource?.name ?? ''}${mode === 'copy' && fieldSource ? ' 副本' : ''}`,
      formulaText: String((isMetric ? metricSource?.formulaText : fieldSource?.formulaText) || buildFormulaTemplate(isMetric ? 'manual' : 'signedAmount', sourceColumns)),
      valueType: String(fieldSource?.valueType ?? 'number'),
      formatType: String((isMetric ? metricSource?.format?.type : fieldSource?.format?.type) ?? 'auto'),
      enabled: (isMetric ? metricSource?.enabled : fieldSource?.enabled) !== false,
      agentManaged: Boolean((isMetric ? metricSource?.agentManaged : fieldSource?.agentManaged) ?? false),
      template: 'manual',
      groupField: sourceColumns.find(isDateLikeColumn) ?? sourceColumns[0] ?? '',
      description: String(metricSource?.description ?? ''),
    });
  }
  function updateFormulaEditor(patch: Partial<FormulaEditorDraft>, resetPreview = true) {
    cancelFormulaRequest();
    setFormulaEditor((current) => (current ? { ...current, ...patch } : current));
    if (resetPreview) setFormulaPreview(null);
  }
  function applyFormulaTemplate(template: FormulaTemplateKey) {
    if (!formulaEditor) return;
    const columns = payload.tableColumns[formulaEditor.tableKey] ?? [];
    const nextFormula = buildFormulaTemplate(template, columns);
    updateFormulaEditor({ template, formulaText: nextFormula || formulaEditor.formulaText });
  }
  function insertFormulaField(field: string) {
    if (!formulaEditor) return;
    updateFormulaEditor({ formulaText: `${formulaEditor.formulaText}${formulaEditor.formulaText.trim() ? ' ' : ''}[${field}]` });
  }
  function cancelFormulaRequest() {
    cancel();
    setActiveFormulaAction(null);
  }
  function finishFormulaRequest(lease: LatestRequestLease) {
    if (isCurrent(lease)) setActiveFormulaAction(null);
    finish(lease);
  }
  function requestOptions(lease: LatestRequestLease, scope = requestScope) {
    return { signal: lease.controller.signal, requestScope: scope };
  }
  function canPublish(lease: LatestRequestLease, scope = requestScope) {
    return isCurrent(lease) && isCurrentWorkspaceRequestScope(scope);
  }
  async function previewFormulaEditor() {
    if (!formulaEditor?.tableKey || !isCurrentWorkspaceRequestScope(formulaEditor.requestScope)) return;
    if (!formulaEditor.name.trim() || !formulaEditor.formulaText.trim()) {
      Toast.warning('请先填写名称和公式');
      return;
    }
    const lease = begin();
    setActiveFormulaAction('formula');
    try {
      const response = await previewFormula({
        scope: formulaEditor.scope,
        tableKey: formulaEditor.tableKey,
        name: formulaEditor.scope === 'row' ? formulaEditor.name.trim() : undefined,
        metricName: formulaEditor.scope === 'metric' ? formulaEditor.name.trim() : undefined,
        formulaText: formulaEditor.formulaText.trim(),
        groupField: formulaEditor.scope === 'metric' ? formulaEditor.groupField : undefined,
      }, requestOptions(lease, formulaEditor.requestScope));
      if (!canPublish(lease, formulaEditor.requestScope)) return;
      const preview = response.formulaPreview;
      const matches = preview.tableKey === formulaEditor.tableKey;
      setFormulaPreview(matches ? preview : null);
      if (matches) Toast.success('公式预览通过');
    } catch (error) {
      if (!canPublish(lease, formulaEditor.requestScope)) return;
      setFormulaPreview(null);
      Toast.error(error instanceof Error ? error.message : '公式预览失败');
    } finally {
      finishFormulaRequest(lease);
    }
  }
  async function submitFormulaEditor() {
    if (!formulaEditor?.tableKey || !isCurrentWorkspaceRequestScope(formulaEditor.requestScope)) return;
    if (formulaPreview?.tableKey !== formulaEditor.tableKey || formulaPreview.formulaText !== formulaEditor.formulaText.trim()) {
      Toast.warning('保存前请先预览当前公式');
      return;
    }
    const lease = begin();
    setActiveFormulaAction('formula');
    try {
      const { tableKey, requestScope, name, formulaText, formatType, enabled, agentManaged } = formulaEditor;
      const common = {
        name: name.trim(), formulaText: formulaText.trim(),
        format: formatType === 'auto' ? {} : { type: formatType },
        enabled, agentManaged,
      };
      const options = requestOptions(lease, requestScope);
      const row = formulaEditor.scope === 'row';
      const nextPayload = row
        ? await saveCalculatedFormula(tableKey, {
          ...common,
          fieldKey: formulaEditor.fieldKey,
          label: formulaEditor.label.trim() || common.name,
          formulaType: 'expression',
          valueType: formulaEditor.valueType,
          createdBy: 'manual',
          dependencies: {},
        }, options)
        : await saveMetricFormula(tableKey, {
          ...common,
          metricKey: formulaEditor.metricKey,
          metricType: 'formula',
          description: formulaEditor.description.trim(),
          source: 'manual',
          tableKey,
          tableName: '',
          field: '',
          aggregation: 'formula',
          timeField: '',
          filters: [],
        }, options);
      if (!canPublish(lease, formulaEditor.requestScope)) return;
      onCalculatedFieldsSaved(nextPayload);
      Toast.success(row ? '附加字段已保存' : '公式计算已保存');
      setFormulaEditor(null);
      setFormulaPreview(null);
    } catch (error) {
      if (!canPublish(lease, formulaEditor.requestScope)) return;
      Toast.error(error instanceof Error ? error.message : '保存公式失败');
    } finally {
      finishFormulaRequest(lease);
    }
  }
  async function removeFormulaItem(scope: FormulaEditorScope, item: CalculatedFieldConfig | MetricDefinitionConfig) {
    if (!calculatedTableKey || !isCurrentWorkspaceRequestScope(requestScope)) return;
    const lease = begin();
    setActiveFormulaAction('formula');
    try {
      const row = scope === 'row';
      const options = requestOptions(lease);
      const nextPayload = row
        ? await deleteCalculatedFormula(calculatedTableKey, (item as CalculatedFieldConfig).fieldKey, options)
        : await deleteMetricFormula(calculatedTableKey, (item as MetricDefinitionConfig).metricKey, options);
      if (!canPublish(lease)) return;
      onCalculatedFieldsSaved(nextPayload);
      Toast.success(row ? '附加字段已删除' : '公式计算已删除');
    } catch (error) {
      if (!canPublish(lease)) return;
      Toast.error(error instanceof Error ? error.message : '删除公式失败');
    } finally {
      finishFormulaRequest(lease);
    }
  }

  const tableOptions = tableModules.map((module) => {
    const count = originalFields.filter((field) => field.tableKey === module.tableKey).length;
    return {
      label: count ? `${module.name} · ${count} 个` : module.name,
      value: module.tableKey,
    };
  });
  const selectedModule = tableModules.find((module) => module.tableKey === calculatedTableKey);
  const sourceColumns = payload.tableColumns[calculatedTableKey] ?? [];
  const allCurrentFields = listFields(calculatedTableKey);
  const formulaMetrics = getFormulaMetrics(payload, calculatedTableKey);
  const keyword = calculatedSearch.trim().toLowerCase();
  const filteredFields = keyword
    ? allCurrentFields.filter((field) => {
        const dependencyText = calculatedDependencyEntries(field).map((item) => item.value).join(' ');
        return `${field.name} ${field.label} ${field.formulaType} ${dependencyText}`.toLowerCase().includes(keyword);
      })
    : allCurrentFields;
  const filteredFormulaMetrics = keyword
    ? formulaMetrics.filter((metric) => `${metric.name} ${metric.formulaText ?? ''} ${metric.description ?? ''}`.toLowerCase().includes(keyword))
    : formulaMetrics;
  const legacyTalentLookupCount = (payload.config.calculatedFields ?? [])
    .filter((field) => field.tableKey === calculatedTableKey && isLegacyTalentLookupField(field)).length;
  const changedCount = allCurrentFields.filter((field) => calculatedFieldChanged(
    originalFields.find((item) => item.fieldKey === field.fieldKey), field,
  )).length;
  const enabledCount = allCurrentFields.filter((field) => field.enabled !== false).length;
  const usedCount = allCurrentFields.filter((field) => getCalculatedFieldUsage(usageIndex, field).length).length;
  const formulaMetricUsedCount = formulaMetrics.filter((metric) => getMetricFormulaUsage(usageIndex, metric).length).length;
  const missingDependencyCount = allCurrentFields.filter((field) => missingCalculatedDependencies(field, sourceColumns).length > 0).length;
  const managementTabs = renderTabList(
    'formula-management', '口径管理类型', [['metric-scope', '指标口径'], ['business-rule', '业务规则'], ['analysis-note', '分析备注']],
    managementTab, setManagementTab, 'extension-field-tabs management-scope-tabs',
  );
  return (
    <div className="sheet-stack extension-field-panel">
      {managementTabs}
      <div id={`formula-management-panel-${managementTab}`} role="tabpanel" aria-labelledby={`formula-management-tab-${managementTab}`}>
        {managementTab !== 'metric-scope' ? (
          <Suspense fallback={<div className="status-loading"><span>正在读取业务知识...</span></div>}>
            <BusinessKnowledgePanel key={getPayloadRequestScopeKey(payload)}
              payload={payload}
              kind={managementTab}
              memberRole={memberRole}
              defaultTableKey={calculatedTableKey || activeTableKey || contextTableKey}
            />
          </Suspense>
        ) : <>
      <div className="sheet-banner">{FORMULA_MANAGEMENT_COPY.boundary}</div>
      {legacyTalentLookupCount > 0 && (
        <div className="sheet-banner">{legacyTalentLookupCount} {FORMULA_MANAGEMENT_COPY.legacy}</div>
      )}
      <div className="extension-field-summary summary-stat-grid">
        <article>
          <span>当前数据源</span>
          <strong>{selectedModule?.name ?? '未选择'}</strong>
        </article>
        <article>
          <span>口径管理</span>
          <strong>{enabledCount} / {allCurrentFields.length}</strong>
        </article>
        <article>
          <span>公式计算</span>
          <strong>{formulaMetrics.length}</strong>
        </article>
        <article className={missingDependencyCount ? 'danger' : ''}>
          <span>依赖检查</span>
          <strong>{missingDependencyCount ? `${missingDependencyCount} 个异常` : '正常'}</strong>
        </article>
        <article>
          <span>使用中</span>
          <strong>{usedCount + formulaMetricUsedCount}</strong>
        </article>
      </div>
      {renderTabList('formula-scope', '指标口径类型', [['row', '附加字段'], ['metric', '公式计算']], extensionTab, setExtensionTab, 'extension-field-tabs')}
      <div className="extension-field-toolbar">
        <Select
          value={calculatedTableKey}
          optionList={tableOptions}
          className="ui-control-full-width"
          onChange={(value) => setCalculatedTableKey(String(value))}
        />
        <Input
          value={calculatedSearch}
          onChange={setCalculatedSearch}
          showClear
          placeholder="搜索口径、公式或依赖字段"
        />
        <Button
          theme="solid"
          icon={<IconPlus />}
          onClick={() => openFormulaEditor(extensionTab === 'metric' ? 'metric' : 'row', 'create')}
        >
          新建公式
        </Button>
      </div>
      {extensionTab === 'row' ? (
        <div id="formula-scope-panel-row" className="extension-field-list" role="tabpanel" aria-labelledby="formula-scope-tab-row">
          <FormulaRowFieldList
            usageIndex={usageIndex}
            fields={filteredFields}
            hasAnyFields={allCurrentFields.length > 0}
            sourceColumns={sourceColumns}
            onUpdate={catalogDraft.update}
            onOpen={(mode, field) => openFormulaEditor('row', mode, field)}
            onRemove={(field) => { void removeFormulaItem('row', field); }}
          />
        </div>
      ) : (
        <div id="formula-scope-panel-metric" className="extension-field-list" role="tabpanel" aria-labelledby="formula-scope-tab-metric">
          <FormulaMetricList
            usageIndex={usageIndex}
            metrics={filteredFormulaMetrics}
            hasAnyMetrics={formulaMetrics.length > 0}
            sourceColumns={sourceColumns}
            calculatedFields={allCurrentFields}
            onOpen={(mode, metric) => openFormulaEditor('metric', mode, metric)}
            onRemove={(metric) => { void removeFormulaItem('metric', metric); }}
          />
        </div>
      )}
      {extensionTab === 'row' && (
        <div className="extension-field-actions">
          <span>{changedCount ? `${changedCount} 个改动待保存` : '无未保存改动'}</span>
          <Button
            onClick={catalogDraft.restore}
            disabled={!changedCount || calculatedSaving}
          >
            还原
          </Button>
          <Button theme="solid" loading={calculatedSaving} disabled={!changedCount} onClick={() => void submitCalculatedFields()}>保存口径</Button>
        </div>
      )}
        </>}
      </div>
      {managementTab === 'metric-scope' && formulaEditor && (
        <FormulaEditorDialog
          editor={formulaEditor}
          preview={formulaPreview}
          busy={activeFormulaAction === 'formula'}
          sourceColumns={payload.tableColumns[formulaEditor.tableKey] ?? []}
          calculatedFields={listFields(formulaEditor.tableKey)}
          onChange={updateFormulaEditor}
          onApplyTemplate={applyFormulaTemplate}
          onInsertField={insertFormulaField}
          onPreview={() => { void previewFormulaEditor(); }}
          onSubmit={() => { void submitFormulaEditor(); }}
          onClose={() => { cancelFormulaRequest(); setFormulaEditor(null); setFormulaPreview(null); }}
        />
      )}
    </div>
  );
}
