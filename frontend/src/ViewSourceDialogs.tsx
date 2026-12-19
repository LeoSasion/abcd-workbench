import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';

import { AppDialogFrame } from './AppDialogFrame';
import { formatCompactNumber } from './dashboardModel';
import type { buildSourceDeleteImpact } from './metadataImpact';
import type { AnalysisViewType, NavigationModule, TableViewConfig } from './types';

export type ViewDialogMode = 'create' | 'recover' | 'saveSource' | 'saveDrilldown' | 'rename' | 'duplicate';
export type ViewDialogState = {
  mode: ViewDialogMode;
  name: string;
  tagName: string;
  module?: NavigationModule;
  view?: TableViewConfig;
  config?: Record<string, unknown>;
  summary?: string;
  analysisType?: AnalysisViewType;
};
export type ViewDeleteDialogState = { view: TableViewConfig; dirty?: boolean };
export type SourceRenameDialogState = { module: NavigationModule; name: string };
export type SourceDeleteDialogState = {
  module: NavigationModule;
  confirmName: string;
  impact: ReturnType<typeof buildSourceDeleteImpact>;
};

export function ViewDeleteDialog({ state, busy, onClose, onConfirm }: {
  state: ViewDeleteDialogState | null;
  busy: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  if (!state) return null;
  return (
    <AppDialogFrame ariaLabel="删除分析视图" eyebrow="删除视图" title={state.view.name} busy={busy} compact onClose={onClose} actions={<><Button onClick={onClose} disabled={busy}>取消</Button><Button type="danger" theme="solid" loading={busy} onClick={onConfirm}>删除视图</Button></>}>
      <div className="app-modal-warning">删除后要重新创建视图，源表和业务明细保留。{state.dirty && '当前标签页还有未保存的草稿，删除时会一并丢弃。'}</div>
    </AppDialogFrame>
  );
}

export function SourceRenameDialog({ state, busy, onChange, onClose, onSubmit }: {
  state: SourceRenameDialogState | null;
  busy: boolean;
  onChange: (name: string) => void;
  onClose: () => void;
  onSubmit: () => void;
}) {
  if (!state) return null;
  return (
    <AppDialogFrame ariaLabel="重命名数据源" eyebrow="数据源" title="重命名数据源" busy={busy} onClose={onClose} onSubmit={onSubmit} actions={<><Button onClick={onClose} disabled={busy}>取消</Button><Button htmlType="submit" theme="solid" loading={busy}>保存名称</Button></>}>
          <div className="app-modal-meta"><span>内部数据表标识</span><strong>{state.module.tableKey}</strong><em>这里只修改左侧和页面展示名称，不改变内部数据表标识。</em></div>
          <label className="app-modal-field"><span>数据源名称</span><Input value={state.name} onChange={onChange} placeholder="输入新的数据源名称" autoFocus /></label>
    </AppDialogFrame>
  );
}

export function SourceDeleteDialog({ state, rowCount, columnCount, requireNameConfirmation, busy, onChange, onClose, onConfirm }: {
  state: SourceDeleteDialogState | null;
  rowCount: number;
  columnCount: number;
  requireNameConfirmation: boolean;
  busy: boolean;
  onChange: (confirmName: string) => void;
  onClose: () => void;
  onConfirm: () => void;
}) {
  if (!state) return null;
  const impact = state.impact;
  const downstreamCount = impact.views + impact.relationships + impact.widgets;
  const matched = !requireNameConfirmation || state.confirmName.trim() === state.module.name;
  return (
    <AppDialogFrame ariaLabel="删除数据源" eyebrow="删除数据源" title={state.module.name} busy={busy} onClose={onClose} actions={<><Button onClick={onClose} disabled={busy}>取消</Button><Button type="danger" theme="solid" loading={busy} disabled={!matched} onClick={onConfirm}>删除数据源</Button></>}>
          <div className="app-modal-warning">这会删除对应数据表、表内源数据和下游配置。系统会在删除前创建恢复点；恢复时会新建同级沙盒，不会覆盖当前工作区。</div>
          <div className="app-modal-meta danger"><span>将删除</span><strong>{state.module.tableKey}</strong><em>{formatCompactNumber(rowCount)} 行 · {formatCompactNumber(columnCount)} 字段</em></div>
          <div className="relationship-metrics" aria-label="数据源删除影响范围">
            <article><span>字段默认</span><strong>{impact.fieldConfigs}</strong><span>显示名、显隐、宽度、筛选排序默认值</span></article>
            <article><span>导入规则</span><strong>{impact.importPolicies}</strong><span>唯一键、覆盖合并和重复处理规则</span></article>
            <article><span>保存视图</span><strong>{impact.views}</strong><span>依赖该表的视图会一起删除</span></article>
            <article><span>关联关系</span><strong>{impact.relationships}</strong><span>左右表引用该源的关系会移除</span></article>
            <article><span>看板组件</span><strong>{impact.widgets}</strong><span>直接或跨表引用的组件会受影响</span></article>
          </div>
          <div className="app-modal-note">{downstreamCount ? '这些下游资产会被删除或失效。请确认当前数据源确实不再需要。' : '当前没有发现保存视图、关联关系或看板组件依赖。'}</div>
          {requireNameConfirmation ? (
            <label className="app-modal-field"><span>输入“{state.module.name}”确认删除</span><Input value={state.confirmName} onChange={onChange} placeholder={state.module.name} autoFocus /></label>
          ) : (
            <div className="app-modal-note">已按设置关闭名称输入确认，请确认这是要删除的数据源。</div>
          )}
    </AppDialogFrame>
  );
}
