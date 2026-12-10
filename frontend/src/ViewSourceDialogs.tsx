import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import { IconGridView, IconListView } from '@douyinfe/semi-icons';

import { AppDialogFrame } from './AppDialogFrame';
import { formatCompactNumber } from './dashboardModel';
import type { buildSourceDeleteImpact } from './metadataImpact';
import type { AnalysisViewType, NavigationModule, TableViewConfig } from './types';

export type ViewDialogMode = 'create' | 'saveSource' | 'saveDrilldown' | 'rename' | 'duplicate';
export type ViewDialogState = {
  mode: ViewDialogMode;
  name: string;
  tagName: string;
  module?: NavigationModule;
  view?: TableViewConfig;
  config?: Record<string, unknown>;
  analysisType?: AnalysisViewType;
};
export type ViewDeleteDialogState = { view: TableViewConfig };
export type SourceRenameDialogState = { module: NavigationModule; name: string };
export type SourceDeleteDialogState = {
  module: NavigationModule;
  confirmName: string;
  impact: ReturnType<typeof buildSourceDeleteImpact>;
};

export function ViewFormDialog({
  state,
  busy,
  sourceModules,
  onChange,
  onClose,
  onSubmit,
}: {
  state: ViewDialogState | null;
  busy: boolean;
  sourceModules: NavigationModule[];
  onChange: (patch: Partial<Pick<ViewDialogState, 'name' | 'tagName' | 'analysisType' | 'module'>>) => void;
  onClose: () => void;
  onSubmit: () => void;
}) {
  if (!state) return null;
  const sourceName = state.module?.name ?? state.view?.name ?? '当前数据源';
  const actionLabel = state.mode === 'rename' ? '更新视图' : state.mode === 'duplicate' ? '复制视图' : '保存视图';
  const title = state.mode === 'create'
    ? '新建分析视图'
    : state.mode === 'saveSource'
      ? '保存为分析视图'
      : state.mode === 'saveDrilldown'
        ? '保存下钻视图'
        : state.mode === 'duplicate'
          ? '复制分析视图'
          : '重命名分析视图';
  const metaText = state.mode === 'saveSource'
    ? '会保存当前数据源预览的字段、搜索和排序口径'
    : state.mode === 'saveDrilldown'
      ? '会保存当前下钻明细的字段、筛选、搜索和排序口径'
      : state.mode === 'create' && state.analysisType === 'pivot'
        ? '按行、列和值交叉汇总，计算在服务端完成'
        : '保存字段、筛选、排序和搜索口径';
  return (
    <AppDialogFrame
      ariaLabel={title}
      eyebrow="分析视图"
      title={title}
      busy={busy}
      onClose={onClose}
      onSubmit={onSubmit}
      actions={<><Button onClick={onClose} disabled={busy}>取消</Button><Button htmlType="submit" theme="solid" loading={busy}>{actionLabel}</Button></>}
    >
          {state.mode === 'create' ? (
            <div className="app-modal-field">
              <span>主数据源</span>
              <Select
                aria-label="主数据源"
                value={state.module?.moduleKey ?? ''}
                optionList={sourceModules.map((module) => ({ label: module.name, value: module.moduleKey }))}
                placeholder="请选择主数据源"
                disabled={busy}
                zIndex={1301}
                onSelect={(_value, option) => {
                  const module = sourceModules.find((item) => item.moduleKey === String(option.value));
                  if (module) onChange({ module });
                }}
              />
            </div>
          ) : (
            <div className="app-modal-meta"><span>来源</span><strong>{sourceName}</strong><em>{metaText}</em></div>
          )}
          {state.mode === 'create' && (
            <div className="view-type-picker" role="radiogroup" aria-label="分析视图类型">
              <button
                type="button"
                role="radio"
                aria-checked={(state.analysisType ?? 'detail') === 'detail'}
                className={(state.analysisType ?? 'detail') === 'detail' ? 'active' : ''}
                onClick={() => onChange({ analysisType: 'detail' })}
              >
                <IconListView />
                <span><strong>明细视图</strong><em>字段、筛选、排序与逐行查看</em></span>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={state.analysisType === 'pivot'}
                className={state.analysisType === 'pivot' ? 'active' : ''}
                onClick={() => onChange({ analysisType: 'pivot' })}
              >
                <IconGridView />
                <span><strong>透视视图</strong><em>行列交叉、多个值与总计</em></span>
              </button>
            </div>
          )}
          <label className="app-modal-field">
            <span>视图名称</span>
            <Input value={state.name} onChange={(value) => onChange({ name: value })} placeholder="例如：月度业务复盘" autoFocus />
          </label>
          <label className="app-modal-field">
            <span>副标题</span>
            <Input value={state.tagName} onChange={(value) => onChange({ tagName: value })} placeholder="例如：常用筛选口径" />
          </label>
    </AppDialogFrame>
  );
}

export function ViewDeleteDialog({ state, busy, onClose, onConfirm }: {
  state: ViewDeleteDialogState | null;
  busy: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  if (!state) return null;
  return (
    <AppDialogFrame ariaLabel="删除分析视图" eyebrow="删除视图" title={state.view.name} busy={busy} compact onClose={onClose} actions={<><Button onClick={onClose} disabled={busy}>取消</Button><Button type="danger" theme="solid" loading={busy} onClick={onConfirm}>删除视图</Button></>}>
      <div className="app-modal-warning">这只会删除当前视图配置，不会删除源数据表和业务明细。删除后如果要恢复，需要重新创建视图。</div>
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
