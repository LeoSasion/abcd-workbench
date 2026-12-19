import { useStudio } from './InterfaceMode';
import Button from './Button';
import { RelationshipRoleFields } from './RelationshipRoleFields';
import type { FieldPair } from './useRelationshipWorkbenchController';
import Input from '@douyinfe/semi-ui/lib/es/input';
import { IconCopyStroked, IconDeleteStroked, IconEyeOpened, IconLink, IconPlus, IconRefresh } from '@douyinfe/semi-icons';
import type { RelationshipPreAggregationFieldCapability } from './fieldSemantics';
import type { RelationshipEdgeUsageItem, RelationshipMigrationPlanItem } from './metadataImpact';
import type {
  DataRelationshipFieldMapping,
  DataRelationshipFilterRule,
  DataRelationshipJoinType,
  DataRelationshipPreAggregationMeasure,
  NavigationModule,
} from './types';

const numericAggregationOptions = <>
  <option value="sum">求和</option>
  <option value="count">计数</option>
  <option value="avg">平均</option>
  <option value="min">最小</option>
  <option value="max">最大</option>
</>;

type RelationshipDraftEditorProps = {
  editingKey: string;
  enabled: boolean;
  onEnabledChange: (enabled: boolean) => void;
  name: string;
  onNameChange: (name: string) => void;
  namePlaceholder: string;
  pendingMatch?: string;
  selectedMapping?: number;
  tableModules: NavigationModule[];
  leftTableKey: string;
  rightTableKey: string;
  onLeftTableChange: (tableKey: string) => void;
  onRightTableChange: (tableKey: string) => void;
  onMatch: (pair: FieldPair) => void;
  fieldMappings: DataRelationshipFieldMapping[];
  leftColumns: string[];
  rightColumns: string[];
  rightPreAggregationFieldCapabilities: Record<string, RelationshipPreAggregationFieldCapability>;
  onAddFieldMapping: (field?: string) => void;
  onUpdateFieldMapping: (index: number, patch: Partial<DataRelationshipFieldMapping>) => void;
  onRemoveFieldMapping: (index: number) => void;
  relationFilters: DataRelationshipFilterRule[];
  onAddRelationFilter: () => void;
  onUpdateRelationFilter: (index: number, patch: Partial<DataRelationshipFilterRule>) => void;
  onRemoveRelationFilter: (index: number) => void;
  preAggregationEnabled: boolean;
  onPreAggregationEnabledChange: (enabled: boolean) => void;
  preAggregationMeasures: DataRelationshipPreAggregationMeasure[];
  onAddPreAggregationMeasure: () => void;
  onUpdatePreAggregationMeasure: (index: number, patch: Partial<DataRelationshipPreAggregationMeasure>) => void;
  onRemovePreAggregationMeasure: (index: number) => void;
  joinType: DataRelationshipJoinType;
  onJoinTypeChange: (joinType: DataRelationshipJoinType) => void;
  impactTone: string;
  saveBlocked: boolean;
  editingUsageItems: RelationshipEdgeUsageItem[];
  editingUsageDashboardCount: number;
  migrationItems: RelationshipMigrationPlanItem[];
  migrationReady: boolean;
  impactItems: string[];
  onOpenUsage: (usage: RelationshipEdgeUsageItem) => void;
  busy: boolean;
  onSaveAsNew: () => void;
  onMigrateWidgets: () => void;
};

