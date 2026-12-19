import Button from './Button';
import { IconAlertTriangle, IconCheckCircleStroked, IconCopy, IconRefresh } from '@douyinfe/semi-icons';

import { formatCompactNumber } from './dashboardModel';
import { jobActionLabel } from './importJobModel';
import type { ImportJobEnvelope, ImportSchemaChangePreview, ImportUploadReceipt } from './importApi';

const copyReceipt = (envelope: ImportJobEnvelope) => {
  void navigator.clipboard.writeText(JSON.stringify(envelope, null, 2));
};

function SchemaFieldList({ fields, emptyLabel }: { fields: string[]; emptyLabel: string }) {
  return fields.length ? (
    <ul className="import-schema-field-list">
      {fields.map((field) => <li key={field}>{field}</li>)}
    </ul>
  ) : <span className="import-schema-field-empty">{emptyLabel}</span>;
}

export function ImportSchemaChangeReport({ change, targetName }: {
  change: ImportSchemaChangePreview;
  targetName: string;
}) {
  const impact = change.impact;
  const impactGroups = impact ? [
    ['关系', impact.relationships.map((item) => item.name || item.relationKey)],
    ['视图', impact.views.map((item) => item.name || item.viewKey)],
    ['看板组件', impact.widgets.map((item) => item.title || item.moduleKey)],
    ['计算字段', impact.calculatedFields.map((item) => item.name || item.fieldKey)],
    ['指标', impact.metrics.map((item) => item.name || item.metricKey)],
  ].filter((entry): entry is [string, string[]] => (entry[1] as string[]).length > 0) : [];
  const metadataImpactCount = impact
    ? impact.fieldConfigs.length + impact.semantics.length + impact.fieldProfiles.length + impact.importPolicies.length
      + impact.dashboardConfigs.length
    : 0;
  return <section className="import-schema-change" aria-labelledby="import-schema-change-title">
    <div className="import-schema-change-hero">
      <IconAlertTriangle aria-hidden="true" />
      <div>
        <span role="status">已安全暂停，尚未覆盖</span>
        <h3 id="import-schema-change-title">替换整表将改变字段结构</h3>
        <p>系统已完成字段级比较。请核对报告后，再明确确认是否覆盖“{targetName || change.targetTableKey || '目标数据表'}”。</p>
      </div>
    </div>
    <div className="import-schema-change-metrics" aria-label="字段变化概况">
      <article className="added"><span>新表新增</span><strong>{change.addedFields.length}</strong><em>个字段</em></article>
      <article className="removed"><span>旧表将移除</span><strong>{change.removedFields.length}</strong><em>个字段</em></article>
      <article><span>名称相同</span><strong>{change.retainedFields.length}</strong><em>个字段</em></article>
    </div>
    <div className="import-schema-change-groups">
      <article className="added">
        <strong>新表新增字段</strong>
        <p>覆盖后加入目标表，可用于后续字段设置与分析。</p>
        <SchemaFieldList fields={change.addedFields} emptyLabel="没有新增字段" />
      </article>
      <article className="removed">
        <strong>旧表将移除字段</strong>
        <p>覆盖后不再存在；相关下游对象将按下方报告删除或清理失效引用。</p>
        <SchemaFieldList fields={change.removedFields} emptyLabel="没有要移除的字段" />
      </article>
      <article>
        <strong>名称相同字段</strong>
        <p>字段名继续保留，但所有行值都以本次文件为准，不保留旧表行数据。</p>
        <SchemaFieldList fields={change.retainedFields} emptyLabel="没有名称相同的字段" />
      </article>
    </div>
    {change.orderChanged && <div className="import-schema-change-order" role="status">
      字段顺序也发生变化；覆盖后将以本次文件中的顺序为准。
    </div>}
    <div className="import-schema-change-dependencies">
      <strong>确认后将清理以下依赖</strong>
      {impactGroups.length || metadataImpactCount ? <>
        <p>以下对象实际引用了将移除的字段。确认覆盖后，关系、计算字段、指标和看板组件会被移除；视图与看板配置会清理失效引用。</p>
        <dl>{impactGroups.map(([label, names]) => <div key={label}>
          <dt>{label}</dt><dd>{names.join('、')}</dd>
        </div>)}</dl>
        {metadataImpactCount > 0 && <span>另有 {metadataImpactCount} 项字段配置、语义、画像、导入策略或看板配置将同步清理。</span>}
      </> : <p>未发现需要删除或移除失效引用的下游对象。</p>}
    </div>
    <div className="import-schema-change-impact" id="import-schema-change-impact">
      <strong>确认后的影响</strong>
      <ul>
        <li>目标表原有数据将由本次文件整体替换，并以新文件字段结构为准。</li>
        <li>字段元数据会被删除、失效唯一键会被移除，下游对象按上述报告删除或清理引用。</li>
        <li>系统复用已上传并解析的暂存结果，不会再次上传或重新读取文件。</li>
        <li>覆盖前仍会创建恢复点；若不确认，当前目标表不会发生变化。</li>
      </ul>
    </div>
  </section>;
}

