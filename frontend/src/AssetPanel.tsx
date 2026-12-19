import { useEffect, useRef, useState } from 'react';
import Button from './Button';
import Input from '@douyinfe/semi-ui/lib/es/input';
import {
  IconApps,
  IconCopyStroked,
  IconDeleteStroked,
  IconEdit,
  IconFile,
  IconGridView,
  IconHistogram,
  IconListView,
  IconLockStroked,
  IconPlus,
  IconUpload,
} from '@douyinfe/semi-icons';
import { jobActionLabel, jobHasFailureStatus, jobIsActive, jobStatusMeta } from './importJobModel';
import type {
  DashboardDataPayload,
  NavigationModule,
  TableViewConfig,
  WorkspaceMemberRole,
} from './types';
import { isWorkspaceTableModule, AREA_NAV_LABELS } from './workspaceNavigation';
import type { Area, PanelKind } from './workspaceNavigation';
import { getViewAnalysisType } from './pivotModel';

type AssetPanelProps = {
  viewDrafts?: import('./viewDrafts').ViewDrafts;
  area: Area;
  payload: DashboardDataPayload;
  activeModule?: NavigationModule;
  activeDashboardKey: string;
  dashboardModuleCounts: ReadonlyMap<string, number>;
  onSelectDashboard: (dashboardKey: string) => void;
  onCreateDashboard: () => void;
  onRenameDashboard: (dashboardKey: string) => void;
  onDuplicateDashboard: (dashboardKey: string) => void;
  onDeleteDashboard: (dashboardKey: string) => void;
  onSelectSource: (module: NavigationModule) => void;
  onRenameSource: (module: NavigationModule) => void;
  onDeleteSource: (module: NavigationModule) => void;
  activeViewKey: string;
  onSelectView: (view: TableViewConfig) => void;
  onRenameView: (view: TableViewConfig) => void;
  onDuplicateView: (view: TableViewConfig) => void;
  onDeleteView: (view: TableViewConfig) => void;
  onCreateAsset: (area: Area) => void;
  onSelectArea: (area: Area) => void;
  openPanel: (kind: Exclude<PanelKind, null>) => void;
  dashboardReadOnly: boolean;
  memberRole: WorkspaceMemberRole;
  relationshipNavigatorHostRef?: (node: HTMLDivElement | null) => void;
};

