import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import Input from '@douyinfe/semi-ui/lib/es/input';
import { formatCompactNumber, inferDimensionColumns, inferMeasureColumns, inferNumericColumns, isDateLikeColumn, isIdentifierColumn } from './dashboardModel';
import { getFieldValueProfile } from './fieldSemantics';
import { getFieldKindLabel, normalizeCalculatedValueType } from './tableFilterModel';
import { uniqueFieldNames } from './tableFieldModel';
import { getViewportOverlayRoot, getVirtualViewport } from './viewportFloor';
import type { CalculatedFieldConfig } from './types';

type FieldPickerMode = 'dimension' | 'measure' | 'filter';

export function FieldPicker({
  mode,
  value,
  rows,
  columns,
  calculatedFields,
  calculatedFieldConfigs,
  progressiveDisclosure = true,
  onChange,
}: {
  mode: FieldPickerMode;
  value?: string;
  rows: Array<Record<string, unknown>>;
  columns: string[];
  calculatedFields?: string[];
  calculatedFieldConfigs?: CalculatedFieldConfig[];
  progressiveDisclosure?: boolean;
  onChange: (field: string) => void;
}) {
  const [keyword, setKeyword] = useState('');
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(() => new Set());
  const pickerId = useId().replace(/[^a-zA-Z0-9_-]/g, '') || 'field-picker';
  const normalizedKeyword = keyword.trim().toLowerCase();
  const searchActiveRef = useRef(false);
  searchActiveRef.current = Boolean(normalizedKeyword);
  const { calculatedMeasureFields, calculatedDimensionFields, allCalculatedFieldNames, nonCalculatedColumns } = useMemo(() => {
    const fields = calculatedFieldConfigs?.length
      ? calculatedFieldConfigs
        .filter((field) => field.enabled !== false)
        .map((field) => ({
          name: field.name,
          valueType: normalizeCalculatedValueType(field.valueType),
        }))
      : (calculatedFields ?? []).map((name) => ({ name, valueType: 'number' }));
    const names = new Set(fields.map((field) => field.name));
    return {
      calculatedMeasureFields: fields.filter((field) => field.valueType === 'number').map((field) => field.name),
      calculatedDimensionFields: fields.filter((field) => field.valueType !== 'number').map((field) => field.name),
      allCalculatedFieldNames: fields.map((field) => field.name),
      nonCalculatedColumns: columns.filter((column) => !names.has(column)),
    };
  }, [calculatedFieldConfigs, calculatedFields, columns]);
  const numericColumns = useMemo(() => inferNumericColumns(rows, nonCalculatedColumns), [nonCalculatedColumns, rows]);
  const numericSet = useMemo(() => new Set(numericColumns), [numericColumns]);
  const measureColumns = useMemo(() => inferMeasureColumns(rows, nonCalculatedColumns, numericColumns), [nonCalculatedColumns, numericColumns, rows]);
  const dimensionColumns = useMemo(() => inferDimensionColumns(nonCalculatedColumns), [nonCalculatedColumns]);
  const valueProfileMap = useMemo(() => new Map(
    nonCalculatedColumns.map((field) => [field, getFieldValueProfile(rows, field, 15, 4)]),
  ), [nonCalculatedColumns, rows]);
  const groups = useMemo(() => {
    const dimensionSet = new Set(dimensionColumns);
    const dateFields = nonCalculatedColumns.filter(isDateLikeColumn);
    const identifierFields = nonCalculatedColumns.filter(isIdentifierColumn);
    const identifierSet = new Set(identifierFields);
    const textFields = nonCalculatedColumns.filter((column) => !numericSet.has(column) && !identifierSet.has(column));
    if (mode === 'measure') {
      return [
        { title: '附加数值字段', note: '由源字段逐行计算并加入明细，不属于导入文件字段', fields: calculatedMeasureFields },
        { title: '推荐指标', note: '金额、数量、利润等适合聚合', fields: measureColumns },
        { title: '标识字段', note: '通常只适合计数，不建议求和', fields: identifierFields },
      ];
    }
    if (mode === 'filter') {
      return [
        { title: '附加字段', note: '由源字段或隐藏映射逐行生成', fields: allCalculatedFieldNames },
        { title: '日期 / 时间', note: '适合按起止范围筛选', fields: dateFields },
        { title: '数值字段', note: '适合按金额、数量、比例区间筛选', fields: numericColumns.filter((column) => !identifierSet.has(column)) },
        { title: '常用文本', note: '适合包含、等于、属于多个值', fields: textFields.filter((column) => !dateFields.includes(column)) },
        { title: '标识字段', note: '适合筛选业务编号、对象编码或人员ID', fields: identifierFields },
      ];
    }
    return [
      { title: '文本附加字段', note: '适合做分类、切片和昵称映射', fields: calculatedDimensionFields },
      { title: '日期 / 时间', note: '适合趋势、范围筛选和时间切片', fields: dateFields },
      { title: '推荐维度', note: '适合状态、类型、对象等分类字段', fields: dimensionColumns.filter((column) => !dateFields.includes(column)) },
      { title: '文本字段', note: '适合切片、明细筛选和构成分析', fields: textFields.filter((column) => !dimensionSet.has(column) && !dateFields.includes(column)) },
      { title: '标识字段', note: '适合关联或计数，谨慎作为图表维度', fields: identifierFields },
      { title: '数值字段', note: '也可作为区间筛选字段', fields: numericColumns.filter((column) => !identifierSet.has(column)) },
    ];
  }, [allCalculatedFieldNames, calculatedDimensionFields, calculatedMeasureFields, dimensionColumns, measureColumns, mode, nonCalculatedColumns, numericColumns, numericSet]);
  const fieldMatchesKeyword = (field: string) => {
    if (!normalizedKeyword) return true;
    if (field.toLowerCase().includes(normalizedKeyword)) return true;
    const profile = valueProfileMap.get(field);
    return Boolean(profile?.values.some((option) => option.value.toLowerCase().includes(normalizedKeyword)));
  };
  const visibleGroups = groups
    .map((group) => ({
      ...group,
      fields: uniqueFieldNames(group.fields).filter(fieldMatchesKeyword),
    }))
    .filter((group) => group.fields.length);
  const selectedGroupTitle = groups.find((group) => group.fields.includes(value ?? ''))?.title
    ?? (!value ? groups.find((group) => group.fields.length)?.title : undefined);
  useEffect(() => {
    if (!progressiveDisclosure || !selectedGroupTitle || searchActiveRef.current) return;
    setExpandedGroups((current) => {
      if (current.has(selectedGroupTitle)) return current;
      const next = new Set(current);
      next.add(selectedGroupTitle);
      return next;
    });
  }, [progressiveDisclosure, selectedGroupTitle, value]);
  const toggleExpandedGroup = (groupTitle: string) => {
    if (searchActiveRef.current) return;
    setExpandedGroups((current) => {
      const next = new Set(current);
      if (next.has(groupTitle)) next.delete(groupTitle); else next.add(groupTitle);
      return next;
    });
  };
  const renderFieldOptions = (fields: string[]) => (
    <div className="field-picker-options">
      {fields.map((field) => {
        const kind = getFieldKindLabel(field, rows, nonCalculatedColumns, calculatedFieldConfigs, numericSet);
        const profile = valueProfileMap.get(field);
        return (
          <button
            key={field}
            type="button"
            className={value === field ? 'active' : ''}
            aria-pressed={value === field}
            onClick={() => onChange(field)}
            title={field}
          >
            <span>{field}</span>
            <em>{profile?.groupable ? `${kind} · ${profile.distinctCount}组` : kind}</em>
            {profile?.groupable && <small className="field-value-preview">
              {profile.values.map((option) => `${option.value} ${formatCompactNumber(option.count)}`).join(' · ')}
            </small>}
          </button>
        );
      })}
    </div>
  );
  return (
    <div className="field-picker">
      <Input
        size="small"
        showClear
        placeholder={mode === 'measure' ? '搜索指标字段' : mode === 'filter' ? '搜索筛选字段' : '搜索维度字段'}
        value={keyword}
        onChange={setKeyword}
      />
      {value && <div className="field-picker-current" role="status"><span>已选字段</span><strong title={value}>{value}</strong></div>}
      <div className="field-picker-groups">
        {visibleGroups.length ? visibleGroups.map((group, groupIndex) => {
          const header = <><strong>{group.title}</strong><span>{group.note}</span></>;
          if (!progressiveDisclosure) return <section key={group.title} className="field-picker-group"><div>{header}</div>{renderFieldOptions(group.fields)}</section>;
          const isOpen = searchActiveRef.current || expandedGroups.has(group.title);
          const contentId = `${pickerId}-group-${groupIndex}`;
          return (
            <section
              key={group.title}
              className={`field-picker-group field-picker-group-disclosure${isOpen ? ' open' : ''}`}
            >
              <button
                type="button"
                className="field-picker-group-toggle"
                aria-expanded={isOpen}
                aria-controls={contentId}
                onClick={() => toggleExpandedGroup(group.title)}
              >
                <span className="field-picker-group-summary">
                  <span className="field-picker-group-chevron" aria-hidden="true" />
                  <span>{header}</span>
                  <em>{group.fields.length} 个字段</em>
                </span>
              </button>
              <div id={contentId} hidden={!isOpen} className="field-picker-group-content">
                {renderFieldOptions(group.fields)}
              </div>
            </section>
          );
        }) : (
          <div className="field-picker-empty">没有匹配字段</div>
        )}
      </div>
    </div>
  );
}