export function ImportTaskReceipt({ envelope, upload, onImportAnother, children }: {
  envelope: ImportJobEnvelope; upload: ImportUploadReceipt | null; onImportAnother: () => void;
  children?: React.ReactNode;
}) {
  const result = envelope.importResult;
  if (envelope.job.status !== 'succeeded' || !result) return null;
  const durable = envelope.job.result && typeof envelope.job.result === 'object' ? envelope.job.result : {};
  const postprocess = durable.postprocess && typeof durable.postprocess === 'object'
    ? durable.postprocess as { status?: string; error?: { message?: string } } : {};
  const audit = envelope.audit ?? (durable.audit && typeof durable.audit === 'object'
    ? durable.audit as { eventKey?: string; replayed?: boolean } : undefined);
  const postprocessLabel = postprocess.status === 'completed' ? '已完成'
    : postprocess.status === 'failed' ? `失败${postprocess.error?.message ? `：${postprocess.error.message}` : ''}`
      : postprocess.status === 'pending' ? '处理中' : '未记录';
  const metrics: Array<[string, number | undefined, string]> = [
    ['导入前', result.beforeRows, '行'], ['读取', result.importedRows, '行'],
    ['新增', result.insertedRows, '行'], ['覆盖 / 补齐', (result.overwrittenRows ?? 0) + (result.updatedRows ?? 0), '行'],
    ['跳过', result.skippedRows, '行'], ['拒绝', result.rejectedRows, '行 · 本版整批校验'],
    ['匹配冲突', result.existingConflictRows, '行'], ['导入后', result.afterRows, '行'],
  ];
  const summary: Array<[string, string]> = [
    ['任务回执', envelope.job.jobKey], ['操作回执', envelope.operation?.operationKey || '由持久任务记录'],
    ['文件指纹', upload?.sha256 || '已由服务器校验'], ['目标数据表', result.tableKey],
    ['完成时间', envelope.job.updatedAt || envelope.operation?.finishedAt || '刚刚'],
    ['唯一键', result.uniqueFields?.length ? result.uniqueFields.join('、') : '未设置'],
    ['事务状态', envelope.committed === false ? '未提交' : '业务数据与审计已提交'],
    ['审计事件', audit?.eventKey ? `${audit.eventKey}${audit.replayed ? ' · 幂等重放' : ''}` : '由持久任务记录'],
    ['后处理', postprocessLabel], ['冲突规则', result.conflictRule || '不适用'],
  ];
  return <section className="import-result-page" aria-labelledby="import-result-title">
    <div className="import-result-hero"><IconCheckCircleStroked aria-hidden="true" /><div><span>导入完成</span>
      <h3 id="import-result-title">{result.tableName || result.filename}</h3>
      <p>{jobActionLabel(result.action)}已提交，完整任务回执保留在下方。</p></div>
    </div>
    <div className="import-result-metrics">{metrics.map(([label, value, unit]) =>
      <article key={label}><span>{label}</span><strong>{formatCompactNumber(value ?? 0)}</strong><em>{unit}</em></article>)}</div>
    {children}
    <dl className="import-receipt-summary">{summary.map(([label, value]) =>
      <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    {envelope.recoverySnapshot?.status === 'ready' && <div className="import-result-note">
      已创建恢复点“{envelope.recoverySnapshot.label}”（{envelope.recoverySnapshot.snapshotKey}）。
    </div>}
    {!!envelope.warnings?.length && <div className="import-result-warnings" role="status"><strong>完成时提示</strong>
      <ul>{envelope.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul></div>}
    <details className="import-raw-receipt"><summary>查看完整 JSON 回执</summary><pre>{JSON.stringify(envelope, null, 2)}</pre></details>
    <div className="import-result-actions"><Button icon={<IconCopy aria-hidden="true" />} onClick={() => copyReceipt(envelope)}>复制回执</Button>
      <Button theme="solid" icon={<IconRefresh aria-hidden="true" />} onClick={onImportAnother}>继续导入</Button></div>
  </section>;
}
