import { isWorkspaceTableModule } from './workspaceNavigation';
import { useLayoutEffect, useMemo, useReducer, useRef, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Modal from '@douyinfe/semi-ui/lib/es/modal';
import Popconfirm from '@douyinfe/semi-ui/lib/es/popconfirm';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Switch from '@douyinfe/semi-ui/lib/es/switch';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import TextArea from '@douyinfe/semi-ui/lib/es/input/textarea';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconDelete, IconEdit, IconPlus, IconRefresh, IconSearch } from '@douyinfe/semi-icons';

import { fetchBusinessKnowledge, writeBusinessKnowledge } from './businessKnowledgeApi';
import type { BusinessKnowledgeEntry, DashboardDataPayload, WorkspaceMemberRole } from './types';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope } from './workspaceClient';

type KnowledgeKind = BusinessKnowledgeEntry['kind'];

type KnowledgeDraft = {
  knowledgeKey?: string;
  version?: number;
  name: string;
  body: string;
  tableKeys: string[];
  fieldIds: string[];
  metricKeys: string;
  relationshipKeys: string;
  dashboardKeys: string;
  aliases: string;
  exceptions: string;
  unit: string;
  status: BusinessKnowledgeEntry['status'];
  enabled: boolean;
  priority: string;
};

const splitList = (value: string) => Array.from(new Set(
  value.split(/[,，;；\n]/).map((item) => item.trim()).filter(Boolean),
));
const ADVANCED_DRAFT_FIELDS = [
  ['aliases', '同义词', '用逗号分隔'],
  ['unit', '单位', '例如：比例内部值 0-1'],
  ['metricKeys', '指标键', '用逗号分隔'],
  ['relationshipKeys', '关系键', '用逗号分隔'],
  ['dashboardKeys', '看板键', '用逗号分隔'],
  ['exceptions', '例外说明', '用逗号或换行分隔'],
] as const;

function toDraft(entry?: BusinessKnowledgeEntry, tableKey = ''): KnowledgeDraft {
  const bindings = entry?.bindings;
  const structure = entry?.structure;
  return {
    knowledgeKey: entry?.knowledgeKey,
    version: entry?.version,
    name: entry?.name ?? '',
    body: entry?.body ?? '',
    tableKeys: bindings?.tables ?? (tableKey ? [tableKey] : []),
    fieldIds: bindings?.fields.map((item) => `${item.tableKey}:${item.field}`) ?? [],
    metricKeys: bindings?.metrics.join(', ') ?? '',
    relationshipKeys: bindings?.relationships.join(', ') ?? '',
    dashboardKeys: bindings?.dashboards.join(', ') ?? '',
    aliases: Array.isArray(structure?.aliases) ? structure.aliases.join(', ') : '',
    exceptions: Array.isArray(structure?.exceptions) ? structure.exceptions.join('\n') : '',
    unit: String(structure?.unit ?? ''),
    status: entry?.status ?? 'active',
    enabled: entry?.enabled ?? true,
    priority: String(entry?.priority ?? 50),
  };
}