export function RelationshipDraftEditor({
  editingKey,
  enabled,
  onEnabledChange,
  name,
  onNameChange,
  namePlaceholder,
  pendingMatch,
  selectedMapping,
  tableModules,
  leftTableKey,
  rightTableKey,
  onLeftTableChange,
  onRightTableChange,
  onMatch,
  fieldMappings,
  leftColumns,
  rightColumns,
  rightPreAggregationFieldCapabilities,
  onAddFieldMapping,
  onUpdateFieldMapping,
  onRemoveFieldMapping,
  relationFilters,
  onAddRelationFilter,
  onUpdateRelationFilter,
  onRemoveRelationFilter,
  preAggregationEnabled,
  onPreAggregationEnabledChange,
  preAggregationMeasures,
  onAddPreAggregationMeasure,
  onUpdatePreAggregationMeasure,
  onRemovePreAggregationMeasure,
  joinType,
  onJoinTypeChange,
  impactTone,
  saveBlocked,
  editingUsageItems,
  editingUsageDashboardCount,
  migrationItems,
  migrationReady,
  impactItems,
  onOpenUsage,
  busy,
  onSaveAsNew,
  onMigrateWidgets,
}: RelationshipDraftEditorProps) {
  const sameNames = useStudio() ? leftColumns.filter(field => rightColumns.includes(field)
    && !fieldMappings.some(pair => pair.leftField === field || pair.rightField === field)) : [];
  return (
    <div className="relationship-builder">
      <fieldset className="relationship-editor-fieldset" disabled={busy} aria-busy={busy}>
      <div className="relationship-card-head">
        <div>
          <span>保存主题</span>
          <strong>{namePlaceholder}</strong>
        </div>
        <label className="relationship-toggle">
          <input type="checkbox" checked={enabled} onChange={(event) => onEnabledChange(event.target.checked)} />
          <span>启用关系</span>
        </label>
      </div>
      <label className="field-block">
        <span>规则备注名（选填）</span>
        <Input value={name} onChange={onNameChange} placeholder={namePlaceholder} />
      </label>
      {pendingMatch && <p role="status">已选 {pendingMatch}，请选择哪张表接收补充字段。</p>}
      <RelationshipRoleFields modules={tableModules} target={leftTableKey} source={rightTableKey} onTarget={onLeftTableChange} onSource={onRightTableChange} onMatch={onMatch} />
      <div className="relationship-mapping-editor">
        <div className="relationship-preview-head">
          <div><strong>字段映射</strong><span>{fieldMappings.length > 1 ? `全部字段同时满足 · ${fieldMappings.length} 组` : '选择两侧对应字段'}</span></div>
          <Button size="small" icon={<IconPlus aria-hidden="true" />} onClick={() => onAddFieldMapping()}>添加映射</Button>
        </div>
        {sameNames.length > 0 && <div className="su-suggestions"><span>追加同名条件</span>
          {sameNames.map(field => <button key={field} type="button" className="su-chip" onClick={() => onAddFieldMapping(field)}>＋ {field}</button>)}
        </div>}
        {fieldMappings.map((mapping, index) => (
          <div className="relationship-mapping-row" data-selected={selectedMapping === index} key={`mapping-${index}`}>
            <span>{String(index + 1).padStart(2, '0')}</span>
            <select aria-label={`左侧字段 ${index + 1}`} value={mapping.leftField} onChange={(event) => onUpdateFieldMapping(index, { leftField: event.target.value })}>
              {leftColumns.map((column) => <option key={column} value={column}>{column}</option>)}
            </select>
            <b>=</b>
            <select aria-label={`右侧字段 ${index + 1}`} value={mapping.rightField} onChange={(event) => onUpdateFieldMapping(index, { rightField: event.target.value })}>
              {rightColumns.map((column) => <option key={column} value={column}>{column}</option>)}
            </select>
            <Button theme="borderless" type="danger" icon={<IconDeleteStroked aria-hidden="true" />} aria-label={`删除字段映射 ${index + 1}`} disabled={fieldMappings.length === 1} onClick={() => onRemoveFieldMapping(index)} />
          </div>
        ))}
      </div>
      <div className="relationship-scope-editor">
        <div className="relationship-preview-head">
          <div><strong>来源表限定</strong><span>在关联和预聚合之前执行</span></div>
          <Button size="small" icon={<IconPlus aria-hidden="true" />} onClick={onAddRelationFilter}>添加条件</Button>
        </div>
        {relationFilters.map((filter, index) => (
          <div className="relationship-filter-row" key={`relation-filter-${index}`}>
            <span>右表</span>
            <select aria-label={`右表限定字段 ${index + 1}`} value={filter.field} onChange={(event) => onUpdateRelationFilter(index, { field: event.target.value })}>
              {rightColumns.map((column) => <option key={column} value={column}>{column}</option>)}
            </select>
            <select aria-label={`右表限定操作符 ${index + 1}`} value={filter.operator} onChange={(event) => onUpdateRelationFilter(index, { operator: event.target.value as DataRelationshipFilterRule['operator'] })}>
              <option value="contains">包含</option><option value="equals">等于</option><option value="in">属于</option><option value="notEquals">不等于</option><option value="empty">为空</option><option value="notEmpty">不为空</option>
            </select>
            <Input aria-label={`右表限定值 ${index + 1}`} value={filter.value} disabled={filter.operator === 'empty' || filter.operator === 'notEmpty'} onChange={(value) => onUpdateRelationFilter(index, { value })} />
            <Button theme="borderless" type="danger" icon={<IconDeleteStroked aria-hidden="true" />} aria-label={`删除右表限定 ${index + 1}`} onClick={() => onRemoveRelationFilter(index)} />
          </div>
        ))}
        {!relationFilters.length && <p className="relationship-inline-empty">未限定右表范围</p>}
      </div>
      <div className="relationship-scope-editor">
        <div className="relationship-preview-head">
          <div><strong>补充哪些字段</strong><span>在目标表视图中选择这些字段</span></div>
          <label className="relationship-toggle"><input type="checkbox" checked={preAggregationEnabled} onChange={(event) => onPreAggregationEnabledChange(event.target.checked)} /><span>启用补字段</span></label>
        </div>
        {preAggregationEnabled && (
          <>
            <div className="relationship-preaggregate-key"><span>分组键</span><strong>{fieldMappings.map((mapping) => mapping.rightField).filter(Boolean).join(' + ') || '请先选择字段映射'}</strong></div>
            {preAggregationMeasures.map((measure, index) => {
              const capability = rightPreAggregationFieldCapabilities[measure.field] ?? {
                numeric: false,
                typeLabel: '未知字段',
                reason: '字段尚未完成类型识别，只允许透传原值',
              };
              return (
                <div className="relationship-filter-row relationship-output-row" key={`pre-aggregate-${index}`} title={capability.reason}>
                  <span>字段 {index + 1}<em>{capability.typeLabel}</em></span>
                  <select
                    aria-label={`预聚合字段 ${index + 1}`}
                    value={measure.field}
                    onChange={(event) => {
                      const field = event.target.value;
                      const nextCapability = rightPreAggregationFieldCapabilities[field];
                      onUpdatePreAggregationMeasure(index, {
                        field,
                        outputField: measure.outputField && measure.outputField !== measure.field ? measure.outputField : field,
                        aggregation: nextCapability?.numeric ? measure.aggregation : 'none',
                      });
                    }}
                  >
                    {rightColumns.map((column) => <option key={column} value={column}>{column}</option>)}
                  </select>
                  <select
                    aria-label={`预聚合方式 ${index + 1}`}
                    value={capability.numeric ? measure.aggregation : 'none'}
                    title={capability.reason}
                    onChange={(event) => onUpdatePreAggregationMeasure(index, { aggregation: event.target.value as DataRelationshipPreAggregationMeasure['aggregation'] })}
                  >
                    <option value="none">不计算（唯一匹配）</option>
                    {capability.numeric && numericAggregationOptions}
                  </select>
                  <input aria-label={`视图字段名 ${index + 1}`} value={measure.outputField ?? measure.field} onChange={(event) => onUpdatePreAggregationMeasure(index, { outputField: event.target.value })} />
                  <Button theme="borderless" type="danger" icon={<IconDeleteStroked aria-hidden="true" />} aria-label={`删除预聚合字段 ${index + 1}`} onClick={() => onRemovePreAggregationMeasure(index)} />
                </div>
              );
            })}
            <Button size="small" icon={<IconPlus aria-hidden="true" />} onClick={onAddPreAggregationMeasure}>添加补充字段</Button>
            <p className="relationship-inline-empty">数值字段可计算；文本、日期、编号、状态和混合字段只提供“不计算（唯一匹配）”。透传仅在每个左表行最多匹配 1 条右表记录且连接不膨胀时通过验证。</p>
          </>
        )}
      </div>
      <label className="field-block">
        <span>关系类型</span>
        <select value={joinType} onChange={(event) => onJoinTypeChange(event.target.value as DataRelationshipJoinType)}>
          <option value="left">保留目标表全部记录</option>
          <option value="inner">只保留匹配记录</option>
          <option value="lookup">按键查找并补充目标表字段</option>
        </select>
      </label>
      <div className={`relationship-impact-card ${impactTone}`}>
        <div>
          <strong>{saveBlocked ? '暂不能直接更新字段映射' : editingKey ? '更新前确认' : '保存前确认'}</strong>
          <span>
            {saveBlocked
              ? '先处理使用它的看板组件'
              : editingUsageItems.length
                ? `${editingUsageDashboardCount} 个看板正在复用`
                : '关系只写入元数据，不改源表'}
          </span>
        </div>
        <ul>
          {impactItems.map((item) => <li key={item}>{item}</li>)}
        </ul>
        {editingUsageItems.length > 0 && (
          <div className="relationship-impact-usage">
            {editingUsageItems.slice(0, 4).map((item) => (
              <Button
                key={`${item.dashboardKey}-${item.moduleKey}`}
                size="small"
                theme="light"
                icon={<IconEyeOpened aria-hidden="true" />}
                onClick={() => onOpenUsage(item)}
              >
                {item.dashboardName} · {item.title}
              </Button>
            ))}
            {editingUsageItems.length > 4 && <em>还有 {editingUsageItems.length - 4} 个组件</em>}
          </div>
        )}
        {saveBlocked && (
          <div className="relationship-impact-alternatives">
            <div className="relationship-impact-alternatives-head">
              <strong>选择处理方式</strong>
              <span>推荐另存，原关系和现有看板保持不变</span>
            </div>
            <div className="relationship-migration-list">
              {migrationItems.map((item) => (
                <div key={`${item.dashboardKey}-${item.moduleKey}`} className={item.compatible ? 'compatible' : 'incompatible'}>
                  <span>{item.dashboardName} · {item.title}</span>
                  <strong>{item.compatible ? '可迁移' : '需调整'}</strong>
                  {!item.compatible && <em>{item.issues.join('；')}</em>}
                </div>
              ))}
            </div>
            <div className="relationship-impact-actions">
              <Button size="small" icon={<IconCopyStroked aria-hidden="true" />} loading={busy} disabled={busy} onClick={onSaveAsNew}>另存为新关系</Button>
              <Button
                size="small"
                theme="solid"
                icon={<IconRefresh aria-hidden="true" />}
                disabled={!migrationReady || busy}
                title={!migrationReady ? '需先通过关系预览，且全部依赖组件字段兼容' : busy ? '正在保存关系' : undefined}
                onClick={onMigrateWidgets}
              >
                更新并迁移 {migrationItems.length} 个组件
              </Button>
            </div>
          </div>
        )}
      </div>
      <div className="relationship-hint">
        <IconLink aria-hidden="true" />
        <span>规则保存到元数据。预览验证通过后，可在目标表明细视图中选用补充字段。</span>
      </div>
      </fieldset>
    </div>
  );
}
