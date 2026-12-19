import { useState } from 'react';
import Button from './Button';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import SideSheet from '@douyinfe/semi-ui/lib/es/sideSheet';
import Tag from '@douyinfe/semi-ui/lib/es/tag';
import { IconEyeOpened, IconRefresh } from '@douyinfe/semi-icons';
import { fetchRelationshipValidationHistory } from './relationshipApi';
import type { DashboardDataPayload, RelationshipValidationHistoryEntry } from './types';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { getPayloadRequestScope } from './workspaceClient';

export function RelationshipValidationHistory({ payload, relationKey, relationName }: { payload: DashboardDataPayload; relationKey: string; relationName: string }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState<RelationshipValidationHistoryEntry[]>([]);
  const { run, cancel } = useMetadataActionChannel(setBusy);
  const load = () => run(
    getPayloadRequestScope(payload), (options) => fetchRelationshipValidationHistory(relationKey, options),
    ({ history }) => setHistory(history), '读取关系验证历史失败', setBusy,
  );
  return <>
    <Button size="small" icon={<IconEyeOpened />} onClick={() => { setOpen(true); void load(); }}>验证历史</Button>
    <SideSheet title={`${relationName} · 验证历史`} visible={open} footer={null} width="min(680px, calc(var(--bi-viewport-width) - 16px))" onCancel={() => { cancel(); setOpen(false); }}>
      <div className="relationship-history-panel">
        <div className="relationship-history-head"><span>数据导入后会自动重验受影响关系，并保留每次质量收据。</span><Button size="small" theme="borderless" icon={<IconRefresh />} loading={busy} onClick={() => void load()}>刷新</Button></div>
        {busy && !history.length ? <div className="status-loading"><span>正在读取验证历史...</span></div> : history.length ? history.map((entry) => {
          const metrics = entry.validation?.metrics;
          const difference = metrics?.refundReconciliation?.reduce((total, item) => total + Math.abs(item.preAggregationDifference) + Math.abs(item.joinedDifference), 0) ?? 0;
          return <article key={entry.id} className="relationship-history-item">
            <div><Tag color={entry.status === 'validated' ? 'green' : 'orange'}>{entry.status === 'validated' ? '通过' : '需重验'}</Tag><strong>{entry.trigger === 'import' ? '数据刷新自动重验' : '人工验证'}</strong><time>{entry.createdAt}</time></div>
            <div className="relationship-history-metrics"><span>匹配率 <strong>{metrics ? `${(metrics.matchRate * 100).toFixed(1)}%` : '-'}</strong></span><span>空键 <strong>{metrics ? metrics.leftEmptyKeyRows + metrics.rightEmptyKeyRows : '-'}</strong></span><span>重复键 <strong>{metrics ? metrics.leftDuplicateKeyGroups + metrics.rightDuplicateKeyGroups : '-'}</strong></span>{(metrics?.passthroughMeasureCount ?? 0) > 0 && <span>原值冲突 <strong>{metrics?.passthroughDuplicateMatchedKeyGroups ?? 0}</strong></span>}<span>膨胀率 <strong>{metrics?.rowInflationRate?.toFixed(3) ?? '-'}</strong></span><span>安全差额 <strong>{difference.toFixed(2)}</strong></span></div>
            {metrics?.refundReconciliation?.map(item => item.duplicateAttributionGroups
              ? <span key={item.field + item.aggregation}>{item.field} · 重复归因 {item.duplicateAttributionGroups} 组，多计绝对值合计 {item.duplicateAttributionTotal}</span> : null)}
            {entry.sourceJobKey && <em>来源任务：{entry.sourceJobKey}</em>}
          </article>;
        }) : <Empty title="暂无验证历史" description="保存一次关系验证或刷新关联数据后会生成记录。" />}
      </div>
    </SideSheet>
  </>;
}
