export const actions = { start: '登记跟进', execute: '记录执行', observe: '登记复查', close: '结束跟进' };
type Action = keyof typeof actions;
export type Pending = { requestKey: string; action: Action };
type RequestState = 'sending' | 'committed' | 'rejected' | 'unknown';

const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;
// App remounts the workspace when either key, member or role changes. One slot per
// UUID prevents a simultaneous attempt in another tab from replacing the first one.
const prefix = (member: string) => 'abcd:followup:' + member + ':';

export function pendingRequests(member: string): Pending[] {
  if (!member) return [];
  const pending: Pending[] = [];
  try {
    const start = prefix(member);
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      if (!key?.startsWith(start)) continue;
      const requestKey = key.slice(start.length);
      const action = localStorage.getItem(key);
      if (uuid.test(requestKey) && action && Object.prototype.hasOwnProperty.call(actions, action)) {
        pending.push({ requestKey, action: action as Action });
      }
    }
  } catch { /* The pre-send write below reports unavailable storage before submission. */ }
  return pending;
}
export function rememberRequest(member: string, requestKey: string, status: RequestState, action: Action) {
  if (status === 'unknown') return;
  try {
    if (!member || !uuid.test(requestKey)) throw Error();
    const key = prefix(member) + requestKey;
    if (status === 'sending') {
      localStorage.setItem(key, action);
      if (localStorage.getItem(key) !== action) throw Error();
    } else if (localStorage.getItem(key) === action) localStorage.removeItem(key);
  } catch {
    if (status === 'sending') throw Error('浏览器无法保留原请求号，本次未提交。请允许此站点使用本地存储后再试。');
    // A committed response must not become an unknown write because cleanup failed.
  }
}
