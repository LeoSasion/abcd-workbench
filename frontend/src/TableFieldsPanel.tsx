import { useEffect, useMemo, useState } from 'react';
import Button from './Button';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Toast from '@douyinfe/semi-ui/lib/es/toast';

import { updateTableFields } from './sourceApi';
import { getTableFieldConfigs } from './tableFieldModel';
import type { DashboardDataPayload, NavigationModule, TableFieldConfig } from './types';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { getPayloadRequestScope } from './workspaceClient';

export function TableFieldsPanel({
  payload,
  activeModule,
  onSaved,
}: {
  payload: DashboardDataPayload;
  activeModule?: NavigationModule;
  onSaved: (data: DashboardDataPayload) => void;
}) {
  const tableKey = activeModule?.tableKey ?? '';
  const [draftFields, setDraftFields] = useState<TableFieldConfig[]>(() => (
    tableKey ? getTableFieldConfigs(payload, tableKey) : []
  ));
  const [fieldSearch, setFieldSearch] = useState('');
  const [fieldTypeFilter, setFieldTypeFilter] = useState('all');
  const [fieldStateFilter, setFieldStateFilter] = useState('all');
  const [saving, setSaving] = useState(false);
  const { cancel, run } = useMetadataActionChannel(setSaving);

  useEffect(() => {
    cancel();
    setDraftFields(tableKey ? getTableFieldConfigs(payload, tableKey) : []);
  }, [payload, cancel, tableKey]);

  useEffect(() => {
    setFieldSearch('');
    setFieldTypeFilter('all');
    setFieldStateFilter('all');
  }, [tableKey]);

  const fieldTypes = useMemo(() => (
    Array.from(new Set(draftFields.map((field) => field.type || 'text'))).sort((left, right) => left.localeCompare(right, 'zh-CN'))
  ), [draftFields]);
  const filteredFields = useMemo(() => {
    const keyword = fieldSearch.trim().toLowerCase();
    return draftFields.filter((field) => {
      const fieldType = field.type || 'text';
      const matchesKeyword = !keyword
        || field.name.toLowerCase().includes(keyword)
        || (field.label || '').toLowerCase().includes(keyword);
      const matchesType = fieldTypeFilter === 'all' || fieldType === fieldTypeFilter;
      const matchesState =
        fieldStateFilter === 'all'
        || (fieldStateFilter === 'visible' && field.defaultVisible)
        || (fieldStateFilter === 'hidden' && !field.defaultVisible)
        || (fieldStateFilter === 'filterable' && field.filterable)
        || (fieldStateFilter === 'sortable' && field.sortable);
      return matchesKeyword && matchesType && matchesState;
    });
  }, [draftFields, fieldSearch, fieldStateFilter, fieldTypeFilter]);

  if (!activeModule || !tableKey) {
    return (
      <div className="sheet-stack">
        <Empty title="未选择数据源" description="请先在左侧选择一张数据源表。" />
      </div>
    );
  }

  const visibleCount = draftFields.filter((field) => field.defaultVisible).length;
  const sourceName = activeModule.name;
  const updateDraftField = (name: string, patch: Partial<TableFieldConfig>) => {
    setDraftFields((current) => current.map((field) => (
      field.name === name ? { ...field, ...patch } : field
    )));
  };
  const updateFilteredFields = (patch: Partial<TableFieldConfig>) => {
    const names = new Set(filteredFields.map((field) => field.name));
    if (!names.size) return;
    setDraftFields((current) => current.map((field) => (
      names.has(field.name) ? { ...field, ...patch } : field
    )));
  };

  function saveFields() {
    return run(
      getPayloadRequestScope(payload),
      (options) => updateTableFields(tableKey, draftFields.map((field, index) => ({
        ...field,
        label: field.label.trim() || field.name,
        width: Math.min(520, Math.max(80, Number(field.width) || 160)),
        sort: (index + 1) * 10,
      })), options),
      (data) => {
        onSaved(data);
        Toast.success(`已保存“${sourceName}”字段配置`);
      },
      '保存字段配置失败',
      setSaving,
    );
  }

  return (
    <div className="sheet-stack">
      <div className="sheet-banner">字段配置只改显示元数据，不会改原始字段名和业务明细。默认显示会影响数据源预览、导出和保存视图的初始字段。</div>
      <div className="field-config-summary summary-stat-grid">
        <article>
          <span>数据源</span>
          <strong>{activeModule.name}</strong>
        </article>
        <article>
          <span>默认显示</span>
          <strong>{visibleCount} / {draftFields.length}</strong>
        </article>
        <article>
          <span>当前匹配</span>
          <strong>{filteredFields.length}</strong>
        </article>
      </div>
      <div className="field-config-toolbar">
        <Input
          aria-label="搜索字段名或显示名"
          placeholder="搜索字段名或显示名"
          value={fieldSearch}
          onChange={setFieldSearch}
          showClear
        />
        <Select
          aria-label="按字段类型筛选"
          value={fieldTypeFilter}
          className="ui-control-full-width"
          optionList={[
            { label: '全部类型', value: 'all' },
            ...fieldTypes.map((type) => ({ label: type, value: type })),
          ]}
          onChange={(value) => setFieldTypeFilter(String(value))}
        />
        <Select
          aria-label="按字段状态筛选"
          value={fieldStateFilter}
          className="ui-control-full-width"
          optionList={[
            { label: '全部状态', value: 'all' },
            { label: '默认显示', value: 'visible' },
            { label: '已隐藏', value: 'hidden' },
            { label: '可筛选', value: 'filterable' },
            { label: '可排序', value: 'sortable' },
          ]}
          onChange={(value) => setFieldStateFilter(String(value))}
        />
      </div>
      <div className="field-config-actions">
        <Button size="small" onClick={() => setDraftFields((current) => current.map((field) => ({ ...field, defaultVisible: true })))}>全显示</Button>
        <Button size="small" onClick={() => setDraftFields((current) => current.map((field, index) => ({ ...field, defaultVisible: index < 12 })))}>仅前 12 个</Button>
        <Button size="small" disabled={!filteredFields.length} onClick={() => updateFilteredFields({ defaultVisible: true })}>显示匹配</Button>
        <Button size="small" disabled={!filteredFields.length} onClick={() => updateFilteredFields({ defaultVisible: false })}>隐藏匹配</Button>
        <Button size="small" onClick={() => setDraftFields(getTableFieldConfigs(payload, tableKey))}>还原</Button>
        <Button size="small" theme="solid" loading={saving} onClick={saveFields}>保存字段配置</Button>
      </div>
      <div className="field-config-list">
        {filteredFields.map((field) => (
          <div className="field-config-row" key={field.name}>
            <div className="field-config-name">
              <strong>{field.name}</strong>
              <span>{field.type || 'text'}</span>
            </div>
            <Input
              aria-label={`${field.name} 显示名`}
              size="small"
              value={field.label}
              placeholder={field.name}
              onChange={(value) => updateDraftField(field.name, { label: value })}
            />
            <label>
              <input
                aria-label={`${field.name} 默认显示`}
                type="checkbox"
                checked={field.defaultVisible}
                onChange={(event) => updateDraftField(field.name, { defaultVisible: event.target.checked })}
              />
              <span>默认显示</span>
            </label>
            <label>
              <input
                aria-label={`${field.name} 可筛选`}
                type="checkbox"
                checked={field.filterable}
                onChange={(event) => updateDraftField(field.name, { filterable: event.target.checked })}
              />
              <span>可筛选</span>
            </label>
            <label>
              <input
                aria-label={`${field.name} 可排序`}
                type="checkbox"
                checked={field.sortable}
                onChange={(event) => updateDraftField(field.name, { sortable: event.target.checked })}
              />
              <span>可排序</span>
            </label>
            <Input
              aria-label={`${field.name} 列宽`}
              size="small"
              value={String(field.width ?? 160)}
              onChange={(value) => updateDraftField(field.name, { width: value.replace(/[^\d]/g, '') })}
              suffix="px"
            />
          </div>
        ))}
        {!filteredFields.length && (
          <div className="field-config-empty">
            <strong>没有匹配字段</strong>
            <span>请换个关键词、字段类型或状态筛选。</span>
          </div>
        )}
      </div>
    </div>
  );
}
