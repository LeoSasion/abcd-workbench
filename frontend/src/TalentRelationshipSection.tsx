import { isWorkspaceTableModule } from './workspaceNavigation';
import { useEffect, useMemo, useState } from 'react';
import Button from './Button';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconDeleteStroked, IconEdit, IconPlus } from '@douyinfe/semi-icons';

import type { DashboardDataPayload, DataRelationshipConfig } from './types';
import { getPayloadRequestScopeKey } from './workspaceClient';
import './talent-management.css';

export type TalentRelationshipSaveHandler = (relationship: {
  relationKey?: string;
  name: string;
  leftTableKey: string;
  rightTableKey: string;
  fieldMappings: Array<{ leftField: string; rightField: string }>;
  relationFilters: DataRelationshipConfig['relationFilters'];
  preAggregation?: DataRelationshipConfig['preAggregation'];
  validation?: DataRelationshipConfig['validation'];
  talentSync?: DataRelationshipConfig['talentSync'];
  joinType: DataRelationshipConfig['joinType'];
  enabled: boolean;
}) => Promise<boolean> | boolean;

function fieldScore(field: string): number {
  const normalized = field.trim().toLocaleLowerCase('zh-CN');
  if (normalized === '达人id') return 0;
  if (/(达人|主播|作者).*(id|编号)/i.test(normalized)) return 1;
  if (/(id|编号)$/i.test(normalized)) return 2;
  return 3;
}

function nicknameFieldScore(field: string): number {
  if (/^(达人|主播|作者).*(昵称|名称|名字)$/.test(field.trim())) return 0;
  if (/(昵称|名称|名字)/.test(field)) return 1;
  return 2;
}

type TalentBindingDraft = { field: string; nicknameField?: string; videoAccountField: string };
const emptyBindingDraft: TalentBindingDraft = { field: '', videoAccountField: '' };

function normalizeBindingDraft(draft: TalentBindingDraft, fields: string[]): TalentBindingDraft {
  const field = fields.includes(draft.field) ? draft.field : fields[0] ?? '';
  const optionalFields = fields.filter((value) => value !== field);
  const nicknameField = draft.nicknameField === '' || (draft.nicknameField && optionalFields.includes(draft.nicknameField))
    ? draft.nicknameField
    : optionalFields.find((value) => nicknameFieldScore(value) === 0) ?? optionalFields.find((value) => nicknameFieldScore(value) === 1);
  const videoAccountField = optionalFields.includes(draft.videoAccountField) ? draft.videoAccountField : '';
  return field === draft.field && nicknameField === draft.nicknameField && videoAccountField === draft.videoAccountField
    ? draft : { field, nicknameField, videoAccountField };
}

