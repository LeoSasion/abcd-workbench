import { lazy, Suspense, useEffect, useState } from 'react';
import Button from './Button';
import AuxiliaryTablesDialog from './AuxiliaryTablesDialog';
import { AppDialogFrame } from './AppDialogFrame';
import { templateVersions, previewBusinessTemplate, applyBusinessTemplate, type Report, type TemplateIntent } from './businessTemplateApi';
import type { WorkspaceInfo } from './types';
import './styles-business-template.css';

const Coverage = lazy(() => import('./TemplateCoverage'));

export default function BusinessTemplateDialog({ workspace, choices, refresh, close }: {
  workspace: WorkspaceInfo; choices: WorkspaceInfo[]; refresh: () => Promise<void>; close: () => void;
}) {
  const others = choices.filter(item => item.userWorkspaceKey === workspace.userWorkspaceKey && item.key !== workspace.key && item.status === 'active');
  const [auxiliary, setAuxiliary] = useState(false);
  const [repair, setRepair] = useState(false);
  const [publish, setPublish] = useState(false);
  const [source, setSource] = useState(others[0]?.key || '');
  const [version, setVersion] = useState(0);
  const [head, setHead] = useState(0);
  const [preview, setPreview] = useState<{ report: Report; requestKey: string }>();
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState('');
  const reset = () => { setRepair(false); setVersion(0); setHead(0); setError(''); setPreview(undefined); };
  const entry = publish ? workspace.key : source;
  const mode = publish ? 'publish' : 'copy';
  const intent: TemplateIntent = { mode, source: entry, version, ...(!publish && !version && repair ? {repairSettlement:true as const} : {}) };
  const scope = { 'X-BI-User-Workspace-Key': workspace.userWorkspaceKey, 'X-BI-Workspace-Key': workspace.key };
  useEffect(() => {
    if (!entry) return;
    const controller = new AbortController();
    void templateVersions({ mode, source: entry, version: 0 },
      { headers: scope, signal: controller.signal }).then(data => {
        if (!controller.signal.aborted) setHead(data.head);
      }).catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, [entry, mode, workspace.key, workspace.userWorkspaceKey]);
  async function run() {
    if (busy || done) return;
    setError(''); setBusy(true);
    try {
      if (!preview) {
        const report = await previewBusinessTemplate(intent, { headers: scope });
        setPreview({ report, requestKey: crypto.randomUUID() });
      } else {
        const receipt = await applyBusinessTemplate(intent, preview.report.token, preview.requestKey, { headers: scope });
        if (!receipt.committed) throw new Error('未获得保存回执');
        if (receipt.report) setPreview({ ...preview, report: { ...preview.report, ...receipt.report } });
        setDone(true);
        try { await refresh(); } catch { setError('已保存，请刷新页面查看最新配置。'); }
      }
    } catch (e) { setError(e instanceof Error ? e.message : '操作失败，请重新预演'); }
    finally { setBusy(false); }
  }
  const origin = others.find(x => x.key === entry);
  if (auxiliary && origin) return <AuxiliaryTablesDialog origin={origin} workspace={workspace} close={close}
    back={() => setAuxiliary(false)} refresh={refresh} />;
  const report = preview?.report;
  const c = report?.counts;
  const skipped = report?.entries.filter(x => x.reason).length;
  return <AppDialogFrame modalClassName="business-template" ariaLabel="业务模板" eyebrow={'目标工作区 · ' + workspace.name}
    title={publish ? '发布工作区经验包' : '套用业务模板'} onClose={close} busy={busy}
    actions={done ? <Button theme="solid" onClick={close}>完成</Button> : <>
      <Button disabled={busy} onClick={() => { if (preview) { setPreview(undefined); setError(''); } else close(); }}>{preview ? '重新选择' : '取消'}</Button>
      <Button theme="solid" loading={busy} disabled={busy || !entry || !!c && !Object.values(c).some(Boolean)}
        onClick={() => void run()}>{busy ? '正在核对…' : !preview ? '预演并核对' : publish ? '确认发布此版本' : '确认新增可用配置'}</Button></>}>
    <div className="bt-content">
      <fieldset disabled={busy || !!preview} className="bt-options">
        <div>{['从其他工作区套用', '发布本区经验'].map((label,i) =>
          <button key={label} type="button" aria-pressed={publish === !!i} onClick={() => { reset(); setPublish(!!i); }}>{label}</button>)}</div>
        {publish ? <p>将通过复验的关系和可复用公式保存为本区第 {head + 1} 版。字段别名同步加入行业模板。仅同一用户工作区的所有者可选择该版本。</p>
          : others.length ? <>
            <label>来源<select value={source} onChange={e => { reset(); setSource(e.target.value); }}>
              {others.map(item => <option key={item.key} value={item.key}>{item.name}</option>)}</select></label>
            <label>复用范围<select value={version} onChange={e => {setRepair(false); setVersion(Number(e.target.value));}}>
              <option value={0}>当前配置 · 含视图和看板</option>
              {Array.from({ length: head }, (_,i) => <option key={i} value={head-i}>经验包 v{head-i} · 关系和公式</option>)}
            </select></label></> : <p>还没有其他可用工作区。可先发布本区经验，再在新工作区套用。</p>}
        {!publish && !version && origin && <label><input type="checkbox" checked={repair}
          onChange={e=>setRepair(e.target.checked)}/> 旧资金与售后关系放大行数时，另行预演店铺与四项交易编号核验</label>}
      </fieldset>
      {origin && !preview && !version && <Button disabled={busy} onClick={() => setAuxiliary(true)}>复用辅助表</Button>}
      {!publish && !done && <p>按字段结构自动匹配，在本区重新验证。仅新增，不覆盖已有配置，不复制原表或旧搜索。请核实店铺、日期和达人筛选。</p>}
      {error && <div role="alert">{error}</div>}
      {done && <strong role="status">{publish ? '已发布经验包 v' + report?.version : '已新增下列可用配置'}，跳过 {skipped} 项。</strong>}
      {c && report && <>
        {!publish && <strong>{done ? '本次已新增' : '本次可新增'}</strong>}
        <div className="bt-totals">{[[c.formulas,'计算字段'],[c.relations,'关系'],...(publish ? [[report.aliases,'字段别名']] : [[c.views,'视图'],[c.boards,'看板'],[c.widgets,'组件']])].map(([n,k]) =>
          <div key={k}><b>{n}</b>{k}</div>)}</div>
        {!publish ? <Suspense fallback={<p>正在整理复现明细…</p>}>
          <Coverage report={report} version={version} done={done} from={origin?.name || entry} to={workspace.name} />
        </Suspense> : report.entries.map((x,i)=><div className="bt-item" key={i}>
          <b data-state={x.reason ? 'stop' : 'ok'}>{x.kind} · {x.reason ? '跳过' : '通过'}</b>
          <span>{x.name}</span><small>{x.reason || x.detail}</small></div>)}
      </>}
    </div>
  </AppDialogFrame>;
}
