import type { Entry, Followup, FollowupRow, Method, Observation } from './reviewFollowupApi';

export type Choice = { row: FollowupRow; key: string; method?: Method; imported?: boolean; observe?: boolean; entry?: Entry };
export const queueLabels = { pending: '待处理', review: '待复查', waiting: '未到期', overdue: '已逾期', paused: '暂停比较' };
export type Queue = keyof typeof queueLabels;

// The recorded day and date checked both come from the same Shanghai calendar.
export function queueOf(row: FollowupRow): Queue {
  const basis = row.execution ?? row;
  const scheduled = row.nextReview ?? basis.reviewDate ?? basis.due;
  if (row.updatePause || (!row.execution && row.lagDays)) return 'paused';
  if (row.awaitingReview || (row.checked && scheduled && row.checked < scheduled)) return row.method ? 'waiting' : 'pending';
  if (!row.comparable) return 'paused';
  if (row.checked && scheduled && row.checked > scheduled) return 'overdue';
  return row.method ? 'review' : 'pending';
}

export function followupCounts(data: Followup) {
  const counts = { pending: 0, review: 0, waiting: 0, overdue: 0, paused: 0 };
  for (const row of data.active) counts[queueOf(row)]++;
  return counts;
}

export const lastObservation = (row: FollowupRow) => row.observations?.[row.observations.length - 1];

export function reviewState(row: FollowupRow, ended = false) {
  if (ended) return '已结案';
  if (row.updatePause) return '暂停比较';
  if (!row.method) return '待办观察';
  const last = lastObservation(row);
  if (last?.checked && last.checked === row.checked) return '已记录复核';
  if (row.awaitingReview || !row.endDate) return '未到期';
  return row.comparable ? '本次测算待确认' : '暂停比较';
}

export function normalizeEntry(entry?: Entry) {
  if (!entry) return;
  const result: Entry = {};
  if (entry.note?.trim()) result.note = entry.note.trim();
  if (entry.goal?.trim()) result.goal = entry.goal.trim();
  if (entry.reviewDate) result.reviewDate = entry.reviewDate;
  return Object.keys(result).length ? result : undefined;
}

// Reflect only acknowledged actions. A changed row must get fresh offers from the server.
export function applyReceipt(data: Followup, choice: Choice): Followup {
  const { row, method, observe } = choice;
  const saved = { ...row, ticket: undefined, observeTicket: undefined, options: undefined };
  const execution = method?.ticket.item.execution;
  if (execution && method.ticket.action === 'execute') {
    const updated = { ...saved, execution, pendingTask: row.task, method: method.code, task: method.task,
      nextReview: execution.reviewDate ?? execution.due, current: null, change: null, comparable: false,
      awaitingReview: true, outcome: '等待计划复查日', changedBase: undefined };
    return { ...data, active: data.active.map(item => item === row ? updated : item) };
  }
  if (observe) {
    const { checked, startDate, endDate, currentObjectName, comparable, current, change, outcome, afterReview } = row;
    const point: Observation = { checked, startDate, endDate, currentObjectName, comparable, current, change, outcome, nextReview: afterReview };
    const updated = { ...saved, nextReview: afterReview, observations: [...(row.observations ?? []), point] };
    return { ...data, active: data.active.map(item => item === row ? updated : item) };
  }
  if (row.ticket?.action === 'close') {
    return { ...data, experience: undefined, active: data.active.filter(item => item !== row),
      history: [{ ...saved, remeasured: undefined }, ...data.history].slice(0, 6) };
  }
  const entry = normalizeEntry(choice.entry);
  const started = { ...saved, ...entry, task: method?.task ?? row.task, method: method?.code,
    checked: row.recorded, nextReview: entry?.reviewDate ?? row.due,
    ...(!row.lagDays && row.due ? { awaitingReview: true, comparable: false, outcome: '等待计划复查日' } : {}) };
  return { ...data, active: [started, ...data.active], suggestions: data.suggestions.filter(item => item !== row) };
}
