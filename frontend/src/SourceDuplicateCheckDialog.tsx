import { useMemo, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconAlertCircle, IconSearch, IconTickCircle } from '@douyinfe/semi-icons';
import { AppDialogFrame } from './AppDialogFrame';
import { OperationFeedback } from './OperationFeedback';
import { analyzeTableDuplicates, type TableDuplicateReport } from './sourceApi';
import { isActiveOperationStatus } from './operationStatus';
import { runSourceHealthOperation } from './sourceHealthOperations';
import { useOperationRequest } from './useOperationRequest';
import type { WorkspaceRequestScope } from './workspaceClient';

const numberFormatter = new Intl.NumberFormat('zh-CN');

function formatCount(value: number): string {
  return numberFormatter.format(Math.max(0, value));
}

function formatDuplicateValue(value: string | null): string {
  if (value === null) return 'NULL';
  return value === '' ? '（空）' : value;
}

export function SourceDuplicateCheckDialog({
  requestScope,
  tableKey,
  tableName,
  columns,
  onClose,
}: {
  requestScope: WorkspaceRequestScope | undefined;
  tableKey: string;
  tableName: string;
  columns: string[];
  onClose: () => void;
}) {
  const availableFields = useMemo(
    () => Array.from(new Set(columns.map((field) => field.trim()).filter((field) => field && field !== 'id'))),
    [columns],
  );
  const [selectedFields, setSelectedFields] = useState<string[]>(() => [...availableFields]);
  const [search, setSearch] = useState('');
  const [report, setReport] = useState<TableDuplicateReport | null>(null);
  const duplicateRequest = useOperationRequest('table-duplicate-analysis');
  const busy = isActiveOperationStatus(duplicateRequest.status);
  const feedbackReceipt = duplicateRequest.receipt
    ? { ...duplicateRequest.receipt, progress: null }
    : null;
  const selectedSet = useMemo(() => new Set(selectedFields), [selectedFields]);
  const visibleFields = useMemo(() => {
    const keyword = search.trim().toLocaleLowerCase('zh-CN');
    return keyword
      ? availableFields.filter((field) => field.toLocaleLowerCase('zh-CN').includes(keyword))
      : availableFields;
  }, [availableFields, search]);

  function replaceSelection(nextFields: string[]) {
    if (busy) return;
    setSelectedFields(nextFields);
    setReport(null);
    duplicateRequest.reset();
  }

  function toggleField(field: string) {
    replaceSelection(selectedSet.has(field)
      ? selectedFields.filter((item) => item !== field)
      : availableFields.filter((item) => selectedSet.has(item) || item === field));
  }

  function runDuplicateCheck() {
    if (busy || !selectedFields.length) return;
    return runSourceHealthOperation(
      duplicateRequest, requestScope, (options) => analyzeTableDuplicates({ tableKey, fields: selectedFields, sampleLimit: 30 }, options),
      (result) => {
        setReport(result);
        if (result.duplicateGroupCount) {
          Toast.warning(`发现 ${formatCount(result.duplicateGroupCount)} 组重复组合`);
        } else {
          Toast.success('未发现重复组合');
        }
      }, '整表查重失败',
    );
  }

  return (
    <AppDialogFrame
      ariaLabel="整表查重"
      eyebrow="数据健康检测"
      title={`整表查重 · ${tableName}`}
      modalClassName="source-duplicate-dialog"
      busy={busy}
      onClose={onClose}
      onSubmit={() => void runDuplicateCheck()}
      actions={<>
        <Button onClick={onClose} disabled={busy}>关闭</Button>
        <Button htmlType="submit" theme="solid" loading={busy} disabled={!selectedFields.length}>
          {report ? '重新查重' : '开始查重'}
        </Button>
      </>}
    >
      <div className="source-duplicate-intro">
        <strong>将所选字段组合视为唯一键</strong>
        <span>默认全选全部原始字段，用于识别完全相同的原始记录。计算字段与内部 id 不参与查重，本操作不会修改数据。</span>
      </div>

      <section className="source-duplicate-selector" aria-label="选择唯一键字段">
        <header>
          <div>
            <strong>唯一键字段</strong>
            <span>已选 {selectedFields.length} / {availableFields.length}</span>
          </div>
          <div className="source-duplicate-selection-actions" role="group" aria-label="批量选择字段">
            <Button size="small" disabled={busy || selectedFields.length === availableFields.length} onClick={() => replaceSelection([...availableFields])}>全选</Button>
            <Button size="small" disabled={busy || !selectedFields.length} onClick={() => replaceSelection([])}>清空</Button>
          </div>
        </header>
        <Input
          size="small"
          value={search}
          onChange={setSearch}
          showClear
          prefix={<IconSearch aria-hidden="true" />}
          aria-label="搜索唯一键字段"
          placeholder="搜索字段"
          disabled={busy}
        />
        <div className="source-duplicate-field-grid">
          {visibleFields.map((field) => (
            <label key={field} className={selectedSet.has(field) ? 'selected' : ''}>
              <input
                type="checkbox"
                checked={selectedSet.has(field)}
                disabled={busy}
                onChange={() => toggleField(field)}
              />
              <span title={field}>{field}</span>
            </label>
          ))}
          {!visibleFields.length && <p className="source-duplicate-empty">没有匹配字段</p>}
        </div>
        {!selectedFields.length && <p className="source-duplicate-selection-warning" role="status">请至少选择一个字段后再查重。</p>}
      </section>

      <OperationFeedback
        status={duplicateRequest.status}
        receipt={feedbackReceipt}
        elapsedMs={duplicateRequest.elapsedMs}
        error={duplicateRequest.error}
        hasPreviousResult={Boolean(report)}
        onCancel={duplicateRequest.cancel}
        onRetry={() => void runDuplicateCheck()}
      />

      {report && (
        <section className="source-duplicate-result" aria-label="整表查重结果">
          <div className={`source-duplicate-verdict${report.duplicateGroupCount ? ' attention' : ' healthy'}`}>
            {report.duplicateGroupCount ? <IconAlertCircle aria-hidden="true" /> : <IconTickCircle aria-hidden="true" />}
            <div>
              <strong>{report.duplicateGroupCount ? '发现重复记录组合' : '当前唯一键组合未发现重复'}</strong>
              <span>口径：{report.fields.join(' + ')}</span>
            </div>
          </div>
          <div className="source-duplicate-metrics">
            <div><span>总记录</span><strong>{formatCount(report.totalRows)}</strong></div>
            <div><span>不同组合</span><strong>{formatCount(report.distinctKeyCount)}</strong></div>
            <div><span>重复组合</span><strong>{formatCount(report.duplicateGroupCount)}</strong></div>
            <div><span>涉及记录</span><strong>{formatCount(report.duplicateRowCount)}</strong></div>
            <div><span>多余重复</span><strong>{formatCount(report.excessDuplicateRows)}</strong></div>
          </div>
          {report.sampledGroups.length > 0 && (
            <div className="source-duplicate-samples">
              <header>
                <strong>重复组合样本</strong>
                <span>显示前 {report.sampledGroups.length} / 共 {formatCount(report.duplicateGroupCount)} 组</span>
              </header>
              <div className="source-duplicate-table-scroll">
                <table>
                  <thead><tr>{report.fields.map((field) => <th key={field}>{field}</th>)}<th>重复次数</th></tr></thead>
                  <tbody>{report.sampledGroups.map((group, rowIndex) => (
                    <tr key={`${rowIndex}-${group.duplicateCount}`}>
                      {report.fields.map((field) => <td key={field} title={formatDuplicateValue(group.values[field] ?? null)}>{formatDuplicateValue(group.values[field] ?? null)}</td>)}
                      <td>{formatCount(group.duplicateCount)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      )}
    </AppDialogFrame>
  );
}
