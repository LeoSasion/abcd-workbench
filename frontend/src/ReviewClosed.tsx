import { useEffect, useState } from 'react';
import Button from './Button';
import { display } from './apparelResults';
import type { OperationScope } from './operationApi';
import { readArchive } from './reviewRecoveryApi';
import type { FollowupRow } from './reviewFollowupApi';
import { ActionTimeline } from './ReviewActionDetails';
import { basisChange } from './reviewHandoff';

type Criteria = { object: string; from: string; to: string };
type Query = Criteria & { offset: number; count?: number };
type Page = { revision: string; closed: number; total: number; offset: number; more: boolean;
  records: (FollowupRow & { recent: boolean })[] };

// Only this revision's immutable closures. Do not reuse current action
// components, previews or tickets for read-only history.
export default function ReviewClosed({ scope, revision, initial }: {
  scope: OperationScope; revision: string; initial: string;
}) {
  const [draft, edit] = useState<Criteria>({ object: initial, from: '', to: '' });
  const [query, submit] = useState<Query>({ ...draft, offset: 0 });
  const [response, publish] = useState<{ query: Query; data?: Page; error?: string }>();
  const active = response?.query === query ? response : undefined;
  const page = active?.data;
  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ current: revision, offset: String(query.offset) });
    for (const key of ['object', 'from', 'to'] as const) if (query[key]) params.set(key, query[key]);
    if (query.count != null) params.set('count', String(query.count));
    readArchive<Page>(params, { signal: controller.signal, requestScope: scope }).then(data => {
      if (data.revision !== revision || data.offset !== query.offset || !Array.isArray(data.records)) {
        throw Error('方案或页码已变化，请重新核对。');
      }
      if (!controller.signal.aborted) publish({ query, data });
    }).catch(e => {
      if (!controller.signal.aborted) publish({ query, error: e.message || '无法读取结案记录' });
    });
    return () => controller.abort();
  }, [scope.userWorkspaceKey, scope.workspaceKey, revision, query]);
  const invalid = !!(draft.from && draft.to && draft.from > draft.to);
  const changed = draft.object.trim() !== query.object || draft.from !== query.from || draft.to !== query.to;
  const search = () => submit({ ...draft, object: draft.object.trim(), offset: 0 });

  function results() {
    if (invalid) return <p role="alert">结案日止不能早于起始日。</p>;
    if (changed) return <small>查询条件已变更，请重新查询。</small>;
    if (active?.error) return <p role="alert">{active.error}</p>;
    if (!page) return <p role="status">正在查询结案记录…</p>;
    if (!page.total) return <p role="status">{page.closed ? '全部结案中未找到匹配记录。' : '当前方案暂无结案记录。'}</p>;
    const move = (offset: number) => submit({ ...query, count: page.closed, offset });
    return <>
      <div className="apparel-heading">
        <span role="status">全部 {page.closed} 项 · 匹配 {page.total} 项 · 第 {page.offset + 1}–{page.offset + page.records.length} 项</span>
        <div className="review-actions">
          {page.offset > 0 && <Button size="small" onClick={() => move(Math.max(0, page.offset - 20))}>上一页</Button>}
          {page.more && <Button size="small" onClick={() => move(page.offset + page.records.length)}>下一页</Button>}
        </div>
      </div>
      {page.records.map((r, i) => <div className="rf-entry" key={page.offset + i}>
        <div><b>{r.label}</b><small>{r.recorded} 登记 · {r.checked || '日期待核'} 结案</small>
          {r.currentObjectName && r.currentObjectName !== r.objectName && <small>核对时名称 · {r.currentObjectName}</small>}
          <small>{r.recent ? '最近 6 项内' : '早于最近 6 项'} · {r.method ? '已执行' : '仅待办'} · {r.task}</small>
        </div>
        <div><strong>已结案 · {r.awaitingReview ? '未到复查日' : r.outcome || '无判断'}</strong>
          <small>{r.execution && '执行'}基准 {display(Number(r.execution?.base ?? r.base))} {r.unit}
            {r.comparable && r.current != null && ' · 结案值 ' + display(Number(r.current)) + ' ' + r.unit}</small>
          {!r.awaitingReview && r.startDate && r.endDate && <small>业务期 {r.startDate} 至 {r.endDate}</small>}
          {basisChange(r) && <small>{basisChange(r)}</small>}
        </div>
        <ActionTimeline row={r} />
      </div>)}
    </>;
  }

  return <section className="apparel-dates" aria-label="本方案全部结案">
    <strong>本方案全部结案 · 只读 · 保留结案时判断</strong>
    <div className="apparel-inputs rf-closed-filter">
      <label>结案对象或指标<input type="search" value={draft.object} maxLength={120}
        onKeyDown={e => { if (e.key === 'Enter' && !invalid && !e.nativeEvent.isComposing) search(); }}
        onChange={e => edit({ ...draft, object: e.target.value })} /></label>
      <label>结案日起<input type="date" max="9999-12-31" value={draft.from}
        onChange={e => edit({ ...draft, from: e.target.value })} /></label>
      <label>结案日止<input type="date" max="9999-12-31" value={draft.to}
        onChange={e => edit({ ...draft, to: e.target.value })} /></label>
      <Button size="small" disabled={invalid} onClick={search}>查询结案</Button>
    </div>
    {results()}
  </section>;
}
