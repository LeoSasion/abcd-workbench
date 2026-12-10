import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Space from '@douyinfe/semi-ui/lib/es/space';
import Tag from '@douyinfe/semi-ui/lib/es/tag';

import {
  calculatedDependencyEntries,
  calculatedFormatLabel,
  calculatedFormulaDescription,
  calculatedFormulaLabel,
  calculatedValueTypeLabel,
  missingCalculatedDependencies,
} from './formulaManagementModel';
import { getCalculatedFieldUsage, getMetricFormulaUsage, type FormulaUsageIndex } from './formulaUsageIndex';
import type { CalculatedFieldConfig, MetricDefinitionConfig } from './types';

type FormulaOpenMode = 'edit' | 'copy';

function formulaUsageLabel(items: string[], emptyLabel: string) {
  return items.length
    ? `使用位置：${items.slice(0, 3).join('、')}${items.length > 3 ? ` 等 ${items.length} 处` : ''}`
    : emptyLabel;
}

export function FormulaRowFieldList({
  usageIndex,
  fields,
  hasAnyFields,
  sourceColumns,
  onUpdate,
  onOpen,
  onRemove,
}: {
  usageIndex: FormulaUsageIndex;
  fields: CalculatedFieldConfig[];
  hasAnyFields: boolean;
  sourceColumns: string[];
  onUpdate: (fieldKey: string, patch: Partial<CalculatedFieldConfig>) => void;
  onOpen: (mode: FormulaOpenMode, field: CalculatedFieldConfig) => void;
  onRemove: (field: CalculatedFieldConfig) => void;
}) {
  if (!fields.length) {
    return (
      <div className="field-config-empty">
        <strong>{hasAnyFields ? '没有匹配的附加字段' : '当前数据源暂无附加字段'}</strong>
        <span>{hasAnyFields ? '请换个关键词搜索。' : '以后新增附加字段、映射字段或派生标签后，会在这里集中管理。'}</span>
      </div>
    );
  }
  return <>{fields.map((field) => {
    const dependencies = calculatedDependencyEntries(field);
    const missingDependencies = missingCalculatedDependencies(field, sourceColumns);
    const usage = getCalculatedFieldUsage(usageIndex, field);
    return (
      <article key={field.fieldKey} className={missingDependencies.length ? 'extension-field-card danger' : 'extension-field-card'}>
        <div className="extension-field-card-head">
          <div><span>{calculatedFormulaLabel(field.formulaType)}</span><strong>{field.name}</strong></div>
          <Space spacing={6} wrap>
            <Tag color={field.enabled ? 'green' : 'grey'}>{field.enabled ? '启用' : '停用'}</Tag>
            <Tag color={field.createdBy === 'agent' ? 'blue' : 'grey'}>{field.createdBy === 'agent' ? 'AI创建' : '人工创建'}</Tag>
            {field.agentManaged && <Tag className="bi-info-tag">AI 可管理</Tag>}
          </Space>
        </div>
        <div className="extension-field-map">
          <div className="extension-map-node source">
            <span>源字段</span>
            <div>{dependencies.map((item) => <em key={item.key} className={sourceColumns.includes(item.value) ? '' : 'missing'}>{item.label}：{item.value}</em>)}</div>
          </div>
          <div className="extension-map-arrow">→</div>
          <div className="extension-map-node formula"><span>公式</span><strong>{calculatedFormulaLabel(field.formulaType)}</strong><p>{calculatedFormulaDescription(field)}</p></div>
          <div className="extension-map-arrow">→</div>
          <div className="extension-map-node target"><span>输出字段</span><strong>{field.label || field.name}</strong><em>{calculatedValueTypeLabel(field.valueType)} · {calculatedFormatLabel(field.format)}</em></div>
        </div>
        {missingDependencies.length > 0 && <div className="extension-field-warning">缺少依赖字段：{missingDependencies.map((item) => item.value).join('、')}。请检查数据源字段是否被删除或导入结构是否变化。</div>}
        <div className="extension-field-editor">
          <label><span>显示名</span><Input size="small" value={field.label} placeholder={field.name} onChange={(value) => onUpdate(field.fieldKey, { label: value })} /></label>
          <label>
            <span>格式</span>
            <Select
              size="small"
              value={String(field.format?.type ?? 'auto')}
              optionList={[
                { label: '自动', value: 'auto' },
                { label: '金额', value: 'currency' },
                { label: '数值', value: 'number' },
                { label: '文本', value: 'text' },
                { label: '百分比', value: 'percent' },
              ]}
              onChange={(value) => {
                const type = String(value);
                onUpdate(field.fieldKey, { format: type === 'auto' ? {} : { ...(field.format ?? {}), type } });
              }}
            />
          </label>
          <label className="extension-field-check"><input type="checkbox" checked={field.enabled !== false} onChange={(event) => onUpdate(field.fieldKey, { enabled: event.currentTarget.checked })} /><span>启用</span></label>
          <label className="extension-field-check"><input type="checkbox" checked={Boolean(field.agentManaged)} onChange={(event) => onUpdate(field.fieldKey, { agentManaged: event.currentTarget.checked })} /><span>允许 AI 管理</span></label>
        </div>
        <div className="extension-field-foot">
          <span>字段键：{field.fieldKey}</span><span>更新：{field.updatedAt || '-'}</span>
          <span>{formulaUsageLabel(usage, '尚未被组件或指标引用')}</span>
          <button type="button" onClick={() => onOpen('edit', field)} disabled={field.formulaType !== 'expression'}>编辑公式</button>
          <button type="button" onClick={() => onOpen('copy', field)}>复制</button>
          <button type="button" onClick={() => onRemove(field)} disabled={Boolean(usage.length)}>删除</button>
        </div>
      </article>
    );
  })}</>;
}

