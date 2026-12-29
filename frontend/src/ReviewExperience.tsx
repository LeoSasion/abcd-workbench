import { lazy, useState } from 'react';
import Button from './Button';
import ReviewHeld, { type Context } from './ReviewHeld';
import { dimension, dimensions, objectLabel } from './reviewHandoff';
import type { FollowupRow, Method } from './reviewFollowupApi';

const Evidence = lazy(() => import('./ReviewEvidence'));
const metrics: Record<string, string> = {
  orderLines: '提交子订单', refundAmount: '退款额', netSalesAmount: '净销售额', netSalesQty: '净销量', shop: '店铺净销量',
};

export type Experience = {
  source: string; kind: string; method: string; task: string; objectType: keyof typeof dimensions;
  days: number; unit: string; latest: string | null; total: number; objects?: number | null;
  improved: number; stable: number; worsened: number; unavailable: number; held?: string; heldKey?: string;
};

type Props = Context & {
  items: Experience[]; suggestions: FollowupRow[];
  onUse: (row: FollowupRow, method: Method) => void;
};

function UseMethod({ item, suggestions, disabled, onUse }: Omit<Props, 'items'> & { item: Experience }) {
  // Store the exact local offer. Removing or refreshing it must never select the next object.
  const [selected, select] = useState<FollowupRow>();
  const matches = suggestions.filter(row => row.ticket?.action === 'start' && row.source === item.source
    && row.days === item.days && row.unit === item.unit && row.kind === item.kind
    && dimension(row) === item.objectType
    && row.options?.some(option => option.code === item.method));
  if (!item.improved || !matches.length) return null;
  const index = selected ? matches.indexOf(selected) : -1;
  return <div className="apparel-inputs">
    <label>本次对象
      <select value={index} disabled={disabled} onChange={e => select(matches[Number(e.target.value)])}>
        <option value={-1}>选择当前建议</option>
        {matches.map((row, i) => <option key={i} value={i}>{objectLabel(row, matches)}</option>)}
      </select>
    </label>
    <Button size="small" disabled={disabled || index < 0} onClick={() => {
      const row = matches[index];
      const method = row?.options?.find(o => o.code === item.method);
      if (method && !disabled) onUse(row, method);
    }}>核对并复用</Button>
  </div>;
}

export default function ReviewExperience({ items, ...props }: Props) {
  return <details>
    <summary>本方案经验库 · {items.length} 组行动记录</summary>
    <small>每次行动结案计一次，同一对象可有多次记录。复盘重核基准期和复核期，依据一致才可比。
      变化不能证明行动效果。复用前请核对今天实际执行的行动。</small>
    {items.map(item => <div className="rf-entry" key={JSON.stringify([
      item.source, item.days, item.kind, item.method, item.objectType, item.unit,
    ])}>
      <div><b>{item.task}</b><small>{dimensions[item.objectType]} · {metrics[item.kind]} · {item.days} 天 · {item.unit}</small></div>
      <div><strong>改善 {item.improved} · 持平 {item.stable} · 恶化 {item.worsened}</strong>
        <small>样本 {item.total} 次，可比 {item.total - item.unavailable} 次，无法比较 {item.unavailable} 次</small>
        {item.held && <small>{item.held}</small>}
        {item.heldKey && <ReviewHeld Evidence={Evidence} key={item.heldKey + props.report.operation.operationKey} item={item} {...props} />}
        <small>{item.objectType !== 'all' && (item.objects == null ? '对象数待核对' : '去重后 ' + item.objects + ' 个对象')}
          {item.latest && (item.objectType === 'all' ? '' : ' · ') + '最近核对 ' + item.latest}</small>
        {item.total - item.unavailable === 1 && <small>仅有一次可比记录，仍需继续观察。</small>}</div>
      <UseMethod {...props} item={item} />
    </div>)}
  </details>;
}
