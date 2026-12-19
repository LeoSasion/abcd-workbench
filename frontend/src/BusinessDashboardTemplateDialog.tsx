import { useMemo, useState } from 'react';
import Button from './Button';
import { AppDialogFrame } from './AppDialogFrame';
import { getAggregationLabel, parseRangeValues } from './dashboardModel';
import { WIDGET_NAME } from './chartCapabilities';
import {
  BUSINESS_TEMPLATES, buildTemplatePreview, resolveTemplate, templateFields,
  type BusinessDashboardContext, type BusinessDashboardPreview, type BusinessTemplate, type TemplateSelection,
} from './businessDashboardTemplates';
import './styles-business-dashboard.css';

export type BusinessDashboardAction = 'create' | 'overwrite';

type DialogProps = {
  open: boolean;
  context: BusinessDashboardContext | null;
  stale: boolean;
  busy: boolean;
  onClose: () => void;
  onChoose: (mode: BusinessDashboardAction, preview: BusinessDashboardPreview) => void;
};

export function BusinessDashboardChoiceDialog({ context, ...props }: DialogProps) {
  return context ? <TemplateDialog {...props} context={context} /> : null;
}

function TemplateDialog({ open, context, stale, busy, onClose, onChoose }: DialogProps & { context: BusinessDashboardContext }) {
  const { payload, dashboardKey } = context;
  const dashboard = payload.config.dashboards.find((item) => item.key === dashboardKey);
  const canOverwrite = !!dashboard?.templateRevision?.trim();
  const [selection, setSelection] = useState<TemplateSelection>({ template: 'overview', tableKey: context.tableKey });
  const [confirmOverwrite, setConfirmOverwrite] = useState(false);
  const { tableKey, template } = selection;
  const fields = useMemo(() => templateFields(payload, tableKey), [payload, tableKey]);
  const preview = useMemo(() => buildTemplatePreview(payload, fields, selection), [payload, fields, selection]);
  if (!open) return null;

  const current = BUSINESS_TEMPLATES[template];
  const { missing, recommendations, choices, dimension, measure } = preview;
  const locked = busy || stale || confirmOverwrite;
  const blocked = busy || stale || !preview.widgets.length || missing.length > 0;
  const singleTable = template !== 'overview';
  const visibleCount = payload.config.dashboardModules.filter((item) => (item.dashboardKey ?? 'default') === dashboardKey).length;
  const replaced = dashboard?.templateWidgetCount == null
    ? `全部组件（含停用，当前显示 ${visibleCount} 个）`
    : `全部 ${dashboard.templateWidgetCount} 个组件（含停用）`;
  return (
    <AppDialogFrame
      ariaLabel="预览并生成经营分析看板"
      eyebrow="经营分析模板"
      title={confirmOverwrite ? '确认覆盖当前看板' : '选择模板并核对字段'}
      busy={busy}
      modalClassName="business-dashboard-preview-dialog"
      onClose={onClose}
      actions={confirmOverwrite ? <>
        <Button disabled={busy} onClick={() => setConfirmOverwrite(false)}>返回调整</Button>
        <Button type="warning" theme="solid" loading={busy} disabled={blocked || !canOverwrite} onClick={() => onChoose('overwrite', preview)}>确认覆盖</Button>
      </> : <>
        <Button onClick={onClose} disabled={busy}>取消</Button>
        <Button type="warning" disabled={blocked || !canOverwrite} onClick={() => setConfirmOverwrite(true)}>覆盖当前看板</Button>
        <Button theme="solid" loading={busy} disabled={blocked} onClick={() => onChoose('create', preview)}>新建看板</Button>
      </>}
    >
      <div className="business-template-switch" role="group" aria-label="经营看板模板">
        {(Object.keys(BUSINESS_TEMPLATES) as BusinessTemplate[]).map((key) => {
          const next = key === template ? selection : {
            template: key,
            tableKey: tableKey || (key !== 'overview' && fields.sources.length === 1 ? fields.sources[0].tableKey : ''),
            measure: selection.measure,
          };
          const gaps = key === template ? missing : resolveTemplate(fields, next).missing;
          return (
            <button key={key} type="button" aria-label={BUSINESS_TEMPLATES[key].title} aria-pressed={key === template} disabled={locked} onClick={() => setSelection(next)}>
              <strong>{BUSINESS_TEMPLATES[key].title}</strong>
              <span>{!tableKey && key !== 'overview' ? '单表分析' : gaps.length ? '待补充字段' : key === 'overview' ? '自动推荐' : '字段已匹配'}</span>
            </button>
          );
        })}
      </div>
      <div className="business-template-fields">
        <label>数据表
          <select value={tableKey} disabled={locked} title={fields.source?.name}
            onChange={(event) => setSelection({ template, tableKey: event.target.value })}>
            <option value="" disabled={singleTable}>{singleTable ? '请选择数据表' : '全部数据源'}</option>
            {tableKey && !fields.source && <option value={tableKey} disabled>已失效 · {tableKey}</option>}
            {fields.sources.map((item) => <option value={item.tableKey} key={item.tableKey}>{item.name}</option>)}
          </select>
        </label>
        {singleTable && <>
          <label>求和指标
            <select value={measure?.field ?? ''} title={measure?.field} disabled={locked || !fields.measures.length}
              onChange={(event) => setSelection({ ...selection, measure: event.target.value })}>
              <option value="">请选择数值字段</option>
              {fields.measures.map((item) => <option key={item.field} value={item.field}>{item.field}</option>)}
            </select>
          </label>
          <label>{current.field}
            <select value={dimension ?? ''} title={dimension} disabled={locked || !choices.length}
              onChange={(event) => setSelection({ ...selection, dimension: event.target.value, grain: undefined, rollingDays: undefined })}>
              <option value="">请选择{current.field}</option>
              {choices.map((field) => <option key={field} value={field}>{field}</option>)}
            </select>
          </label>
          {template === 'trend' && <label>时间粒度
            <select value={preview.grain} disabled={locked} onChange={(event) =>
              setSelection({ ...selection, grain: event.target.value === 'day' ? 'day' : 'month' })}>
              <option value="month">按月</option>{dimension && fields.dailyDates.has(dimension) && <option value="day">按日</option>}
            </select>
          </label>}
          {preview.canRoll && <label>统计范围
            <select value={selection.rollingDays ?? ''} disabled={locked} onChange={(event) => {
              const days = Number(event.target.value);
              setSelection({ ...selection, rollingDays: days === 1 || days === 7 || days === 30 ? days : undefined });
            }}>
              <option value="">全部日期</option><option value="1">滚动 · 昨天</option>
              <option value="7">滚动 · 近 7 天</option><option value="30">滚动 · 近 30 天</option>
            </select>
          </label>}
        </>}
      </div>
      <div className="business-template-hint">{current.hint}</div>
      {!canOverwrite && <div className="app-modal-note">缺少当前看板版本，请刷新后再覆盖。仍可新建看板。</div>}
      {preview.filters.length > 0 && <div className="business-template-range" role="status">
        按“{dimension}”滚动统计{selection.rollingDays === 1 ? '昨天' : `近 ${selection.rollingDays} 天`}，截至上海时间昨天。本次范围为 {parseRangeValues(preview.filters[0].value).join(' 至 ')}。
      </div>}
      {stale ? <div className="app-modal-warning" role="alert">数据、看板或权限已变更，请关闭并重新预览。</div>
        : missing.length ? <div className="app-modal-warning" role="status">{missing.join('。')}</div>
        : confirmOverwrite ? <div className="app-modal-warning business-template-impact" role="alert">
          <strong>沙盒“{payload.workspace?.name || context.workspaceKey}”（{context.workspaceKey}） · 当前看板“{dashboard?.name}”（{dashboardKey}）</strong>
          <div>将替换{replaced}及布局，移除 {dashboard?.filters?.length ?? 0} 条原有全局筛选。写入 {recommendations.length} 个组件和 {preview.filters.length} 条全局筛选。数据表保持不变。</div>
        </div> : null}
      <div className="business-dashboard-preview-summary" aria-live="polite">
        <strong>{recommendations.length} 个组件 · {preview.sources.length} 张表</strong>
        {!blocked && <span>{confirmOverwrite ? `覆盖“${dashboard?.name}”` : `新建“${preview.name}”`}</span>}
      </div>
      {!!recommendations.length && <div className="business-dashboard-preview-list" aria-label="推荐组件与字段映射" key={`${tableKey}-${template}`}>
        {recommendations.map((recommendation, index) => {
          const evidence = recommendation.evidence;
          const aggregationLabel = evidence.aggregation ? getAggregationLabel(evidence.aggregation) : '不聚合';
          return (
            <article key={recommendation.id} className="business-dashboard-preview-item">
              <div>
                <span>{index + 1}</span>
                <strong>{recommendation.title}</strong>
                <em>{WIDGET_NAME[recommendation.type]}</em>
              </div>
              <dl>
                <div><dt>数据源</dt><dd>{evidence.sourceName}</dd></div>
                {evidence.dimension && <div><dt>维度</dt><dd>{evidence.dimension}</dd></div>}
                {evidence.measure && <div><dt>指标</dt><dd>{evidence.measure}</dd></div>}
                <div><dt>聚合</dt><dd>{['table', 'slicer'].includes(recommendation.type) ? '不聚合' : aggregationLabel}</dd></div>
                {!singleTable && <div><dt>置信度</dt><dd className={`confidence-${evidence.confidence}`}>{evidence.confidence === 'high' ? '高' : '中'}</dd></div>}
              </dl>
              {evidence.warnings.length > 0 && <p>{evidence.warnings.join('；')}</p>}
            </article>
          );
        })}
      </div>}
    </AppDialogFrame>
  );
}
