import { useState } from 'react';
import Button from '../Button';
import type { DataRelationshipConfig, DataRelationshipFieldMapping as Mapping } from '../types';
import { RelationshipEffectBody } from '../RelationshipEffectDialog';
import { compareMapping, type MappingComparison, type Group } from '../relationshipEvidenceApi';
import { useLatestRequest } from '../useLatestRequest';

type MatchProps = {
  relation: DataRelationshipConfig; target: string; source: string;
  leftFields: string[]; rightFields: string[];
  onEdit?: (pair?: Mapping) => void;
};
const labels = { unique: '唯一匹配', multiple: '匹配到多条', missing: '未匹配' };
const num = (n: number) => n.toLocaleString('zh-CN');

function TrialResult({ result, target }: { result: MappingComparison; target: string }) {
  const { before, after, changes, fields } = result;
  const total = before.unique + before.multiple + before.missing;
  if (!total) return <p role="status">{target}目前没有记录，无法比较。</p>;
  const lost = after.missing - before.missing;
  const toUnique = changes.find(c => c.after === 'unique')?.count ?? 0;
  const fromUnique = changes.find(c => c.before === 'unique')?.count ?? 0;
  return <div className="su-outcome">
    <div role="status">
      <strong>共 {num(total)} 行</strong>
      {changes.length ? <>
        <span>{num(toUnique)} 行从多条变为唯一匹配</span>
        <span data-loss={lost > 0}>新增未匹配 {num(lost)} 行{lost > 0 && `，其中 ${num(fromUnique)} 行原来唯一匹配`}</span>
      </> : <span>加入条件后，各行的匹配分组没有变化。</span>}
    </div>
    <div className="su-counts">{(Object.keys(labels) as Group[]).map(k => {
      const delta = after[k] - before[k];
      return <section key={k} data-improved={k === 'unique' && delta > 0}>
        <small>{labels[k]}</small>
        <span aria-label={labels[k] + '当前 ' + num(before[k]) + ' 行，试算后 ' + num(after[k]) + ' 行'}>
          {num(before[k])} <i>→</i> <b>{num(after[k])}</b>
        </span>
        <em data-loss={k === 'missing' && delta > 0}>{delta ? (delta > 0 ? '+' : '') + num(delta) : '不变'}</em>
      </section>;
    })}</div>
    {changes.map(c => <details key={c.before + c.after}>
      <summary>{labels[c.before]} → {labels[c.after]} · {num(c.count)} 行 <small>查看 {c.examples.length} 条样例</small></summary>
      <div className="effect-scroll" tabIndex={0} role="region" aria-label="试算变化样例"><table>
        <thead><tr><th>目标记录 ID</th>{fields.map(f => <th key={f}>{f}</th>)}<th>来源命中数</th></tr></thead>
        <tbody>{c.examples.map((row, i) => <tr key={i}><th scope="row">{row.id ?? '—'}</th>
          {row.values.map((v, j) => <td key={j}>{v?.trim() ? v : '（空）'}</td>)}
          <td>{num(row.oldMatches)} → {num(row.newMatches)}</td>
        </tr>)}</tbody></table></div>
    </details>)}
  </div>;
}

function MappingTrial({ relation, target, source, leftFields, rightFields, onEdit }: MatchProps) {
  const { relationshipRevision, fieldMappings, preAggregation, relationKey } = relation;
  const left = leftFields.filter(k => k !== 'id' && !fieldMappings.some(m => m.leftField === k));
  const right = rightFields.filter(k => k !== 'id' && !fieldMappings.some(m => m.rightField === k)
    && !preAggregation?.measures.some(m => m.outputField === k));
  const suggestion = left.find(f => right.includes(f)) ?? '';
  const [pair, setPair] = useState<Mapping>({ leftField: suggestion, rightField: suggestion });
  const [state, setState] = useState<{ busy?: boolean; result?: MappingComparison; error?: string }>({});
  const request = useLatestRequest(true);
  const { busy, result, error } = state;

  function choose(next: Mapping) {
    request.cancel();
    setPair(next);
    setState({});
  }
  async function run() {
    if (!relationshipRevision || busy || !pair.leftField || !pair.rightField) return;
    const lease = request.begin();
    setState({ busy: true });
    try {
      const { comparison } = await compareMapping(relationKey, relationshipRevision, pair, { signal: lease.controller.signal });
      if (request.isCurrent(lease)) setState({ result: comparison });
    } catch (e) {
      if (request.isCurrent(lease)) setState({ error: e instanceof Error ? e.message : '试算失败，请重试' });
    } finally {
      request.finish(lease);
    }
  }
  if (!relationshipRevision || !left.length || !right.length) return <section className="su-guide">
    <h3>核对每行命中的来源记录</h3><p>点击「核对匹配」查看唯一匹配、未匹配和多条命中的明细。</p></section>;
  return <section className="su-guide">
    <h3>试加一组匹配条件</h3>
    <p>沿用当前来源筛选，按汇总前的来源记录数分组。试算不会修改已保存的关系。</p>
    <div className="su-try">
      <label>{target}<select aria-label="试算目标字段" value={pair.leftField} onChange={e => {
        const field = e.target.value;
        choose({ leftField: field, rightField: right.includes(field) ? field : '' });
      }}><option value="">选择目标字段</option>{left.map(f => <option key={f}>{f}</option>)}</select></label>
      <i>＝</i>
      <label>{source}<select aria-label="试算来源字段" value={pair.rightField}
        onChange={e => choose({ ...pair, rightField: e.target.value })}>
        <option value="">选择来源字段</option>{right.map(f => <option key={f}>{f}</option>)}
      </select></label>
      <Button theme={result ? 'light' : 'solid'} onClick={run} disabled={!!busy || !pair.leftField || !pair.rightField}>
        {busy ? '试算中…' : result ? '重新试算' : '试算影响'}
      </Button>
      {onEdit && result && result.before.unique + result.before.multiple + result.before.missing > 0 &&
        <Button theme="solid" onClick={() => onEdit(pair)}>带入编辑</Button>}
    </div>
    {error && <p role="alert">{error}</p>}
    {result && <TrialResult result={result} target={target} />}
    {result && onEdit && <small>带入后可调整并保存草案。要用于新组件，需重新预览并保存验证结果。</small>}
  </section>;
}

export default function StudioMatch(props: MatchProps) {
  const { relation, target, source, onEdit } = props;
  const [preview, setPreview] = useState(false);
  return <div className="su-match">
    <div className="su-map">
      <div><small>目标表</small><strong>{target}</strong></div><span>同时满足</span>
      <div><small>来源表</small><strong>{source}</strong></div>
      {relation.fieldMappings.map((pair, i) => <section key={i}>
        <b>{pair.leftField}</b><i><span>＝</span></i><b>{pair.rightField}</b>
      </section>)}
    </div>
    <div className="su-actions"><strong>{relation.fieldMappings.length} 组匹配条件</strong>
      {onEdit && <Button onClick={() => onEdit()}>调整条件</Button>}
      <Button theme="solid" onClick={() => setPreview(!preview)}>{preview ? '收起明细' : '核对匹配'}</Button>
    </div>
    {preview && <div className="su-effect"><RelationshipEffectBody relation={relation} target={target} source={source} inline /></div>}
    <div hidden={preview}><MappingTrial {...props} /></div>
  </div>;
}
