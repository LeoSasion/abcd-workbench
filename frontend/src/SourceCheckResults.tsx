import { useEffect, useState } from 'react';
import { IconClock } from '@douyinfe/semi-icons';
import { formatLocalTimestamp } from './displayFormat';
import { checkOptions, distributionRanges, type CheckName, type FieldCheckResult } from './fieldChecks';
import { readFieldHistory } from './fieldCheckApi';
import type { FieldProfileConfig } from './types';

const count = (n: number | undefined) => n === undefined ? '—' : n.toLocaleString('zh-CN') + ' 行';
const numeric = (n: number | null | undefined) => n == null ? '无有效数值' : n.toLocaleString('zh-CN', { maximumSignificantDigits: 15 });
const percent = (n: number, total: number) => total ? (100 * n / total).toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + '%' : '—';

function Bars({ items, total }: { items: { label: string; count: number }[]; total?: number }) {
  const maximum = total || Math.max(1, ...items.map(item => item.count));
  return <div className="src-bars">{items.length ? items.map((item, index) => <div key={index}>
    <span title={item.label}>{item.label}</span>
    <i aria-hidden="true"><b style={{ width: Math.min(100, 100 * item.count / maximum) + '%' }} /></i>
    <strong>{count(item.count)}{total !== undefined && ' · ' + percent(item.count, total)}</strong>
  </div>) : <p>没有非空取值</p>}</div>;
}

function ProfileHistory({ cached, totalRows }: { cached: FieldProfileConfig; totalRows: number }) {
  const [profile, setProfile] = useState(cached.analysis ? cached : undefined);
  const [error, setError] = useState('');
  useEffect(() => {
    if (cached.analysis) return;
    const controller = new AbortController();
    readFieldHistory(cached.tableKey, cached.field, cached.rowCount, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setProfile(data); })
      .catch(reason => { if (!controller.signal.aborted) setError(reason.message); });
    return () => controller.abort();
  }, [cached]);
  if (error) return <p role="alert">{error}</p>;
  if (!profile) return <p role="status">正在读取历史统计…</p>;
  const a = profile.analysis;
  const analysis = a?.stats && a.distribution?.items && a.details?.items && a.advice ? a : undefined;
  return <>
    <div className="src-note history"><IconClock aria-hidden="true" /><span>分析时共 {count(profile.rowCount)} · {profile.updatedAt ? formatLocalTimestamp(profile.updatedAt) : '未记录时间'}<br />
      {profile.rowCount !== totalRows ? '记录数已变化，历史结果仅供参考。' : '未重新核验数据变化。全表指分析时的全部记录。'}</span></div>
    {analysis ? <>
      <h3>完整分析记录</h3>
      <dl>{analysis.stats.map(s => <div key={s.label}><dt>{s.label}<small>{s.hint}</small></dt><dd>{s.value}</dd></div>)}</dl>
      <h3>{analysis.distribution.title}</h3><p>{analysis.distribution.basis}</p>
      <Bars items={analysis.distribution.items} />
      <h3>{analysis.details.title}</h3><p>{analysis.details.basis}</p>
      <dl>{analysis.details.items.map(s => <div key={s.label}><dt>{s.label}</dt><dd>{s.value}</dd></div>)}</dl>
      {analysis.advice.map(note => <p key={note}>{note}</p>)}
    </> : <p>非空 {count(profile.nonEmptyCount)}，空白 {count(profile.emptyCount)}，不同取值 {profile.truncated ? '至少 ' : ''}{profile.distinctCount} 种。</p>}
    {profile.values?.length > 0 && <><h3>常见值 · 占非空行比例</h3>
      <Bars items={profile.values.map(item => ({ label: item.value, count: item.count }))} total={profile.nonEmptyCount} /></>}
  </>;
}

