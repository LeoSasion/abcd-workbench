import Button from './Button';
import { IconAlertTriangle, IconClose, IconRefresh } from '@douyinfe/semi-icons';

import './operation-feedback.css';
import { isActiveOperationStatus } from './operationStatus';
import type { OperationReceipt, OperationStatus } from './types';
import type { useOperationRequest } from './useOperationRequest';
import type { useTableQueryResult } from './useTableQueryResult';

const STAGE_LABELS: Record<string, string> = {
  queued: '正在排队', starting: '正在准备',
  uploading: '正在接收文件', staging: '解析',
  parsing: '正在解析文件', planning: '校验',
  validating: '正在校验',
  matching: '正在匹配',
  resolving: '正在解析查询',
  querying: '正在查询',
  writing: '正在写入', committing: '写入',
  metadata: '正在刷新语义',
  finalizing: '正在完成写入',
  canceling: '正在取消',
  canceled: '已取消',
  'timed-out': '已超时',
  failed: '执行失败',
};

export function ImportTaskError({ message, uncertain = false }: { message: string; uncertain?: boolean }) {
  if (!message) return null;
  return <div className={`import-global-error${uncertain ? ' uncertain' : ''}`} role="alert" aria-live="assertive">
    <IconAlertTriangle aria-hidden="true" /><div><strong>{uncertain ? '导入结果尚未确认' : '导入任务未完成'}</strong>
      <p>{message}</p><span>文件和当前配置仍保留；也可以到“任务”页面核对持久任务状态。</span></div>
  </div>;
}

export function OperationFeedback({
  status,
  receipt,
  elapsedMs,
  error,
  hasPreviousResult = false,
  compact = false,
  delayMs = 1000,
  onCancel,
  onRetry,
}: {
  status: OperationStatus;
  receipt?: OperationReceipt | null;
  elapsedMs: number;
  error?: string;
  hasPreviousResult?: boolean;
  compact?: boolean;
  delayMs?: number;
  onCancel?: () => void | Promise<unknown>;
  onRetry?: () => void;
}) {
  const active = isActiveOperationStatus(status);
  const review = !active && receipt?.error?.requiresReview === true;
  const staged = receipt?.kind === 'import';
  if (status === 'idle' || status === 'succeeded' || (status === 'running' && !error && elapsedMs < delayMs)) return null;
  const stopped = status === 'stopped-locally' || status === 'cancel-accepted';
  const delivering = active && receipt?.status === 'succeeded';
  const tone = status === 'failed' || status === 'timed-out' ? 'error' : status === 'canceled' || stopped ? 'muted' : 'active';
  const stage = status === 'queued' || status === 'canceling' ? status : receipt?.stage || status;
  const title = review ? '执行结果待核对' : stopped ? '已停止本页等待'
    : delivering ? '服务端已完成，正在接收结果' : active && error ? error
    : status === 'canceling' && receipt?.cancelRequested ? '服务端已接受取消，等待确认'
    : receipt?.message || STAGE_LABELS[stage] || (active ? '正在处理' : '本次操作未完成');
  const technicalDetail = error || receipt?.error?.message || '';
  const recoveryText = review ? '请先核对原任务和操作记录，避免重复执行。'
    : status === 'stopped-locally' ? '仅停止本地等待，服务端状态未确认。'
    : status === 'cancel-accepted' ? '服务端已接受取消请求，尚未收到操作登记回执。'
    : receipt?.error?.code === 'QUERY_VERSION_CHANGED' ? '原结果已过期。重试后请从第一页重新核对，勿与旧页合并。下钻时会先刷新原图表。'
    : status === 'timed-out' ? '请求已超时。请缩小时间范围、减少分组字段，或在系统体检中查看索引建议。'
    : status === 'failed'
      ? '请求未完成。当前条件已保留，可直接重试。'
      : status === 'canceled'
        ? '操作已取消。'
        : title;
  const detail = active
    ? `${STAGE_LABELS[stage] || title} · 已用时 ${Math.max(0, Math.round(elapsedMs / 1000))} 秒${staged ? ' · 阶段进度不估算百分比' : ''}${hasPreviousResult ? ' · 当前保留上一结果' : ''}`
    : `${recoveryText}${hasPreviousResult ? ' 本次结果未应用，仍显示上一结果。' : ''}`;
  const canCancel = active && !delivering && status !== 'canceling' && !receipt?.cancelRequested
    && receipt?.cancelable !== false && Boolean(onCancel);
  const canRetry = !active && !review && Boolean(onRetry);
  return (
    <div className={`operation-feedback ${tone}${compact ? ' compact' : ''}`} role={tone === 'error' ? 'alert' : 'status'}>
      <div className="operation-feedback-copy">
        <strong>{title}</strong>
        <span>{detail}</span>
        {!active && !stopped && receipt?.totalMs != null && receipt.queueMs != null &&
          <span>排队 {Math.round(receipt.queueMs)} ms · 执行 {Math.round(receipt.durationMs)} ms · 共 {Math.round(receipt.totalMs)} ms</span>}
        {active && (staged || typeof receipt?.progress === 'number') && (
          <progress max={100} value={staged ? undefined : receipt?.progress ?? 0} aria-label={staged ? '导入处理中' : `${receipt?.progress ?? 0}%`} />
        )}
        {!active && technicalDetail && technicalDetail !== recoveryText && (
          <details>
            <summary>诊断信息</summary>
            <code>{technicalDetail}</code>
          </details>
        )}
      </div>
      <div className="operation-feedback-actions">
        {canCancel && (
          <Button size="small" icon={<IconClose aria-hidden="true" />} aria-label="取消操作" title="取消操作" onClick={(event) => {
            event.stopPropagation();
            void onCancel?.();
          }}>
            取消
          </Button>
        )}
        {canRetry && (
          <Button size="small" icon={<IconRefresh aria-hidden="true" />} onClick={(event) => {
            event.stopPropagation();
            onRetry?.();
          }}>
            重试
          </Button>
        )}
      </div>
    </div>
  );
}

type QueryFeedbackState = Pick<ReturnType<typeof useTableQueryResult>,
  'status' | 'operation' | 'elapsedMs' | 'error' | 'hasPreviousResult' | 'cancel' | 'retry'>;

export function QueryOperationFeedback({
  query, compact, delayMs,
}: { query: QueryFeedbackState; compact?: boolean; delayMs?: number }) {
  return <OperationFeedback
    status={query.status}
    receipt={query.operation}
    elapsedMs={query.elapsedMs}
    error={query.error}
    hasPreviousResult={query.hasPreviousResult}
    onCancel={query.cancel}
    onRetry={query.retry}
    compact={compact}
    delayMs={delayMs}
  />;
}

export function ExportOperationFeedback({ request, onRetry, compact }: {
  request: Pick<ReturnType<typeof useOperationRequest>, 'status' | 'receipt' | 'elapsedMs' | 'error' | 'cancel'> & { delivery?: React.ReactNode };
  onRetry: () => void;
  compact?: boolean;
}) {
  if (request.delivery) return request.delivery;
  return <OperationFeedback
    status={request.status}
    receipt={request.receipt}
    elapsedMs={request.elapsedMs}
    error={request.error}
    onCancel={request.cancel}
    onRetry={onRetry}
    compact={compact}
  />;
}
