import { useEffect, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import type { OperationScope } from './operationApi';
import type { ReviewCatalog, ReviewPlan } from './apparelApi';
import type { Experience } from './ReviewExperience';
import type { FollowupRow, Observation } from './reviewFollowupApi';
import { ruleFields } from './reviewTracking';
import { period } from './ReviewPlanChanges';
import { readArchive } from './reviewRecoveryApi';
import { basisChange } from './reviewHandoff';

const reasons = { save: '已更换', clear: '已清除', restore: '恢复点原方案', legacy: '早期记录' };
type Version = { revision: string; day: string; reason: keyof typeof reasons };
type Entry = FollowupRow & { closed: boolean };
type Detail = { revision: string; plan?: ReviewPlan; pending: number; closed: number; records: Entry[]; experience: Experience[] };
type Page = ({ versions: Version[] } | Detail) & { more: boolean };

function observation(row: Observation) {
  return row.checked + ' 核对 · ' + (row.startDate && row.endDate ? row.startDate + ' 至 ' + row.endDate : '业务期未记录')
    + ' · ' + (row.outcome || '未作判断');
}

function Records({ data, catalog }: { data: Detail; catalog: ReviewCatalog }) {
  const plan = data.plan;
  const names = new Map([...catalog.roles, ...catalog.platformRoles].map(r => [r.key, r.name]));
  return <>
    <strong>未结待办 {data.pending} 项 · 结案 {data.closed} 项 · 经验样本 {data.experience.reduce((n, x) => n + x.total, 0)} 条</strong>
    {plan?.bindings ? <details><summary>原方案 · {period(plan)} · {Object.keys(plan.bindings).length} 张表</summary>
      {Object.entries(plan.bindings).map(([role, key]) => <p key={role}>{names.get(role) || role} · {key}</p>)}
      {ruleFields.map(([field, name, pct]) => plan.rules?.[field] != null
        && <p key={field}>{name} · {plan.rules[field]}{pct ? '%' : ''}</p>)}
    </details> : <p>该版本未保留可读的方案定义。以下记录保持原样。</p>}
    {!!data.experience.length && <details><summary>查看已结束行动的经验</summary>
      {data.experience.map((x, i) => <p key={i}>{x.task} · {x.days} 天 · {x.unit} · 样本 {x.total} 次，
        改善 {x.improved}，持平 {x.stable}，恶化 {x.worsened}，无法比较 {x.unavailable}</p>)}
    </details>}
    {data.records.map((row, i) => <section className="apparel-dates" key={i}>
      <strong>{row.closed ? '已结案' : '未结待办'} · {row.label}</strong>
      <p>{row.recorded} 登记 · {row.pendingTask ?? row.task} · {row.pendingTask || !row.method ? '待办' : '已执行'}</p>
      <small>原基准 {row.start} 至 {row.end} · {row.base} {row.unit}</small>
      {row.execution && <p>{row.execution.recorded} 执行 · {row.execution.task} · 当时基准 {row.execution.start} 至 {row.execution.end} · {row.execution.base} {row.unit}</p>}
      {row.observations?.map((step, j) => <p key={j}>{observation(step)}</p>)}
      {row.closed && row.checked && <p>结案 · {observation(row)}</p>}
      {row.closed && basisChange(row) && <small>{basisChange(row)}</small>}
    </section>)}
  </>;
}

export default function ReviewArchive({ scope, catalog, close }: {
  scope: OperationScope; catalog: ReviewCatalog; close: () => void;
}) {
  const [listOffset, list] = useState(0);
  const [offset, page] = useState(0);
  const [revision, open] = useState('');
  const [data, set] = useState<Page>();
  const [error, report] = useState('');
  const [attempt, retry] = useState(0);
  const index = revision ? offset : listOffset;
  const move = revision ? page : list;
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ offset: String(index) });
    if (revision) params.set('revision', revision);
    report(''); set(undefined);
    readArchive<Page>(params, { requestScope: scope, signal: controller.signal }).then(result => {
      if (revision ? !('revision' in result && result.revision === revision)
        : !('versions' in result && Array.isArray(result.versions))) throw Error('历史版本不符。');
      if (!controller.signal.aborted) set(result);
    }).catch(e => { if (!controller.signal.aborted) report(e.message || '无法读取旧版方案'); });
    return () => controller.abort();
  }, [scope.userWorkspaceKey, scope.workspaceKey, revision, index, attempt]);
  return <AppDialogFrame title="旧版复盘方案" ariaLabel="旧版复盘方案" eyebrow={'只读 · ' + scope.workspaceKey}
    modalClassName="review-confirm" onClose={close} actions={<>
      {revision && <Button onClick={() => open('')}>返回版本列表</Button>}
      {index > 0 && <Button onClick={() => move(index - 20)}>上一页</Button>}
      {data?.more && <Button onClick={() => move(index + 20)}>下一页</Button>}
      <Button onClick={close}>关闭旧版方案</Button>
    </>}>
    <p>仅查阅历史记录。不会使用当前数据重新计算、恢复待办或沿用旧确认。</p>
    {error ? <p role="alert">{error} <Button onClick={() => retry(n => n + 1)}>重试</Button></p>
      : !data ? <p role="status">正在读取旧版方案…</p> : 'versions' in data
        ? data.versions.length ? data.versions.map(row => <div key={row.revision} className="apparel-heading">
          <span>{row.day} · {reasons[row.reason]} · {row.revision.slice(0, 10)}</span>
          <Button size="small" onClick={() => { open(row.revision); page(0); }}>查看记录</Button>
        </div>) : <p>当前沙盒还没有旧版方案。</p>
        : <Records data={data} catalog={catalog} />}
  </AppDialogFrame>;
}
