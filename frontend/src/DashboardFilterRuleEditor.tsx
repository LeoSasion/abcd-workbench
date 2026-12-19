import Button from './Button';
import Select from '@douyinfe/semi-ui/lib/es/select';
import { IconDeleteStroked } from '@douyinfe/semi-icons';

import { FilterFieldPicker } from './FieldPicker';
import { FilterValueEditor } from './FilterValueEditor';
import { FILTER_OPERATOR_OPTIONS } from './filterOperators';
import { isFilterFieldDateLike } from './tableFilterModel';
import type {
  CalculatedFieldConfig,
  DashboardFilterOperator,
  DashboardFilterRule,
  DashboardWidget,
} from './types';

export type DashboardFilterEditorContext = {
  rows: Array<Record<string, unknown>>;
  columns: string[];
  calculatedFieldConfigs: CalculatedFieldConfig[];
};

export function DashboardFilterRuleEditor({
  scope,
  filter,
  context,
  sourceOptions,
  compatibleWidgets,
  reason,
  onPatch,
  onSourceChange,
  onFieldChange,
  onOperatorChange,
  onDelete,
}: {
  scope: 'dashboard' | 'table';
  filter: DashboardFilterRule;
  context: DashboardFilterEditorContext;
  sourceOptions: Array<{ label: string; value: string }>;
  compatibleWidgets: DashboardWidget[];
  reason: string;
  onPatch: (patch: Partial<DashboardFilterRule>) => void;
  onSourceChange: (sourceTableKey: string) => void;
  onFieldChange: (field: string) => void;
  onOperatorChange: (operator: DashboardFilterOperator) => void;
  onDelete: () => void;
}) {
  const compatibleWidgetIds = new Set(compatibleWidgets.map((widget) => widget.id));
  const selectedTargetIds = (filter.targetWidgetIds ?? []).filter((widgetId) => compatibleWidgetIds.has(widgetId));
  return (
    <div className={reason ? 'filter-rule invalid' : 'filter-rule'}>
      <label className="filter-toggle">
        <input
          type="checkbox"
          checked={filter.enabled}
          aria-label="启用筛选条件"
          onChange={(event) => onPatch({ enabled: event.target.checked })}
        />
      </label>
      {scope === 'dashboard' && (
        <Select
          className="dashboard-filter-source-control"
          value={filter.sourceTableKey ?? ''}
          placeholder="选择数据源"
          aria-label="筛选条件数据源"
          optionList={sourceOptions}
          onChange={(value) => onSourceChange(String(value))}
        />
      )}
      <FilterFieldPicker
        value={filter.field}
        rows={context.rows}
        columns={context.columns}
        calculatedFieldConfigs={context.calculatedFieldConfigs}
        onChange={onFieldChange}
      />
      <Select
        className="dashboard-filter-operator-control"
        value={filter.operator}
        aria-label="筛选运算符"
        optionList={FILTER_OPERATOR_OPTIONS}
        onChange={(operator) => onOperatorChange(operator as DashboardFilterOperator)}
      />
      {filter.rollingDays ? <Button size="small" onClick={() => onPatch({ value: filter.value })}
        title="停止每日滚动，固定为当前日期区间">每日滚动 {filter.rollingDays} 天 · 改为固定</Button> : <FilterValueEditor
        filter={filter}
        fieldIsDateLike={isFilterFieldDateLike(filter.field, context.calculatedFieldConfigs)}
        onChange={(value) => onPatch({ value })}
      />}
      {scope === 'dashboard' && (
        <div className="dashboard-filter-target-scope">
          <Select
            value={filter.targetMode === 'selected' ? 'selected' : 'compatible'}
            aria-label="筛选条件作用范围"
            optionList={[
              { label: '所有兼容组件', value: 'compatible' },
              { label: '仅选定组件', value: 'selected' },
            ]}
            onChange={(value) => onPatch({
              targetMode: value === 'selected' ? 'selected' : 'compatible',
              targetWidgetIds: value === 'selected' ? compatibleWidgets.map((widget) => widget.id) : undefined,
            })}
          />
          <span>{filter.targetMode === 'selected'
            ? `已选 ${selectedTargetIds.length}/${compatibleWidgets.length} 个兼容组件`
            : `自动影响 ${compatibleWidgets.length} 个兼容组件`}</span>
          {filter.targetMode === 'selected' && (
            <Select
              multiple
              value={selectedTargetIds}
              aria-label="选择筛选要影响的组件"
              placeholder="至少选择一个组件"
              optionList={compatibleWidgets.map((widget) => ({ label: widget.title || widget.id, value: widget.id }))}
              onChange={(value) => onPatch({ targetWidgetIds: Array.isArray(value) ? value.map(String) : [] })}
            />
          )}
        </div>
      )}
      <Button
        aria-label="删除筛选条件"
        icon={<IconDeleteStroked />}
        theme="borderless"
        title="删除筛选条件"
        type="danger"
        onClick={onDelete}
      />
      {reason && <div className="filter-rule-warning">{reason}，当前不会影响任何组件。</div>}
    </div>
  );
}
