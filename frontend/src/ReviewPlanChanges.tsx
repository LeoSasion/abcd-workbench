import { useEffect, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import type { OperationScope } from './operationApi';
import type { ReviewCatalog, ReviewPlan } from './apparelApi';
import { modes } from './apparelReview';
import { readPlanImpact, type Impact } from './reviewRecoveryApi';

type Diff = {
  saved?: ReviewPlan | null; draft: ReviewPlan; catalog: ReviewCatalog;
  names: Record<string, string>; changes: string[];
};

export function period(plan: ReviewPlan) {
  return plan.review === 'latest' && 'orders' in plan.bindings ? '最近订单日' : modes[plan.review];
}

export function PlanDiff({ saved, draft, catalog, names, changes }: Diff) {
  const roles = [...catalog.roles, ...catalog.platformRoles].filter(r => r.key in draft.bindings || saved?.bindings[r.key]);
  const describe = (key?: string) => key === undefined ? '不使用' : !key ? '待选择'
    : (names[key] || '原表不可用') + ' · ' + key;
  return <>
    <div className="apparel-breakdown"><table aria-label="确认复盘来源">
      <thead><tr><th>复盘设置</th>{saved && <th>当前共享方案</th>}<th>本次选择</th></tr></thead>
      <tbody>
        <tr><th scope="row">日期规则</th>{saved && <td>{period(saved)}</td>}<td>{period(draft)}</td></tr>
        {roles.map(r => <tr key={r.key}><th scope="row">{r.name}</th>
          {saved && <td>{describe(saved.bindings[r.key])}</td>}
          <td>{describe(draft.bindings[r.key])}</td></tr>)}
      </tbody>
    </table></div>
    {!!changes.length && <div className="apparel-alert"><strong>目标与预警变更</strong>
      {changes.map(line => <p key={line}>{line}</p>)}</div>}
  </>;
}

export default function ReviewPlanChanges({ scope, identity, revision, clear, saving, cancel, apply, ...diff }: Diff & {
  scope: OperationScope; identity: string; revision: string; clear: boolean; saving: boolean;
  cancel: () => void; apply: (impactKey: string) => void;
}) {
  const [impact, setImpact] = useState<Impact>();
  const [error, setError] = useState('');
  const { userWorkspaceKey, workspaceKey } = scope;
  useEffect(() => {
    const controller = new AbortController();
    setImpact(undefined); setError('');
    readPlanImpact({ requestScope: scope, signal: controller.signal }).then(data => {
      if (data.revision !== revision || !/^[a-f0-9]{64}$/.test(data.impactKey)
        || [data.pending, data.closed, data.samples].some(v => !Number.isSafeInteger(v) || v < 0)) {
        throw Error('复盘方案或影响范围已变化，请取消并重新读取。');
      }
      if (!controller.signal.aborted) setImpact(data);
    }).catch(e => { if (!controller.signal.aborted) setError(e.message || '暂时无法核对影响范围。'); });
    return () => controller.abort();
  }, [userWorkspaceKey, workspaceKey, revision]);
  const title = clear ? '清除复盘方案' : diff.saved ? '更新复盘方案' : '保存复盘方案';
  return <AppDialogFrame title={title} ariaLabel={title} modalClassName="review-confirm" eyebrow={'当前沙盒 · ' + identity}
    busy={saving} onClose={cancel} actions={<>
      <Button disabled={saving} onClick={cancel}>取消</Button>
      <Button theme="solid" type={clear ? 'danger' : 'primary'} disabled={!impact || impact.revision !== revision}
        loading={saving} onClick={() => impact && impact.revision === revision && apply(impact.impactKey)}>
        {clear ? '确认清除' : '确认保存并计算'}
      </Button>
    </>}>
    <p>用户工作区 {userWorkspaceKey} · 沙盒 {workspaceKey}</p>
    {error ? <p role="alert">{error}</p> : !impact ? <p role="status">正在核对受影响的跟进…</p>
      : (diff.saved || clear || !!(impact.pending + impact.closed)) && <p className="apparel-alert">
        原方案有未结待办 {impact.pending} 项、结案 {impact.closed} 项，其中经验样本 {impact.samples} 条。
        确认后仅可在「查看旧版方案」中查阅，不能继续执行或复查。
      </p>}
    {clear ? <p>将停止当前方案的跟进，同时清除目标和预警规则。此沙盒的所有成员打开日常复盘时将停止自动计算。数据表和仪表盘会保留。</p>
      : <>
        <p>{diff.saved ? '替换原方案并另起跟进记录' : '启用自动复盘'}后，所有成员每次打开日常复盘都将使用「{period(diff.draft)}」和以下来源。</p>
        <PlanDiff {...diff} />
        {!!Object.keys(diff.draft.rules ?? {}).length && <p>沿用来源表的币种和数量单位。{diff.draft.review === 'last7' ? '本期目标按日目标的 7 倍计算。' : '本期目标为日目标。'}降幅达到阈值时预警。</p>}
      </>}
  </AppDialogFrame>;
}
