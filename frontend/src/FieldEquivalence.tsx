import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { createPortal } from 'react-dom';
import { getActiveUserWorkspaceKey, getActiveWorkspaceKey } from './workspaceClient';
import { fetchEquivalences, previewEquivalence, applyEquivalence, exportEquivalence, type Intent, type Pair, type Preview, type Result, type Rule } from './relationshipEvidenceApi';
import type { DashboardDataPayload } from './types';
import type { FieldPair } from './useRelationshipWorkbenchController';
import './styles-field-equivalence.css';

const reportRole = (name: string) => /资金|流水/.test(name) ? '资金流水' : /售后|退款/.test(name) ? '售后明细' : /订单/.test(name) ? '订单明细' : '';
const asMapping = (p: Pair): FieldPair => ({ leftTableKey: p.left.tableKey, leftField: p.left.field, rightTableKey: p.right.tableKey, rightField: p.right.field });
const message = (e: unknown) => e instanceof Error ? e.message : '字段等价请求失败';
function Score({ n }: { n: number }) {
  const hue = 28 + Math.round(Math.max(0, n - 55) * 2.3);
  return <strong className="equivalence-score" style={{ '--score-hue': hue } as CSSProperties}><b>{n}%</b> {n >= 90 ? '高' : n >= 70 ? '中' : '低'}</strong>;
}

