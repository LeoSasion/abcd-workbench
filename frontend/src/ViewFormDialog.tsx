import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';
import { IconGridView, IconListView } from '@douyinfe/semi-icons';

import { AppDialogFrame } from './AppDialogFrame';
import type { NavigationModule } from './types';
import type { ViewDialogState } from './ViewSourceDialogs';
import { reviewPresets } from './viewReviewPresets';
import './view-form.css';

export default function ViewFormDialog({
  state,
  busy,
  sourceModules,
  tableColumns,
  onChange,
  onClose,
  onSubmit,
}: {
  state: ViewDialogState | null;
  busy: boolean;
  sourceModules: NavigationModule[];
  tableColumns: Record<string, string[]>;
  onChange: (patch: Partial<Pick<ViewDialogState, 'name' | 'tagName' | 'analysisType' | 'module' | 'config' | 'summary'>>) => void;
  onClose: () => void;
  onSubmit: () => void;
}) {
  if (!state) return null;
  const sourceName = state.module?.name ?? state.view?.name ?? '当前数据源';
  const columns = tableColumns[state.module?.tableKey ?? ''] ?? [];
  const presets = state.mode === 'create' && state.analysisType === 'detail' ? reviewPresets(columns) : [];
  const selected = presets.find(preset => preset.name === state.summary);
  const stale = state.mode === 'create' && state.config && (!selected
    || state.module?.sourceRevision !== sourceModules.find(item => item.moduleKey === state.module?.moduleKey)?.sourceRevision);
  function choose(module: NavigationModule, analysisType: 'detail' | 'pivot', preset?: typeof presets[number]) {
    if (!state) return;
    const defaults = (source: string, pivot: boolean, title?: string) => ({
      name: source + (title ? ' · ' + title : pivot ? '透视表' : '视图'),
      tagName: title || (pivot ? '交叉汇总分析' : '保存的筛选口径'),
    });
    const old = defaults(sourceName, state.analysisType === 'pivot', state.summary);
    const next = defaults(module.name, analysisType === 'pivot', preset?.name);
    onChange({ module, analysisType, summary: preset?.name,
      config: preset ? { columns: preset.columns, filters: [], sort: {}, search: '', rowHeight: 'standard' } : undefined,
      name: state.name === old.name ? next.name : state.name,
      tagName: state.tagName === old.tagName ? next.tagName : state.tagName });
  }
  const recovery = state.mode === 'recover';
  const actionLabel = recovery ? '另存为新视图' : state.mode === 'rename' ? '更新视图' : state.mode === 'duplicate' ? '复制视图' : '保存视图';
  const title = recovery ? '视图已在其他页面更新或删除' : state.mode === 'create'
    ? '新建分析视图'
    : state.mode === 'saveSource'
      ? '保存为分析视图'
      : state.mode === 'saveDrilldown'
        ? '保存下钻视图'
        : state.mode === 'duplicate'
          ? '复制分析视图'
          : '重命名分析视图';
  const metaText = recovery ? '原视图未被覆盖。可将本次提交的字段和分析条件另存为新视图，或返回继续编辑。' : state.mode === 'saveSource'
    ? state.summary ? state.summary + '。保存全部匹配条件，数据随源表更新。' : '使用默认字段，不包含当前搜索、筛选和排序。'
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
      onSubmit={() => { if (!stale) onSubmit(); }}
      actions={<><Button onClick={onClose} disabled={busy}>{recovery ? '继续编辑' : '取消'}</Button><Button htmlType="submit" theme="solid" disabled={Boolean(stale)} loading={busy}>{actionLabel}</Button></>}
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
                  if (module) choose(module, state.analysisType ?? 'detail');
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
                onClick={() => state.module && state.analysisType !== 'detail' && choose(state.module, 'detail')}
              >
                <IconListView aria-hidden="true" />
                <span><strong>明细视图</strong><em>字段、筛选、排序与逐行查看</em></span>
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={state.analysisType === 'pivot'}
                className={state.analysisType === 'pivot' ? 'active' : ''}
                onClick={() => state.module && choose(state.module, 'pivot')}
              >
                <IconGridView aria-hidden="true" />
                <span><strong>透视视图</strong><em>行列交叉、多个值与总计</em></span>
              </button>
            </div>
          )}
          {presets.length > 0 && <div className="view-preset" role="group" aria-label="明细视图显示列">
            <strong>显示哪些字段</strong>
            <div><button type="button" aria-pressed={!selected} disabled={busy}
              onClick={() => state.module && choose(state.module, 'detail')}>全部原始字段</button>
              {presets.map(preset => <button type="button" key={preset.name} aria-pressed={selected === preset} disabled={busy}
                onClick={() => state.module && choose(state.module, 'detail', preset)}>{preset.name}</button>)}</div>
            <p>{selected ? selected.columns.length + ' 列 · ' + selected.columns.join('、') : columns.length + ' 列 · 保留原表顺序'}</p>
          </div>}
          {stale && <p role="alert">来源字段已变化，请重新选择数据源和显示列。</p>}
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
