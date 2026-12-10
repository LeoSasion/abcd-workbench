import Input from '@douyinfe/semi-ui/lib/es/input';
import { parseFilterValues, parseRangeValues } from './dashboardModel';
import { encodeListFilterValue, encodeRangeFilterValue, getDateInputValue } from './tableFilterModel';
import type { DashboardFilterRule } from './types';

export function FilterValueEditor({
  filter,
  fieldIsDateLike,
  onChange,
}: {
  filter: DashboardFilterRule;
  fieldIsDateLike: boolean;
  onChange: (value: string) => void;
}) {
  if (filter.operator === 'empty' || filter.operator === 'notEmpty') {
    return (
      <div className="filter-value-static">
        <span>无需输入筛选值</span>
      </div>
    );
  }
  if (filter.operator === 'between') {
    const [start, end] = parseRangeValues(filter.value);
    return (
      <div className="filter-range-editor">
        <input
          type={fieldIsDateLike ? 'date' : 'text'}
          value={fieldIsDateLike ? getDateInputValue(start) : start}
          placeholder={fieldIsDateLike ? undefined : '起始'}
          onChange={(event) => onChange(encodeRangeFilterValue(event.target.value, end))}
        />
        <span>至</span>
        <input
          type={fieldIsDateLike ? 'date' : 'text'}
          value={fieldIsDateLike ? getDateInputValue(end) : end}
          placeholder={fieldIsDateLike ? undefined : '结束'}
          onChange={(event) => onChange(encodeRangeFilterValue(start, event.target.value))}
        />
      </div>
    );
  }
  if (filter.operator === 'in') {
    const values = parseFilterValues(filter.value);
    return (
      <div className="filter-list-editor">
        <Input
          value={values.join('，')}
          placeholder="多个值用逗号隔开"
          onChange={(value) => onChange(encodeListFilterValue(value.split(/[,，\n]/).map((item) => item.trim()).filter(Boolean)))}
        />
        {values.length > 0 && (
          <div className="filter-value-chips">
            {values.slice(0, 6).map((value) => <span key={value}>{value}</span>)}
            {values.length > 6 && <span>+{values.length - 6}</span>}
          </div>
        )}
      </div>
    );
  }
  return (
    <Input
      className="filter-value-input"
      value={filter.value}
      placeholder="筛选值"
      onChange={onChange}
    />
  );
}