export default function FieldEquivalence({ host, payload, onMatch, readOnly }: { host: HTMLElement | null; payload: DashboardDataPayload; onMatch: (p: FieldPair) => void; readOnly: boolean }) {
  const [data, setData] = useState<Result>();
  const [error, setError] = useState('');
  const [selected, select] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState<'pair' | 'history' | 'template'>('pair');
  const [form, setForm] = useState<'publish' | 'remap' | 'bind'>();
  const [rule, setRule] = useState<Rule>();
  const [fields, setFields] = useState<{ tableKey: string; field: string }[]>([]);
  const [review, setReview] = useState<{ intent: Intent; preview: Preview; requestKey: string }>();
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const scope = payload.workspace;
  const owner = scope?.userWorkspaceKey ?? getActiveUserWorkspaceKey();
  const sandbox = scope?.key ?? getActiveWorkspaceKey();
  const headers = { 'X-BI-User-Workspace-Key': owner, 'X-BI-Workspace-Key': sandbox };
  useEffect(() => {
    const cancel = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await fetchEquivalences({ signal: cancel.signal, headers });
        if (!cancel.signal.aborted) setData(result);
        if (!result.progress.dirty && result.progress.done === result.progress.total) return;
      } catch (e) { if (!cancel.signal.aborted) setError(message(e)); }
      if (!cancel.signal.aborted) timer = setTimeout(poll, 3500);
    };
    void poll();
    return () => { cancel.abort(); clearTimeout(timer); };
  }, [owner, sandbox, reload, payload]);
  const visible = data?.pairs.filter((p) => p.status !== '不等价' && [p.left.table, p.left.field, p.right.table, p.right.field].join(' ').toLowerCase().includes(search.trim().toLowerCase())) ?? [];
  const pair = visible.find((p) => p.key === selected) ?? visible[0];
  const modules = payload.config.navigation.filter((m) => m.type === 'table' && m.tableKey && m.tableKey !== '达人映射');
  const reset = () => { setForm(undefined); setReview(undefined); setError(''); };
  const navigate = (next: typeof page) => { reset(); setPage(next); };
  async function inspect(intent: Intent) {
    setBusy(true); setError(''); setReview(undefined);
    try {
      const preview = await previewEquivalence(intent, { headers });
      setReview({ intent, preview, requestKey: crypto.randomUUID() });
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  }
  async function apply() {
    if (!review || busy) return;
    setBusy(true); setError('');
    try {
      await applyEquivalence({ intent: review.intent, token: review.preview.token, requestKey: review.requestKey }, { headers });
      reset(); setReload((v) => v + 1);
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  }
  async function download() {
    try {
      const files = await exportEquivalence(data!.template.revision, { headers });
      const url = URL.createObjectURL(new Blob([JSON.stringify(files, null, 2)], { type: 'application/json' }));
      const link = document.createElement('a'); link.href = url; link.download = `字段等价行业模板-1.0.${data!.template.revision}.json`; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setError(message(e)); }
  }
  const changeRule = (key: keyof Rule, value: string, i?: number) => setRule((old) => old && ({ ...old, [key]: i === undefined ? value : (old[key] as string[]).map((v, j) => j === i ? value : v) }));
  const localFields = (side: number) => {
    const f = fields[side] ?? { tableKey: '', field: '' };
    const change = (next: typeof f) => setFields((values) => values.map((v, i) => side === i ? next : v));
    return <div key={side} className="equivalence-field"><label>{rule && form === 'bind' ? rule.roles[side] : `第 ${side + 1} 张表`}<select value={f.tableKey} onChange={(e) => change({ tableKey: e.target.value, field: '' })}><option value="">选择表</option>{modules.map((m) => <option key={m.tableKey} disabled={fields[1-side]?.tableKey === m.tableKey} value={m.tableKey}>{m.name}</option>)}</select></label>
      <label>本地字段<select value={f.field} onChange={(e) => change({ ...f, field: e.target.value })}><option value="">选择字段</option>{(payload.tableColumns[f.tableKey] ?? []).filter((c) => c !== 'id').map((c) => <option key={c}>{c}</option>)}</select></label></div>;
  };
  const progress = data?.progress;
  const sidebar = <nav className="relationship-navigator equivalence-nav" aria-label="自动识别的字段对">
    <div className="relationship-navigator-head"><input aria-label="搜索字段对" placeholder="搜索表或字段" value={search} onChange={(e) => { reset(); setSearch(e.target.value); setPage('pair'); }} /><small>字段对 · 置信度从高到低</small></div>
    <div className="relationship-navigator-scroll">{visible.map((p) => <button key={p.key} type="button" disabled={busy} aria-pressed={page === 'pair' && p.key === pair?.key} className="equivalence-pair" onClick={() => { navigate('pair'); select(p.key); }}><span>{p.left.table} · {p.left.field}<br />{p.right.table} · {p.right.field}</span><Score n={p.confidence} /></button>)}</div>
    <div className="equivalence-actions"><button type="button" disabled={busy} onClick={() => navigate('history')}>纠错记录</button><button type="button" disabled={busy} onClick={() => navigate('template')}>行业模板</button></div>
  </nav>;
  return <>{host && createPortal(sidebar, host)}<section className="connector-workspace equivalence-page">
    <fieldset className="equivalence-workbench" disabled={busy} aria-busy={busy}>
    <header className="data-workspace-header"><h1>{page === 'history' ? '纠错记录' : page === 'template' ? '行业模板' : '字段等价'}</h1></header>
    <details className="equivalence-progress"><summary>{progress?.status ?? '正在读取分析进度'}　{progress ? `${progress.done} / ${progress.total} 个字段对` : ''}</summary>
      <p>{progress?.checkpoint ? `最近断点　${progress.checkpoint.table}.${progress.checkpoint.field} · 第 ${progress.checkpoint.batches} 批 · 已读取 ${progress.checkpoint.rows} 行` : '等待首批字段。'}{progress?.dirty ? ' · 正在等待核对数据版本' : ''}</p></details>
    {error && <p role="alert">{error}</p>}
    {page === 'pair' && (pair ? <article className="equivalence-card">
      <header><h2>{pair.left.table}.{pair.left.field} ↔ {pair.right.table}.{pair.right.field}</h2><Score n={pair.confidence} /></header>
      <p>{pair.status} · {pair.eligible ? '可用于匹配建议' : '候选'}　名称相似度 {pair.nameScore}%</p>
      <h3>值重合证据</h3><p>{pair.sampled ? '哈希抽样' : '全量'} · 非空去重 · 共有 {pair.shared} 个值</p>
      <div className="equivalence-evidence">{[pair.left, pair.right].map((f, i) => <div key={f.tableKey}><small>{f.table}侧覆盖率</small><strong>{(pair.coverage[i] * 100).toFixed(1)}%</strong><span>{pair.shared} / {pair.distinct[i]} 个不同值</span><span>非空 {pair.nonempty[i]} / {pair.rows[i]} 行</span><span>{f.kind} · {f.grain || '粒度待识别'}</span></div>)}</div>
      {pair.reasons.length > 0 && <p>{pair.reasons.join(' · ')}</p>}
      {!readOnly && <div className="equivalence-actions"><button type="button" className="primary" onClick={() => onMatch(asMapping(pair))}>用作匹配</button>
        <button type="button" onClick={() => { reset(); select(pair.key); setForm('remap'); setFields([pair.left, pair.right]); }}>纠错</button>
        <button type="button" onClick={() => { reset(); select(pair.key); setForm('publish'); setRule({ platform: '', meaning: pair.left.field, grain: pair.left.grain || '', kind: pair.left.kind, roles: [reportRole(pair.left.table), reportRole(pair.right.table)], aliases: [pair.left.field, pair.right.field] }); }}>确认并加入行业模板</button></div>}
    </article> : <p>{data && !progress?.dirty && progress?.done === progress?.total ? '没有符合条件的字段对。' : '空闲分析完成字段对后，证据会自动出现在这里。'}</p>)}
    {page === 'history' && <article className="equivalence-card">{!data?.history.length && <p>暂无人工纠错记录。</p>}{data?.history.map((h) => <div key={h.key}><strong>{h.label}</strong><p>{h.action === 'reject' ? '标为不等价' : '改配为 ' + h.fields?.map((f) => (modules.find((m) => m.tableKey === f.tableKey)?.name ?? f.tableKey) + '.' + f.field).join(' ↔ ')} · {new Date(h.time).toLocaleString()}</p>{h.undone ? <span>已撤销</span> : !readOnly && <button type="button" onClick={() => void inspect({ action: 'undo', key: h.key })}>撤销纠错</button>}</div>)}</article>}
    {page === 'template' && <article className="equivalence-card"><header><h2>字段等价行业模板</h2><span>{data?.template.revision ? 'v1.0.' + data.template.revision : '尚无版本'}</span></header>
      <div className="equivalence-actions"><button type="button" disabled={!data?.template.revision} onClick={() => void download()}>导出模板</button>{!readOnly && <button type="button" onClick={() => fileInput.current?.click()}>导入模板</button>}</div>
      <input type="file" hidden accept=".json" ref={fileInput} onChange={async (e) => { const file = e.target.files?.[0]; e.target.value = ''; if (file) try { if (file.size > 512000) throw Error('模板文件过大'); await inspect({ action: 'import', files: JSON.parse(await file.text()) }); } catch (err) { setError(message(err)); } }} />
      {data?.template.rules.map((r, i) => <div className="equivalence-rule" key={i}><strong>{r.meaning} · {r.platform}</strong><p>{r.roles[0]}.{r.aliases[0]} ↔ {r.roles[1]}.{r.aliases[1]} · {r.grain} · {r.kind}</p>{!readOnly && <button type="button" onClick={() => { reset(); setForm('bind'); setRule(r); setFields([{ tableKey: '', field: '' }, { tableKey: '', field: '' }]); }}>绑定本地字段</button>}</div>)}</article>}
    {form && !review && !readOnly && <section className="equivalence-card"><h2>{form === 'publish' ? '白名单条目预览' : form === 'remap' ? '纠正字段对应' : '绑定本地字段'}</h2>
      {form === 'publish' && rule && <div className="equivalence-form">{([['platform', '平台'], ['meaning', '字段语义'], ['grain', '业务粒度']] as const).map(([key, title]) => <label key={key}>{title}<input value={rule[key]} onChange={(e) => changeRule(key, e.target.value)} /></label>)}<label>字段类型<select value={rule.kind} onChange={(e) => changeRule('kind', e.target.value)}>{['标识','文本','数值','时间'].map((v) => <option key={v} value={v}>{v === '标识' ? '编号' : v}</option>)}</select></label>
        {([['roles','报表角色'],['aliases','字段别名']] as const).flatMap(([key, title]) => rule[key].map((v, i) => <label key={key+i}>{title} {i+1}<input value={v} onChange={(e) => changeRule(key, e.target.value, i)} /></label>))}</div>}
      {form !== 'publish' && [0,1].map(localFields)}<div className="equivalence-actions"><button type="button" disabled={busy} onClick={() => void inspect({ action: form, ...(form !== 'bind' && pair ? { key: pair.key, revision: pair.revision } : {}), ...(form !== 'remap' ? { rule } : {}), ...(form !== 'publish' ? { fields: fields.map(({ tableKey,field }) => ({ tableKey,field })) } : {}) })}>预览{form === 'publish' ? '入包' : form === 'bind' ? '绑定' : '改配'}</button>
      {form === 'remap' && pair && <button type="button" disabled={busy} onClick={() => void inspect({ action: 'reject', key: pair.key, revision: pair.revision })}>标为不等价</button>}<button type="button" onClick={reset}>返回</button></div></section>}
    {review && !readOnly && <section className="equivalence-card" aria-label="确认变更"><h2>确认本次变更</h2><p>{({ publish:'加入行业模板白名单', import:'启用导入模板', bind:'绑定本地字段', undo:'撤销本次纠错', reject:'将这组字段标为不等价', remap:'改配字段并保留纠错记录' } as Record<string,string>)[review.intent.action]}</p>
      {review.intent.rule && <p>{review.intent.rule.platform} · {review.intent.rule.roles.join(' ↔ ')} · {review.intent.rule.aliases.join(' ↔ ')} · {review.intent.rule.grain}</p>}
      {review.intent.fields && <p>{review.intent.fields.map((f) => (modules.find((m) => m.tableKey === f.tableKey)?.name ?? f.tableKey) + '.' + f.field).join(' ↔ ')}</p>}
      {['publish','import'].includes(review.intent.action) && <p>模板 v1.0.{review.preview.nextRevision} · {review.preview.rules.length} 条白名单</p>}
      {review.intent.action === 'import' && review.preview.rules.map((r, i) => <p key={i}>{r.platform} · {r.roles.join(' ↔ ')} · {r.aliases.join(' ↔ ')} · {r.grain}</p>)}
      <div className="equivalence-actions"><button type="button" className="primary" disabled={busy} onClick={() => void apply()}>确认{review.intent.action === 'publish' ? '入白名单' : '应用'}</button><button type="button" disabled={busy} onClick={reset}>取消</button></div></section>}
  </fieldset></section></>;
}
