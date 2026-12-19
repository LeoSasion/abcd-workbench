import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';

import { AppDialogFrame } from './AppDialogFrame';
import { DependentViews } from './DependentViews';
import { connectorStatusLabel, connectorTypeLabel } from './connectorModel';
import type { confirmedRelationshipWidgets, RelationshipEdgeUsageItem } from './metadataImpact';
import { relationshipJoinTypeLabel } from './relationshipModel';
import type { DataConnectorConfig, DataRelationshipConfig } from './types';

export type ConnectorActionDialogState = {
  action: 'delete' | 'sync';
  connector: DataConnectorConfig;
  confirmName: string;
};
export type RelationshipDeleteDialogState = {
  relationship: DataRelationshipConfig;
  confirmName: string;
  affectedWidgets: RelationshipEdgeUsageItem[];
  confirmedWidgets: ReturnType<typeof confirmedRelationshipWidgets>;
};

export function ConnectorActionDialog({ state, requireNameConfirmation, busy, onChange, onClose, onConfirm }: {
  state: ConnectorActionDialogState | null;
  requireNameConfirmation: boolean;
  busy: boolean;
  onChange: (confirmName: string) => void;
  onClose: () => void;
  onConfirm: () => void;
}) {
  if (!state) return null;
  const isSync = state.action === 'sync';
  const requiresName = isSync || requireNameConfirmation;
  const matched = !requiresName || state.confirmName.trim() === state.connector.name;
  const title = isSync ? '同步连接器' : '删除连接器';
  const endpoint = String(state.connector.config?.endpoint ?? '');
  const importMode = String(state.connector.config?.importMode ?? 'auto');
  return (
    <AppDialogFrame
      ariaLabel={title}
      eyebrow={isSync ? '同步连接器' : '删除连接器'}
      title={state.connector.name}
      busy={busy}
      onClose={onClose}
      actions={(
        <>
          <Button onClick={onClose} disabled={busy}>取消</Button>
          <Button type={isSync ? 'warning' : 'danger'} theme="solid" loading={busy} disabled={!matched} onClick={onConfirm}>{isSync ? '同步连接器' : '删除连接器'}</Button>
        </>
      )}
    >
      <div className={isSync ? 'app-modal-warning' : 'app-modal-meta'}>{isSync ? '同步会按照连接器保存的导入方式执行，可能新建、追加、覆盖合并或替换数据表。执行结果会写入导入任务日志。' : '这只会删除连接器配置，不会删除已经导入的数据源表和业务明细。'}</div>
      <div className={isSync ? 'app-modal-meta danger' : 'app-modal-meta'}><span>{isSync ? '将同步' : '将删除'}</span><strong>{state.connector.connectorKey}</strong><em>{connectorTypeLabel(state.connector.type)} · {connectorStatusLabel(state.connector.status)} · {state.connector.provider || '未填提供方'} · {importMode}</em>{endpoint && <em>{endpoint}</em>}</div>
      {requiresName ? <label className="app-modal-field"><span>输入“{state.connector.name}”确认{isSync ? '同步' : '删除'}</span><Input value={state.confirmName} onChange={onChange} placeholder={state.connector.name} autoFocus /></label> : <div className="app-modal-note">已按设置关闭删除名称输入确认，请确认这是要删除的连接器。</div>}
    </AppDialogFrame>
  );
}

export function RelationshipDeleteDialog({ state, requireNameConfirmation, busy, onChange, onClose, onConfirm }: {
  state: RelationshipDeleteDialogState | null;
  requireNameConfirmation: boolean;
  busy: boolean;
  onChange: (confirmName: string) => void;
  onClose: () => void;
  onConfirm: () => void;
}) {
  if (!state) return null;
  const affectedWidgets = state.affectedWidgets ?? [];
  const hasAffectedWidgets = affectedWidgets.length > 0;
  const requiresExactName = requireNameConfirmation || hasAffectedWidgets || Boolean(state.relationship.dependentViews?.length);
  const matched = !requiresExactName || state.confirmName.trim() === state.relationship.name;
  const mappings = state.relationship.fieldMappings
    .map((mapping) => `${state.relationship.leftTableKey}.${mapping.leftField} = ${state.relationship.rightTableKey}.${mapping.rightField}`)
    .join('；');
  return (
    <AppDialogFrame
      ariaLabel="删除数据源关系"
      eyebrow="删除数据源关系"
      title={state.relationship.name}
      busy={busy}
      onClose={onClose}
      actions={(
        <>
          <Button onClick={onClose} disabled={busy}>取消</Button>
          <Button type="danger" theme="solid" loading={busy} disabled={!matched} onClick={onConfirm}>删除关系</Button>
        </>
      )}
    >
      <div className="app-modal-warning">{hasAffectedWidgets ? `这条关联被 ${affectedWidgets.length} 个组件使用。删除仅移除元数据，组件保留独立配置。` : '这只会删除关联配置，不会删除左右两张源数据表，也不会改写业务明细。'}</div>
      <div className="app-modal-meta danger"><span>将删除</span><strong>{state.relationship.relationKey}</strong><em>{mappings || '未配置字段映射'} · {relationshipJoinTypeLabel(state.relationship.joinType)}</em></div>
      <DependentViews views={state.relationship.dependentViews} />
      {hasAffectedWidgets && <div className="app-modal-note">影响组件：{affectedWidgets.slice(0, 5).map((item) => `${item.dashboardName}.${item.title}`).join('、')}{affectedWidgets.length > 5 ? ' 等' : ''}</div>}
      {requiresExactName ? <label className="app-modal-field"><span>输入“{state.relationship.name}”确认删除</span><Input value={state.confirmName} onChange={onChange} placeholder={state.relationship.name} autoFocus /></label> : <div className="app-modal-note">已按设置关闭名称输入确认，请确认这是要删除的数据源关系。</div>}
    </AppDialogFrame>
  );
}
