import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import Select from '@douyinfe/semi-ui/lib/es/select';

import { AppDialogFrame } from './AppDialogFrame';
import { formatFilterRuleSummaryList } from './dashboardFilterPresentation';
import type { FormulaPreviewResult } from './formulaApi';
import type { CalculatedFieldConfig, MetricDefinitionConfig } from './types';

export type FormulaEditorScope = 'row' | 'metric';
export type FormulaEditorMode = 'create' | 'edit' | 'copy';
export type FormulaTemplateKey = 'manual' | 'signedAmount' | 'arithmetic' | 'conditional' | 'concat' | 'datePart';
export type FormulaEditorDraft = {
  scope: FormulaEditorScope;
  mode: FormulaEditorMode;
  fieldKey?: string;
  metricKey?: string;
  filters: MetricDefinitionConfig['filters'];
  timeField: string;
  name: string;
  label: string;
  formulaText: string;
  valueType: string;
  formatType: string;
  enabled: boolean;
  agentManaged: boolean;
  template: FormulaTemplateKey;
  groupField: string;
  description: string;
};

const FORMULA_TEMPLATES: Array<{ label: string; value: FormulaTemplateKey }> = [
  { label: '手写', value: 'manual' },
  { label: '方向金额净额', value: 'signedAmount' },
  { label: '字段加减乘除', value: 'arithmetic' },
  { label: '条件映射', value: 'conditional' },
  { label: '文本拼接', value: 'concat' },
  { label: '日期拆分', value: 'datePart' },
];

