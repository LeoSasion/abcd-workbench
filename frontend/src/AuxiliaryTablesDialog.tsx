import { useEffect, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import type { WorkspaceInfo } from './types';
import { auxiliaryOptions, previewAuxiliaryTables, copyAuxiliaryTables, type AuxiliaryTable } from './auxiliaryTableApi';

export default function AuxiliaryTablesDialog({ origin, workspace, close, back, refresh }: {
  origin: WorkspaceInfo;
  workspace: WorkspaceInfo;
  close: () => void;
  back: () => void;
  refresh: () => Promise<void>;
}) {
  const [items, setItems] = useState<AuxiliaryTable[]>([]);
  const [tables, setTables] = useState<string[]>([]);
  const [talent, setTalent] = useState('');
  const [review, setReview] = useState<{ token: string; items: AuxiliaryTable[]; requestKey: string }>();
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [done, setDone] = useState(false);
  const [error, setError] = useState('');
  const headers = { 'X-BI-User-Workspace-Key': workspace.userWorkspaceKey, 'X-BI-Workspace-Key': workspace.key };
  useEffect(() => {
    const ctrl = new AbortController();
    void auxiliaryOptions(origin.key, headers, ctrl.signal).then(r => {
      if (!ctrl.signal.aborted) setItems(r.tables);
    }).catch(e => { if (!ctrl.signal.aborted) setError(String(e)); })
      .finally(() => { if (!ctrl.signal.aborted) setLoading(false); });
    return () => ctrl.abort();
  }, [origin.key, workspace.userWorkspaceKey, workspace.key]);

  async function run() {
    if (busy || done) return;
    setBusy(true); setError('');
    try {
      const intent = { source: origin.key, tables, talent };
      if (!review) {
        const r = await previewAuxiliaryTables(intent, headers);
        setReview({ ...r, requestKey: crypto.randomUUID() });
      } else {
        const r = await copyAuxiliaryTables(intent, review.token, review.requestKey, headers);
        if (!r.committed) throw new Error('复制结果未确认，请核对原批次');
        setDone(true);
        try { await refresh(); } catch { setError('已保存，请刷新后再套用模板。'); }
      }
    } catch (e) { setError(e instanceof Error ? e.message : '请重新选择来源'); }
    finally { setBusy(false); }
  }
  const visible = review?.items ?? items;
  return <AppDialogFrame modalClassName="business-template" ariaLabel="复用辅助表" eyebrow={origin.name + ' → ' + workspace.name}
    title={done ? '辅助表已复制' : '复用辅助表'} onClose={close} busy={busy}
    actions={done ? <Button theme="solid" onClick={back}>继续套用业务模板</Button> : <>
      <Button disabled={busy} onClick={() => { if (review) { setReview(undefined); setError(''); } else back(); }}>{review ? '重新选择' : '返回模板'}</Button>
      <Button theme="solid" disabled={!tables.length || busy} loading={busy} onClick={() => void run()}>{review ? '确认复制所选原表' : '预演复制'}</Button>
    </>}>
    <div className="bt-content">
      <p>{done ? '数据已独立保存。下一步重新预演关系、计算字段、视图和看板。' :
        '只列出本区尚未匹配的来源。仅勾选适用于新店的表，复制会包含全部原始明细。原表不改动，后续数据各自维护。'}</p>
      {loading ? <p>正在核对两区表结构…</p> : !error && !visible.length && <p>没有缺少的来源表。</p>}
      {visible.map(t => <div className="bt-item" key={t.key}>
        <label><input type="checkbox" disabled={busy || !!review} checked={tables.includes(t.key)} onChange={e => {
          setTables(e.target.checked ? [...tables, t.key] : tables.filter(k => k !== t.key));
          if (talent === t.key) setTalent('');
        }} /> {t.name}</label>
        <span>{t.rows.toLocaleString()} 行 · {t.columns.length} 列</span>
        <div><details><summary>查看字段</summary><small>{t.columns.join('、')}</small></details>
          {t.talent && tables.includes(t.key) && <label><input type="checkbox" disabled={busy || !!review} checked={talent === t.key}
            onChange={e => setTalent(e.target.checked ? t.key : '')} /> 用此表初始化本区空白达人映射（ID、昵称、视频账号）</label>}</div>
      </div>)}
      {review && <p role="status">{done ? '已复制' : '将新增'} {review.items.length} 张独立原表，共 {review.items.reduce((n, t) => n + t.rows, 0).toLocaleString()} 行。{talent && '含达人映射初始化。'}</p>}
      {error && <div role="alert">{error}</div>}
    </div>
  </AppDialogFrame>;
}