export default function SourceCheckResults({ result, totalRows, cachedProfile }: {
  result: FieldCheckResult | 'profile'; totalRows: number; cachedProfile?: FieldProfileConfig;
}) {
  if (result === 'profile') return cachedProfile ? <ProfileHistory cached={cachedProfile} totalRows={totalRows} /> : <p>历史统计已失效。</p>;
  const { stats: s, scope, sampledAt, checkedAt, checks, cacheHit } = result;
  const sample = scope === 'sample';
  function row(label: string, text: string, alert = false) {
    return <div><dt>{label}</dt><dd className={alert ? 'src-attention' : undefined}>{text}</dd></div>;
  }
  function content(key: CheckName) {
    switch (key) {
      case 'blank': return <dl>{row('空白', count(s.blank), Boolean(s.blank))}{row('非空', count(s.rows - s.blank!))}</dl>;
      case 'duplicates': return <>
        <dl>{row('多出的重复行', count(s.duplicates), Boolean(s.duplicates))}</dl>
        <p>忽略空白，同一编号从第二次出现起计数。{sample && '样本中没有重复也不能证明全表唯一。'}</p></>;
      case 'distinct': return <dl>{row('不同的非空值', s.distinct!.toLocaleString() + ' 种')}</dl>;
      case 'top': return <><p>按出现次数排列，最多 8 种。占比以 {count(s.nonEmpty)}非空值为分母。</p>
        <Bars items={s.top!.map(item => ({ label: item.value, count: item.count }))} total={s.nonEmpty} /></>;
      case 'zeroDash': return <dl>{row('数值等于 0', count(s.zero))}{row('原文「-」', count(s.dash))}</dl>;
      case 'numberFormat': return <dl>{row('有效数值', count(s.numbers))}
        {!checks.includes('zeroDash') && row('原文「-」', count(s.dash))}
        {row('其他无法识别的非空值', count(s.invalidNumbers), Boolean(s.invalidNumbers))}</dl>;
      case 'range': return <dl>{row('最小值', numeric(s.minimum))}{row('最大值', numeric(s.maximum))}</dl>;
      case 'median': return <dl>{row('有效数值的中位数', numeric(s.median))}</dl>;
      case 'distribution': return <><p>只统计有效数值，百分数按小数计算。</p>
        <Bars items={distributionRanges.map((label, i) => ({ label, count: s.distribution![i] }))} /></>;
      case 'dateFormat': return <dl>{row('有效日期时间', count(s.dates))}{row('原文「-」', count(s.dash))}
        {row('其他无法识别的非空值', count(s.invalidDates), Boolean(s.invalidDates))}</dl>;
      case 'dateRange': return <dl>{row('最早时间', s.earliest || '无有效日期')}{row('最晚时间', s.latest || '无有效日期')}</dl>;
      case 'length': return <dl>{row('最短', s.shortest == null ? '无内容' : s.shortest + ' 字')}{row('最长', s.longest == null ? '无内容' : s.longest + ' 字')}</dl>;
      case 'spaces': return <dl>{row('含首尾空格的非空记录', count(s.spaces))}</dl>;
    }
  }
  return <div className="src-result" role="status">
    <div className="src-note history"><IconClock aria-hidden="true" /><span>
      {sample ? '样本结果 · 前 ' : '全表结果 · '}{count(s.rows)} · {formatLocalTimestamp(checkedAt)}{cacheHit && ' · 已复用'}<br />
      {sample ? '仅代表这批样本' + (sampledAt ? '，取自 ' + formatLocalTimestamp(sampledAt) + ' 的工作区快照。' : '。')
        : s.rows !== totalRows ? '行数与打开时不一致，请刷新数据源。' : '按检查时的原表统计，不受预览筛选影响。'}
    </span></div>
    {checks.map(key => <section key={key}><h3>{checkOptions[key][0]}</h3>{content(key)}</section>)}
    {s.dash !== undefined && s.dash > 0 && <div className="src-note warning">原文「-」单独统计，没有计入零值或空白。</div>}
  </div>;
}