export function AssetPanel({
  area,
  payload,
  activeModule,
  activeDashboardKey,
  dashboardModuleCounts,
  onSelectDashboard,
  onCreateDashboard,
  onRenameDashboard,
  onDuplicateDashboard,
  onDeleteDashboard,
  onSelectSource,
  onRenameSource,
  onDeleteSource,
  activeViewKey, viewDrafts,
  onSelectView,
  onRenameView,
  onDuplicateView,
  onDeleteView,
  onCreateAsset,
  onSelectArea,
  openPanel,
  dashboardReadOnly,
  memberRole,
  relationshipNavigatorHostRef,
}: AssetPanelProps) {
  const tables = payload.config.navigation.filter(isWorkspaceTableModule);
  const referenceSources = (payload.config.referenceSources ?? []).filter((source) => source.exists);
  const [search, setSearch] = useState('');
  const [onlyDrafts, setOnlyDrafts] = useState(false);
  const draftCount = viewDrafts?.size ?? 0;
  useEffect(() => { if (!draftCount) setOnlyDrafts(false); }, [draftCount]);
  const keyword = search.trim().toLowerCase();
  const hasSearch = Boolean(keyword);
  const matches = (...values: unknown[]) => !keyword || values.some(v => String(v ?? '').toLowerCase().includes(keyword));
  const activeList = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!hasSearch) activeList.current?.querySelector('.asset-item.active')?.scrollIntoView({ block: 'nearest' });
  }, [activeViewKey, activeDashboardKey, activeModule?.moduleKey, hasSearch]);
  const matchingTitles = new Map<string, string>();
  if (area === 'dashboards' && keyword) for (const module of payload.config.dashboardModules) {
    const key = module.dashboardKey ?? 'default';
    if (!matchingTitles.has(key) && matches(module.title)) matchingTitles.set(key, module.title);
  }
  const dashboards = area === 'dashboards' ? (payload.config.dashboards ?? [])
    .filter(d => matches(d.name, d.key) || matchingTitles.has(d.key)) : [];
  const filteredTables = tables.filter(m => matches(m.name, m.moduleKey, m.tableKey));
  const filteredReferenceSources = referenceSources.filter(s => matches(s.name, s.tableKey, '系统引用表 受保护'));
  const sources = new Map(tables.map(t => [t.tableKey, t.name]));
  const views = area === 'views' ? payload.config.tableViews.filter(view =>
    (!onlyDrafts || !draftCount || viewDrafts?.read(view)) && matches(view.name, view.tagName, view.viewKey, sources.get(view.tableKey),
      getViewAnalysisType(view) === 'pivot' ? '透视表' : '明细视图', viewDrafts?.read(view) ? '未保存 草稿' : '')) : [];
  const filteredJobs = (payload.config.importJobs ?? []).filter(job =>
    (jobIsActive(job) || jobHasFailureStatus(job))
    && matches(job.filename, job.tableName, job.tableKey, job.action, job.status, job.errorMessage));
  const canWrite = memberRole !== 'viewer';
  const dashboardActionsReadOnly = dashboardReadOnly || !canWrite;
  const createActionLabel = area === 'connectors'
    ? '新建关联'
    : area === 'sources' || area === 'jobs'
      ? '导入数据源'
      : area === 'views' && !tables.length
        ? '导入数据源'
      : `新建${AREA_NAV_LABELS[area]}`;
  return (
    <aside className={area === 'connectors' ? 'asset-panel relationship-asset-panel' : 'asset-panel'}>
      <div className="asset-header">
        <div>
          <span>分析资产</span>
          <strong>{AREA_NAV_LABELS[area]}</strong>
        </div>
        {canWrite && area !== 'workflow' && area !== 'connectors' && !(area === 'dashboards' && dashboardReadOnly) && (
          <Button
            icon={<IconPlus />}
            size="small"
            theme="borderless"
            aria-label={createActionLabel}
            title={createActionLabel}
            onClick={() => onCreateAsset(area)}
          />
        )}
      </div>
      {area !== 'connectors' && area !== 'workflow' && (
        <div className="asset-search">
          <Input aria-label={`搜索${AREA_NAV_LABELS[area]}`} placeholder={`搜索${AREA_NAV_LABELS[area]}`} value={search} onChange={setSearch} showClear />
        </div>
      )}
      {area === 'dashboards' && (
        <div className="asset-list" ref={activeList}>
          {hasSearch && !dashboards.length && <div className="asset-empty" role="status">
            <strong>没有匹配的仪表盘</strong><span>可按名称或组件标题查找。</span>
          </div>}
          {dashboards.map((dashboard) => {
            const match = matchingTitles.get(dashboard.key);
            const count = dashboardModuleCounts.get(dashboard.key) ?? 0;
            return (
              <div key={dashboard.key} className={dashboard.key === activeDashboardKey ? 'asset-item active' : 'asset-item'}>
                <button type="button" className="asset-item-main" onClick={() => onSelectDashboard(dashboard.key)}>
                  <IconHistogram />
                  <div>
                    <strong className="asset-title-line">
                      <span title={dashboard.name}>{dashboard.name}</span>
                    </strong>
                    <span title={match}>{match && !matches(dashboard.name) ? '组件 · ' + match : count + ' 个组件'}</span>
                  </div>
                </button>
                {!dashboardActionsReadOnly && (
                  <div className="asset-item-actions">
                    <Button size="small" theme="borderless" title="重命名仪表盘" aria-label={`重命名 ${dashboard.name}`} icon={<IconEdit />} onClick={(event) => { event.stopPropagation(); onRenameDashboard(dashboard.key); }} />
                    <Button size="small" theme="borderless" title="复制仪表盘" aria-label={`复制 ${dashboard.name}`} icon={<IconCopyStroked />} onClick={(event) => { event.stopPropagation(); onDuplicateDashboard(dashboard.key); }} />
                    <Button className="danger" size="small" theme="borderless" title="删除仪表盘" aria-label={`删除 ${dashboard.name}`} type="danger" icon={<IconDeleteStroked />} onClick={(event) => { event.stopPropagation(); onDeleteDashboard(dashboard.key); }} />
                  </div>
                )}
              </div>
            );
          })}
          {!dashboardActionsReadOnly && (
            <button type="button" className="asset-item muted" onClick={onCreateDashboard}>
              <IconPlus />
              <div>
                <strong>新建仪表盘</strong>
                <span>空白画布或模板</span>
              </div>
            </button>
          )}
        </div>
      )}
      {area === 'sources' && (
        <div className="asset-list source-assets" ref={activeList}>
          {filteredTables.map((module) => (
            <div key={module.moduleKey} className={module.moduleKey === activeModule?.moduleKey ? 'asset-item active' : 'asset-item'}>
              <button type="button" className="asset-item-main" onClick={() => onSelectSource(module)}>
                <IconListView aria-hidden="true" />
                <div>
                  <strong className="asset-title-line">
                    <span title={module.name}>{module.name}</span>
                  </strong>
                  <span>{(payload.summary.tableCounts[module.tableKey] ?? 0).toLocaleString()} 行 · {payload.tableColumns[module.tableKey]?.length ?? 0} 字段</span>
                </div>
              </button>
              {canWrite && <div className="asset-item-actions">
                <button type="button" title="重命名数据源" aria-label={`重命名 ${module.name}`} onClick={() => onRenameSource(module)}><IconEdit /></button>
                <button type="button" title="删除数据源" aria-label={`删除 ${module.name}`} className="danger" onClick={() => onDeleteSource(module)}><IconDeleteStroked /></button>
              </div>}
            </div>
          ))}
          {filteredReferenceSources.map((source) => (
            <div key={source.sourceKey} className="asset-item system-reference-asset">
              <button type="button" className="asset-item-main" aria-label={`打开系统引用表 ${source.name}`} disabled={!canWrite} onClick={() => openPanel('talent')}>
                <IconLockStroked />
                <div><strong className="asset-title-line"><span title={source.name}>{source.name}</span></strong><span className="system-reference-badge">系统引用表 · 受保护 · {source.rowCount} 行 · {source.columns.length} 字段</span></div>
              </button>
            </div>
          ))}
          {!filteredTables.length && !filteredReferenceSources.length && (
            <div className="asset-empty">
              <strong>{hasSearch ? '没有匹配的数据源' : '暂无数据源'}</strong>
              <span>{hasSearch ? '尝试更换关键词或清空搜索。' : '导入 CSV 或 Excel 工作簿，开始分析。'}</span>
            </div>
          )}
          {canWrite && <button type="button" className="asset-item muted" onClick={() => openPanel('tableImport')}>
            <IconUpload />
            <div>
              <strong>导入数据源</strong>
              <span>上传文件或配置连接器</span>
            </div>
          </button>}
        </div>
      )}
      {area === 'views' && draftCount > 0 && <label className="asset-draft-filter">
        <input type="checkbox" checked={onlyDrafts} onChange={e => setOnlyDrafts(e.target.checked)} />
        只看未保存的视图 · {draftCount}
      </label>}
      {area === 'views' && (
        <div className="asset-list" ref={activeList}>
          {views.length ? views.map((view: TableViewConfig) => {
            const isPivot = getViewAnalysisType(view) === 'pivot';
            return <div key={view.viewKey} className={view.viewKey === activeViewKey ? 'asset-item active' : 'asset-item'}>
              <button type="button" className="asset-item-main" onClick={() => onSelectView(view)}>
                {isPivot ? <IconGridView /> : <IconApps />}
                <div>
                  <strong className="asset-title-line">
                    <span title={view.name}>{view.name}</span>
                    {viewDrafts?.read(view) && <small className="view-draft-mark">未保存</small>}
                  </strong>
                  <span>{isPivot ? `透视表${view.tagName ? ` · ${view.tagName}` : ''}` : view.tagName || '明细视图'}</span>
                </div>
              </button>
              {canWrite && <div className="asset-item-actions">
                <button type="button" title="重命名视图" aria-label={`重命名 ${view.name}`} onClick={() => onRenameView(view)}><IconEdit /></button>
                <button type="button" title="复制视图" aria-label={`复制 ${view.name}`} onClick={() => onDuplicateView(view)}><IconCopyStroked /></button>
                <button type="button" title="删除视图" aria-label={`删除 ${view.name}`} className="danger" onClick={() => onDeleteView(view)}><IconDeleteStroked /></button>
              </div>}
            </div>;
          }) : (
            <div className="asset-empty">
              <strong>{hasSearch ? '没有匹配的视图' : '暂无分析视图'}</strong>
              <span>{hasSearch ? '可按名称、标签或来源表查找。' : '保存明细视图或透视视图后会出现在这里。'}</span>
            </div>
          )}
        </div>
      )}
      {area === 'connectors' && (
        <div
          ref={relationshipNavigatorHostRef}
          className="relationship-asset-navigator-host"
          aria-label="当前工作区关系列表"
        />
      )}
      {area === 'workflow' && (
        <div className="asset-list">
          {[
            ['导入数据', `${tables.length} 个数据源`],
            ['理解字段', `${payload.config.fieldSemantics?.length ?? 0} 个字段语义`],
            ['拓展口径', `${payload.config.calculatedFields?.length ?? 0} 个附加字段`],
            ['建立关联', `${payload.config.relationships?.length ?? 0} 条已保存关联`],
            ['保存视图', `${payload.config.tableViews.length} 个视图`],
            ['生成看板', `${payload.config.dashboardModules.length} 个组件`],
          ].map(([title, meta]) => (
            <button
              key={title}
              type="button"
              className="asset-item"
              disabled={!canWrite && (title === '导入数据' || title === '拓展口径')}
              onClick={() => {
                if (!canWrite && (title === '导入数据' || title === '拓展口径')) return;
                if (title === '导入数据') openPanel('tableImport');
                if (title === '理解字段') onSelectArea('sources');
                if (title === '拓展口径') openPanel('extensionFields');
                if (title === '建立关联') onSelectArea('connectors');
                if (title === '保存视图') onSelectArea('views');
                if (title === '生成看板') onSelectArea('dashboards');
              }}
            >
              <IconApps />
              <div>
                <strong>{title}</strong>
                <span>{meta}</span>
              </div>
            </button>
          ))}
        </div>
      )}
      {area === 'jobs' && (
        <div className="asset-list">
          <div className="asset-job-summary">待处理任务 · {filteredJobs.length} 条<br />完整历史见右侧任务列表</div>
          {filteredJobs.length ? filteredJobs.slice(0, 30).map((job) => {
            const status = jobStatusMeta(job.status);
            return (
              <div key={job.jobKey} className={job.status === 'failed' ? 'asset-item job-asset failed' : 'asset-item job-asset'}>
                <IconFile />
                <div>
                  <strong title={job.filename || job.tableName || '导入任务'}>{job.filename || job.tableName || '导入任务'}</strong>
                  <span>{jobActionLabel(job.action)} · {job.tableName || job.tableKey || '未绑定数据表'} · {status.label}</span>
                </div>
              </div>
            );
          }) : (
            <div className="asset-empty">
              <strong>暂无待处理任务</strong>
              <span>成功记录保留在右侧历史列表中。</span>
            </div>
          )}
          {canWrite && <button type="button" className="asset-item muted" onClick={() => openPanel('tableImport')}>
            <IconUpload />
            <div>
              <strong>导入数据源</strong>
              <span>上传文件或配置连接器</span>
            </div>
          </button>}
        </div>
      )}
    </aside>
  );
}