export function FormulaEditorDialog({
  editor,
  preview,
  busy,
  sourceColumns,
  calculatedFields,
  onChange,
  onApplyTemplate,
  onInsertField,
  onPreview,
  onSubmit,
  onClose,
}: {
  editor: FormulaEditorDraft;
  preview: FormulaPreviewResult | null;
  busy: boolean;
  sourceColumns: string[];
  calculatedFields: CalculatedFieldConfig[];
  onChange: (patch: Partial<FormulaEditorDraft>, resetPreview?: boolean) => void;
  onApplyTemplate: (template: FormulaTemplateKey) => void;
  onInsertField: (field: string) => void;
  onPreview: () => void;
  onSubmit: () => void;
  onClose: () => void;
}) {
  const fieldChoices = [...sourceColumns, ...calculatedFields.filter((field) => field.enabled !== false).map((field) => field.name)]
    .filter((field, index, array) => field && array.indexOf(field) === index)
    .slice(0, 80);
  const grouped = preview?.groupRows?.length;
  const previewColumns = (grouped ? preview.groupColumns : preview?.columns) ?? [];
  const previewRows = (grouped ? preview.groupRows : preview?.rows) ?? [];
  const filterSummary = formatFilterRuleSummaryList(editor.filters.map((filter) => ({
    ...filter, enabled: filter.enabled !== false,
    value: Array.isArray(filter.value) ? JSON.stringify(filter.value) : String(filter.value ?? ''),
  })));
  return (
    <AppDialogFrame
      ariaLabel="公式编辑器"
      eyebrow={editor.scope === 'row' ? '附加字段' : '公式计算'}
      title={editor.mode === 'create' ? '新建公式' : editor.mode === 'copy' ? '复制公式' : '编辑公式'}
      busy={busy}
      onClose={onClose}
      modalClassName="formula-editor-dialog"
      actions={(
        <>
          <Button onClick={onClose} disabled={busy}>取消</Button>
          <Button theme="solid" loading={busy} disabled={!preview || preview.formulaText !== editor.formulaText.trim()} onClick={onSubmit}>保存公式</Button>
        </>
      )}
    >
        <div className="formula-editor-body">
          <section className="formula-editor-main">
            <div className="formula-editor-grid">
              <label><span>{editor.scope === 'row' ? '字段名' : '指标名'}</span><Input autoFocus value={editor.name} onChange={(name) => onChange({ name })} placeholder={editor.scope === 'row' ? '例如 调整后金额' : '例如 转化率'} /></label>
              {editor.scope === 'row'
                ? <label><span>显示名</span><Input value={editor.label} onChange={(label) => onChange({ label })} placeholder="默认同字段名" /></label>
                : <label><span>说明</span><Input value={editor.description} onChange={(description) => onChange({ description })} placeholder="说明这个指标的业务含义" /></label>}
              <label>
                <span>格式</span>
                <Select value={editor.formatType} optionList={[
                  { label: '自动', value: 'auto' },
                  { label: '金额', value: 'currency' },
                  { label: '数值', value: 'number' },
                  { label: '文本', value: 'text' },
                  { label: '百分比', value: 'percent' },
                ]} onChange={(formatType) => onChange({ formatType: String(formatType) })} />
              </label>
              {editor.scope === 'row' && (
                <label>
                  <span>值类型</span>
                  <Select value={editor.valueType} optionList={[
                    { label: '数值', value: 'number' },
                    { label: '文本', value: 'text' },
                    { label: '日期', value: 'date' },
                    { label: '布尔', value: 'boolean' },
                  ]} onChange={(valueType) => {
                    const nextValueType = String(valueType);
                    onChange({
                      valueType: nextValueType,
                      formatType: nextValueType === 'text' ? 'text' : editor.formatType === 'text' ? 'auto' : editor.formatType,
                    });
                  }} />
                </label>
              )}
            </div>
            {editor.scope === 'metric' && (editor.timeField || editor.filters.length > 0) && (
              <div className="formula-helper-block">
                <strong>保存时保留原有口径</strong>
                {editor.timeField && <p>时间字段为「{editor.timeField}」，不随预览分组变化。</p>}
                {editor.filters.length > 0 && <p>预览筛选　{filterSummary || '原筛选已停用'}</p>}
              </div>
            )}
            <div className="formula-template-row">
              {FORMULA_TEMPLATES.map((item) => <button key={item.value} type="button" className={editor.template === item.value ? 'active' : ''} onClick={() => onApplyTemplate(item.value)}>{item.label}</button>)}
            </div>
            <label className="formula-textarea-label">
              <span>公式</span>
              <textarea value={editor.formulaText} spellCheck={false} placeholder={editor.scope === 'metric' ? '例如 SAFE_DIVIDE(SUM([数值字段A]), SUM([数值字段B]))' : '例如 IF([状态字段]="目标值",[数值字段],0)'} onChange={(event) => onChange({ formulaText: event.currentTarget.value })} />
            </label>
            <div className="formula-option-row">
              <label><input type="checkbox" checked={editor.enabled} onChange={(event) => onChange({ enabled: event.currentTarget.checked })} /><span>启用</span></label>
              <label><input type="checkbox" checked={editor.agentManaged} onChange={(event) => onChange({ agentManaged: event.currentTarget.checked })} /><span>允许 AI 管理</span></label>
              {editor.scope === 'metric' && <Select className="formula-preview-group-control" prefix="预览分组" value={editor.groupField} optionList={sourceColumns.map((column) => ({ label: column, value: column }))} onChange={(groupField) => onChange({ groupField: String(groupField) })} />}
            </div>
          </section>
          <aside className="formula-editor-side">
            <div className="formula-helper-block">
              <strong>字段</strong>
              <div className="formula-chip-list">{fieldChoices.map((field) => <button key={field} type="button" onClick={() => onInsertField(field)}>{field}</button>)}</div>
            </div>
            <div className="formula-helper-block"><strong>函数</strong><p>{editor.scope === 'metric' ? 'SUM、AVG、MIN、MAX、COUNT、COUNT_DISTINCT、SAFE_DIVIDE、IF、ABS、ROUND、COALESCE、CONCAT' : 'IF、ABS、ROUND、COALESCE、CONCAT、SAFE_DIVIDE'}</p></div>
            <div className="formula-preview-block">
              <div className="formula-preview-head"><strong>{grouped ? '分组预览（最多 20 组）' : '计算结果'}</strong><Button size="small" loading={busy} onClick={onPreview}>预览</Button></div>
              {!!grouped && <strong>整体结果　{String(preview.rows[0]?.[preview.columns[0]] ?? '—')}</strong>}
              {preview ? (
                <div className="formula-preview-table-wrap">
                  <table className="formula-preview-table">
                    <thead><tr>{previewColumns.map((column) => <th key={column}>{column}</th>)}</tr></thead>
                    <tbody>{previewRows.slice(0, 20).map((row, index) => <tr key={index}>{previewColumns.map((column) => <td key={column}>{String(row[column] ?? '')}</td>)}</tr>)}</tbody>
                  </table>
                </div>
              ) : <div className="formula-preview-empty">保存前先预览。预览通过后，系统才允许保存公式。</div>}
            </div>
          </aside>
        </div>
    </AppDialogFrame>
  );
}
