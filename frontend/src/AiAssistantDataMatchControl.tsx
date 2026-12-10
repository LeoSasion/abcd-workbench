import { formatProfilePercent } from './fieldSemantics';

type MatchOption = Record<string, unknown>;
type AiAssistantDataMatchControlProps = Record<'currentTableValue' | 'currentBusinessScopeKey' | 'reason', string> & {
  tableOptions: MatchOption[];
  fieldOptions: MatchOption[];
  businessScopeCandidates: MatchOption[];
  currentFieldValues: string[];
  multiField: boolean;
  onTableChange: (value: string) => void;
  onFieldChange: (values: string[]) => void;
  onBusinessScopeChange: (value: string) => void;
};

export function scopeExpression(scope: MatchOption) {
  const filters = Array.isArray(scope.filters) ? scope.filters as MatchOption[] : [];
  return filters.map((filter) => `${String(filter.field ?? '')}${String(filter.operator) === 'contains' ? '包含' : '='}${String(filter.value ?? '')}`).join('；');
}

function MatchSelect({ options, value, field, onChange }: {
  options: MatchOption[];
  value: string;
  field?: boolean;
  onChange: (value: string) => void;
}) {
  const valueKey = field ? 'id' : 'tableKey';
  const labelKey = field ? 'field' : 'name';
  return (
    <select className="agent-match-select" aria-label={field ? '匹配字段' : '匹配数据表'} value={value} onChange={(event) => onChange(event.currentTarget.value)}>
      {options.map((candidate) => (
        <option key={String(candidate[valueKey] ?? candidate.label)} value={String(candidate[valueKey] ?? '')}>
          {String(candidate[labelKey] ?? candidate.label ?? '未命名')}
        </option>
      ))}
    </select>
  );
}

export function AiAssistantDataMatchControl({ tableOptions, fieldOptions, businessScopeCandidates, currentTableValue, currentFieldValues, currentBusinessScopeKey, multiField, reason, onTableChange, onFieldChange, onBusinessScopeChange }: AiAssistantDataMatchControlProps) {
  const selectedScope = businessScopeCandidates.find((scope) => String(scope.key ?? '') === currentBusinessScopeKey) ?? businessScopeCandidates[0];
  return (
    <>
      <div className="agent-match-control-stack">
        <label>
          <span>数据表</span>
          {tableOptions.length > 1
            ? <MatchSelect options={tableOptions} value={currentTableValue} onChange={onTableChange} />
            : <strong>{String(tableOptions[0]?.name ?? '未明确')}</strong>}
        </label>
        {selectedScope && (
          <div className="agent-match-field-control">
            <span>业务口径</span>
            <select className="agent-match-select" aria-label="业务口径" value={String(selectedScope.key ?? '')} onChange={(event) => onBusinessScopeChange(event.currentTarget.value)}>
              {businessScopeCandidates.map((scope, index) => (
                <option key={String(scope.key ?? index)} value={String(scope.key ?? '')}>
                  {index === 0 ? '推荐 · ' : ''}{String(scope.label ?? '未命名口径')}
                </option>
              ))}
            </select>
            <em role="status">全部条件同时满足：{scopeExpression(selectedScope)} · 命中 {Number(selectedScope.matchedRows ?? 0).toLocaleString()} 行 · 置信度 {formatProfilePercent(Number(selectedScope.confidence))}</em>
            <em>{String(selectedScope.reason ?? '基于字段取值与联合样本分布推断')}</em>
          </div>
        )}
        {!selectedScope && <div className="agent-match-field-control">
          <span>{multiField ? '字段（可多选）' : '字段'}</span>
          {multiField ? (
            <div className="agent-match-field-list" role="group" aria-label="匹配字段">
              {fieldOptions.map((candidate) => {
                const value = String(candidate.id ?? '');
                const selected = currentFieldValues.includes(value);
                return (
                  <label key={value || String(candidate.label)}>
                    <input type="checkbox" checked={selected} onChange={() => onFieldChange(selected ? currentFieldValues.filter((item) => item !== value) : [...currentFieldValues, value])} />
                    <span>{String(candidate.field ?? candidate.label ?? '未命名字段')}</span>
                  </label>
                );
              })}
            </div>
          ) : fieldOptions.length > 1
            ? <MatchSelect options={fieldOptions} value={currentFieldValues[0] ?? ''} field onChange={(value) => onFieldChange([value])} />
            : <strong>{String(fieldOptions[0]?.field ?? '暂无可选字段')}</strong>}
        </div>}
      </div>
      {!selectedScope && <em>{reason}</em>}
    </>
  );
}
