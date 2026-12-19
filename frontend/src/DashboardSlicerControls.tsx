import { useEffect, useMemo, useState } from 'react';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Popover from '@douyinfe/semi-ui/lib/es/popover';
import Toast from '@douyinfe/semi-ui/lib/es/toast';

import { clampInteger, formatCompactNumber, parseRangeValues } from './dashboardModel';
import { formatSlicerSummary, getSlicerActiveValues } from './dashboardWidgetModel';
import { encodeListFilterValue, encodeRangeFilterValue, getDateInputValue } from './tableFilterModel';
import type { DashboardFilterOperator, DashboardFilterRule, DashboardWidget } from './types';

type SlicerItem = {
  name: string;
  value: number;
};

export function DashboardSlicerControls({
  widget,
  dimension,
  items,
  blank,
  activeFilter,
  rangeSupported,
  rangeValueType,
  rangeCountLoading,
  rangeCountRows,
  queryLoading,
  fallbackMessage,
  onSetFilter,
  onClearFilter,
}: {
  widget: DashboardWidget;
  dimension: string;
  items: SlicerItem[];
  blank?: string;
  activeFilter?: DashboardFilterRule;
  rangeSupported: boolean;
  rangeValueType: 'date' | 'number';
  rangeCountLoading: boolean;
  rangeCountRows: number;
  queryLoading: boolean;
  fallbackMessage: string;
  onSetFilter: (field: string, operator: DashboardFilterOperator, value: string, message?: string) => void;
  onClearFilter: (field: string) => void;
}) {
  const [search, setSearch] = useState('');
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const appliedRange = activeFilter?.operator === 'between'
    ? parseRangeValues(activeFilter.value)
    : ['', ''] as [string, string];
  const [rangeDraft, setRangeDraft] = useState<[string, string]>(appliedRange);
  const [rangeStart, rangeEnd] = rangeDraft;
  const displayMode = widget.slicerDisplay ?? 'list';
  const rangeMode = displayMode === 'range';
  const multiSelect = widget.slicerMultiSelect === true && !rangeMode;
  const searchable = widget.slicerSearchable !== false && !rangeMode;
  const temporalField = rangeValueType === 'date';
  const activeValues = getSlicerActiveValues(activeFilter);
  const searchKeyword = search.trim().toLowerCase();
  const visibleItems = useMemo(() => (
    (searchKeyword ? items.filter((item) => item.name.toLowerCase().includes(searchKeyword)) : items)
      .slice(0, clampInteger(widget.topN, 8, 1, 500))
  ), [items, searchKeyword, widget.topN]);

  useEffect(() => {
    setRangeDraft([appliedRange[0], appliedRange[1]]);
  }, [appliedRange[0], appliedRange[1], widget.id]);

  const toggleValue = (value: string) => {
    if (!dimension) return;
    if (multiSelect && activeValues.length && (value === '') !== activeValues.includes('')) {
      Toast.warning('空值只能单独筛选，请先清除已选项');
      return;
    }
    if (!multiSelect || !value) {
      if (activeValues.length === 1 && activeValues[0] === value) {
        onClearFilter(dimension);
        return;
      }
      onSetFilter(dimension, value ? 'equals' : 'empty', value, `已按 ${dimension} = ${value || blank} 筛选`);
      setDropdownOpen(false);
      return;
    }
    const nextValues = activeValues.includes(value)
      ? activeValues.filter((item) => item !== value)
      : [...activeValues, value];
    if (!nextValues.length) {
      onClearFilter(dimension);
      return;
    }
    onSetFilter(dimension, 'in', encodeListFilterValue(nextValues), `已选择 ${nextValues.length} 项 ${dimension}`);
  };

  const applyRange = () => {
    if (!dimension) return;
    const start = rangeStart.trim();
    const end = rangeEnd.trim();
    if (!start && !end) {
      onClearFilter(dimension);
      return;
    }
    if (start && end) {
      const startValue = temporalField ? Date.parse(start) : Number(start);
      const endValue = temporalField ? Date.parse(end) : Number(end);
      if (!Number.isFinite(startValue) || !Number.isFinite(endValue)) {
        Toast.warning(temporalField ? '请输入有效日期' : '范围模式只接受数值');
        return;
      }
      if (startValue > endValue) {
        Toast.warning('起始值不能大于结束值');
        return;
      }
    }
    onSetFilter(dimension, 'between', encodeRangeFilterValue(start, end), `已按 ${dimension} 范围筛选`);
  };

  const clearRange = () => {
    setRangeDraft(['', '']);
    if (activeFilter) onClearFilter(dimension);
  };
  const optionListId = `slicer-options-${widget.id}`;
  const optionList = (
    <div
      id={optionListId}
      className="slicer-options"
      role="listbox"
      aria-label={`${dimension} 筛选选项`}
      aria-multiselectable={multiSelect || undefined}
    >
      {visibleItems.map((item) => {
        const value = item.name === blank ? '' : item.name;
        const active = activeValues.includes(value);
        return (
          <button
            key={item.name}
            type="button"
            className={active ? 'slicer-option active' : 'slicer-option'}
            onClick={(event) => {
              event.stopPropagation();
              toggleValue(value);
            }}
            role="option"
            aria-selected={active}
            title={item.name}
          >
            <span>{item.name}</span>
            <em>{formatCompactNumber(item.value)}</em>
          </button>
        );
      })}
    </div>
  );

  return (
    <>
      <div className="slicer-summary">
        <span>{formatSlicerSummary(activeFilter)}</span>
        {activeFilter && (
          <button type="button" onClick={(event) => { event.stopPropagation(); onClearFilter(dimension); }}>
            清空
          </button>
        )}
      </div>
      {rangeMode ? (
        dimension && rangeSupported ? (
          <div className="slicer-range">
            {(['起始', '结束'] as const).map((label, index) => (
              <label key={label}>
                <span>{label}</span>
                <input
                  type={temporalField ? 'date' : 'number'}
                  value={temporalField ? getDateInputValue(rangeDraft[index]) : rangeDraft[index]}
                  placeholder={temporalField ? undefined : index === 0 ? '最小值' : '最大值'}
                  onClick={(event) => event.stopPropagation()}
                  onChange={(event) => setRangeDraft(index === 0
                    ? [event.target.value, rangeEnd] : [rangeStart, event.target.value])}
                  onKeyDown={(event) => { if (event.key === 'Enter') applyRange(); }}
                />
              </label>
            ))}
            <div className="slicer-range-actions">
              <button type="button" onClick={(event) => { event.stopPropagation(); applyRange(); }}>应用范围</button>
              <button type="button" onClick={(event) => { event.stopPropagation(); clearRange(); }} disabled={!rangeStart && !rangeEnd && !activeFilter}>清空</button>
            </div>
            <em>{rangeCountLoading
              ? null
              : activeFilter?.operator === 'between'
                ? `当前范围 ${formatCompactNumber(rangeCountRows)} 行`
                : '输入边界后点击“应用范围”'}</em>
          </div>
        ) : <Empty title="当前字段不支持范围" description="范围模式仅支持日期、时间或数值字段" />
      ) : (
        <>
          {fallbackMessage && <span className="relationship-widget-error">{fallbackMessage}</span>}
          {searchable && (
            <Input
              className="slicer-search"
              size="small"
              placeholder="搜索选项"
              aria-label={`搜索 ${dimension} 筛选选项`}
              value={search}
              showClear
              onClick={(event) => event.stopPropagation()}
              onChange={setSearch}
            />
          )}
          {displayMode === 'dropdown' ? (
            <div className="slicer-dropdown">
              <Popover
                trigger="custom"
                visible={dropdownOpen}
                position="bottomLeft"
                contentClassName="slicer-dropdown-popover"
                content={visibleItems.length ? optionList : <div id={optionListId} aria-busy={queryLoading}>{!queryLoading && <Empty title="没有匹配选项" description="请更换搜索词" />}</div>}
                onClickOutSide={() => setDropdownOpen(false)}
                onEscKeyDown={() => setDropdownOpen(false)}
                showArrow={false}
                zIndex={1600}
              >
                <button
                  type="button"
                  className="slicer-dropdown-toggle"
                  aria-haspopup="listbox"
                  aria-controls={optionListId}
                  aria-expanded={dropdownOpen}
                  onClick={(event) => { event.stopPropagation(); setDropdownOpen((opened) => !opened); }}
                >
                  <span>{activeValues.length ? formatSlicerSummary(activeFilter).replace(/^当前：/, '') : '选择筛选项'}</span>
                  <em>{dropdownOpen ? '收起' : '展开'}</em>
                </button>
              </Popover>
            </div>
          ) : (
            visibleItems.length ? optionList : queryLoading ? null : <Empty title={searchKeyword ? '没有匹配选项' : '缺少可筛选字段'} description={searchKeyword ? '请更换搜索词' : '请选择一个分类字段'} />
          )}
        </>
      )}
    </>
  );
}
