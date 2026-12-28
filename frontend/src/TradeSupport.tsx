import { useEffect, useRef, useState } from 'react';
import { ApiResponseError } from './apiErrors';
import Button from './Button';
import { createOperationKey, requestOperationCancel } from './operationApi';
import { uploadImportFile } from './importApi';
import { downloadCsv } from './fileDownload';
import { shopLabel, type Review } from './tradeReviewApi';
import { GapCounts, RefundBalance, money, n } from './TradeLedger';
import { applyTradeAdjustment, exportGaps, listTradeEvidence, previewTradeAdjustment,
  type Alias, type Decision, type Evidence, type Filters, type Intent, type ListKind, type Options, type TradeScope } from './tradeSupportApi';
import './styles-trade-support.css';

type Props = TradeScope & {
  kind:ListKind; readOnly:boolean; report:Review;
  gaps?:Filters; onGaps:(filters:Filters)=>void;
  onExpired:(message:string)=>void;
  onTask:(work?:{label:string;stop?:()=>void})=>void; onSaved:(message:string)=>void;
};
const span = (a:string,b:string)=>a && b && a!==b ? a+' 至 '+b : a || b || '无日期';
const reasons:Record<string,string> = {add:'可补入',native:'当期已有',existing:'历史池已有',duplicate:'文件内重复',
  invalid:'编号或日期无效',conflict:'证据冲突',unrelated:'不在缺单范围',retire:'将停用'};
const issues:Record<string,string> = {invalid:'关键编号或日期无效',versions:'同店同一子单有多个版本',
  child:'子单已在另一张当期主单',stored:'与历史池记录冲突',identity:'主单号或商品不同',sku:'商家编码不一致',
  date:'下单晚于申请或与资金日期不同'};
const template = '主订单编号 子订单编号 商品ID 商家编码 订单提交时间'.split(' ');

function Confirm({decision,back,submit}:{decision:Decision;back:()=>void;submit:()=>void}) {
  const {intent,impact}=decision;
  const retiring=intent.action==='retire';
  const direction=retiring?1:-1;
  const title='alias' in impact ? impact.name?'确认使用别名':'确认撤销别名':retiring?'确认停用批次':'确认补入历史池';
  return <section className="ts-confirm">
    <strong>变更预演 · 尚未保存</strong>
    {'alias' in impact ? <>
      <h3>{shopLabel(impact.alias.shop)} · 达人 ID {impact.alias.hid}</h3>
      <div className="ts-impact">{impact.alias.chosen || '待核实'} → {impact.name || '撤销人工选择'}</div>
      <p>涉及 {n(impact.alias.orders)} 行订单、{n(impact.alias.funds)} 行资金。仅对选定的订单和资金表生效。
        {impact.name?'出现新的原名后需重新核实。':'恢复按映射和唯一原名核对。'}</p>
    </> : <>
      <h3>{impact.filename}{intent.action==='retire'?' · '+intent.batch.slice(0,8):''}</h3>
      <div className="ts-tags">{Object.entries(reasons).map(([key,label])=>impact.counts[key]?
        <span key={key} data-kind={key}>{label} {n(impact.counts[key])} 行</span>:null)}</div>
      <div className="ts-impact">{retiring?'退回待查':'可归入历史订单'} {n(impact.rows)} 笔退款 · {money(impact.fen)} 元</div>
      <p>全部缺单退款将从 {n(impact.beforeRows)} 笔变为 {n(impact.beforeRows+direction*impact.rows)} 笔，
        缺单金额从 {money(impact.beforeFen)} 元变为 {money(impact.beforeFen+direction*impact.fen)} 元。其他待核原因不变。</p>
      {impact.invalid>0 && <p role="alert">其中 {impact.invalid} 笔金额无效，只计笔数。</p>}
      {impact.examples.length>0 && <details open><summary>跳过记录示例 · 最多 5 行</summary>
        {impact.examples.map(x=><p key={x.row}>数据行 {x.row}　{x.shop ? shopLabel(x.shop) : '缺店铺'} / {x.parent || '缺主单'} / {x.line || '缺子单'}　{issues[x.reason]}</p>)}</details>}
      <p>{retiring?'停用后保留批次记录，重新启用需重新补录。':'仅保存匹配缺单的订单索引，其他行不写入。'}
        历史池与所选订单表绑定。当期销售额、视图和仪表盘保持不变。</p>
    </>}
    <div className="ts-row"><Button onClick={back}>返回</Button>
      {impact.canApply ? <><Button theme="solid" type={retiring?'danger':'primary'} onClick={submit}>{title}</Button>
        <small>预演 15 分钟内有效</small></> : <b>没有可补录的订单</b>}</div>
  </section>;
}