type ScrollSnapshot = {
  element: Element;
  left: number;
  top: number;
};

function captureScrollSnapshot(element: HTMLElement | null): ScrollSnapshot[] {
  const snapshots: ScrollSnapshot[] = [];
  let current: HTMLElement | null = element?.parentElement ?? null;
  while (current) {
    if (current.scrollHeight > current.clientHeight || current.scrollWidth > current.clientWidth) {
      snapshots.push({
        element: current,
        left: current.scrollLeft,
        top: current.scrollTop,
      });
    }
    current = current.parentElement;
  }
  const scrollingElement = document.scrollingElement;
  if (scrollingElement) {
    snapshots.push({
      element: scrollingElement,
      left: scrollingElement.scrollLeft,
      top: scrollingElement.scrollTop,
    });
  }
  return snapshots;
}

function restoreScrollSnapshot(snapshots: ScrollSnapshot[]) {
  snapshots.forEach((snapshot) => {
    snapshot.element.scrollLeft = snapshot.left;
    snapshot.element.scrollTop = snapshot.top;
  });
}

export function FilterFieldPicker({
  value,
  rows,
  columns,
  calculatedFieldConfigs,
  onChange,
  placementPreference = 'auto',
}: {
  value: string;
  rows: Array<Record<string, unknown>>;
  columns: string[];
  calculatedFieldConfigs?: CalculatedFieldConfig[];
  onChange: (field: string) => void;
  placementPreference?: 'auto' | 'down';
}) {
  const pickerRef = useRef<HTMLDivElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const positionFrameIdsRef = useRef<number[]>([]);
  const positionTimerIdsRef = useRef<number[]>([]);
  const [opened, setOpened] = useState(false);
  const [placement, setPlacement] = useState<'down' | 'up'>('down');
  const [popoverStyle, setPopoverStyle] = useState<CSSProperties | null>(null);
  const nonCalculatedColumns = useMemo(() => {
    const calculatedNames = new Set((calculatedFieldConfigs ?? []).filter((field) => field.enabled !== false).map((field) => field.name));
    return columns.filter((column) => !calculatedNames.has(column));
  }, [calculatedFieldConfigs, columns]);
  const fieldKind = useMemo(() => getFieldKindLabel(value, rows, nonCalculatedColumns, calculatedFieldConfigs), [value, rows, nonCalculatedColumns, calculatedFieldConfigs]);
  const updatePopoverPosition = useCallback(() => {
    if (!pickerRef.current) return;
    const physicalRect = pickerRef.current.getBoundingClientRect();
    const viewport = getVirtualViewport();
    const rect = {
      left: physicalRect.left / viewport.scale,
      right: physicalRect.right / viewport.scale,
      top: physicalRect.top / viewport.scale,
      bottom: physicalRect.bottom / viewport.scale,
      width: physicalRect.width / viewport.scale,
    };
    const padding = 12;
    const gap = 6;
    const comfortableHeight = 260;
    const viewportWidth = viewport.virtualWidth;
    const viewportHeight = viewport.virtualHeight;
    const availableWidth = Math.max(220, viewportWidth - padding * 2);
    const compactViewport = viewportWidth <= 560;
    const targetWidth = compactViewport ? availableWidth : Math.max(rect.width, 220);
    const width = Math.min(targetWidth, availableWidth);
    const left = Math.min(Math.max(padding, rect.left), Math.max(padding, viewportWidth - width - padding));
    const spaceBelow = viewportHeight - rect.bottom - gap - padding;
    const spaceAbove = rect.top - gap - padding;
    const preferDown = placementPreference === 'down';
    const canSafelyDropDown = spaceBelow >= 220 || spaceBelow >= spaceAbove;
    const nextPlacement = (preferDown ? canSafelyDropDown : (spaceBelow >= comfortableHeight || spaceBelow >= spaceAbove))
      ? 'down'
      : 'up';
    const availableSpace = Math.max(120, nextPlacement === 'up' ? spaceAbove : spaceBelow);
    const maxHeight = Math.floor(Math.min(360, availableSpace));
    setPlacement(nextPlacement);
    setPopoverStyle({
      position: 'fixed',
      boxSizing: 'border-box',
      left,
      width,
      maxHeight,
      overflowY: 'auto',
      overscrollBehavior: 'contain',
      ...(nextPlacement === 'up'
        ? { bottom: viewportHeight - rect.top + gap }
        : { top: rect.bottom + gap }),
    });
  }, [placementPreference]);
  const clearDeferredPositionWork = useCallback(() => {
    positionFrameIdsRef.current.forEach((id) => window.cancelAnimationFrame(id));
    positionFrameIdsRef.current = [];
    positionTimerIdsRef.current.forEach((id) => window.clearTimeout(id));
    positionTimerIdsRef.current = [];
  }, []);
  const schedulePositionFrame = useCallback((callback: () => void) => {
    const id = window.requestAnimationFrame(() => {
      callback();
    });
    positionFrameIdsRef.current.push(id);
  }, []);
  const schedulePositionTimer = useCallback((callback: () => void, delay: number) => {
    const id = window.setTimeout(() => {
      callback();
    }, delay);
    positionTimerIdsRef.current.push(id);
  }, []);
  const toggleOpened = () => {
    const scrollSnapshot = captureScrollSnapshot(pickerRef.current);
    clearDeferredPositionWork();
    if (!opened) updatePopoverPosition();
    setOpened((current) => !current);
    if (!opened) {
      schedulePositionFrame(() => {
        restoreScrollSnapshot(scrollSnapshot);
        updatePopoverPosition();
        schedulePositionFrame(() => restoreScrollSnapshot(scrollSnapshot));
      });
      schedulePositionTimer(() => {
        restoreScrollSnapshot(scrollSnapshot);
        updatePopoverPosition();
      }, 50);
      schedulePositionTimer(() => {
        restoreScrollSnapshot(scrollSnapshot);
        updatePopoverPosition();
      }, 160);
    }
  };
  useEffect(() => {
    if (!opened) {
      clearDeferredPositionWork();
      return undefined;
    }
    updatePopoverPosition();
    const handleOutsideClick = (event: MouseEvent) => {
      const target = event.target as Node;
      if (pickerRef.current?.contains(target) || popoverRef.current?.contains(target)) return;
      setOpened(false);
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpened(false);
    };
    window.addEventListener('resize', updatePopoverPosition);
    window.addEventListener('scroll', updatePopoverPosition, true);
    document.addEventListener('mousedown', handleOutsideClick);
    document.addEventListener('keydown', handleEscape);
    return () => {
      window.removeEventListener('resize', updatePopoverPosition);
      window.removeEventListener('scroll', updatePopoverPosition, true);
      document.removeEventListener('mousedown', handleOutsideClick);
      document.removeEventListener('keydown', handleEscape);
    };
  }, [clearDeferredPositionWork, opened, updatePopoverPosition]);
  useEffect(() => () => {
    clearDeferredPositionWork();
  }, [clearDeferredPositionWork]);
  const popover = opened && popoverStyle && typeof document !== 'undefined'
    ? createPortal(
      <div
        ref={popoverRef}
        className={`filter-field-popover filter-field-popover-portal drop-${placement}`}
        style={popoverStyle}
      >
        <FieldPicker
          mode="filter"
          value={value}
          rows={rows}
          columns={columns}
          calculatedFieldConfigs={calculatedFieldConfigs}
          progressiveDisclosure={false}
          onChange={(field) => {
            onChange(field);
            setOpened(false);
          }}
        />
      </div>,
      getViewportOverlayRoot(),
    )
    : null;
  return (
    <div ref={pickerRef} className={opened ? `filter-field-picker open drop-${placement}` : 'filter-field-picker'}>
      <button
        type="button"
        className="filter-field-trigger"
        onMouseDown={(event) => {
          event.preventDefault();
        }}
        onClick={toggleOpened}
      >
        <span>{value || '选择字段'}</span>
        <em>{fieldKind}</em>
      </button>
      {popover}
    </div>
  );
}