export default function BusinessKnowledgePanel({
  payload,
  kind,
  memberRole,
  defaultTableKey,
}: {
  payload: DashboardDataPayload;
  kind: KnowledgeKind;
  memberRole: WorkspaceMemberRole;
  defaultTableKey?: string;
}) {
  const [entries, setEntries] = useState<BusinessKnowledgeEntry[]>([]);
  const [search, setSearch] = useState('');
  const [includeArchived, setIncludeArchived] = useState(false);
  const [refreshVersion, refresh] = useReducer((version: number) => version + 1, 0);
  const [reading, setReading] = useState(false);
  const [deleting, setDeleting] = useState(0);
  const [draft, setDraft] = useState<KnowledgeDraft | null>(null);
  const { run, cancel } = useMetadataActionChannel(setReading);
  const requestScope = getPayloadRequestScope(payload);
  const panel = useRef<HTMLElement>(null);
  const busy = reading || deleting > 0;
  const visibleEntries = entries.filter((entry) => entry.kind === kind);
  const canEdit = memberRole !== 'viewer';
  const canDelete = memberRole === 'owner';

  const tableOptions = useMemo(() => payload.config.navigation
    .filter(isWorkspaceTableModule)
    .map((module) => ({ label: module.name, value: String(module.tableKey) })), [payload.config.navigation]);
  const tableNameByKey = useMemo(() => new Map(tableOptions.map((item) => [item.value, item.label])), [tableOptions]);
  const fieldOptions = useMemo(() => {
    const selected = new Set(draft?.tableKeys ?? []);
    return Array.from(selected).flatMap((tableKey) => (payload.tableColumns[tableKey] ?? []).map((field) => ({
      label: `${tableNameByKey.get(tableKey) ?? tableKey} · ${field}`,
      value: `${tableKey}:${field}`,
    })));
  }, [draft?.tableKeys, payload.tableColumns, tableNameByKey]);

  // Typing only updates the input. A search uses the current text when a list refresh is requested.
  useLayoutEffect(() => {
    void run(requestScope, (options) => fetchBusinessKnowledge({
      kind, search: search.trim(), includeArchived,
    }, options), setEntries, '读取业务知识失败', setReading);
    return cancel;
  }, [kind, includeArchived, refreshVersion, run, cancel]);

  async function runMutation(
    knowledgeKey: string | undefined,
    mutation: Parameters<typeof writeBusinessKnowledge>[1],
  ) {
    if (!requestScope) return;
    const canPublish = () => panel.current && isCurrentWorkspaceRequestScope(requestScope);
    if (!canPublish()) return;
    const isDelete = mutation.action === 'delete';
    if (isDelete) setDeleting((count) => count + 1);
    try {
      await writeBusinessKnowledge(knowledgeKey, mutation, { requestScope });
      if (!canPublish()) return;
      if (!isDelete) setDraft(null);
      refresh();
      Toast.success(isDelete ? '知识已删除，不影响指标、字段或业务数据' : knowledgeKey ? '知识已更新' : '知识已创建');
    } catch (error) {
      if (canPublish()) Toast.error(error instanceof Error ? error.message : isDelete ? '删除业务知识失败' : '保存业务知识失败');
    } finally {
      if (isDelete) setDeleting((count) => count - 1);
    }
  }

  function submit() {
    if (!draft?.name.trim()) {
      Toast.warning('请输入名称');
      return;
    }
    if (!draft.body.trim()) {
      Toast.warning(kind === 'business-rule' ? '请输入业务规则正文' : '请输入分析备注正文');
      return;
    }
    const priority = Number(draft.priority);
    if (!draft.priority || !Number.isInteger(priority) || priority < 0 || priority > 100) {
      Toast.warning('优先级请输入 0 至 100 的整数');
      return;
    }
    const fields = draft.fieldIds.map((fieldId) => {
      const separator = fieldId.indexOf(':');
      return { tableKey: fieldId.slice(0, separator), field: fieldId.slice(separator + 1) };
    }).filter((item) => item.tableKey && item.field);
    return runMutation(draft.knowledgeKey, {
      kind,
      name: draft.name.trim(),
      body: draft.body.trim(),
      structure: {
        aliases: splitList(draft.aliases),
        exceptions: splitList(draft.exceptions),
        unit: draft.unit.trim(),
      },
      bindings: {
        tables: draft.tableKeys,
        fields,
        metrics: splitList(draft.metricKeys),
        relationships: splitList(draft.relationshipKeys),
        dashboards: splitList(draft.dashboardKeys),
      },
      source: 'manual' as const,
      status: draft.status,
      enabled: draft.enabled,
      priority,
      expectedVersion: draft.version,
    });
  }

  const kindLabel = kind === 'business-rule' ? '业务规则' : '分析备注';
  return (
    <section ref={panel} className="business-knowledge-panel" aria-label={kindLabel}>
      <div className="sheet-banner">
        {kind === 'business-rule'
          ? '业务规则会约束 AI 的公式、单位、过滤和判断；规则只引用现有数据资产，不复制指标或字段定义。'
          : '分析备注用于记录业务背景、异常解释和临时说明；它可以帮助 AI 理解上下文，但不会直接改变公式或过滤。'}
      </div>
      {!canEdit && <div className="sheet-banner">当前为查看者权限，可读取业务知识和 AI 命中结果，但不能新增或修改。</div>}
      <div className="business-knowledge-toolbar">
        <Input
          value={search}
          prefix={<IconSearch />}
          showClear
          placeholder={`搜索${kindLabel}`}
          onChange={setSearch}
          onEnterPress={refresh}
        />
        <label className="business-knowledge-archive-toggle">
          <Switch size="small" checked={includeArchived} onChange={setIncludeArchived} />
          <span>含已归档</span>
        </label>
        <Button icon={<IconRefresh />} loading={busy} aria-label="刷新" onClick={refresh} />
        <Button theme="solid" icon={<IconPlus />} disabled={!canEdit} onClick={() => setDraft(toDraft(undefined, defaultTableKey))}>新增{kindLabel}</Button>
      </div>
      <div className="business-knowledge-list" aria-busy={busy}>
        {visibleEntries.length ? visibleEntries.map((entry) => {
          const active = entry.enabled && entry.status === 'active';
          return <article key={entry.knowledgeKey} className={active ? '' : 'muted'}>
            <div className="business-knowledge-main">
              <div className="business-knowledge-title">
                <strong>{entry.name}</strong>
                <Tag color={active ? 'green' : 'grey'}>
                  {entry.status === 'archived' ? '已归档' : entry.status === 'draft' ? '草稿' : entry.enabled ? '生效中' : '已停用'}
                </Tag>
                <Tag>优先级 {entry.priority}</Tag>
              </div>
              <p>{entry.body}</p>
              <div className="business-knowledge-bindings">
                {entry.bindings.tables.map((tableKey) => <span key={tableKey}>数据源：{tableNameByKey.get(tableKey) ?? tableKey}</span>)}
                {entry.bindings.fields.map((field) => <span key={`${field.tableKey}:${field.field}`}>字段：{field.field}</span>)}
                {!entry.bindings.tables.length && !entry.bindings.fields.length && <span>当前沙盒全局</span>}
              </div>
            </div>
            <div className="business-knowledge-actions">
              <Button icon={<IconEdit />} aria-label="编辑" disabled={!canEdit} onClick={() => setDraft(toDraft(entry))} />
              {canDelete && (
                <Popconfirm title="确认删除这条知识？" content="只删除规则或备注，不会删除指标、字段和业务数据。" onConfirm={() => void runMutation(entry.knowledgeKey, { action: 'delete', expectedVersion: entry.version })}>
                  <Button type="danger" icon={<IconDelete />} aria-label="删除" />
                </Popconfirm>
              )}
            </div>
          </article>;
        }) : (
          <div className={`business-knowledge-empty${busy ? ' loading-feedback' : ''}`}>{busy ? '正在读取...' : `暂无${kindLabel}`}</div>
        )}
      </div>
      <Modal
        title={`${draft?.knowledgeKey ? '编辑' : '新增'}${kindLabel}`}
        visible={Boolean(draft)}
        width={680}
        okText="保存"
        cancelText="取消"
        onOk={submit}
        onCancel={() => setDraft(null)}
      >
        {draft && (
          <div className="business-knowledge-form">
            <label><span>名称</span><Input value={draft.name} onChange={(name) => setDraft({ ...draft, name })} maxLength={120} /></label>
            <label><span>正文</span><TextArea value={draft.body} onChange={(body) => setDraft({ ...draft, body })} autosize={{ minRows: 4, maxRows: 9 }} maxCount={8000} /></label>
            <div className="business-knowledge-form-grid">
              <label><span>绑定数据源</span><Select multiple value={draft.tableKeys} optionList={tableOptions} onChange={(value) => setDraft({ ...draft, tableKeys: value as string[], fieldIds: [] })} /></label>
              <label><span>绑定字段</span><Select multiple filter value={draft.fieldIds} optionList={fieldOptions} onChange={(value) => setDraft({ ...draft, fieldIds: value as string[] })} /></label>
              <label><span>状态</span><Select value={draft.status} optionList={[{ label: '生效', value: 'active' }, { label: '草稿', value: 'draft' }, { label: '归档', value: 'archived' }]} onChange={(value) => setDraft({ ...draft, status: value as KnowledgeDraft['status'] })} /></label>
              <label><span>优先级</span><Input type="number" min={0} max={100} step={1} value={draft.priority} onChange={(priority) => setDraft({ ...draft, priority })} /></label>
            </div>
            <label className="business-knowledge-enabled"><Switch checked={draft.enabled} onChange={(enabled) => setDraft({ ...draft, enabled })} /><span>启用并允许 AI 检索</span></label>
            <details>
              <summary>高级结构与绑定</summary>
              <div className="business-knowledge-form-grid">
                {ADVANCED_DRAFT_FIELDS.map(([key, label, placeholder]) => (
                  <label key={key}><span>{label}</span><Input value={draft[key]} onChange={(value) => setDraft({ ...draft, [key]: value })} placeholder={placeholder} /></label>
                ))}
              </div>
            </details>
          </div>
        )}
      </Modal>
    </section>
  );
}
