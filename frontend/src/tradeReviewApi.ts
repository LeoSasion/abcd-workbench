import { postJson } from './apiClient';

// Labels are display-only. Confirmation and selection always use the original shop key.
export function shopLabel(key: string) {
  const match = /^(平台编号|平台名称)与(店号|标记) (\[.*\])$/.exec(key);
  if (match) {
    try {
      const [platform, shop] = JSON.parse(match[3]);
      return match[1]+' '+platform+' · 店铺'+(match[2]==='店号'?'编号':'标记')+' '+shop;
    } catch { return key; }
  }
  return key;
}

export type Ledger = { rows: number; fen: number; invalid: number;
  groups: { reason: string; rows: number; fen: number; invalid: number }[] };
type Hosts = { counts: Record<string,number>; rows: number; base: number; added: number; named: number; people: number;
  groups: number; leaders: { shop: string; suffix: string; name: string; kind: string; rows: number; viaOrder: number }[] };
export type Review = {
  reportVersion: string;
  shopFields: string[];
  paused: Record<string,string>;
  settlements?: Ledger & { matched: number; tickets: number; multiple: number; refund: number; badRefund: number; refundFlows?: {rows:number;matched:number} };
  refunds?: Ledger & { assigned: number; additional: number; historical:number; unassigned: number };
  hosts?: { funds: Hosts; orders: Hosts };
  missing?: { month: string; rows: number; fen: number; outside: number; dated: number; dates: string[]; outsideFen: number; early: number; earlyFen: number }[];
};

export function runTradeReview(selection: Record<string,string>, options: {
  operationKey: string; headers: HeadersInit; signal?: AbortSignal;
}) {
  return postJson<{report: Review}>('/api/trade-reconciliation',selection,options);
}
