import Button from './Button';
import type { Binding, ReviewCatalog, ReviewPlan } from './apparelApi';
import { matchReportSources } from './apparelModel';
import type { DashboardDataPayload } from './types';

export type ReviewQuestion = 'orders' | 'sales' | 'apparel';
export const sourceLabels = {
  orders: '订单趋势 · 订单表',
  sales: '退款变化 · 售后表',
  pair: '退款与原单 · 订单和售后表',
  platform: '平台订单与售后 · 三表',
  apparel: '出库与库存 · 七表',
};
export type Source = keyof typeof sourceLabels;
export const temporary = (source: Source) => source !== 'platform' && source !== 'apparel';

export function rolesFor(spec: ReviewCatalog, source: Source) {
  if (source === 'platform') return spec.platformRoles;
  if (source === 'apparel') return spec.roles;
  return spec.quickRoles.filter(role => source === 'pair' || role.key === source);
}

export function carrySources(payload: DashboardDataPayload, spec: ReviewCatalog, source: Source,
  selection: Binding, active: Binding) {
  const next = source === 'apparel' ? 'apparel' : 'platform';
  const binding = { ...selection, ...active };
  // Keep a selected id even if the full role requires additional columns. An
  // unsuitable selection must not silently turn into a different matching table.
  const match = matchReportSources(payload, rolesFor(spec, next), binding);
  return { next, binding: { ...match.bindings, ...binding } } as const;
}

export function initialSource(payload: DashboardDataPayload, spec: ReviewCatalog, question?: ReviewQuestion,
  saved?: ReviewPlan | null): Source {
  if (question === 'apparel' || question === 'orders') return question;
  if (!question && saved) return 'orders' in saved.bindings ? 'platform' : 'apparel';
  const match = (source: Source) => matchReportSources(payload, rolesFor(spec, source), {});
  const apparel = !question && match('apparel');
  if (apparel && apparel.ready) return 'apparel';
  const platform = !question && match('platform');
  if (platform && platform.inputs.every(i => i.choices.length)) return 'platform';
  const [orders, sales] = match('pair').inputs;
  if (orders.choices.length && sales.choices.length) return 'pair';
  if (question === 'sales' || sales.choices.length) return 'sales';
  if (orders.choices.length) return 'orders';
  if (platform && platform.inputs.some(i => i.choices.length)) return 'platform';
  if (apparel && apparel.inputs.some(i => i.choices.length)) return 'apparel';
  // With an incomplete first file, show the missing columns for the closest
  // single-table task. The hint does not bind a table or start a query.
  const hits = (input: typeof orders) => input.closest ? input.fields.length - input.closest.missing.length : 0;
  return hits(sales) > hits(orders) ? 'sales' : 'orders';
}

// Match the actual receipt targets, never file or display names. A saved plan
// may run automatically only if it includes every updated table. Otherwise
// require a fresh look at the bindings, including any ambiguous candidates.
export function afterUpdate(payload: DashboardDataPayload, spec: ReviewCatalog, keys: string[], saved?: ReviewPlan | null) {
  const current = initialSource(payload, spec, undefined, saved);
  const active = new Set(Object.values(saved?.bindings ?? {}));
  if (saved && keys.some(key => active.has(key))) {
    return { source: current, reuse: true, auto: keys.every(key => active.has(key)), clear: false };
  }
  const updated = new Set(keys);
  const options: Source[] = ['apparel', 'platform', 'pair', 'orders', 'sales'];
  const candidates = options.map(source => {
    const { inputs } = matchReportSources(payload, rolesFor(spec, source), {});
    const hits = inputs.filter(i => i.choices.some(t => updated.has(t.key))).length;
    return { source, hits, missing: inputs.filter(i => !i.choices.length).length };
  }).filter(option => option.hits);
  candidates.sort((a, b) => a.missing - b.missing || b.hits - a.hits);
  return { source: candidates[0]?.source ?? current, reuse: false, auto: false, clear: !candidates.length };
}

export function UpdatedTables({ payload, keys, bindings }: {
  payload: DashboardDataPayload; keys: string[]; bindings: Binding;
}) {
  const selected = new Set(Object.values(bindings).filter(Boolean));
  const labels = new Map(payload.config.navigation.filter(t => t.type === 'table').map(t => [t.tableKey, t.name]));
  const remaining = keys.filter(key => !selected.has(key));
  const updated = new Set(keys);
  const retained = [...selected].filter(key => !updated.has(key));
  const list = (tables: string[]) => <ul>{tables.map(key =>
    <li key={key}>{labels.get(key) ?? '此表已不可用'} · {key}</li>)}</ul>;
  return <div className={remaining.length || retained.length ? 'apparel-alert' : undefined} role="status">
    最近一次导入 {keys.length} 张表，当前复盘选用其中 {keys.length - remaining.length} 张。
    {remaining.length > 0 && <details><summary>核对未选用的表</summary>
      <p>请核对业务来源和选表。未选用的表不会参与计算。</p>
      {list(remaining)}
    </details>}
    {retained.length > 0 && <details><summary>另选用 {retained.length} 张表，请核对业务日期</summary>
      <p>以下来源在此前导入。请按各表回执和日期范围核对。</p>
      {list(retained)}
    </details>}
  </div>;
}

const hints = {
  orders: '按提交日比较子订单数，含未支付和取消订单。补充售后表可核对退款。',
  sales: '按申请日比较已成功的退款商品额。补充订单表可匹配退款原单。',
  pair: '按提交日统计子订单，按申请日统计成功退款。按同店主单、子单、商品、时间及相容商家编码核对原单。',
  platform: '资金流水用于核对主播和交易。提交子订单和成功退款金额不能推算净销售额。',
  apparel: '出库与售后解释净销售额变化，库存快照用于核对期间和存货。',
};

export function ReviewRequirements({ source, match, busy, onSource, quick }: {
  source: Source; match: ReturnType<typeof matchReportSources>; busy: boolean; onSource: (key: string) => void;
  quick?: Source[];
}) {
  return <section className="apparel-dates" aria-label="分析范围">
    <p>{hints[source]}</p>
    {temporary(source) && <small>三表复盘可核对主播与资金。保存共享方案需要完整三表或出库与库存七表。</small>}
    {!match.ready && !!quick?.length && <p>可先在「业务来源」中试算 {quick.map(s => sourceLabels[s]).join('、')}。</p>}
    {match.inputs.map(({ key, name, closest, selected, matchFields, fields, choices, stale }) => {
      const table = selected ?? closest;
      if (!table) return <small key={key}>{name} · {stale ? '原选择不可用，请核对后重选。'
        : choices.length ? '有 ' + choices.length + ' 张可用表，请核对来源后手动选择。' : '缺少符合条件的表，必需列为 ' + fields.join('、')}</small>;
      const missing = source === 'pair' ? matchFields?.filter(f => !table.columns.has(f)) : undefined;
      const note = closest ? '缺少必需列 ' + closest.missing.join('、')
        : missing?.length ? '匹配原单还缺 ' + missing.join('、')
          : temporary(source) && !table.columns.has('商品ID') ? '按商品分析还缺商品ID' : '';
      return note && <div className="apparel-heading" key={key}>
        <small>{name}「{table.name}」{note}
          {!!closest?.hints.length && <>。请核对{closest.hints.join('、')}。仅作提示，未自动替换字段。</>}
          {closest && <> 核实后请更正文件副本并重新导入。修改显示名称不会补齐原表列。</>}
        </small>
        <Button size="small" disabled={busy} onClick={() => onSource(table.key)}>查看{name}字段</Button>
      </div>;
    })}
  </section>;
}
