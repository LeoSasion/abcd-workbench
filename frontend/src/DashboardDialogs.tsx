import { useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';

import { AppDialogFrame } from './AppDialogFrame';
import { formatCompactNumber } from './dashboardModel';
import { WIDGET_NAME } from './chartCapabilities';
import { formatJobTime, jobActionLabel, jobStatusMeta } from './importJobModel';
import type { DashboardDataPayload, DashboardPageConfig, DashboardWidget, ImportJobLog } from './types';
import type { WorkspaceRequestScope } from './workspaceClient';

export type DashboardDialogState = {
  mode: 'create' | 'rename' | 'duplicate' | 'recover';
  copyKey?: string;
  draft?: { key: string; title: string; reason: string; widgets?: number; filters?: number };
  name: string;
  dashboard?: DashboardPageConfig;
  createdBy?: 'manual' | 'agent';
  agentManaged?: boolean;
  onCreated?: (dashboardKey: string) => void;
  scope: WorkspaceRequestScope | undefined;
};
export type DashboardDeleteDialogState = {
  dashboard: DashboardPageConfig;
  confirmName: string;
  scope: WorkspaceRequestScope | undefined;
};
export type DashboardDiscardDialogState = { actionLabel: string; onDiscard: (nextPayload?: DashboardDataPayload) => void; scope: WorkspaceRequestScope | undefined; replacingWorkspace?: boolean; canDiscard?: () => boolean };
export type WidgetDeleteDialogState = { widget: DashboardWidget };
export type WidgetDuplicateDialogState = { widget: DashboardWidget; filterCount: number };
export type ImportJobDeleteDialogState = { job: ImportJobLog };

type DashboardFormProps = {
  state: DashboardDialogState | null;
  busy: boolean;
  onChange: (patch: Partial<Pick<DashboardDialogState, 'name'>>) => void;
  onClose: () => void;
  onSubmit: () => void;
  onReload: () => void;
};

function DashboardConflictDialog({ state, busy, onChange, onClose, onSubmit, onReload }: DashboardFormProps) {
  const [discard, setDiscard] = useState(false);
  if (!state?.draft) return null;
  const { draft } = state;
  const title = discard ? '确认放弃本页草稿' : '看板未保存';
  return <AppDialogFrame ariaLabel={title} eyebrow="保存冲突" title={title} busy={busy} onClose={onClose}
    onSubmit={discard ? undefined : onSubmit}
    actions={discard ? <>
      <Button disabled={busy} onClick={() => setDiscard(false)}>返回</Button>
      <Button theme="solid" type="danger" loading={busy} onClick={onReload}>放弃草稿并加载最新版本</Button>
    </> : <>
      <Button disabled={busy} type="tertiary" onClick={() => setDiscard(true)}>放弃草稿…</Button>
      <Button disabled={busy} onClick={onClose}>继续编辑</Button>
      <Button htmlType="submit" theme="solid" loading={busy} disabled={!state.name.trim()}>另存为新看板</Button>
    </>}>
    <div className="app-modal-meta">
      <span>本页草稿 · {draft.widgets} 个组件 · {draft.filters} 条看板筛选</span>
      <strong>{draft.title}</strong>
      <em>{discard ? '加载成功后，本页未保存的修改将丢失。原看板已删除时会打开其余可用看板。'
        : draft.reason + ' 另存会保留本页组件、布局和筛选。'}</em>
    </div>
    {!discard && <label className="app-modal-field"><span>新看板名称</span>
      <Input value={state.name} onChange={name => onChange({ name })} autoFocus /></label>}
  </AppDialogFrame>;
}

export function DashboardFormDialog(props: DashboardFormProps) {
  const { state, busy, onChange, onClose, onSubmit } = props;
  if (!state) return null;
  if (state.mode === 'recover') return <DashboardConflictDialog {...props} />;
  const isCreate = state.mode === 'create';
  const isDuplicate = state.mode === 'duplicate';
  const title = isCreate ? '新建仪表盘' : isDuplicate ? '复制仪表盘' : '重命名仪表盘';
  return (
    <AppDialogFrame ariaLabel={title} eyebrow="仪表盘" title={title} busy={busy} onClose={onClose} onSubmit={onSubmit} actions={<><Button onClick={onClose} disabled={busy}>取消</Button><Button htmlType="submit" theme="solid" loading={busy}>{isCreate ? '创建仪表盘' : isDuplicate ? '复制仪表盘' : '保存名称'}</Button></>}>
          <div className="app-modal-meta">
            <span>{isCreate ? '数据源策略' : isDuplicate ? '复制来源' : '当前仪表盘'}</span>
            <strong>{isCreate ? '组件独立选择' : isDuplicate ? state.dashboard?.name : state.dashboard?.key}</strong>
            <em>{isCreate ? '所有数据源平等；新增组件时单独选择分析表。' : isDuplicate ? '只复制当前可见组件、布局和筛选。副本共用原数据源，不含停用组件。' : '这里只修改仪表盘名称，不影响任何数据源表。'}</em>
          </div>
          <label className="app-modal-field"><span>仪表盘名称</span><Input value={state.name} onChange={(value) => onChange({ name: value })} placeholder="例如：月度经营看板" autoFocus /></label>
          {isCreate && state.createdBy === 'agent' && <div className="app-modal-note">AI 已预填推荐名称，可以直接修改后创建。</div>}
    </AppDialogFrame>
  );
}

export function DashboardDeleteDialog({ state, widgetCount, filterCount, requireNameConfirmation, busy, onChange, onClose, onConfirm }: {
  state: DashboardDeleteDialogState | null;
  widgetCount: number;
  filterCount: number;
  requireNameConfirmation: boolean;
  busy: boolean;
  onChange: (confirmName: string) => void;
  onClose: () => void;
  onConfirm: () => void;
}) {
  if (!state) return null;
  const matched = !requireNameConfirmation || state.confirmName.trim() === state.dashboard.name;
  return (
    <AppDialogFrame ariaLabel="删除仪表盘" eyebrow="删除仪表盘" title={state.dashboard.name} busy={busy} onClose={onClose} actions={<><Button onClick={onClose} disabled={busy}>取消</Button><Button type="danger" theme="solid" loading={busy} disabled={!matched} onClick={onConfirm}>删除仪表盘</Button></>}>
        <div className="app-modal-warning">这会删除该仪表盘里的组件布局和筛选配置，不会删除任何数据源表或业务明细。</div>
        <div className="app-modal-meta danger"><span>将删除</span><strong>{state.dashboard.key}</strong><em>{formatCompactNumber(widgetCount)} 个组件（含停用） · {formatCompactNumber(filterCount)} 条筛选</em></div>
        {requireNameConfirmation ? <label className="app-modal-field"><span>输入“{state.dashboard.name}”确认删除</span><Input value={state.confirmName} onChange={onChange} placeholder={state.dashboard.name} autoFocus /></label> : <div className="app-modal-note">已按设置关闭名称输入确认，请确认这是要删除的仪表盘。</div>}
    </AppDialogFrame>
  );
}

export function DashboardDiscardDialog({ state, onClose, onConfirm }: { state: DashboardDiscardDialogState | null; onClose: () => void; onConfirm: () => void }) {
  if (!state) return null;
  return <AppDialogFrame ariaLabel="丢弃仪表盘草稿" eyebrow="未保存改动" title="丢弃当前仪表盘草稿？" compact onClose={onClose} actions={<><Button onClick={onClose}>{state.replacingWorkspace ? '保留草稿' : '继续编辑'}</Button><Button type="warning" theme="solid" onClick={onConfirm}>丢弃草稿并继续</Button></>}><div className="app-modal-warning">当前仪表盘有未保存改动，继续“{state.actionLabel}”会先恢复到上一次保存的状态。这不会删除数据源表，也不会影响已保存的其他仪表盘。</div></AppDialogFrame>;
}

export { BusinessDashboardChoiceDialog, type BusinessDashboardAction } from './BusinessDashboardTemplateDialog';

export function WidgetDeleteDialog({ state, sourceName, onClose, onConfirm }: { state: WidgetDeleteDialogState | null; sourceName: string; onClose: () => void; onConfirm: () => void }) {
  if (!state) return null;
  const widget = state.widget;
  const dataModeLabel = widget.dataMode === 'relationship' ? '跨表关系' : widget.dataMode === 'view' ? '保存视图' : '数据表';
  return <AppDialogFrame ariaLabel="删除仪表盘组件" eyebrow="删除组件" title={widget.title} compact onClose={onClose} actions={<><Button onClick={onClose}>取消</Button><Button type="danger" theme="solid" onClick={onConfirm}>删除组件</Button></>}><div className="app-modal-warning">从当前草稿移除该组件，点击“保存改动”后生效。数据源表和明细会保留。</div><div className="app-modal-meta danger"><span>将移除</span><strong>{WIDGET_NAME[widget.type]} · {widget.title}</strong><em>{dataModeLabel}：{sourceName || widget.subtitle || widget.tableKey || '未选择数据源'}</em></div></AppDialogFrame>;
}

export function ImportJobDeleteDialog({ state, busy, onClose, onConfirm }: { state: ImportJobDeleteDialogState | null; busy: boolean; onClose: () => void; onConfirm: () => void }) {
  if (!state) return null;
  const job = state.job;
  return <AppDialogFrame ariaLabel="删除导入任务日志" eyebrow="删除导入记录" title={job.filename || job.jobKey} busy={busy} compact onClose={onClose} actions={<><Button disabled={busy} onClick={onClose}>取消</Button><Button type="danger" theme="solid" loading={busy} onClick={onConfirm}>删除记录</Button></>}><div className="app-modal-warning">仅删除任务日志，保留数据源表，不会撤销已导入、覆盖或更新的业务数据。</div><div className="app-modal-meta danger"><span>将移除日志</span><strong>{jobActionLabel(job.action)} · {jobStatusMeta(job.status).label}</strong><em>{job.tableName || job.tableKey || '未绑定数据表'} · {formatJobTime(job.createdAt)}</em></div></AppDialogFrame>;
}

export function WidgetDuplicateDialog({ state, onClose, onDuplicate }: { state: WidgetDuplicateDialogState | null; onClose: () => void; onDuplicate: (options: { keepFilters: boolean }) => void }) {
  if (!state) return null;
  const widget = state.widget;
  return <AppDialogFrame ariaLabel="复制仪表盘组件" eyebrow="复制组件" title={widget.title} compact actionsClassName="wrap" onClose={onClose} actions={<><Button onClick={onClose}>取消</Button><Button onClick={() => onDuplicate({ keepFilters: false })}>清空筛选复制</Button><Button theme="solid" type="primary" onClick={() => onDuplicate({ keepFilters: true })}>保留筛选复制</Button></>}><div className="app-modal-warning">这个组件有 {state.filterCount} 条局部筛选。复制时可以保留同样口径，也可以清空筛选后作为普通组件继续编辑。</div><div className="app-modal-meta"><span>将复制</span><strong>{WIDGET_NAME[widget.type]} · {widget.title}</strong><em>复制后会进入当前仪表盘草稿，点击“保存改动”后才会生效。</em></div></AppDialogFrame>;
}
