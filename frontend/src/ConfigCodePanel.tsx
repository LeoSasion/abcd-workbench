import { useCallback, useEffect, useRef, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import {
  IconCodeStroked,
  IconDownload,
  IconRefresh,
} from '@douyinfe/semi-icons';
import { AppDialogFrame } from './AppDialogFrame';
import { applyConfig, exportConfig, type MetadataConfigExport } from './api';
import { formatCompactNumber } from './dashboardModel';
import { downloadJson } from './fileDownload';
import type { DashboardDataPayload } from './types';
import { useLatestRequest } from './useLatestRequest';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { getPayloadRequestScope, isCurrentWorkspaceRequestScope } from './workspaceClient';

type ConfigCodePanelProps = {
  payload: DashboardDataPayload;
  onApplied: (data: DashboardDataPayload) => void;
  onClose: () => void;
};

export function ConfigCodePanel({ payload, onApplied, onClose }: ConfigCodePanelProps) {
  const [requestScope] = useState(() => getPayloadRequestScope(payload));
  const [configText, setConfigText] = useState('');
  const editRevision = useRef(0);
  const [busy, setBusy] = useState(false);
  const [loadedAt, setLoadedAt] = useState('');
  const [pendingApply, setPendingApply] = useState<MetadataConfigExport | null>(null);
  const [applyConfirm, setApplyConfirm] = useState('');
  const exportRequest = useLatestRequest();
  const applyRequest = useMetadataActionChannel(setBusy);

  const loadConfig = useCallback(async (showSuccess = false) => {
    if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
    const lease = exportRequest.begin();
    const revisionAtStart = editRevision.current;
    const canPublish = () => exportRequest.isCurrent(lease) && isCurrentWorkspaceRequestScope(requestScope);
    setBusy(true);
    try {
      const config = await exportConfig({ signal: lease.controller.signal, requestScope });
      if (!canPublish()) return;
      if (editRevision.current !== revisionAtStart) return;
      setConfigText(JSON.stringify(config, null, 2));
      setLoadedAt(config.exportedAt ? String(config.exportedAt) : new Date().toISOString());
      if (showSuccess) Toast.success('已重新读取当前配置');
    } catch (error) {
      if (!canPublish()) return;
      Toast.error(error instanceof Error ? error.message : '配置导出失败');
    } finally {
      if (exportRequest.isCurrent(lease)) setBusy(false);
      exportRequest.finish(lease);
    }
  }, [exportRequest.begin, exportRequest.finish, exportRequest.isCurrent, requestScope]);

  useEffect(() => {
    void loadConfig();
    return exportRequest.cancel;
  }, [exportRequest.cancel, loadConfig]);

  async function copyConfigText() {
    if (!configText.trim()) {
      Toast.warning('暂无配置内容');
      return;
    }
    try {
      await navigator.clipboard.writeText(configText);
      Toast.success('配置 JSON 已复制');
    } catch {
      Toast.warning('浏览器不允许直接复制，可以手动全选文本复制');
    }
  }

  function downloadConfigText() {
    if (!configText.trim()) {
      Toast.warning('暂无配置内容');
      return;
    }
    downloadJson(`bi_config_${new Date().toISOString().slice(0, 10)}`, configText);
  }

  function prepareConfigApply() {
    let parsed: MetadataConfigExport;
    try {
      parsed = JSON.parse(configText) as MetadataConfigExport;
    } catch {
      Toast.error('JSON 格式不正确');
      return;
    }
    if (!parsed || typeof parsed !== 'object' || !parsed.tables || typeof parsed.tables !== 'object') {
      Toast.error('配置缺少 tables，无法应用');
      return;
    }
    setPendingApply(parsed);
    setApplyConfirm('');
    applyRequest.resetMutation();
  }

  function confirmConfigApply() {
    if (!pendingApply) return;
    if (applyConfirm.trim() !== 'APPLY') {
      Toast.warning('请输入 APPLY 后再应用配置');
      return;
    }
    return applyRequest.run(
      requestScope,
      (options) => applyConfig(pendingApply, options),
      (nextPayload) => {
        onApplied(nextPayload);
        const recoveryReceipt = nextPayload.appliedConfig?.recoverySnapshot;
        Toast.success(recoveryReceipt?.status === 'ready' ? `已应用配置；已创建恢复点“${recoveryReceipt.label}”` : '已应用配置');
        setPendingApply(null);
        setApplyConfirm('');
        onClose();
      },
      '应用配置失败',
      setBusy,
      false,
      'config-apply',
      'current-workspace-config',
    );
  }

  function closeApplyDialog() {
    if (busy) return;
    setPendingApply(null);
    setApplyConfirm('');
    applyRequest.resetMutation();
  }

  const tableCount = configText
    ? (() => {
        try {
          const parsed = JSON.parse(configText) as MetadataConfigExport;
          return parsed.tables ? Object.keys(parsed.tables).length : 0;
        } catch {
          return 0;
        }
      })()
    : 0;
  const pendingTables = pendingApply?.tables ?? {};
  const countRows = (name: string) => Array.isArray(pendingTables[name]) ? pendingTables[name].length : 0;

  return (
    <>
      <div className="sheet-stack config-code-panel">
        <div className="sheet-banner">配置代码只包含导航、表格视图、仪表盘、关系和导入策略等元数据，不导出业务明细数据；连接器密钥会被脱敏，迁移后需在目标机器重新配置。</div>
        <div className="config-code-summary summary-stat-grid">
          <article>
            <span>配置表</span>
            <strong>{tableCount || '-'}</strong>
          </article>
          <article>
            <span>加载时间</span>
            <strong>{loadedAt || '-'}</strong>
          </article>
          <article>
            <span>字符数</span>
            <strong>{formatCompactNumber(configText.length)}</strong>
          </article>
        </div>
        <div className="config-code-actions">
          <Button icon={<IconRefresh />} loading={busy} onClick={() => void loadConfig(true)}>重新读取</Button>
          <Button icon={<IconCodeStroked />} onClick={() => void copyConfigText()}>复制 JSON</Button>
          <Button icon={<IconDownload />} onClick={downloadConfigText}>下载 JSON</Button>
          <Button theme="solid" type="warning" loading={busy} onClick={prepareConfigApply}>应用配置</Button>
        </div>
        <textarea
          className="config-code-textarea"
          value={configText}
          spellCheck={false}
          placeholder="配置 JSON"
          onChange={(event) => {
            editRevision.current += 1;
            setConfigText(event.currentTarget.value);
          }}
        />
      </div>
      {pendingApply && (
        <AppDialogFrame
          ariaLabel="应用配置"
          eyebrow="高影响操作"
          title="应用配置代码"
          busy={busy}
          onClose={closeApplyDialog}
          actions={(
            <>
              <Button onClick={closeApplyDialog} disabled={busy}>取消</Button>
              <Button theme="solid" type="warning" loading={busy} disabled={applyConfirm.trim() !== 'APPLY'} onClick={() => void confirmConfigApply()}>应用配置</Button>
            </>
          )}
        >
          <div className="app-modal-warning">
            应用后会覆盖导航、表格视图、仪表盘、组件、关联、连接器和导入策略等元数据配置；不会覆盖业务明细数据表。系统会在写入前创建恢复点；恢复时会新建同级沙盒，不会覆盖当前工作区。
          </div>
          <div className="app-modal-meta danger">
            <span>待应用配置</span>
            <strong>{Object.keys(pendingTables).length} 个配置表</strong>
            <em>
              导航 {countRows('应用导航')} 条 · 视图 {countRows('表格视图')} 条 · 仪表盘 {countRows('仪表盘配置')} 个 · 组件 {countRows('仪表盘模块')} 个 · 关系 {countRows('数据源关系')} 条 · 连接器 {countRows('数据连接器')} 个
            </em>
          </div>
          <label className="app-modal-field">
            <span>输入 APPLY 确认应用配置</span>
            <Input value={applyConfirm} onChange={setApplyConfirm} placeholder="APPLY" autoFocus />
          </label>
        </AppDialogFrame>
      )}
    </>
  );
}
