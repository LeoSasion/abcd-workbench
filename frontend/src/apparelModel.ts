import type { Binding, LastReport, Role } from './apparelApi';
import type { DashboardDataPayload } from './types';

export function reportScope({ workspace }: DashboardDataPayload) {
  return workspace?.userWorkspaceKey && workspace.key ? JSON.stringify([workspace.userWorkspaceKey, workspace.key]) : '';
}

export function rememberedSelection(scope: string, last?: LastReport) {
  return scope && last?.scope === scope ? last : undefined;
}

export const hasShopId = (fields: Iterable<string>) => Array.from(fields).some(f =>
  /^(?:(店铺|门店)(id|编号|编码)|(shop|store)(id|code))$/i.test(f.replace(/[ _-]/g, '')));

const alternatives: Record<string, string[]> = {
  店铺标记: ['门店', '店铺', '店铺名称'], 子订单编号: ['子订单号', '子单号'],
  订单提交时间: ['下单时间', '提交时间'], 售后单号: ['售后编号', '退款单号'],
  售后申请时间: ['申请时间', '退款申请时间'], '退商品金额（元）': ['退款金额', '退款金额（元）'],
};

export function matchReportSources(payload: DashboardDataPayload, roles: Role[], selection: Binding) {
  const tables = payload.config.navigation.flatMap(t => t.type === 'table' && t.tableKey
    ? [{ key: t.tableKey, name: t.name, columns: new Set(payload.tableColumns[t.tableKey]) }] : []);
  const bindings: Binding = {};
  const inputs = roles.map(role => {
    const candidates = tables.map(t => ({ ...t, missing: role.fields.filter(f =>
      !t.columns.has(f) && !(f === '店铺标记' && hasShopId(t.columns))) }));
    const choices = candidates.filter(t => !t.missing.length);
    const key = selection[role.key] ?? (choices.length === 1 ? choices[0].key : '');
    const selected = choices.find(t => t.key === key);
    bindings[role.key] = selected?.key ?? '';
    const hint = (c: typeof candidates[number]) => ({
      ...c, hints: c.missing.flatMap(field => (alternatives[field] ?? []).filter(alias => c.columns.has(alias))
        .map(alias => '「' + alias + '」是否对应「' + field + '」')),
    });
    const previous = key && !selected && candidates.find(t => t.key === key);
    const closest = previous ? hint(previous) : !choices.length ? candidates.map(hint)
      .filter(c => c.missing.length < role.fields.length || c.hints.length)
      .sort((a, b) => a.missing.length - b.missing.length || b.hints.length - a.hints.length)[0] : undefined;
    return { ...role, choices, closest, selected, stale: Boolean(key && !selected) };
  });
  const keys = Object.values(bindings).filter(Boolean);
  const duplicates = new Set(keys.filter((key, i) => keys.indexOf(key) !== i));
  return { bindings, inputs, duplicates, count: keys.length, ready: !!roles.length && keys.length === roles.length && !duplicates.size };
}

// Shanghai calendar days, independent of host timezone.
export function shiftDay(day: string, by: number) {
  const value = new Date(day + 'T00:00:00Z');
  value.setUTCDate(value.getUTCDate() + by);
  return Number.isFinite(value.getTime()) && value.getUTCFullYear() > 0 && value.getUTCFullYear() <= 9999
    ? value.toISOString().slice(0, 10) : '';
}

export function snapshotMonths(dates: string[]) {
  const available = new Set(dates);
  return dates.flatMap(end => {
    const start = end.slice(0, 7) + '-01';
    return shiftDay(end, 1).endsWith('-01') && available.has(shiftDay(start, -1)) ? [{ start, end }] : [];
  }).reverse();
}
