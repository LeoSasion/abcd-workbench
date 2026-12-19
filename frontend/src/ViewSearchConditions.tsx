import Button from './Button';
import type { SearchScope } from './viewModel';

type Scope = SearchScope & { search?: string };
type Props = { scope: Scope; onChange: (value: Scope) => void };

export function ViewSearchConditions({ scope, onChange }: Props) {
  const terms = [...new Set([...(scope.searchTerms ?? []), scope.search].filter((s): s is string => !!s))];
  if (!terms.length && !scope.searchColumns) return null;
  return <div className="view-search-terms" role="group" aria-label="搜索条件">
    {terms.length > 0 && <span>同时包含</span>}
    {terms.map(term => <button key={term} type="button" title={term} aria-label={'移除搜索词「' + term + '」'} onClick={() => {
      const next = scope.searchTerms?.filter(item => item !== term);
      onChange({ ...scope, ...(scope.search === term ? { search: '' } : {}), searchTerms: next?.length ? next : undefined });
    }}><span>{term}</span> ×</button>)}
    {scope.searchColumns && <button type="button" title={'在这些列内搜索：' + scope.searchColumns.join('、')}
      aria-label="解除搜索字段限制" onClick={() => onChange({ ...scope, searchColumns: undefined })}>
      限定 {scope.searchColumns.length} 列 ×
    </button>}
  </div>;
}

export function RepairSearchColumns({ scope, onChange, columns }: Props & { columns: string[] }) {
  const valid = scope.searchColumns?.filter(field => columns.includes(field));
  return <Button size="small" onClick={() => onChange({ ...scope, searchColumns: valid?.length ? valid : undefined })}>
    {valid?.length ? '仅在剩余 ' + valid.length + ' 列搜索' : '改为搜索全部字段'}
  </Button>;
}
