import Button from './Button';
import Empty from '@douyinfe/semi-ui/lib/es/empty';
import { IconDeleteStroked } from '@douyinfe/semi-icons';
import type { AgentActionLogEntry } from './agentActionModel';
import { formatAgentActionKindLabel, formatLocalTimestamp } from './displayFormat';

export function AiAssistantActionHistoryPanel({
  entries,
  onClear,
}: {
  entries: AgentActionLogEntry[];
  onClear: () => void;
}) {
  return (
    <div className="sheet-stack agent-ask-panel agent-history-page">
      <section className="status-section agent-history-section">
        <div className="status-section-head">
          <span>记录 AI 在前端确认后执行过的写入动作。</span>
          <Button icon={<IconDeleteStroked />} disabled={!entries.length} onClick={onClear}>清空历史记录</Button>
        </div>
        {entries.length ? (
          <div className="compact-table-wrap">
            <table className="compact-table agent-history-table">
              <thead><tr><th>时间</th><th>动作</th><th>结果</th><th>状态</th></tr></thead>
              <tbody>
                {entries.map((entry) => (
                  <tr key={entry.id} className="agent-history-row">
                    <td><time title={new Date(entry.createdAt).toLocaleString('zh-CN')}>{formatLocalTimestamp(entry.createdAt)}</time></td>
                    <td>{formatAgentActionKindLabel(entry.actionKind)}</td>
                    <td>
                      <details className="agent-history-result">
                        <summary title={entry.resultDetail || entry.resultTitle}>{entry.resultTitle}</summary>
                        {entry.resultDetail && <em>{entry.resultDetail}</em>}
                        {(entry.analysisReceiptKey || entry.analysisDefinitionDigest) && (
                          <span className="agent-history-analysis-meta">
                            {entry.analysisReceiptKey && <>回执 <code>{entry.analysisReceiptKey}</code></>}
                            {entry.analysisDefinitionDigest && <>口径 <code>{entry.analysisDefinitionDigest.replace(/^sha256:/, '').slice(0, 12)}</code></>}
                          </span>
                        )}
                      </details>
                    </td>
                    <td>服务端已验证</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty title="暂无 AI 操作记录" description="执行过需要确认的 AI 写入动作后，会在这里留下记录。" />
        )}
      </section>
    </div>
  );
}