function Names({item:a,choose}:{item:Alias;choose?:(intent:Intent)=>void}) {
  const pick=(name:string)=>choose?.({action:'alias',shop:a.shop,hid:a.hid,name});
  return <details className="ts-alias">
    <summary>{shopLabel(a.shop)}　达人 ID {a.hid}　<span>{a.names.length} 个原名 · 订单 {n(a.orders)} 行 · 资金 {n(a.funds)} 行</span>
      <b>{a.official?'已有映射 · '+a.official:a.active?'已确认 · '+a.chosen:a.chosen?'需复核 · '+a.chosen:'待核实'}</b></summary>
    <table><thead><tr><th>原名</th><th>出现的下单日期</th><th>订单行</th><th>资金行</th><th>本店显示名</th></tr></thead>
      <tbody>{a.names.map(v=><tr key={v.name}><td>{v.name}</td><td>{span(v.first,v.last)}</td><td>{n(v.orders)}</td><td>{n(v.funds)}</td>
        <td>{a.active && a.chosen===v.name?'已选用':choose && !a.official && a.names.length>1?
          <Button size="small" onClick={()=>pick(v.name)}>选用「{v.name}」</Button>:'—'}</td></tr>)}</tbody></table>
    {choose && a.chosen && <Button onClick={()=>pick('')}>撤销别名</Button>}
  </details>;
}

