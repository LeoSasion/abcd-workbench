import { useEffect, useState } from 'react';
import Button from './Button';
import { confirmUpdateCoverage, readUpdateCoverage, type UpdateGap as Gap, type CoverageConfirmation as Confirmation } from './importUpdateApi';
import { createOperationKey } from './operationApi';
import { stableMutationFailureOutcome, useLatestRequest } from './useLatestRequest';
import { isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

export default function ImportUpdateCoverage({ scope, name, onRefresh }: {
  scope: WorkspaceRequestScope;
  name: (key: string) => string;
  onRefresh: (scope: WorkspaceRequestScope) => Promise<void>;
}) {
  const [gaps, show] = useState<Gap[]>([]);
  const [busy, wait] = useState(false);
  const [proof, ask] = useState<Confirmation>();
  const [unknown, reconcile] = useState<Confirmation>();
  const [message, report] = useState('');
  const [key, enter] = useState('');
  const { begin, isCurrent } = useLatestRequest(true);
  const active = () => isCurrentWorkspaceRequestScope(scope);
  const matches = (r: WorkspaceRequestScope) => r.userWorkspaceKey === scope.userWorkspaceKey && r.workspaceKey === scope.workspaceKey;

  async function read(gap?: Gap, original?: Confirmation, lookup = '') {
    if (!active() || busy) return;
    const lease = begin();
    wait(true); ask(undefined); report('');
    try {
      const data = await readUpdateCoverage(scope, lease.controller.signal, gap, lookup);
      if (!isCurrent(lease) || !active()) return;
      if (!matches(data)) throw new Error();
      if (lookup) {
        const r = data.receipt;
        if (r?.requestKey !== lookup || !r.gapKey || !r.batchKey || !r.digest || !r.tableKeys.length) throw new Error();
        report('已查到原覆盖回执 ' + r.requestKey + ' · 批次 ' + r.batchKey + ' · ' + r.tableKeys.join('、'));
      } else if (gap) {
        const p = data.preview;
        if (!p?.digest || p.gapKey !== gap.gapKey || p.batchKey !== gap.batchKey
          || JSON.stringify(p.tableKeys) !== JSON.stringify(gap.tableKeys)
          || JSON.stringify(p.pendingTables) !== JSON.stringify(gap.pendingTables)) throw new Error();
        if (original) {
          if (p.digest !== original.digest) throw new Error();
          reconcile(undefined);
          report('原号暂未查到回执，核对范围未变。可核实后按原请求号再次确认。');
        }
        ask({ ...p, requestKey: original?.requestKey ?? createOperationKey('update-coverage') });
      } else if (Array.isArray(data.gaps)) show(data.gaps);
      else throw new Error();
    } catch {
      if (isCurrent(lease)) report(lookup ? '未能核实原覆盖回执，请核对工作区、权限和请求号。'
        : original ? '原核对尚未查实，请保留请求号 ' + original.requestKey
        : '缺口、权限或当前数据可能已变化，请刷新核对。');
    } finally {
      if (isCurrent(lease)) wait(false);
    }
  }
  useEffect(() => { void read(); }, []);

  async function finish(item: Confirmation, lookup: boolean) {
    if (busy || !active()) return;
    const lease = begin();
    const { gapKey, batchKey, requestKey, digest } = item;
    const signal = lease.controller.signal;
    wait(true); ask(undefined);
    try {
      const data = lookup
        ? await readUpdateCoverage(scope, signal, undefined, requestKey)
        : await confirmUpdateCoverage(scope, item, signal);
      if (!isCurrent(lease) || !active()) return;
      const r = data.receipt;
      if (!matches(data) || (!lookup && data.committed !== true) || r?.requestKey !== requestKey
        || r.gapKey !== gapKey || r.batchKey !== batchKey || r.digest !== digest) throw new Error();
      reconcile(undefined);
      show(rows => rows.filter(row => row.gapKey !== gapKey));
      report('已核对覆盖，本处缺口已解除。请重新计算相关复盘。请求号 ' + requestKey);
      try { await onRefresh(scope); } catch {
        if (isCurrent(lease)) report('核对已完成，请手动刷新页面。请求号 ' + requestKey);
      }
    } catch (error) {
      if (!isCurrent(lease)) return;
      if (lookup && error instanceof Error && 'code' in error && error.code === 'IMPORT_RUNTIME_NOT_FOUND') {
        await read(item, item);
      } else if (lookup || stableMutationFailureOutcome(error) === 'unknown') {
        reconcile(item);
        report('结果尚未核实，请用原请求号查询，勿重复提交。请求号 ' + requestKey);
      } else {
        report('核对未生效，请刷新后重新预览。');
      }
    } finally {
      if (isCurrent(lease)) wait(false);
    }
  }

  if (!active()) return null;
  return <section aria-label="核对更新缺口">
    {message && <p role="status">{message}</p>}
    {unknown ? <Button disabled={busy} onClick={() => void finish(unknown, true)}>按原请求号核实覆盖结果</Button>
      : <details>
        <summary>核对覆盖回执</summary>
        <div className="multi-update-actions">
          <Button size="small" disabled={busy} onClick={() => void read()}>刷新更新缺口</Button>
          <input placeholder="原核对请求号" aria-label="原核对请求号" value={key} onChange={e => enter(e.target.value)} />
          <Button size="small" disabled={busy || !key.trim()} onClick={() => void read(undefined, undefined, key.trim())}>查覆盖回执</Button>
        </div>
      </details>}
    {gaps.map(gap => <div key={gap.gapKey} className="batch-import-rule-summary">
      <strong>{gap.copied ? '副本更新未齐' : '其他成员的更新未齐'} · {gap.pendingTables.map(name).join('、')}</strong>
      <span>沙盒 {scope.workspaceKey} · 缺口 {gap.gapKey.slice(0, 12)}</span>
      <span>核对范围　{gap.tableKeys.map(k => name(k) + ' · ' + k).join('、')}</span>
      <span>{gap.reason || '本人最新完整替换批次 ' + gap.batchKey}</span>
      {gap.batchKey && !unknown && (proof?.gapKey === gap.gapKey ? <>
        <span>已核对所有目标表、原文件与当前数据版本。确认将解除此处暂停，其他缺口保留，原任务和数据均不更改。</span>
        <div className="multi-update-actions">
          <Button disabled={busy} onClick={() => ask(undefined)}>保留暂停</Button>
          <Button disabled={busy} onClick={() => void finish(proof, false)}>确认已完整覆盖</Button>
        </div>
      </> : <Button size="small" disabled={busy} onClick={() => void read(gap)}>预览覆盖范围</Button>)}
    </div>)}
  </section>;
}
