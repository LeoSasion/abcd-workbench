import { useMemo, useState, type ReactNode } from 'react';
import { IconArrowRight, IconGridView, IconFilter, IconApps, IconSearch } from '@douyinfe/semi-icons';
import { workflowChecks, type AssetCheck, type CheckGroup } from './workflowChecks';
import Button from '../Button';
import './workflow.css';
import type { ImportFollowUpTarget } from '../importJobModel';
import type { DashboardDataPayload } from '../types';
import type { Area, OpenAsset } from '../workspaceNavigation';

export default function StudioWorkflow({ payload, openAsset, openTable, onReview, navigate, guidance }: {
  guidance: ReactNode;
  payload: DashboardDataPayload; openAsset: OpenAsset; openTable: (target: ImportFollowUpTarget) => void;
  onReview: () => void; navigate: (area: Area) => void;
}) {
  const checks = useMemo(() => workflowChecks(payload), [payload]);
  const [filter, setFilter] = useState('待核对');
  const [group, setGroup] = useState<CheckGroup | '全部'>('全部');
  const [search, setSearch] = useState('');
  const tables = payload.config.navigation.filter(t => t.type === 'table' && t.tableKey);
  const pending = checks.filter(c => c.group === '关系');
  const checking = filter === '待核对';
  const tabs = {
    待核对: checks.length, 数据源: tables.length, 视图: payload.config.tableViews.length, 仪表盘: payload.config.dashboards.length,
  };
  const term = search.trim().toLocaleLowerCase();
  const matches = (...values: string[]) => !term || values.some(v => v.toLocaleLowerCase().includes(term));
  const visible = checks.filter(c => (group === '全部' || c.group === group) && (matches(c.title, c.source, c.reason)
    || c.affected?.some(row => matches(row.name, row.title))));
  const links = {
    数据源: tables.map(t => ({ title: t.name, text: (payload.summary.tableCounts[t.tableKey]?.toLocaleString() ?? '—') + ' 行',
      open: () => openTable({ moduleKey: t.moduleKey, tableKey: t.tableKey, tableName: t.name }) })),
    视图: payload.config.tableViews.map(v => ({ title: v.name, text: tables.find(t => t.tableKey === v.tableKey)?.name ?? v.tableKey, open: () => openAsset('views', v.viewKey) })),
    仪表盘: payload.config.dashboards.map(d => ({ title: d.name, text: '打开画布', open: () => openAsset('dashboards', d.key) })),
  };
  const items = links[filter as keyof typeof links]?.filter(item => matches(item.title, item.text));
  const hasItems = checking ? visible.length : items?.length;
  function open(check: AssetCheck) {
    if (check.group === '关系') openAsset('connectors', check.key);
    else if (check.group === '视图') openAsset('views', check.key);
    else openAsset('dashboards', check.key, check.widget);
  }
  const top = checks[0];
  const problems = checks.length - pending.length;
  return <>
    {problems > 0 ? <div className="workflow-hero su-priority">
      <div>
        <strong>{problems} 项配置需要修复</strong>
        <p>建议先核对{top.group}「{top.title}」{top.affected?.length ? '，影响 ' + top.affected.length + ' 个看板组件。' : '。' + top.reason}</p>
      </div>
      <Button theme="solid" onClick={() => open(top)}>查看{top.group}<IconArrowRight aria-hidden="true" /></Button>
    </div> : guidance}
    <div className="su-flow">
    <section className="su-inventory" aria-label="资产核对">
      <header>
        <div className="su-tabs">{Object.entries(tabs).map(([name, count]) =>
          <button key={name} type="button" aria-pressed={name === filter} onClick={() => {
            setFilter(name);
            setSearch('');
            setGroup('全部');
          }}>{name} · {count}</button>)}</div>
        <label><IconSearch aria-hidden="true" /><input type="search" value={search} aria-label="查找当前列表"
          onChange={e => setSearch(e.target.value)} placeholder={checking ? '名称、字段或问题' : '查找' + filter} /></label>
      </header>
      {checking && !!checks.length && <div className="su-check-options" role="group" aria-label="按核对对象筛选">
        {(['全部', '视图', '组件', '关系'] as const).map(name => <button type="button" key={name}
          aria-pressed={group === name} onClick={() => setGroup(name)}>
          {name} {name === '全部' ? checks.length : checks.filter(c => c.group === name).length}
        </button>)}
        <small role="status">显示 {visible.length} 项</small>
      </div>}
      <div className="su-assets" key={filter + group + term}>
        {!hasItems && <div className="su-blank">
          <strong>{term ? '没有匹配项' : checking ? '当前没有' + (group === '全部' ? '' : group) + '待核对项' : '尚无' + filter}</strong>
          {term && <button type="button" className="su-button" onClick={() => setSearch('')}>清空搜索</button>}
        </div>}
        {checking && visible.map(c => <div key={JSON.stringify([c.group, c.key, c.widget])} className="su-check">
          <button type="button" className="su-link" onClick={() => open(c)}>
            <small data-kind={c.group}>{c.group}</small>
            <div><strong>{c.title}</strong><span>{c.source}</span><p>{c.reason}</p></div>
            <b>{c.group === '组件' ? '定位组件' : '打开' + c.group}</b><IconArrowRight />
          </button>
          {!!c.affected?.length && <details>
            <summary>影响 {new Set(c.affected.map(a => a.board)).size} 张看板的 {c.affected.length} 个组件</summary>
            {c.affected.map(a => <button className="su-link" type="button" key={JSON.stringify([a.board, a.widget])}
              onClick={() => openAsset('dashboards', a.board, a.widget)}>{a.name} · {a.title}<IconArrowRight /></button>)}
          </details>}
        </div>)}
        {items?.map(({ title, text, open }, i) => <button className="su-link" key={i} type="button" onClick={open}>
          <strong>{title}</strong><span>{text}</span><IconArrowRight /></button>)}
      </div>
    </section>
    <section><h3>分析路径</h3>
      <button className="su-link" type="button" onClick={() => navigate('sources')}><IconGridView />检查原始数据<span>{tables.length} 张表</span><IconArrowRight /></button>
      <button className="su-link" type="button" onClick={() => navigate('connectors')}><IconFilter />核对匹配规则<span>{pending.length} 条待核对</span><IconArrowRight /></button>
      <button className="su-link" type="button" onClick={onReview}><IconApps />日常复盘<span>比较两期经营指标</span><IconArrowRight /></button>
      <p className="su-scope">待核对项来自已保存的视图、组件绑定和启用的关系。空值与重复记录可在数据源中单独核对。</p>
    </section>
    </div>
  </>;
}
