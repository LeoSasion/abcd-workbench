import { useState } from 'react';
import Button from './Button';
import type { Report } from './businessTemplateApi';
import { downloadCsv } from './fileDownload';
import './styles-template-coverage.css';

export type Coverage = {
  scope: 'experience' | 'current'; tables: number; matched: number; missing: string[]; missingColumns: number;
  rows: { kind: string; total: number; complete: number; partial: number; kept: number; skipped: number; alternatives: number }[];
  components: number | null; uncheckedFilters: number;
};

export default function TemplateCoverage({ report, done, from, to, version }: {
  report: Report; done: boolean; from: string; to: string; version: number;
}) {
  const [issues, showIssues] = useState(false);
  const data = report.coverage;
  const problem = (item: Report['entries'][number]) => item.reason || item.kept || item.partial || item.checkFilters;
  const list = issues ? report.entries.filter(problem) : report.entries;
  const category = (e: Report['entries'][number]) => e.kept ? '保留' : e.reason ? '跳过'
    : e.partial ? (e.kind === '关系' ? '替代' : '部分') : '通过';
  const mode = done ? '已保存' : '预演';
  const pack = data?.scope === 'experience';
  const selection = pack ? '经验包 v' + version : '当前配置';
  function exportReport() {
    const context = { 来源: from, 目标: to, 状态: mode, 范围: selection };
    const tables = report.matches.map(m => ({ ...context, 分类: '原表', 名称: m.source,
      结果: !m.target ? '未匹配' : m.missing?.length ? '缺列' : '已匹配', 对应表: m.target,
      说明: m.reason || (m.missing ?? []).join('、') }));
    const rows = report.entries.map(x => ({ ...context, 分类: x.kind, 名称: x.name, 结果: category(x),
      说明: [x.reason || x.detail, x.checkFilters && '复核筛选取值'].filter(Boolean).join(' · '), 命中数: x.hits, 原行数: x.rows, 关联行数: x.joined }));
    downloadCsv('工作区复现核对_' + mode, [...Object.keys(context), '分类', '名称', '结果', '对应表', '说明',
      '命中数', '原行数', '关联行数'], [...tables, ...rows]);
  }
  return <section className="bt-coverage" aria-label="工作区复现核对">
    <header><strong>工作区复现核对 · {mode}</strong>
      <Button size="small" onClick={exportReport}>导出核对清单</Button></header>
    <p>{from} → {to} · {pack ? selection + ' 只带关系和公式。要复用视图与看板，请选择来源的当前配置。' :
      '核对的是配置和依赖。金额、退款归因、主播覆盖率需另做经营核对。'}</p>
    {data && <>
      <div className="bt-matrix"><table aria-label="复现明细统计">
        <thead><tr>{['配置', '来源', '完整', '部分', '保留', '跳过', '另加替代'].map(s => <th key={s}>{s}</th>)}</tr></thead>
        <tbody>{data.rows.map(r => <tr key={r.kind}><th scope="row">{r.kind}</th>
          <td>{r.total}</td><td>{r.complete}</td><td>{r.partial}</td><td>{r.kept}</td><td>{r.skipped}</td><td>{r.alternatives}</td></tr>)}</tbody>
      </table></div>
      <small>保留项沿用目标定义，尚未核实是否相同。替代关系单独计数。
        {data.components != null && ' 本次新增组件 ' + report.counts.widgets + ' / ' + data.components + ' 个。'}</small>
      {!!data.missing.length && <p className="bt-attention">未匹配 {data.missing.length} 张表 · {data.missing.join('、')}。请核对表名和表头，缺少的辅助表可返回后单独预演复用。</p>}
      {!!data.missingColumns && <p className="bt-attention">已匹配表中缺少 {data.missingColumns} 列，展开表与字段匹配查看。</p>}
      {!!data.uncheckedFilters && <p className="bt-attention">有 {data.uncheckedFilters} 项看板筛选字段需复核店铺和日期取值。</p>}
    </>}
    <details open={!!data?.missing.length || !!data?.missingColumns}>
      <summary>表与字段匹配 · {report.matches.filter(x => x.target).length} / {report.matches.length}</summary>
      {report.matches.map((m, i) => <div className="bt-item" key={i}><b>{m.source}</b><span>{m.target || m.reason}</span>
        <small>{m.target && m.shared + ' / ' + m.columns + ' 列'}{m.missing?.length ? ' · 缺 ' + m.missing.join('、') : ''}</small></div>)}
    </details>
    <header><strong>配置明细 · {list.length} 项</strong><label><input type="checkbox" checked={issues}
      onChange={e => showIssues(e.target.checked)} />只看待核对项</label></header>
    {list.length === 0 && <small>{issues ? '没有符合此筛选的配置项。' : '来源没有可列出的定义。'}</small>}
    {list.map((x, i) => <div className="bt-item" key={i}><b data-state={x.kept || x.partial ? 'partial' : x.reason ? 'stop' : 'ok'}>
      {x.kind} · {category(x)}</b><span>{x.name}</span><small>
        {x.hits !== undefined && '命中 ' + x.hits.toLocaleString() + ' / ' + x.rows?.toLocaleString() + '，关联后 ' + x.joined?.toLocaleString() + ' 行 · '}{x.reason || x.detail}</small></div>)}
  </section>;
}
