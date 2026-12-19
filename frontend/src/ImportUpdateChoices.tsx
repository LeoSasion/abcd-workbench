import Button from './Button';
import { jobActionLabel, jobIsSuccessful } from './importJobModel';
import { IMPORT_CONFLICT_OPTIONS } from './importOptions';
import type { DashboardDataPayload, ImportMode, NavigationModule } from './types';

// Compare labels only. Reading the file and validating its fields belong to the import task.
function seriesName(name: string) {
  return name.trim().toLowerCase().replace(/\.(csv|xls[xmb]?)$/, '')
    .replace(/[-_ .]*(?:19|20)\d{2}[-_.年]?(?:0[1-9]|1[0-2])(?:[-_.月]?(?:0[1-9]|[12]\d|3[01])日?)?月?$/, '').trim();
}

export function ImportUpdateChoices({ payload, tables, filename, onChoose }: {
  payload: DashboardDataPayload;
  tables: NavigationModule[];
  filename: string;
  onChoose: (key: string, mode: Exclude<ImportMode, 'created' | 'create'>) => void;
}) {
  const name = seriesName(filename);
  const matches = payload.config.importJobs.filter((job) => jobIsSuccessful(job)
    && (job.filename === filename || (name && seriesName(job.filename) === name)));
  const candidates = tables.filter((table) => (name && seriesName(table.name) === name)
    || matches.some((job) => job.tableKey === table.tableKey));
  if (!candidates.length) return null;
  return (
    <section className="import-section" aria-label="更新已有表">
      <div className="import-section-title">
        <strong>可能要更新的表</strong>
        <span>仅按文件名和表名提示，尚未核对字段。下方按钮只设置导入动作，仍可先预演。</span>
      </div>
      {candidates.map(({ tableKey, name }) => {
        const previous = matches.find((job) => job.tableKey === tableKey);
        const policy = payload.config.tableImportPolicies.find((item) => item.tableKey === tableKey);
        const rule = IMPORT_CONFLICT_OPTIONS.find((item) => item.value === policy?.conflictRule);
        return <div key={tableKey} className="import-section-title">
          <strong>{name} · {payload.summary.tableCounts[tableKey] ?? '未知'} 行</strong>
          {previous && <span>历史文件 {previous.filename} · {jobActionLabel(previous.action)}</span>}
          {policy?.uniqueFields.length && rule ? <span>已存唯一键 {policy.uniqueFields.join(' + ')} · {rule.label}</span> : null}
          <div className="job-followup-actions">
            <Button size="small" onClick={() => onChoose(tableKey, 'merge')}>设置合并</Button>
            <Button size="small" onClick={() => onChoose(tableKey, 'append')}>设置追加（不去重）</Button>
            <Button size="small" onClick={() => onChoose(tableKey, 'replace')}>设置替换整表</Button>
          </div>
        </div>;
      })}
    </section>
  );
}
