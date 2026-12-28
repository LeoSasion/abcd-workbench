import type { ReviewReport, ReviewRules } from './apparelApi';
import { display, reviewGap } from './apparelResults';

type Key = keyof ReviewRules;
export type RuleInputs = Partial<Record<Key, string>>;
export const ruleFields: [Key, string, boolean][] = [
  ['dailyNetSales', '日净销售额目标', false], ['dailyNetQty', '日净销量目标', false],
  ['salesDropPct', '净销售额降幅', true], ['shopDropPct', '单店净销量降幅', true],
];
export function ruleInputs(rules: ReviewRules = {}): RuleInputs {
  return Object.fromEntries(ruleFields.map(([key]) => [key, String(rules[key] ?? '')]));
}

export function parseRules(inputs: RuleInputs, saved: ReviewRules = {}) {
  const rules: ReviewRules = {}, errors: RuleInputs = {};
  const changes: string[] = [];
  for (const [key, label, percent] of ruleFields) {
    const raw = inputs[key]?.trim();
    if (raw) {
      if (!/^\d+(?:\.\d{1,2})?$/.test(raw) || Number(raw) <= 0 || Number(raw) > (percent ? 100 : 999999999999.99)) {
        errors[key] = percent ? '请输入 0.01 至 100，最多两位小数' : '请输入正数，整数最多 12 位，小数最多 2 位';
        continue;
      }
      rules[key] = Number(raw);
    }
    const describe = (v?: number) => v == null ? '未启用' : display(v) + (percent ? '%' : '');
    if (saved[key] !== rules[key]) changes.push(label + '　' + describe(saved[key]) + ' → ' + describe(rules[key]));
  }
  return { rules, changes, errors, valid: !Object.keys(errors).length };
}

const pct = (v: number | null) => v == null ? '—' : display(v) + '%';
const delta = (v: number | null) => (v != null && v > 0 ? '+' : '') + display(v);
export function trackingFigures({ tracking, review, definition }: ReviewReport) {
  if (!tracking) return;
  const { currency = '原币', unit = '原表单位' } = definition.units;
  const lines: string[] = [];
  const evidence: Record<string, unknown>[] = [];
  function add(group: string, subject: string, metric: string, value: number | null, units: string, note: string) {
    evidence.push({ 分组: group, 对象: subject, 指标: metric, 数值: value, 单位: units, 说明: note });
  }
  const targets = tracking.targets.map(row => {
    const sales = row.metric === 'netSalesAmount';
    const label = sales ? '净销售额' : '净销量', units = sales ? currency : unit;
    const gap = row.difference;
    const status = gap == null ? (reviewGap(review, row.metric) || '缺数') + '，暂不判断'
      : gap === 0 ? '达标' : (row.met ? '超出 ' : '还差 ') + display(Math.abs(gap));
    const progress = row.met === false && pct(row.attainment) === '100%' ? '<100%' : pct(row.attainment);
    lines.push(label + '目标 ' + display(row.goal) + ' ' + units + '，实际 ' + display(row.actual)
      + (row.met == null ? '' : '，达成 ' + progress) + '，' + status);
    const goal = (k: string, n: number | null, u = units) => add('目标追踪', label, k, n, u, status);
    goal('日目标', row.daily); goal('期间目标', row.goal); goal('实际值', row.actual);
    goal('实际减目标', gap); goal('达成率', row.attainment, '%');
    return { ...row, label, units, progress, status };
  });
  const { salesAlert: sale, shopAlerts: shop } = tracking;
  const alerts: { text: string; hit: boolean }[] = [];
  if (sale) {
    const { triggered, threshold, dropPct, actual, previous } = sale;
    const state = triggered == null ? '不可比' : triggered ? '预警' : '未触发预警';
    const reason = dropPct == null ? reviewGap(review) || (actual == null || previous == null ? '缺少交易记录' : '前期净销售额不为正')
      : dropPct === 0 ? '持平' : (dropPct > 0 ? '下降 ' : '增长 ') + pct(Math.abs(dropPct));
    const text = '净销售额' + state + ' · ' + reason + '，降幅阈值 ' + pct(threshold);
    alerts.push({ text, hit: !!triggered }); lines.push(text);
    add('经营预警', '净销售额', '降幅阈值', threshold, '%', state);
    add('经营预警', '净销售额', '实际降幅', dropPct, '%', text);
  }
  const shops = (shop?.items ?? []).map(row => {
    const label = row.name === row.id ? row.id : row.name + ' · ' + row.id;
    const sold = delta(row.soldChange), returned = delta(row.returnChange);
    const text = label + '　净销量减少 ' + display(row.loss) + ' ' + unit + '，下降 ' + pct(row.dropPct)
      + '（销售量变化 ' + sold + '，退货量变化 ' + returned + '）';
    add('店铺预警', label, '净销量降幅', row.dropPct, '%', text);
    add('店铺预警', label, '净销量减少', row.loss, unit, text);
    add('店铺预警', label, '销售量变化', row.soldChange, unit, '本期减前期');
    add('店铺预警', label, '退货量变化', row.returnChange, unit, '本期减前期');
    return { ...row, label, text, sold, returned };
  });
  if (shop) {
    const state = !shop.comparable ? '暂无可比店铺' : shops.length ? shops.length + ' 家预警' : '未触发';
    const text = '单店净销量降幅 ≥ ' + pct(shop.threshold) + ' · ' + state
      + '，' + shop.comparable + ' 家可比，' + shop.excluded + ' 家不可比';
    alerts.push({ text, hit: shops.length > 0 }); lines.push(text, ...shops.slice(0, 3).map(r => r.text));
    if (shops.length > 3) lines.push('仅列净销量减少最多的 3 家，其余见复盘 CSV。');
    add('经营预警', '单店净销量', '降幅阈值', shop.threshold, '%', text);
    add('经营预警', '单店净销量', '触发店铺', shop.comparable ? shops.length : null, '家', text);
    add('经营预警', '单店净销量', '不可比店铺', shop.excluded, '家', text);
  }
  return { targets, alerts, shops, lines, evidence, days: review.days, unit };
}
