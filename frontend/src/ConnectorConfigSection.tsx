import { useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconDeleteStroked, IconEdit, IconLink, IconRefresh, IconSaveStroked } from '@douyinfe/semi-icons';
import { CONNECTOR_STATUS_OPTIONS, connectorStatusLabel, connectorTypeLabel } from './connectorModel';
import { IMPORT_CONFLICT_OPTIONS } from './importOptions';
import type { DataConnectorConfig, ImportConflictRule, ImportMode, NavigationModule, WorkspaceMemberRole } from './types';

type ConnectorImportMode = Exclude<ImportMode, 'created'> | 'auto';

export type ConnectorSaveDraft = {
  connectorKey?: string;
  name: string;
  type: string;
  provider: string;
  status: string;
  config: Record<string, unknown>;
  schedule: Record<string, unknown>;
};

export type ConnectorConfigActions = {
  onSave: (connector: ConnectorSaveDraft) => Promise<void>;
  onDelete: (connector: DataConnectorConfig) => void | Promise<void>;
  onSync: (connector: DataConnectorConfig) => void | Promise<void>;
};

export function ConnectorConfigSection({
  visible,
  connectors,
  tableModules,
  memberRole,
  onClose,
  onSave,
  onDelete,
  onSync,
}: ConnectorConfigActions & {
  visible: boolean;
  connectors: DataConnectorConfig[];
  tableModules: NavigationModule[];
  memberRole: WorkspaceMemberRole;
  onClose: () => void;
}) {
  const [editingKey, setEditingKey] = useState('');
  const [name, setName] = useState('本地文件同步');
  const [status, setStatus] = useState('draft');
  const [endpoint, setEndpoint] = useState('');
  const [importMode, setImportMode] = useState<ConnectorImportMode>('auto');
  const [targetTableKey, setTargetTableKey] = useState('');
  const [uniqueFieldsText, setUniqueFieldsText] = useState('');
  const [conflictRule, setConflictRule] = useState<ImportConflictRule>('overwrite');
  const [notes, setNotes] = useState('');
  const [saveBusy, setSaveBusy] = useState(false);
  const canManageConfig = memberRole === 'owner';
  const uniqueFields = uniqueFieldsText.split(',').map((item) => item.trim()).filter(Boolean);
  const targetTableRequired = ['merge', 'append', 'replace'].includes(importMode);
  const draftIssue = !name.trim()
    ? '请填写接入名称'
    : !endpoint.trim()
      ? '请填写 CSV 或 Excel 工作簿路径'
      : targetTableRequired && !targetTableKey
        ? '当前导入方式需要选择目标数据表'
        : importMode === 'merge' && !uniqueFields.length
          ? '覆盖合并需要填写唯一键字段'
          : '';

  function resetDraft() {
    setEditingKey('');
    setName('本地文件同步');
    setStatus('draft');
    setEndpoint('');
    setImportMode('auto');
    setTargetTableKey('');
    setUniqueFieldsText('');
    setConflictRule('overwrite');
    setNotes('');
  }

  function editConnector(connector: DataConnectorConfig) {
    const config = connector.config ?? {};
    setEditingKey(connector.connectorKey);
    setName(connector.name);
    setStatus(connector.status || 'draft');
    setEndpoint(String(config.endpoint ?? ''));
    setImportMode((config.importMode as ConnectorImportMode | undefined) ?? 'auto');
    setTargetTableKey(String(config.targetTableKey ?? ''));
    setUniqueFieldsText(Array.isArray(config.uniqueFields) ? config.uniqueFields.map(String).join(',') : String(config.uniqueFields ?? ''));
    setConflictRule((config.conflictRule as ImportConflictRule | undefined) ?? 'overwrite');
    setNotes(String(config.notes ?? ''));
  }

  async function submitConnector() {
    if (!canManageConfig) return;
    const nameValue = name.trim();
    if (!nameValue) {
      Toast.warning('请输入连接器名称');
      return;
    }
    if (!endpoint.trim()) {
      Toast.warning('本地文件连接器需要填写 CSV / XLSX / XLSM 路径');
      return;
    }
    if (['merge', 'append', 'replace'].includes(importMode) && !targetTableKey) {
      Toast.warning('当前导入方式需要选择目标数据表');
      return;
    }
    if (importMode === 'merge' && !uniqueFields.length) {
      Toast.warning('覆盖合并需要填写唯一键字段');
      return;
    }
    setSaveBusy(true);
    try {
      await onSave({
        connectorKey: editingKey || undefined,
        name: nameValue,
        type: 'file',
        provider: 'local',
        status,
        config: {
          endpoint: endpoint.trim(),
          importMode,
          targetTableKey,
          uniqueFields,
          conflictRule,
          notes: notes.trim(),
        },
        schedule: { mode: 'manual' },
      });
    } finally {
      setSaveBusy(false);
    }
  }

  if (!visible) return null;

  return (
    <div className="connector-config-grid" id="connector-settings-section">
      <div className="connector-config-intro">
        <div>
          <span>连接器导入</span>
          <strong>保存重复取数方式，再从这里手动同步</strong>
          <p>当前仅支持本地 CSV 或 Excel 工作簿的手动同步。ERP、API 和数据库接入暂未开放。</p>
        </div>
        <Button size="small" onClick={onClose}>返回文件上传</Button>
      </div>
      {canManageConfig ? <div className="connector-config-card">
        <div className="relationship-card-head">
          <div>
            <span>{editingKey ? '编辑接入配置' : '新建接入配置'}</span>
            <strong>{editingKey || '未保存'}</strong>
          </div>
          <Button size="small" theme="solid" icon={<IconSaveStroked />} loading={saveBusy} disabled={saveBusy || Boolean(draftIssue)} title={draftIssue || '保存接入配置'} onClick={submitConnector}>保存连接器</Button>
        </div>
        <div className="connector-form-grid">
          <label className="field-block">
            <span>接入名称</span>
            <Input value={name} onChange={setName} placeholder="例如：每日业务文件" />
          </label>
          <label className="field-block">
            <span>状态</span>
            <select value={status} onChange={(event) => setStatus(event.target.value)}>
              {CONNECTOR_STATUS_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </label>
          <label className="field-block">
            <span>文件路径</span>
            <Input value={endpoint} onChange={setEndpoint} placeholder="项目内 CSV / XLSX / XLSM 路径" />
          </label>
          <label className="field-block">
            <span>导入方式</span>
            <select value={importMode} onChange={(event) => setImportMode(event.target.value as ConnectorImportMode)}>
              <option value="auto">自动：不匹配已有表时新建</option>
              <option value="create">总是新建表</option>
              <option value="merge">覆盖合并</option>
              <option value="append">直接追加</option>
              <option value="replace">替换整表</option>
            </select>
          </label>
          <label className="field-block">
            <span>目标数据表</span>
            <select value={targetTableKey} onChange={(event) => setTargetTableKey(event.target.value)}>
              <option value="">自动 / 新建时可留空</option>
              {tableModules.map((module) => <option key={module.tableKey} value={module.tableKey}>{module.name}</option>)}
            </select>
          </label>
          <label className="field-block">
            <span>唯一键字段</span>
            <Input value={uniqueFieldsText} onChange={setUniqueFieldsText} placeholder="多个字段用英文逗号分隔" />
          </label>
          <label className="field-block">
            <span>重复策略</span>
            <select value={conflictRule} onChange={(event) => setConflictRule(event.target.value as ImportConflictRule)}>
              {IMPORT_CONFLICT_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          </label>
        </div>
        <label className="field-block">
          <span>备注</span>
          <Input value={notes} onChange={setNotes} placeholder="记录账号归属、接口范围、同步口径等，不要填写明文密钥" />
        </label>
        <div className="relationship-hint" role="status">
          <IconLink />
          <span>{draftIssue || '保存后由你手动触发同步；每次执行都会记录在“导入任务”。'}</span>
        </div>
      </div> : <div className="sheet-banner">编辑者可同步文件；只有所有者能管理连接器配置。</div>}
      <div className="connector-config-card connector-list-card">
        <div className="relationship-list-head">
          <strong>已保存接入配置</strong>
          <span>{connectors.length ? '文件配置可编辑；暂未开放的历史配置只读' : '暂无接入配置'}</span>
          {canManageConfig && <Button size="small" onClick={resetDraft}>新建接入</Button>}
        </div>
        {connectors.length ? connectors.map((connector) => {
          const configurable = connector.capabilities.configurable;
          const canSync = connector.capabilities.executable && memberRole !== 'viewer';
          return (
            <article key={connector.connectorKey} className="connector-item">
              <div>
                <span>{configurable ? connectorStatusLabel(connector.status) : '暂未开放 · 历史配置'} · {connectorTypeLabel(connector.type)} · {connector.provider || '未填提供方'}</span>
                <strong>{connector.name}</strong>
                <p>{String(connector.config?.endpoint ?? '') || '未填写接口地址 / 文件路径'} · {configurable ? `${String(connector.config?.importMode ?? 'auto')} · 手动同步` : connector.capabilities.reason}</p>
              </div>
              <div className="relationship-actions">
                {configurable ? <>
                  <Button size="small" icon={<IconRefresh />} disabled={!canSync} title={canSync ? '按保存配置同步' : connector.capabilities.reason} onClick={() => onSync(connector)}>同步</Button>
                  {canManageConfig && <Button size="small" icon={<IconEdit />} onClick={() => editConnector(connector)}>编辑</Button>}
                </> : null}
                {canManageConfig && <Button size="small" type="danger" icon={<IconDeleteStroked />} onClick={() => onDelete(connector)}>删除</Button>}
              </div>
            </article>
          );
        }) : (
          <div className="relationship-empty compact">
            <IconLink />
            <strong>还没有连接器</strong>
            <span>可配置一个本地文件连接器并按需手动同步。</span>
          </div>
        )}
      </div>
    </div>
  );
}
