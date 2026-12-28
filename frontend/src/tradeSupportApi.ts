import { parseJsonResponse, postJson, request } from './apiClient';
import type { OperationScope } from './operationApi';
import { downloadBlob } from './fileDownload';

export type ListKind = 'gaps' | 'batches' | 'aliases' | 'records';
export type Filters = { page?: number; search?: string; month?: string; priority?: string };
type Review = { selection: Record<string,string>; reportVersion: string };
export type TradeScope = { scope: OperationScope; review: Review; headers: Record<string,string> };
export type Options = { operationKey: string; headers: Record<string,string>; signal?: AbortSignal };
type Gap = { shop: string; parent: string; rows: number; fen: number; invalid: number; dates: string[];
  outside: number; early: number; noLine: number };
type Batch = { batch: string; filename: string; added: number; active: boolean; created: string; rows: number; fen: number };
export type Alias = { shop: string; hid: string; chosen: string; active: boolean; official: string; orders: number; funds: number;
  names: {name: string; orders: number; funds: number; first: string; last: string}[] };
export type Evidence = { page: number; pageSize: number } & (
  { kind:'gaps'; orders: number; rows: number; fen: number; invalid: number; noLine: number; items: Gap[] }
  | { kind:'batches'; total: number; items: Batch[] }
  | { kind:'records'; total:number; items:{shop:string;parent:string;line:string;product:string;sku:string;
    date:string;batch:string;rows:number;fen:number;invalid:number;native:boolean}[] }
  | { kind:'aliases'; total: number; items: Alias[] }
);
export type Intent = {action:'supplement'; uploadToken:string} | {action:'retire'; batch:string}
  | {action:'alias'; shop:string; hid:string; name:string};
export type Impact = { canApply:boolean } & (
  { alias:Alias; name:string } | {
    beforeRows:number; beforeFen:number; rows:number; fen:number; invalid:number; filename:string;
    counts:Record<string,number>; examples:{row:number; shop:string; parent:string; line:string; reason:string}[];
  });
export type Decision = { intent:Intent; token:string; requestKey:string; impact:Impact };

export async function listTradeEvidence(review:Review, kind:ListKind, filters:Filters, options:Options) {
  const data = await postJson<Evidence>('/api/trade-evidence',{...review,kind,filters},options);
  return {...data,kind} as Evidence;
}

export async function previewTradeAdjustment(review:Review, intent:Intent, options:Options) {
  return postJson<{token:string; impact:Impact}>('/api/trade-adjustment/preview',{...review,intent},options);
}

export async function applyTradeAdjustment(review:Review, decision:Decision, options:Options) {
  const {intent,token,requestKey}=decision;
  return postJson<{committed:boolean; replayed:boolean}>('/api/trade-adjustment/apply',
    {...review,intent,token,requestKey,confirm:true}, {...options,signal:options.signal,headers:{...options.headers,'X-BI-Request-Key':requestKey}});
}

export async function exportGaps(review:Review, filters:Filters, options:Options) {
  const response=await request('/api/trade-evidence/export',{
    method:'POST', signal:options.signal, body:JSON.stringify({...review,kind:'gaps',filters}),
    headers:{...options.headers,'Content-Type':'application/json','X-BI-Operation-Key':options.operationKey},
  },'导出失败');
  if (!response.ok) await parseJsonResponse(response,'导出失败');
  if (!response.headers.get('Content-Type')?.includes('spreadsheetml.sheet')) throw new Error('未收到有效的 Excel 清单');
  downloadBlob(await response.blob(),'待补主单与退款明细','xlsx');
}
