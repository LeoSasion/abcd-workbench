import { parseJsonResponse, postJson, request } from './apiClient';
import type { OperationScope } from './operationApi';
import type { OperationReceipt, RequestOptions } from './types';
export type Role = { key: string; name: string; fields: string[]; matchFields?: string[] };
export type ReviewCatalog = { roles: Role[]; platformRoles: Role[]; quickRoles: Role[] };
export type Binding = Record<string, string>;
export type Selection = { bindings: Binding; start: string; end: string };
export type LastReport = Selection & { scope: string };
export type SnapshotDates = { dates: string[]; totalDays: number; invalidRows: number; operation: OperationReceipt };
export type Values = Record<string, number | null>;
export type Report = {
  analysisWindow: { start: string; end: string };
  metrics: {
    grossSalesAmount: number | null; refundAmount: number | null; netSalesAmount: number | null;
    netSalesCost: number | null; netSalesQty: number | null; grossSalesQty: number | null; returnedQty: number | null;
    eligibleSkuCount: number; movingSkuCount: number | null; dynamicSalesRate: number | null;
    companySellThroughRate: number | null; companySellThroughDenominator: number | null;
    stockSalesRatio: number | null; endingAvailableInventoryQty: number | null; last30NetSalesQty: number | null;
    inventoryTurnoverRate: number | null; averageInventoryCost: number | null;
    windows: Record<string, Values>; warehouseDrilldown: Record<string, Values>;
    channelSellThrough: Record<string, { shopName: string; netSalesQty: number | null;
      grossSalesQty: number | null; returnedQty: number | null; transferInQty: number;
      transferOutQty: number; sellThroughDenominator: number | null; sellThroughRate: number | null }>;
  };
  diagnostics: string[];
  definition: { units: Binding; stockSalesStart: string; averageInventoryMethod: string; openingSnapshot: string; endingSnapshot: string;
    sales: string; returns: string; company: string; shop: string; cost: string; lateData: string; eligible: string };
  rowCounts: Values;
  operation: OperationReceipt;
};
export type ReviewMode = 'latest' | 'yesterday' | 'last7';
export type ReviewRules = Partial<Record<'dailyNetSales' | 'dailyNetQty' | 'salesDropPct' | 'shopDropPct', number>>;
type Drop = { actual: number | null; previous: number | null; threshold: number; dropPct: number | null; triggered: boolean | null };
export type Tracking = {
  targets: { metric: 'netSalesAmount' | 'netSalesQty'; daily: number; goal: number; actual: number | null;
    difference: number | null; attainment: number | null; met: boolean | null }[];
  salesAlert?: Drop;
  shopAlerts?: { threshold: number; comparable: number; excluded: number;
    items: (Drop & { id: string; name: string; loss: number; soldChange: number | null; returnChange: number | null })[] };
};
export type ReviewPlan = { bindings: Binding; review: ReviewMode; rules?: ReviewRules };
export type SavedPlan = { plan: ReviewPlan | null; revision: string; invalidReason?: string };
export type ReviewReport = Report & {
  decision?: { cards: import('./DecisionBrief').DecisionCard[] };
  shopNotice?: string;
  shopComparisons?: { id: string; current: number | null; prior: number | null; currentDays: number; priorDays: number;
    comparable: boolean; reason: string; delta: number | null; rate: number | null; rateReason: string;
    soldChange: number | null; returnChange: number | null }[];
  followup?: import('./reviewFollowupApi').Followup;
  tracking?: Tracking;
  review: { mode: ReviewMode; today: string; asOf: string; days: number; lagDays: number;
    partial?: boolean; shopCoverageChanged?: boolean; pauses?: Binding; shopPause?: string; stockPause?: string;
    latestSnapshot: string | null; hasActivity: boolean; previousHasActivity: boolean };
  previous: Omit<Report, 'operation'>;
};
type ScopedOptions = RequestOptions & { headers: HeadersInit };
export async function describeApparelMetrics(options: RequestOptions & { headers?: HeadersInit }): Promise<ReviewCatalog> {
  return postJson('/api/apparel-metrics', { describe: true }, options);
}
export async function fetchSnapshotDates(snapshotTable: string, options: RequestOptions): Promise<SnapshotDates> {
  return postJson('/api/apparel-metrics', { snapshotTable }, options);
}
export async function calculateApparelMetrics(payload: Selection, options: RequestOptions): Promise<Report> {
  return postJson('/api/apparel-metrics', payload, options);
}
export async function fetchReviewPlan(options: ScopedOptions): Promise<SavedPlan> {
  return parseJsonResponse(await request('/api/apparel-review-plan', { ...options, method: 'GET' }));
}
export async function saveReviewPlan(payload: OperationScope & Pick<SavedPlan, 'plan' | 'revision'> & { impactKey: string }, options: ScopedOptions): Promise<SavedPlan> {
  return postJson('/api/apparel-review-plan', payload, options);
}
export async function calculateReview(payload: ReviewPlan & { reviewRevision?: string; asOf?: string }, options: ScopedOptions): Promise<import('./DecisionBrief').DailyReport> {
  return postJson('/api/apparel-metrics', payload, options);
}