export function FormulaMetricList({
  usageIndex,
  metrics,
  hasAnyMetrics,
  sourceColumns,
  calculatedFields,
  onOpen,
  onRemove,
}: {
  usageIndex: FormulaUsageIndex;
  metrics: MetricDefinitionConfig[];
  hasAnyMetrics: boolean;
  sourceColumns: string[];
  calculatedFields: CalculatedFieldConfig[];
  onOpen: (mode: FormulaOpenMode, metric: MetricDefinitionConfig) => void;
  onRemove: (metric: MetricDefinitionConfig) => void;
}) {
  if (!metrics.length) {
    return (
      <div className="field-config-empty">
        <strong>{hasAnyMetrics ? '没有匹配的公式计算' : '当前数据源暂无公式计算'}</strong>
        <span>例如费用率、净额占比、客单价等，都适合保存为公式计算，用于指标卡或支持公式口径的看板组件。</span>
      </div>
    );
  }
  return <>{metrics.map((metric) => {
    const dependencyFields = Array.isArray(metric.dependencies?.fields) ? metric.dependencies.fields.map((item) => String(item)) : [];
    const missingDependencies = dependencyFields.filter((field) => !sourceColumns.includes(field) && !calculatedFields.some((item) => item.name === field));
    const usage = getMetricFormulaUsage(usageIndex, metric);
    return (
      <article key={metric.metricKey} className={missingDependencies.length ? 'extension-field-card danger' : 'extension-field-card'}>
        <div className="extension-field-card-head">
          <div><span>公式计算</span><strong>{metric.name}</strong></div>
          <Space spacing={6} wrap>
            <Tag color={metric.enabled ? 'green' : 'grey'}>{metric.enabled ? '启用' : '停用'}</Tag>
            <Tag color={metric.source === 'agent' ? 'blue' : 'grey'}>{metric.source === 'agent' ? 'AI创建' : '人工创建'}</Tag>
            {metric.agentManaged && <Tag className="bi-info-tag">AI 可管理</Tag>}
          </Space>
        </div>
        <div className="extension-field-map metric-formula-map">
          <div className="extension-map-node source"><span>依赖字段</span><div>{dependencyFields.length ? dependencyFields.map((field) => <em key={field} className={missingDependencies.includes(field) ? 'missing' : ''}>{field}</em>) : <em>无字段依赖</em>}</div></div>
          <div className="extension-map-arrow">→</div>
          <div className="extension-map-node formula"><span>计算公式</span><strong>{metric.formulaText || '未配置'}</strong><p>{metric.description || '先汇总后计算，可用于指标卡、趋势图和排行图。'}</p></div>
          <div className="extension-map-arrow">→</div>
          <div className="extension-map-node target"><span>图表指标</span><strong>{metric.name}</strong><em>{calculatedFormatLabel(metric.format)}</em></div>
        </div>
        {missingDependencies.length > 0 && <div className="extension-field-warning">缺少依赖字段：{missingDependencies.join('、')}。请检查数据源或相关附加字段。</div>}
        <div className="extension-field-foot">
          <span>指标键：{metric.metricKey}</span><span>更新：{metric.updatedAt || '-'}</span>
          <span>{formulaUsageLabel(usage, '尚未被组件引用')}</span>
          <button type="button" onClick={() => onOpen('edit', metric)}>编辑公式</button>
          <button type="button" onClick={() => onOpen('copy', metric)}>复制</button>
          <button type="button" onClick={() => onRemove(metric)} disabled={Boolean(usage.length)}>删除</button>
        </div>
      </article>
    );
  })}</>;
}