export function TalentRelationshipSection({
  payload,
  open,
  editingRelationKey,
  draftConnection,
  onClose,
  onRequestOpen,
  onDeleteRelationship,
  onSaveRelationship,
  readOnly = false,
}: {
  payload: DashboardDataPayload;
  open: boolean;
  editingRelationKey?: string;
  draftConnection?: { tableKey: string; sourceField: string };
  onClose: () => void;
  onRequestOpen?: (relationKey: string) => void;
  onDeleteRelationship?: (relationship: DataRelationshipConfig) => void | Promise<void>;
  onSaveRelationship: TalentRelationshipSaveHandler;
  readOnly?: boolean;
}) {
  const [tableKey, setTableKey] = useState(draftConnection?.tableKey ?? '');
  const [bindingDraft, setBindingDraft] = useState(emptyBindingDraft);
  const { field, nicknameField, videoAccountField } = bindingDraft;
  const [saving, setSaving] = useState(false);
  const workspaceScopeKey = getPayloadRequestScopeKey(payload);
  const tables = useMemo(
    () => payload.config.navigation.filter(isWorkspaceTableModule),
    [payload.config.navigation],
  );
  const relationships = (payload.config.relationships ?? []).filter((relationship) => (
    relationship.leftTableKey === '达人映射' || relationship.rightTableKey === '达人映射'
  ));
  const current = editingRelationKey
    ? relationships.find((relationship) => relationship.relationKey === editingRelationKey)
    : undefined;
  const currentTableKey = current && (current.leftTableKey === '达人映射' ? current.rightTableKey : current.leftTableKey);
  const selectedTable = tables.find((module) => module.tableKey === (currentTableKey ?? tableKey)) ?? (current ? undefined : tables[0]);
  const fields = useMemo(
    () => (payload.tableColumns[selectedTable?.tableKey ?? ''] ?? [])
      .filter((item) => item !== 'id')
      .sort((left, right) => fieldScore(left) - fieldScore(right) || left.localeCompare(right, 'zh-CN')),
    [payload.tableColumns, selectedTable?.tableKey],
  );
  const optionalFields = fields.filter((item) => item !== field);
  const currentMapping = current?.fieldMappings.find((mapping) => (
    current.rightTableKey === '达人映射' ? mapping.rightField === '达人ID' : mapping.leftField === '达人ID'
  ));
  const currentSourceField = currentMapping
    ? current?.rightTableKey === '达人映射' ? currentMapping.leftField : currentMapping.rightField
    : '';
  const currentNicknameField = current?.talentSync?.fieldBindings
    .find((binding) => binding.targetField === '达人昵称')?.sourceField ?? '';
  const currentVideoAccountField = current?.talentSync?.fieldBindings
    .find((binding) => binding.targetField === '视频账号')?.sourceField ?? '';
  useEffect(() => {
    setTableKey('');
    setBindingDraft(emptyBindingDraft);
  }, [workspaceScopeKey]);
  useEffect(() => {
    const requestedTableKey = currentTableKey ?? draftConnection?.tableKey;
    if (!open || !requestedTableKey) return;
    setTableKey(requestedTableKey);
    setBindingDraft((draft) => ({
      field: currentTableKey ? currentSourceField : draftConnection?.sourceField ?? '',
      nicknameField: editingRelationKey ? currentNicknameField || undefined : draft.nicknameField,
      videoAccountField: editingRelationKey ? currentVideoAccountField : draft.videoAccountField,
    }));
  }, [open, editingRelationKey, draftConnection, currentTableKey, currentSourceField, currentNicknameField, currentVideoAccountField, workspaceScopeKey]);
  useEffect(() => {
    setTableKey(selectedTable?.tableKey ?? '');
  }, [selectedTable?.tableKey]);
  useEffect(() => {
    setBindingDraft((draft) => normalizeBindingDraft(draft, fields));
  }, [fields, bindingDraft]);

  function changeBinding(change: Partial<TalentBindingDraft>) {
    setBindingDraft((draft) => ({ ...draft, ...change }));
  }

  async function submit() {
    if (!selectedTable || !field) {
      Toast.warning('请选择要关联的数据表和达人ID字段');
      return;
    }
    setSaving(true);
    try {
      const talentSync = {
        fieldBindings: [
          ...(current?.talentSync?.fieldBindings ?? []).filter((binding) => !['达人昵称', '视频账号'].includes(binding.targetField)),
          ...(nicknameField ? [{ targetField: '达人昵称' as const, sourceField: nicknameField }] : []),
          ...(videoAccountField ? [{ targetField: '视频账号' as const, sourceField: videoAccountField }] : []),
        ],
        timeField: current?.talentSync?.timeField,
      };
      const talentOnRight = current?.rightTableKey === '达人映射';
      const nextMappings = current && !talentOnRight
        ? [{ leftField: '达人ID', rightField: field }]
        : [{ leftField: field, rightField: '达人ID' }];
      const mappingChanged = Boolean(current && JSON.stringify(current.fieldMappings) !== JSON.stringify(nextMappings));
      const saved = await onSaveRelationship(current ? {
        relationKey: current.relationKey,
        name: current.name,
        leftTableKey: current.leftTableKey,
        rightTableKey: current.rightTableKey,
        fieldMappings: nextMappings,
        relationFilters: current.relationFilters,
        preAggregation: mappingChanged ? null : current.preAggregation,
        validation: mappingChanged ? { status: 'draft' } : current.validation,
        talentSync,
        joinType: current.joinType,
        enabled: current.enabled,
      } : {
        name: `${selectedTable.name} - 达人映射`,
        leftTableKey: selectedTable.tableKey,
        rightTableKey: '达人映射',
        fieldMappings: [{ leftField: field, rightField: '达人ID' }],
        relationFilters: [],
        talentSync,
        joinType: 'lookup',
        enabled: true,
      });
      if (saved) onClose();
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      {open && !readOnly && (
        <section className="talent-relationship-builder" aria-label="配置达人ID关联">
          <div><strong>配置达人关联</strong><span>达人ID是唯一关联键；昵称和视频账号可按需从数据源同步，不会组成联合关联键。视频账号仅保存在本系统，不回写抖音。</span></div>
          <label><span>数据表</span><select value={selectedTable?.tableKey ?? ''} disabled={Boolean(current)} onChange={(event) => setTableKey(event.currentTarget.value)}>{tables.map((table) => <option key={table.tableKey} value={table.tableKey}>{table.name}</option>)}</select></label>
          <label><span>达人ID字段</span><select value={field} onChange={(event) => changeBinding({ field: event.currentTarget.value })}>{fields.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
          <label><span>达人昵称字段（可选）</span><select value={nicknameField ?? ''} onChange={(event) => changeBinding({ nicknameField: event.currentTarget.value })}><option value="">不从数据源同步</option>{optionalFields.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
          <label><span>视频账号字段（可选）</span><select value={videoAccountField} onChange={(event) => changeBinding({ videoAccountField: event.currentTarget.value })}><option value="">不从数据源同步</option>{optionalFields.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
          <div className="talent-relationship-target"><span>目标字段</span><strong>达人映射.达人ID</strong></div>
          <Button theme="solid" icon={<IconPlus />} loading={saving} disabled={!selectedTable || !field} onClick={() => void submit()}>{current ? '更新关联' : '保存关联'}</Button>
        </section>
      )}
      {open && relationships.length > 0 && (
        <div className="talent-relationship-list">
          <span>已建立 {relationships.length} 条关联</span>
          {relationships.map((relationship) => (
            <div key={relationship.relationKey}>
              <strong>{relationship.name}</strong>
              {!readOnly && onRequestOpen && (
                <Button
                  size="small"
                  theme="borderless"
                  icon={<IconEdit />}
                  aria-label={`编辑达人关联 ${relationship.name}`}
                  onClick={() => onRequestOpen(relationship.relationKey)}
                />
              )}
              {!readOnly && onDeleteRelationship && (
                <Button
                  size="small"
                  theme="borderless"
                  type="danger"
                  icon={<IconDeleteStroked />}
                  aria-label={`删除达人关联 ${relationship.name}`}
                  onClick={() => void onDeleteRelationship(relationship)}
                />
              )}
            </div>
          ))}
        </div>
      )}
    </>
  );
}
