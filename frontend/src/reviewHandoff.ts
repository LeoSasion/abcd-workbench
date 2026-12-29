import type { Followup, FollowupRow as Row } from './reviewFollowupApi';
import { lastObservation, queueLabels, queueOf, reviewState } from './reviewActions';

export type Selection = Pick<Followup, 'active' | 'history'>;
export const dimensions = { all: '整体', product: '商品', shop: '店铺', host: '主播' };
export const dimension = (row: Row) => row.objectType ?? (row.kind === 'shop' ? 'shop' : 'all');
export const actionScope = (row: Row) => ({
  all: '全部店铺', product: '商品按全部店铺汇总', shop: '单店', host: '同店主播的全部商品',
})[dimension(row)];
const issue = (row: Row, data?: Followup) => row.basisIssue || (row.key && data?.recheck?.[row.key]);
export function basisChange(row: Row, data?: Followup) {
  const held = issue(row, data);
  return [row.changedBase == null ? ''
    : '来源已变化，' + (row.execution ? '执行' : '') + (!data || data.history.includes(row) ? '基准期结案时重算为 ' : '基准期现为 ')
      + row.changedBase + ' ' + row.unit + '，已保存基准保持原值。',
    row.revisedComparison, held && held + '。不计入可比经验。'].filter(Boolean).join(' ');
}

function same(a: Row, b: Row) {
  return dimension(a) === dimension(b) && (a.objectKey ?? a.shop) === (b.objectKey ?? b.shop);
}

export function objectLabel(row: Row, all: Row[], name = row.label) {
  return row.objectKey && all.some(r => r.objectKey && r.objectKey !== row.objectKey
    && r.objectType === row.objectType && r.objectName === row.objectName)
    ? name + ' · 标识 ' + row.objectKey.slice(-8) : name;
}

export function summaryOptions(data: Followup, rows?: Selection) {
  const options: { value: string; label: string; rows?: Selection }[] = [{ value: 'all', label: '全部跟进' }];
  const { active, history } = rows ?? data;
  const all = [...active, ...history];
  if (rows) {
    const single = all.length && all.every(r => same(r, all[0]));
    options.unshift({ value: 'filtered', label: single ? '当前对象' : '当前筛选', rows });
  } else all.forEach((r, i) => {
    const match = (other: Row) => same(r, other);
    if (all.findIndex(match) !== i) return;
    const name = dimensions[dimension(r)] + ' · ' + (r.objectName || r.shop || '全部店铺');
    options.push({ value: String(i), label: objectLabel(r, all, name),
      rows: { active: active.filter(match), history: history.filter(match) } });
  });
  return options;
}

export function handoffDates(row: Row) {
  const basis = row.execution ?? row;
  const awaiting = row.awaitingReview || !row.endDate;
  return {
    executed: row.method ? basis.recorded : '',
    scheduled: !row.execution && row.lagDays ? '' : row.nextReview ?? basis.reviewDate ?? basis.due,
    checked: awaiting ? '' : row.checked,
    start: awaiting ? '' : row.startDate,
    end: awaiting ? '' : row.endDate,
  };
}

export function actionList(rows: Row[], data: Followup, label: (r: Row) => string, status: (r: Row) => string) {
  return rows.map(row => {
    const active = data.active.includes(row), offer = data.suggestions.includes(row);
    const dates = handoffDates(row);
    const basis = row.execution ?? row;
    const last = lastObservation(row), fresh = row.remeasured;
    return {
      状态: status(row), 今日待办: active ? queueLabels[queueOf(row)] : '', 对象类型: dimensions[dimension(row)],
      对象: label(row), 对象范围: actionScope(row), 复核时名称: row.currentObjectName,
      行动状态: offer ? '' : row.method ? '已执行' : '未记录行动', 建议: row.task, 依据: row.reason,
      登记日: offer ? '' : row.recorded, 首次计划复查日: offer || row.lagDays ? '' : row.reviewDate ?? row.due,
      下次复查日: active ? dates.scheduled : '', 已记录期数: row.observations?.length ?? 0,
      基准开始: row.start, 基准结束: row.end, 基准值: Number(row.base), 单位: row.unit,
      原待办: row.pendingTask, 执行日: dates.executed, 执行基准开始: row.method ? basis.start : '',
      执行基准结束: row.method ? basis.end : '', 执行基准值: row.method ? Number(basis.base) : null,
      核对日: dates.checked, 核对开始: dates.start, 核对截至: dates.end,
      核对值: !row.comparable || row.current == null ? null : Number(row.current),
      变化: !row.comparable || row.change == null ? null : Number(row.change), 判断: row.outcome,
      复核状态: offer ? '' : reviewState(row, !active), 待核原因: row.updatePause ?? issue(row, data),
      上次已记录核对日: last?.checked, 上次已记录开始: last?.startDate, 上次已记录截至: last?.endDate,
      已记录值: last?.comparable && last.current != null ? Number(last.current) : null, 已记录判断: last?.outcome,
      同日重算值: fresh?.comparable && fresh.current != null ? Number(fresh.current) : null, 同日重算提示: fresh?.outcome,
      基准期重算值: row.changedBase == null ? null : Number(row.changedBase), 来源变更说明: basisChange(row, data),
      结案日: active || offer ? '' : row.checked,
    };
  });
}