export default function TradeSupport({kind:initial,readOnly,review,headers,scope,report:{shopFields,refunds,missing},gaps={},onGaps,onTask,onSaved,onExpired}:Props) {
  const [data,setData]=useState<Evidence>();
  const kind=data?.kind??initial;
  const [draft,setDraft]=useState(gaps);
  const [filters,setFilters]=useState(gaps);
  const [decision,setDecision]=useState<Decision>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(true);
  const fileInput=useRef<HTMLInputElement>(null);
  const active=useRef<AbortController|null>(null);
  const months=missing?.map(m=>m.month)??[];
  const search=useRef<HTMLInputElement>(null);
  const trigger=useRef<Element|null>(null);
  useEffect(()=>{
    const el=trigger.current;
    if (!busy && kind==='gaps' && document.activeElement===document.body)
      (el instanceof HTMLElement && el.isConnected && el.matches(':enabled')?el:search.current)?.focus();
  },[busy,kind]);
  const total=data ? data.kind==='gaps'?data.orders:data.total:0;
  const pages=data?Math.ceil(total/data.pageSize):0;
  const changed=!!data && (['search','priority','month'] as const).some(k=>(draft[k]||'')!==(filters[k]||''));
  const monthOptions=filters.month && !months.includes(filters.month) ? [filters.month,...months] : months;

  async function job(run:(step:(label:string,mode?:'upload'|'commit')=>Required<Options>)=>Promise<void>, stalePrefix='') {
    if (active.current) return;
    trigger.current=document.activeElement;
    const controller=new AbortController();
    active.current=controller;
    setBusy(true);setError('');
    function step(label:string,mode?:'upload'|'commit') {
      const operationKey=createOperationKey('trade');
      const stop=mode==='upload'?()=>controller.abort():()=>void requestOperationCancel(operationKey,scope)
        .catch(()=>setError('停止请求未确认，请等待操作结果。'));
      onTask({label,stop:mode==='commit'?undefined:stop});
      return {operationKey,signal:controller.signal,headers};
    }
    try { await run(step); }
    catch(e) {
      if (e instanceof ApiResponseError && e.code==='TRADE_REVIEW_CHANGED') onExpired(stalePrefix+e.message);
      else setError(controller.signal.aborted?'已停止上传':e instanceof Error?e.message:'操作未完成，请重试。');
    }
    finally {active.current=null;setBusy(false);onTask();}
  }
  function load(next:Filters,requested=kind) {
    void job(async step=>{
      if (requested==='gaps') onGaps({...next,page:1});
      const result=await listTradeEvidence(review,requested,next,step('正在核对清单…'));
      setData(result);setFilters(next);setDraft(next);
    });
  }
  useEffect(()=>{
    const id=window.setTimeout(()=>load(filters),0);
    return ()=>{window.clearTimeout(id);active.current?.abort();};
  },[]);
  function preview(source:File|Intent) {
    void job(async step=>{
      const intent:Intent=source instanceof File ? {action:'supplement',
        uploadToken:(await uploadImportFile(source,step('正在暂存订单文件…','upload'))).upload.uploadToken}:source;
      const result=await previewTradeAdjustment(review,intent,step('正在核实变更影响…'));
      setDecision({...result,intent,requestKey:createOperationKey('trade-save')});
    });
  }
  function save() {
    if (!decision) return;
    void job(async step=>{
      const receipt=await applyTradeAdjustment(review,decision,step('正在核对并保存…','commit'));
      if (!receipt.committed) throw new Error('未收到保存回执，请用同一次预演重试。');
      onSaved(receipt.replayed?'本次变更已保存，未重复写入':decision.intent.action==='alias'?'主播别名已更新':'历史订单池已更新');
    });
  }
  return <fieldset className="ts-panel" disabled={busy}>
    {error && <p role="alert">{error}</p>}
    {refunds && kind!=='aliases' && <RefundBalance refunds={refunds}/>}
    {decision ? <Confirm decision={decision} back={()=>{setDecision(undefined);setError('');}} submit={save}/> : <>
      {initial==='batches' && <div className="tr-switch">
        <button type="button" aria-pressed={kind==='batches'} onClick={()=>load({},'batches')}>补录批次</button>
        <button type="button" aria-pressed={kind==='records'} onClick={()=>load({},'records')}>已补订单</button></div>}
      {kind==='gaps' && <p>仅列同店缺主单的成功退款，按子单归因。下单日期只取店铺、主单、子单、商品均匹配且日期唯一的资金流水。</p>}
      {kind==='aliases' && <p>展开同店、同一达人 ID 的原名，选择核对时使用的名称。正式映射优先，0 号标签不参与。只影响本组订单与资金表，不改达人管理。</p>}
      {kind!=='batches' && <form className="ts-row" onSubmit={e=>{e.preventDefault();load({...draft,page:1});}}>
        <input ref={search} type="search" aria-label="搜索清单" value={draft.search??''} maxLength={200}
          placeholder={kind==='records'?'店铺、主单、子单或批次号':kind==='gaps'?'店铺或主订单号':'店铺、达人 ID 或原名'} onChange={e=>setDraft({...draft,search:e.target.value})}/>
        {kind==='gaps' && <>
          {monthOptions.length>0 && <select value={draft.month??''} aria-label="申请月份" onChange={e=>setDraft({...draft,month:e.target.value})}>
            <option value="">全部申请月份</option>{monthOptions.map(m=><option key={m}>{m}</option>)}</select>}
          <select aria-label="日期线索" value={draft.priority??''} onChange={e=>setDraft({...draft,priority:e.target.value})}>
            <option value="">全部线索</option><option value="outside">下单日期超出订单期</option>
            <option value="early">订单期前已申请</option><option value="unknown">其余待查</option></select></>}
        <Button htmlType="submit" theme="solid">查询</Button><Button onClick={()=>load({})}>重置</Button>
        {kind==='gaps' && !readOnly && <Button disabled={!total || changed}
          onClick={()=>void job(step=>exportGaps(review,filters,step('正在生成两张清单…')),'清单未导出。')}>导出全部筛选结果</Button>}
      </form>}
      {changed && <p>筛选条件已修改，点击查询后更新下方结果。</p>}
      {kind==='batches' && <div className="ts-upload">
        <strong>跨期补录 · 仅参与经营核对</strong>
        <p>上传平台导出的真实订单。仅收录同店、主单、子单和商品一致的缺单行。当期主单优先，不计入当期销售额。</p>
        {!shopFields.length ? <p role="alert">订单与售后的平台或店铺识别字段不一致，核对原表后再补录。</p>
          : !readOnly && <><div className="ts-row">
          <input hidden ref={fileInput} type="file" accept=".csv,.xlsx" onChange={e=>{
            const file=e.target.files?.[0];e.target.value='';if(file) preview(file);
          }}/>
          <Button theme="solid" onClick={()=>fileInput.current?.click()}>选择文件并预演</Button>
          <Button onClick={()=>downloadCsv('历史订单空白模板',[...shopFields,...template],[])}>下载空白模板</Button><span>CSV / XLSX 首张工作表</span></div>
          <p>必填{shopFields.join('、')}、主订单编号、子订单编号及商品ID。编号按文本填写，保留前导零。可附商家编码、订单提交时间。</p></>}
      </div>}
      {data?.kind==='gaps' && <>
        <GapCounts data={data}/>
        {total>0 && <table><thead><tr><th>店铺 / 主订单号</th><th>申请日期</th><th>下单日期线索</th><th>退款笔数</th><th>金额（元）</th></tr></thead>
          <tbody>{data.items.map(r=><tr key={JSON.stringify([r.shop,r.parent])}><td>{shopLabel(r.shop)} · {r.parent}{!!r.noLine && <small>缺子单号 {r.noLine} 笔</small>}</td>
            <td>{span(r.dates[0],r.dates[1])}</td><td>{span(r.dates[2],r.dates[3])}
              {!!r.outside && <small>超出订单期 {r.outside} 笔</small>}{!!r.early && <small>订单期前申请 {r.early} 笔</small>}</td>
            <td>{r.rows}</td><td>{money(r.fen)}{!!r.invalid && <small>无效 {r.invalid} 笔</small>}</td></tr>)}</tbody></table>}
        {total>0 && <p>取得原始订单后，到「历史订单池」预演补录。{!readOnly && '导出包含符合条件的全部主单及明细，单次最多 10 万笔。'}</p>}
      </>}
      {data?.kind==='batches' && total>0 && <table><thead><tr><th>文件 / 批次</th><th>保存时间</th><th>收录行</th><th>当前命中</th><th>退款（元）</th><th>状态</th></tr></thead>
        <tbody>{data.items.map(r=><tr key={r.batch}><td>{r.filename}<small>{r.batch.slice(0,8)}</small></td>
          <td>{r.created}</td><td>{r.added}</td><td>{r.rows} 笔</td><td>{money(r.fen)}</td>
          <td>{!r.active?'已停用':readOnly?'生效中':<Button onClick={()=>preview({action:'retire',batch:r.batch})}>预演停用</Button>}</td></tr>)}</tbody></table>}
      {data?.kind==='records' && total>0 && <table><thead><tr><th>店铺 / 主单</th><th>子单</th>
        <th>商品 ID / 商家编码</th><th>下单日期</th><th>批次</th><th>当前核对</th></tr></thead>
        <tbody>{data.items.map(r=><tr key={JSON.stringify([r.shop,r.line])}>
          <td>{shopLabel(r.shop)}<small>{r.parent}</small></td><td>{r.line}</td><td>{r.product}<small>{r.sku}</small></td>
          <td>{r.date||'—'}</td><td>{r.batch.slice(0,8)}</td><td>{r.native?'当期主单已接管':
            r.rows?r.rows+' 笔 · '+money(r.fen)+' 元':'未命中退款'}{!!r.invalid && <small>无效 {r.invalid} 笔</small>}</td>
        </tr>)}</tbody></table>}
      {data?.kind==='aliases' && data.items.map(a=><Names key={JSON.stringify([a.shop,a.hid])} item={a} choose={readOnly?undefined:preview}/>)}
      {data && !total && <div className="ts-empty">{kind==='gaps'?'当前范围没有待补主单':kind==='batches'?'尚无补录批次':kind==='records'?'未找到生效中的历史订单':'没有符合条件的别名或名称冲突'}</div>}
      {data && pages>1 && <div className="ts-row"><span>共 {n(total)} 项 · 第 {data.page} / {pages} 页</span>
        <Button disabled={changed || data.page<=1} onClick={()=>load({...filters,page:data.page-1})}>上一页</Button>
        <Button disabled={changed || data.page>=pages} onClick={()=>load({...filters,page:data.page+1})}>下一页</Button></div>}
      {error && !data && <Button onClick={()=>load(filters)}>重试</Button>}
    </>}
  </fieldset>;
}
