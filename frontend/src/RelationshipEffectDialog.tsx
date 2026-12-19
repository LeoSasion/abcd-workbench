import { useEffect, useState } from 'react';
import { AppDialogFrame } from './AppDialogFrame';
import Button from './Button';
import { previewEffect, type Effect, type Group } from './relationshipEvidenceApi';
import type { DataRelationshipConfig, DataRelationshipPreview } from './types';
import './styles-relationship-effect.css';

const groups = { unique: '唯一匹配', missing: '没匹配', multiple: '匹配到多条' } as const;
export default function RelationshipEffectDialog({ relation, target, source, onClose }: {
  relation: DataRelationshipConfig | DataRelationshipPreview;
  target: string; source: string; onClose: () => void;
}) {
  return <AppDialogFrame title="补字段效果预览" ariaLabel="补字段效果预览" eyebrow={target + ' ← ' + source} onClose={onClose}
    modalClassName="relationship-effect-dialog" actions={<Button onClick={onClose}>关闭</Button>}>
    <RelationshipEffectBody relation={relation} target={target} source={source} />
  </AppDialogFrame>;
}

export function RelationshipEffectBody({ relation, target, source, inline }: {
  relation: DataRelationshipConfig | DataRelationshipPreview; target: string; source: string; inline?: boolean;
}) {
  const [group, setGroup] = useState<Group>('unique');
  const [offset, setOffset] = useState(0);
  const [attempt, retry] = useState(0);
  const [page, setPage] = useState<{ request: string; effect: Effect }>();
  const [error, setError] = useState<{ request: string; message: string }>();
  const config = 'sqlShape' in relation
    ? { ...relation.sqlShape, fieldMappings: relation.fieldMappings }
    : { relationKey: relation.relationKey, expectedRelationshipRevision: relation.relationshipRevision };
  const request = JSON.stringify({ ...config, effectGroup: group, offset });
  useEffect(() => {
    const controller = new AbortController();
    setError(undefined);
    previewEffect(JSON.parse(request), { signal: controller.signal })
      .then(({ effect }) => { if (!controller.signal.aborted) setPage({ request, effect }); })
      .catch((reason: Error) => { if (!controller.signal.aborted) setError({ request, message: reason.message }); });
    return () => controller.abort();
  }, [request, attempt]);
  const effect = request === page?.request ? page.effect : undefined;
  const labels: Record<Effect['columns'][number]['side'], string> = { original: target + '原有', passthrough: source + (group === 'multiple' ? '候选' : '补入'),
    candidate: source + '原值', aggregate: source + '汇总补入', targetKey: target + '匹配键', sourceKey: source + '匹配键', sourceRow: source + '记录', reason: '未匹配' };
  const num = (n: number) => n.toLocaleString('zh-CN');
  const counts = effect?.counts;
  const total = counts && counts.unique + counts.multiple + counts.missing;
  return <>
    {inline && counts && !!total && <div className="su-segments">
      <strong>{target} · 共 {num(total)} 行</strong><span>唯一匹配 {(100 * counts.unique / total).toFixed(1)}%</span>
      <div>{(Object.keys(groups) as Group[]).map(key => <i key={key} data-part={key} style={{ width: (counts[key] / total * 100) + '%' }} />)}</div>
    </div>}
    <p className="effect-keys">{relation.fieldMappings.map(m => target + ' · ' + m.leftField + ' = ' + source + ' · ' + m.rightField).join('　且　')}</p>
    <div className="effect-groups" aria-label={'按' + target + '记录分组'}>{(Object.keys(groups) as Group[]).map(key =>
      <button type="button" key={key} aria-pressed={group === key} onClick={() => { setGroup(key); setOffset(0); }}>
        <span>{groups[key]}</span><strong>{counts ? num(counts[key]) : '…'} <small>行</small></strong>
      </button>)}</div>
    {error?.request === request ? <p role="alert">{error.message} <Button onClick={() => retry(n => n + 1)}>重试</Button></p>
      : !effect ? <p role="status">正在读取匹配明细…</p>
      : !effect.rows.length ? <p role="status">此页没有{groups[group]}的{target}记录。</p>
      : <>
        <p className="effect-note">{group === 'multiple'
          ? `${num(effect.counts.multiple)} 行${target}共命中 ${num(effect.candidateRows)} 条候选，单行最多 ${num(effect.maxMatches)} 条。每条候选各占一行，要求唯一匹配的字段无法取值。`
          : group === 'missing' ? '来源表中没有满足全部匹配条件和来源筛选的记录。' : '每条目标记录命中一条来源记录。'}</p>
        <div className="effect-scroll" tabIndex={0} role="region" aria-label="补字段明细"><table><thead><tr>
          <th>{target}{effect.hasTargetId ? '记录 ID' : '行序'}</th><th>命中数</th>{effect.columns.map((col, i) => <th key={i}><small>{labels[col.side]}</small>{col.field}</th>)}
        </tr></thead><tbody>{effect.rows.map((row, index) => <tr key={offset + index}>
          <th scope="row">{effect.hasTargetId ? row.targetId ?? '—' : num(row.target)}</th><td>{row.matches}</td>{effect.columns.map((col, i) => {
            const different = group === 'unique' && col.side === 'passthrough' && effect.columns[i - 1]?.side === 'original'
              && row.values[i] !== row.values[i - 1];
            return <td key={i} data-side={col.side}>{row.values[i] ?? '—'}{different && <small>与原值不同</small>}</td>;
          })}
        </tr>)}</tbody></table></div>
      </>}
    {effect && (offset > 0 || effect.hasMore) && <nav className="effect-pages" aria-label="明细翻页">
      <Button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - effect.pageSize))}>上一页</Button>
      <span>第 {Math.floor(offset / effect.pageSize) + 1} 页 · {group === 'multiple' ? '候选' : '记录'} {effect.rows.length ? num(offset + 1) + '–' + num(offset + effect.rows.length) : '—'} / {num(group === 'multiple' ? effect.candidateRows : effect.counts[group])}</span><Button disabled={!effect.hasMore} onClick={() => setOffset(offset + effect.pageSize)}>下一页</Button>
    </nav>}
  </>;
}
