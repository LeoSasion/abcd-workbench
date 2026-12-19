import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { IconArrowRight, IconChevronRight, IconLink, IconSearch, IconShieldStroked, IconStar, IconStarStroked } from '@douyinfe/semi-icons';
import { isDateLikeColumn, isIdentifierColumn } from './dashboardModel';
import { formatLocalTimestamp } from './displayFormat';
import { checkOptions, suggestedChecks, type CheckChoice, type FieldCheckResult } from './fieldChecks';
import { fieldSemanticRoleLabel, sourceRole } from './fieldSemantics';
import { getSourceAssets } from './metadataImpact';
import { SourceFieldInspector } from './SourceFieldInspector';
import type { SourcePreview } from './studio/sourcePreview';
import { getFieldLabel } from './tableFieldModel';
import type { CalculatedFieldConfig, DashboardDataPayload, FieldProfileConfig, FieldSemanticConfig, NavigationModule, TableFieldConfig } from './types';
import type { OpenAsset } from './workspaceNavigation';

export type SourcePanelKind = 'tableImport' | 'tableFields' | 'tableFilter';
export type SourceFieldProfileItem = {
  column: string;
  index: number;
  cachedProfile?: FieldProfileConfig;
  semantic?: FieldSemanticConfig;
  fieldConfig?: TableFieldConfig;
  calculated?: CalculatedFieldConfig;
};

function fieldUse(item: SourceFieldProfileItem) {
  const role = sourceRole(item.semantic, item.column);
  if (role && fieldSemanticRoleLabel(role) !== '未识别') return role;
  const type = item.calculated?.valueType ?? item.fieldConfig?.type;
  if (isIdentifierColumn(item.column)) return 'identifier';
  if (type === 'date' || type === 'datetime' || isDateLikeColumn(item.column)) return 'time';
  if (['number', 'numeric', 'currency', 'percent'].includes(type ?? '') || item.cachedProfile?.valueType === 'number') return 'measure';
  if (/状态|进度|status/i.test(item.column)) return 'status';
  if (item.cachedProfile?.groupable) return 'dimension';
  return 'text';
}

function readPreferences(key: string): Map<string, CheckChoice> {
  try {
    if (key) return new Map(JSON.parse(localStorage.getItem(key) || '[]'));
  } catch { /* Storage may be disabled. Keep this visit usable. */ }
  return new Map();
}

