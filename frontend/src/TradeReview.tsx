import { lazy, Suspense, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import { hasShopId } from './apparelModel';
import { runTradeReview, shopLabel, type Review } from './tradeReviewApi';
import { LedgerTable, money, n, pct } from './TradeLedger';
import type { Filters } from './tradeSupportApi';
import { createOperationKey, requestOperationCancel } from './operationApi';
import type { DashboardDataPayload, WorkspaceInfo } from './types';
import './styles-trade-review.css';

const TradeSupport = lazy(()=>import('./TradeSupport'));
const lists = ['gaps','batches','aliases'] as const;
const roles = [
  ['orders','订单','主订单编号 子订单编号 商品ID 商家编码 达人ID 达人昵称'],
  ['sales','售后','售后单号 订单号 商品单号 商品ID 商家编码 售后状态 退商品金额（元）'],
  ['funds','资金','售后编号 订单号 子订单号 商品ID 动账方向 动账金额 达人ID 达人名称'],
] as const;
const flow: Record<string,string> = { exact:'五项一致', missing:'店铺或订单字段缺失', noTicket:'无售后编号',
  notFound:'同店无对应售后单', duplicate:'同店售后单重复', conflict:'同号但交易字段冲突', orderCode:'未命中且编号与订单号相同' };
const refunds: Record<string,string> = { primary:'原复合键命中', line:'由唯一子订单补齐', resolved:'由子订单消除歧义',
  sku:'商家编码冲突', late:'订单提交晚于申请', scope:'平台或店铺识别字段不一致',
  history:'跨期 · 已核实历史订单', missing:'店铺、主订单或商品缺失', noTicket:'缺售后单号', duplicate:'重复售后单待核', noParent:'同店缺少主订单',
  conflict:'子订单与原匹配冲突', ambiguous:'匹配多个订单行', noItem:'同一主单内无对应商品行' };
const channels: Record<string,string> = { mapped:'管理表已映射', zero:'已维护的 0 号标签', observed:'同店同 ID 唯一原名',
  orderMap:'唯一订单对应的已维护主播', orderRaw:'唯一订单对应的原名', orderZero:'唯一订单的 0 号标签',
  alias:'已确认的同店别名', orderAlias:'唯一订单对应的同店别名',
  conflict:'同一 ID 多个原名，待核', noID:'无可用 ID', unnamed:'有 ID 无名称' };

function Cards({ items }: {items: [string,string,string][]}) {
  return <div className="tr-cards">{items.map(([title,value,hint]) =>
    <div key={title}><span>{title}</span><b>{value}</b><small>{hint}</small></div>)}</div>;
}

function Results({ data,tab }: {data:Review;tab:number}) {
  const [isOrder,setOrder] = useState(true);
  const {settlements:s,refunds:r,missing} = data;
  const h = isOrder ? data.hosts?.orders : data.hosts?.funds;
  return <>
    {tab===0 && s && <>
      <Cards items={[
        ['资金净额（元）',money(s.fen),n(s.rows)+' 笔流水'],
        ['匹配流水',n(s.matched),pct(s.matched,s.rows)+' · '+n(s.tickets)+' 张售后单'],
        ['命中单的成功退款（元）',money(s.refund),n(s.multiple)+' 张对应多笔流水，已按单去重'],
      ]}/>
      {s.refundFlows && <div>退款场景命中 <b>{pct(s.refundFlows.matched,s.refundFlows.rows)}</b>　
        {n(s.refundFlows.matched)} / {n(s.refundFlows.rows)} 笔 · 仅统计动账场景以“退款”开头的流水</div>}
      <p>店铺、售后编号、主订单、子订单与商品 ID 必须全部一致。资金净额包含多种收支，不能直接与商品退款相减。</p>
      {s.badRefund>0 && <p role="alert">{s.badRefund} 笔退款金额无效，已排除。</p>}
      <LedgerTable data={s} labels={flow} title="动账净额"/>
    </>}
    {tab===1 && r && <>
      <Cards items={[
        ['退款成功（元）',money(r.fen),n(r.rows)+' 条售后记录'],
        ['归入订单（元）',money(r.assigned),'子单补齐 '+money(r.additional)+' · 历史 '+money(r.historical)+' 元'],
        ['待核退款（元）',money(r.unassigned),'单列待核，不修改原看板'],
      ]}/>
      <p>仅计末项为“退款成功”的退商品金额。同店先核对主单、商品和商家编码，再按唯一子单补查。编码冲突、子单重复或提交晚于申请均待核。</p>
      <LedgerTable data={r} labels={refunds} title="退款"/>
      {missing?.length ? <details open><summary>缺主订单 · 按售后申请月份排查</summary>
        <table><thead><tr><th>申请月份</th><th>行数</th><th>金额（元）</th><th>下单日期可核（笔）</th><th>超出订单范围（笔）</th></tr></thead>
          <tbody>{missing.map(m=><tr key={m.month}><td>{m.month}</td><td>{n(m.rows)}</td><td>{money(m.fen)}</td>
            <td>{n(m.dated)}</td><td>{n(m.outside)}</td></tr>)}</tbody></table>
        <p>同店资金流水的唯一下单日期在订单范围外的有 {n(missing.reduce((a,m)=>a+m.outside,0))} 笔，
          合计 {money(missing.reduce((a,m)=>a+m.outsideFen,0))} 元。另有 {n(missing.reduce((a,m)=>a+m.early,0))} 笔无唯一下单日期，
          但在首笔订单前已申请售后，合计 {money(missing.reduce((a,m)=>a+m.earlyFen,0))} 元。日期仅作查找线索。</p></details> : null}
    </>}
    {tab===2 && h && <>
      <div className="tr-switch">{['订单表','资金表'].map((name,i) =>
        <button type="button" key={name} aria-pressed={isOrder===(i===0)} onClick={()=>setOrder(i===0)}>{name}</button>)}</div>
      <Cards items={[
        ['原标签覆盖',pct(h.base,h.rows),n(h.base)+' / '+n(h.rows)+' 行'],
        ['核对后标签覆盖',pct(h.named,h.rows),'补齐 '+n(h.added)+' 行，含 0 号标签'],
        ['可识别主播覆盖',pct(h.people,h.rows),n(h.people)+' 行 · 排除 0 号标签'],
      ]}/>
      <p>已维护映射优先，再用已确认别名或同店同 ID 唯一原名。资金缺 ID 时核对唯一订单行。多名冲突可在「主播别名」核实，原公式不变。</p>
      <table><thead><tr><th>识别依据</th><th>行数</th><th>占比</th></tr></thead>
        <tbody>{Object.keys(channels).filter(k=>h.counts[k]).map(k=><tr key={k}><td>{channels[k]}</td><td>{n(h.counts[k])}</td><td>{pct(h.counts[k],h.rows)}</td></tr>)}</tbody></table>
      <details><summary>已识别 {n(h.groups)} 组店铺与主播 ID · 查看前十组</summary>
        <table><thead><tr><th>店铺</th><th>名称</th><th>ID 末位</th><th>依据</th><th>行数</th><th>其中借助订单</th></tr></thead>
        <tbody>{h.leaders.map((l,i)=><tr key={i}><td>{shopLabel(l.shop)}</td><td>{l.name}</td><td>{l.suffix}</td>
          <td>{l.kind}</td><td>{n(l.rows)}</td><td>{n(l.viaOrder)}</td></tr>)}</tbody></table></details>
    </>}
  </>;
}

export default function TradeReview({payload,workspace,readOnly,close,initial}:{
  initial?: Record<string,string>;
  payload:DashboardDataPayload;workspace:WorkspaceInfo;readOnly:boolean;close:()=>void;
}) {
  const choices = roles.map(([, ,fields])=>payload.config.navigation.filter(m=>{
    const cols = payload.tableColumns[m.tableKey];
    return cols && (cols.includes('店铺标记') || hasShopId(cols)) && fields.split(' ').every(f=>cols.includes(f));
  }));
  const [keys,setKeys] = useState(()=>choices.map((list,i)=> initial
    ? list.find(m=>m.tableKey===initial[roles[i][0]])?.tableKey ?? '' : list.length===1?list[0].tableKey:''));
  const [busy,setBusy] = useState('');
  const [task,setTask] = useState<{label:string;stop?:()=>void}>();
  const [tab,select] = useState(0);
  const [gaps,setGaps] = useState<Filters>({});
  const [saved,setSaved] = useState('');
  const [error,setError] = useState('');
  const [result,setResult] = useState<Review>();
  const scope = { userWorkspaceKey:workspace.userWorkspaceKey, workspaceKey:workspace.key };
  const headers={'X-BI-User-Workspace-Key':scope.userWorkspaceKey,'X-BI-Workspace-Key':scope.workspaceKey};
  const selection=Object.fromEntries(roles.map(([role],i)=>[role,keys[i]]));
  const pause=result?.paused[['settlements','refunds','hosts','history','history','hosts'][tab]];
  async function run(message='') {
    setSaved(message);
    const operationKey=createOperationKey('trade');
    setBusy(operationKey);setError('');setResult(undefined);
    try {
      const x=await runTradeReview(selection,{operationKey,headers});
      setResult(x.report);
    } catch(e){setError(e instanceof Error?e.message:'核对失败，请检查数据源。');}
    finally{setBusy('');}
  }
  return <AppDialogFrame modalClassName="trade-review" busy={!!busy || !!task} title="经营核对" ariaLabel="经营核对"
    eyebrow={workspace.name+' · 全量核对'+(readOnly?' · 仅读取':'')} onClose={close} actions={task?
      <><span role="status">{task.label}</span>{task.stop && <Button onClick={task.stop}>停止</Button>}</>:busy?
      <Button onClick={()=>void requestOperationCancel(busy,scope).catch(()=>setError('取消未确认，请等待结果。'))}>停止核对</Button>:
      <><Button onClick={close}>关闭</Button><Button theme="solid" disabled={keys.includes('') || new Set(keys).size!==3}
        onClick={()=>void run()}>{result || error?'重新核对':'开始核对'}</Button></>}>
    <div className="tr-inputs">{roles.map(([role,label],i)=>
      <label key={role}>{label}<select disabled={!!busy || !!task} value={keys[i]} onChange={e=>{
        setKeys(keys.map((x,j)=>i===j?e.target.value:x));setResult(undefined);setGaps({});setError('');setSaved('');select(0);
      }}><option value="">{choices[i].length?'请选择原表':'缺少匹配表'}</option>
        {choices[i].map(m=><option key={m.tableKey} value={m.tableKey}>{m.name} · {n(payload.summary.tableCounts[m.tableKey]??0)} 行</option>)}
      </select></label>)}</div>
    {saved && <p role="status" className="tr-saved">{saved}{busy?"，正在重新核对":result?"，已按当前原表重新核对":"，请重新核对"}</p>}
    {error && <p role="alert">{error}</p>}
    {busy ? <p role="status">正在核对资金流水、退款去向和主播名称…</p>:result?<><div className="tr-switch tr-tabs">
      {['资金与售后','退款归因','主播覆盖','缺单清单','历史订单池','主播别名'].map((name,i)=>
        <button type="button" key={name} disabled={!!task} aria-pressed={tab===i} onClick={()=>{select(i);setSaved('');}}>{name}</button>)}</div>
      {pause ? <p role="status">{pause}，完成后点「重新核对」。</p>
        : tab<3 ? <Results data={result} tab={tab}/> : <Suspense fallback={<p>正在打开核对清单…</p>}>
        <TradeSupport key={tab} kind={lists[tab-3]} report={result} scope={scope}
          gaps={tab===3?gaps:undefined} onGaps={setGaps}
          onExpired={message=>{setError(message);setResult(undefined);setSaved('');}}
          review={{selection,reportVersion:result.reportVersion}} headers={headers} readOnly={readOnly} onTask={setTask} onSaved={run}/>
      </Suspense>}</>:tab===3?<p>重新核对会沿用已提交的筛选条件，从第一页显示。请核实范围后再导出。</p>:
      <div className="tr-guide"><b>先核对三张原表，再查看归因结果</b>
        <p>同时核对店铺和交易编号，检查重复计款、缺单退款与主播名称冲突。点击开始后才计算，默认只读。补录与别名须另行预演和确认，均不改变原表、公式或看板。</p>
        <details open={choices.some(list=>!list.length)}><summary>查看所需原始字段</summary>
          {roles.map(([k,name,f])=><p key={k}><b>{name}</b>　店铺编号或标记 {f}</p>)}</details></div>}
  </AppDialogFrame>;
}
