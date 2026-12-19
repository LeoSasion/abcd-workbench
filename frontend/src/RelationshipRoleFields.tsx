import './styles-relationship-editor.css';
import { useEffect, useState } from 'react';
import { fetchFieldMatches, type Match } from './relationshipEvidenceApi';
import type { NavigationModule } from './types';
import type { FieldPair } from './useRelationshipWorkbenchController';

export function RelationshipRoleFields({ modules, target, source, onTarget, onSource, onMatch }: {
  modules: NavigationModule[]; target: string; source: string;
  onTarget: (key: string) => void; onSource: (key: string) => void; onMatch: (pair: FieldPair) => void;
}) {
  const [matches, setMatches] = useState<Match[]>([]);
  useEffect(() => {
    const abort = new AbortController();
    setMatches([]);
    if (target && source) {
      void fetchFieldMatches(target, source, { signal: abort.signal })
        .then(({ matches: rows }) => { if (!abort.signal.aborted) setMatches(rows); })
        .catch(() => { /* Manual field selection remains available. */ });
    }
    return () => abort.abort();
  }, [target, source]);
  return <><div className="relationship-form-grid">
    {([{ title: '补到哪张表', key: target, other: source, change: onTarget },
       { title: '从哪张表取', key: source, other: target, change: onSource }]).map((side) =>
      <label className="field-block" key={side.title}><span>{side.title}</span><select aria-label={side.title} value={side.key} onChange={(e) => side.change(e.target.value)}>
        <option value="">选择数据表</option>{modules.map((m) => <option key={m.tableKey} value={m.tableKey} disabled={m.tableKey === side.other}>{m.name}</option>)}
      </select></label>)}
  </div>{matches.length > 0 && <details><summary>可采用的字段匹配（{matches.length}）</summary>
    {matches.map(({ left, right, confidence, status }) => <button type="button" key={JSON.stringify([left.field, right.field])}
      onClick={() => onMatch({ leftTableKey: left.tableKey, rightTableKey: right.tableKey, leftField: left.field, rightField: right.field })}>
      {left.field} = {right.field} · {confidence}% · {status}
    </button>)}</details>}</>;
}
