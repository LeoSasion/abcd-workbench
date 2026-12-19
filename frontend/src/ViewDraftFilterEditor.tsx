import type { Dispatch, SetStateAction } from 'react';
import Button from './Button';
import Select from '@douyinfe/semi-ui/lib/es/select';
import { IconDeleteStroked, IconPlus } from '@douyinfe/semi-icons';
import { FilterFieldPicker } from './FieldPicker';
import { FilterValueEditor } from './FilterValueEditor';
import { FILTER_OPERATOR_OPTIONS } from './filterOperators';
import {
  createFilterRule,
  getDefaultFilterOperatorForField,
  getEmptyValueForOperator,
  isFilterFieldDateLike,
  transitionFilterValueForOperator,
} from './tableFilterModel';
import type { CalculatedFieldConfig, DashboardFilterOperator, DashboardFilterRule } from './types';

export function ViewDraftFilterEditor({
  draftFilters,
  setDraftFilters,
  columns,
  sampleRows,
  calculatedFieldConfigs,
  getDefaultField,
  deleteLabel,
  emptyMessage,
}: {
  draftFilters: DashboardFilterRule[];
  setDraftFilters: Dispatch<SetStateAction<DashboardFilterRule[]>>;
  columns: string[];
  sampleRows: Array<Record<string, unknown>>;
  calculatedFieldConfigs: CalculatedFieldConfig[];
  getDefaultField: () => string;
  deleteLabel: string;
  emptyMessage: string;
}) {
  function updateDraftFilter(id: string, patch: Partial<DashboardFilterRule>) {
    setDraftFilters((current) => current.map((filter) => (filter.id === id ? { ...filter, ...patch } : filter)));
  }
  function updateDraftFilterField(filter: DashboardFilterRule, field: string) {
    const operator = getDefaultFilterOperatorForField(field, sampleRows, columns, calculatedFieldConfigs);
    updateDraftFilter(filter.id, { field, operator, value: getEmptyValueForOperator(operator) });
  }
  function updateDraftFilterOperator(filter: DashboardFilterRule, operator: DashboardFilterOperator) {
    updateDraftFilter(filter.id, { operator, value: transitionFilterValueForOperator(filter, operator) });
  }
  function addDraftFilter() {
    const field = getDefaultField();
    const operator = getDefaultFilterOperatorForField(field, sampleRows, columns, calculatedFieldConfigs);
    setDraftFilters((current) => [...current, { ...createFilterRule(field), operator, value: getEmptyValueForOperator(operator) }]);
  }

  return (
    <>
      <div className="view-filter-actions view-filter-actions-top">
        <Button size="small" icon={<IconPlus />} onClick={addDraftFilter} disabled={!columns.length}>添加条件</Button>
        <Button size="small" onClick={() => setDraftFilters([])} disabled={!draftFilters.length}>清空</Button>
      </div>
      <div className="view-filter-list">
        {draftFilters.length ? draftFilters.map((filter) => (
          <div className="view-filter-rule" key={filter.id}>
            <label className="filter-toggle">
              <input
                type="checkbox"
                aria-label={'启用筛选条件 ' + filter.field}
                checked={filter.enabled}
                onChange={(event) => updateDraftFilter(filter.id, { enabled: event.target.checked })}
              />
            </label>
            <FilterFieldPicker
              value={filter.field}
              rows={sampleRows}
              columns={columns}
              calculatedFieldConfigs={calculatedFieldConfigs}
              placementPreference="down"
              onChange={(field) => updateDraftFilterField(filter, field)}
            />
            <Select
              value={filter.operator}
              className="ui-control-full-width"
              position="bottomLeft"
              autoAdjustOverflow
              maxHeight={240}
              dropdownClassName="view-filter-operator-dropdown"
              optionList={FILTER_OPERATOR_OPTIONS}
              onChange={(operator) => updateDraftFilterOperator(filter, operator as DashboardFilterOperator)}
            />
            <FilterValueEditor
              filter={filter}
              fieldIsDateLike={isFilterFieldDateLike(filter.field, calculatedFieldConfigs)}
              onChange={(value) => updateDraftFilter(filter.id, { value })}
            />
            <Button
              aria-label={deleteLabel}
              icon={<IconDeleteStroked />}
              theme="borderless"
              title={deleteLabel}
              type="danger"
              onClick={() => setDraftFilters((current) => current.filter((item) => item.id !== filter.id))}
            />
          </div>
        )) : (
          <div className="view-filter-empty">{emptyMessage}</div>
        )}
      </div>
    </>
  );
}