export function SourceQualityWorkbench({
  payload, module, openAsset, memberKey, fieldProfileItems, fieldConfigMap,
  totalRows, preview, setPreview, readOnly, onAnalyzeField, children,
}: {
  payload: DashboardDataPayload;
  module: NavigationModule;
  openAsset: OpenAsset;
  memberKey: string;
  fieldProfileItems: SourceFieldProfileItem[];
  fieldConfigMap: Map<string, TableFieldConfig>;
  totalRows: number;
  preview: SourcePreview;
  setPreview: (next: SourcePreview) => void;
  readOnly: boolean;
  onAnalyzeField: (field: string) => void;
  children?: ReactNode;
}) {
  const { tableKey } = module;
  const user = payload.workspace?.userWorkspaceKey;
  const workspace = payload.workspace?.key;
  const storage = user && workspace && memberKey ? 'abcd.fieldChecks.v1.' + JSON.stringify([user, workspace, memberKey, tableKey]) : '';
  const [saved, setSaved] = useState(() => readPreferences(storage));
  const [temporary, setTemporary] = useState(false);
  const [search, setSearch] = useState('');
  const [role, setRole] = useState('');
  const [pinned, setPinned] = useState(false);
  const [records, setRecords] = useState<FieldCheckResult[]>([]);
  const [opened, setOpened] = useState<FieldCheckResult | 'profile'>();
  const assets = useMemo(() => getSourceAssets(payload, module), [module, payload]);
  const impactCount = assets.relationships.length + assets.views.length + assets.widgets.length;
  const fields = useMemo(() => {
    const linked = new Set<string>();
    for (const relation of assets.relationships) for (const mapping of relation.fieldMappings ?? []) {
      linked.add(relation.leftTableKey === tableKey ? mapping.leftField : mapping.rightField);
    }
    return fieldProfileItems.map(item => {
      const label = item.calculated?.label || getFieldLabel(fieldConfigMap, item.column);
      const role = fieldUse(item);
      const usage = fieldSemanticRoleLabel(role);
      const suggestion = suggestedChecks(role, label);
      return { ...item, label, role, usage, suggestion, linked: linked.has(item.column),
        keyword: [label, item.column, usage, item.calculated ? '附加字段' : '原始字段'].join(' ').toLowerCase() };
    });
  }, [fieldConfigMap, fieldProfileItems, assets, tableKey]);
  const common = useMemo(() => {
    const map = new Map<string, CheckChoice>();
    for (const item of fields) {
      const prefs = saved.get(item.column);
      if (!Array.isArray(prefs?.checks) || fieldSemanticRoleLabel(prefs.purpose) === '未识别') continue;
      const valid = suggestedChecks(prefs.purpose, item.label).options.filter(key => prefs.checks.includes(key));
      if (valid.length) map.set(item.column, { purpose: prefs.purpose, checks: valid });
    }
    return map;
  }, [fields, saved]);
  const previous = fields.filter(item => item.cachedProfile);
  const keyword = search.trim().toLowerCase();
  const filtered = fields.filter(item => (!pinned || common.has(item.column)) && (!role || item.role === role)
    && (!keyword || item.keyword.includes(keyword)));
  const selectedFieldItem = filtered.find(item => item.column === preview.selected) ?? filtered[0];
  const tab = preview.tab;
  useEffect(() => {
    if (tab !== 'rows') return;
    setOpened(undefined);
    if (preview.selected && preview.selected !== selectedFieldItem?.column) {
      setSearch(''); setRole(''); setPinned(false);
    }
  }, [tab, preview.selected, selectedFieldItem?.column]);
  const tabs = [
    ['fields', '字段与质量', fields.length], ['impact', '关联影响', impactCount], ['records', '检查记录', records.length + previous.length],
  ] as const;
  function select(field: string, record?: FieldCheckResult | 'profile') {
    setOpened(record);
    if (record) { setSearch(''); setRole(''); setPinned(false); }
    setPreview({ ...preview, tab: 'fields', selected: field });
  }
  function remember(field: string, choice?: CheckChoice) {
    const next = new Map(common);
    if (choice) next.set(field, choice);
    else next.delete(field);
    setSaved(next);
    if (!next.size) setPinned(false);
    try {
      if (storage) localStorage.setItem(storage, JSON.stringify([...next]));
      setTemporary(!storage);
    } catch { setTemporary(true); }
  }
  return <div className="source-quality-shell">
    <nav className="src-tabs" aria-label="数据源内容">
      {tabs.map(([value, title, count]) => <button key={value} type="button" aria-pressed={value === tab}
        onClick={() => { setOpened(undefined); setPreview({ ...preview, tab: value }); }}>
        {title}<span>{count}</span>
      </button>)}
      {tab === 'rows' && <button type="button" aria-pressed="true" onClick={() => select(preview.selected)}>抽查原表 ×</button>}
      <small><IconShieldStroked aria-hidden="true" />{tab === 'rows' ? '仅预览，不修改原表' : '打开或切换字段不会运行检查'}</small>
    </nav>
    {tab === 'rows' && children}
    {tab === 'impact' && <section className="src-ledger" aria-label="关联影响">
      <h2>哪些地方用到了这张表？</h2>
      <p>更新原表前核对引用字段，更新后重新验证关联条件。</p>
      {!impactCount && <p>这张表暂时没有被关系、视图或看板组件引用。</p>}
      {assets.relationships.map(r => <button type="button" key={r.relationKey} onClick={() => openAsset('connectors', r.relationKey)}>
        <span>建模</span><strong>{r.name || r.relationKey}</strong><small>{(r.fieldMappings ?? []).map(m => m.leftField + ' ↔ ' + m.rightField).join('、')}</small><IconArrowRight aria-hidden="true" /></button>)}
      {assets.views.map(v => <button type="button" key={v.viewKey} onClick={() => openAsset('views', v.viewKey)}>
        <span>视图</span><strong>{v.name}</strong><small>打开视图</small><IconArrowRight aria-hidden="true" /></button>)}
      {assets.widgets.map(w => <button type="button" key={w.moduleKey} onClick={() => openAsset('dashboards', w.dashboardKey || 'default')}>
        <span>看板组件</span><strong>{w.title}</strong><small>打开仪表盘</small><IconArrowRight aria-hidden="true" /></button>)}
    </section>}
    {tab === 'records' && <section className="src-ledger" aria-label="检查记录">
      <h2>本次检查</h2>
      <p>{records.length ? '保留当前数据表最近 30 条结果，离开数据源后清空。' : '还没有检查记录。选择字段并运行检查后，结果会出现在这里。'}</p>
      {records.map((r, i) => <button key={i} type="button" onClick={() => select(r.field, r)}>
        <span>{r.scope === 'table' ? '全表' : '样本'} · {r.stats.rows.toLocaleString()} 行</span>
        <strong>{r.field} · {r.checks.map(key => checkOptions[key][0]).join('、')}</strong>
        <small>{formatLocalTimestamp(r.checkedAt)}</small><IconChevronRight aria-hidden="true" /></button>)}
      {previous.length > 0 && <><h2>上次完整分析</h2><p>点击只读取该字段保存的结果。历史记录没有重新核验原表变化。</p>
        {previous.map(item => <button key={item.column} type="button" onClick={() => select(item.column, 'profile')}>
          <span>{item.usage}</span><strong>{item.label}</strong>
          <small>{item.cachedProfile?.updatedAt ? formatLocalTimestamp(item.cachedProfile.updatedAt) : '未记录时间'}</small><IconChevronRight aria-hidden="true" /></button>)}
      </>}
    </section>}
    {tab === 'fields' && <section className="source-quality-workbench" aria-label="字段与质量">
      <div className="src-catalog">
        <div className="src-tools">
          <label><IconSearch aria-hidden="true" />
            <input type="search" aria-label="搜索字段" placeholder="搜索字段名或用途" value={search}
              onChange={event => { setSearch(event.target.value); setOpened(undefined); }} />
          </label>
          <select aria-label="按字段用途筛选" value={role} onChange={event => { setRole(event.target.value); setOpened(undefined); }}>
            <option value="">全部用途</option>
            {[...new Set(fields.map(item => item.role))].map(value => <option value={value} key={value}>{fieldSemanticRoleLabel(value)}</option>)}
          </select>
          <button type="button" aria-pressed={pinned} onClick={() => { setPinned(!pinned); setOpened(undefined); }}>
            {pinned ? <IconStar aria-hidden="true" /> : <IconStarStroked aria-hidden="true" />}常用检查 <span>{common.size}</span>
          </button>
        </div>
        <div className="src-directory">
          <div className="src-columns" aria-hidden="true"><span>列序</span><span>字段名称</span><span>字段用途</span><span>可检查的问题</span></div>
          <nav aria-label="字段列表">
            {filtered.map(item => <button key={item.column} type="button" className="source-quality-field-row"
              aria-current={selectedFieldItem?.column === item.column ? 'true' : undefined}
              onClick={() => select(item.column)}
              onKeyDown={event => {
                if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
                const node = event.currentTarget;
                const target = event.key === 'ArrowUp' ? node.previousElementSibling : event.key === 'ArrowDown' ? node.nextElementSibling
                  : event.key === 'Home' ? node.parentElement?.firstElementChild : node.parentElement?.lastElementChild;
                if (target instanceof HTMLButtonElement) { event.preventDefault(); target.focus(); target.click(); }
              }}>
              <span>{String(item.index + 1).padStart(2, '0')}</span>
              <span className="src-field-name"><strong title={item.label + ' · ' + item.column}>{item.label}</strong>
                {item.calculated && <small>附加</small>}
                {item.linked && <IconLink aria-label="用于关联" />}
                {common.has(item.column) && <IconStar aria-label="常用" />}
              </span>
              <span className={'source-role-tag role-' + item.role}>{item.usage}</span>
              <span className="src-question" title={item.suggestion.question}>{item.suggestion.question}</span>
              <IconChevronRight aria-hidden="true" />
            </button>)}
            {!filtered.length && <div className="src-no-fields">
              <strong>{pinned && !common.size ? '还没有常用检查' : '没有匹配的字段'}</strong>
              <span>{pinned && !common.size ? '在字段右侧点击“记住选项”，下次可以快速找到。' : '可以更换关键词或字段用途。'}</span>
              <button type="button" onClick={() => { setSearch(''); setRole(''); setPinned(false); }}>显示全部字段</button>
            </div>}
          </nav>
        </div>
        <footer><span>显示 {filtered.length} / {fields.length} 个字段</span><span>↑ ↓ 切换字段</span></footer>
      </div>
      {selectedFieldItem ? <SourceFieldInspector key={JSON.stringify([selectedFieldItem.column, selectedFieldItem.role])}
        item={selectedFieldItem} tableKey={tableKey} tableName={module.name} sampleRows={payload.tableData[tableKey] ?? []}
        totalRows={totalRows} sampledAt={payload.generatedAt} readOnly={readOnly}
        saved={common.get(selectedFieldItem.column)} temporary={temporary} onRemember={remember}
        opened={opened} onAnalyzeField={onAnalyzeField}
        onRecord={result => setRecords(list => [result, ...list].slice(0, 30))}
      /> : <div className="src-no-fields">选择一个字段查看可用检查</div>}
    </section>}
  </div>;
}
