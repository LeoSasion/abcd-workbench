import { useState } from 'react';
import Select from '@douyinfe/semi-ui/lib/es/select';
import Button from './Button';
import { getRelationshipValidationState, getSourceAssets } from './metadataImpact';
import type { DashboardDataPayload, ModuleImportResult, NavigationModule, TableViewConfig } from './types';

export type ImportNavigation = {
  openImportReview: (tableKeys: string[]) => void;
  openImportFollowUpTable: (module: NavigationModule, panel?: 'tableFields') => void;
  openImportFollowUpRelationships: (module: NavigationModule) => void;
  createPivotViewFromSource: (module: NavigationModule) => void;
  selectView: (view: TableViewConfig) => void;
  selectDashboard: (key: string) => void;
};

export default function ImportAnalysis({
  payload, tables, result, navigation, onClose, readOnly,
}: {
  payload: DashboardDataPayload;
  tables: NavigationModule[];
  result?: ModuleImportResult;
  navigation: ImportNavigation;
  onClose: () => void;
  readOnly: boolean;
}) {
  const [selected, setSelected] = useState('');
  const module = tables.find((table) => table.tableKey === selected) ?? tables[0];
  if (!module) return null;
  const { views, relationships, widgets } = getSourceAssets(payload, module);
  const dashboards = new Set(widgets.map((widget) => widget.dashboardKey ?? 'default'));
  const pages = payload.config.dashboards.filter((page) => dashboards.has(page.key));
  const pending = relationships.filter((item) => item.enabled && !item.talentSync
    && getRelationshipValidationState(payload, item) !== 'validated');
  const open = (action: () => void) => { onClose(); action(); };
  const delta = result ? result.afterRows - result.beforeRows : 0;
  return (
    <section className="import-section" aria-label="导入后分析">
      <div className="import-section-title">
        <strong>继续分析 · {module.name}</strong>
        {tables.length > 1 && (
          <Select aria-label="选择本批次数据源" className="ui-control-full-width" value={module.tableKey}
            optionList={tables.map((table) => ({ value: table.tableKey, label: table.name }))}
            onChange={(value) => setSelected(String(value))} />
        )}
        {result && <span>导入前 {result.beforeRows} 行 → 导入后 {result.afterRows} 行（净变化 {delta > 0 ? '+' : ''}{delta} 行）</span>}
        {pending.length > 0 && <span className="import-warning" role="status">
          请核验 {pending.length} 条关联，确认匹配率、行数和金额后再使用跨表结果。涉及 {pending.map((item) => item.name).join('、')}
        </span>}
      </div>
      <div className="job-followup-actions">
        <Button theme="solid" size="small" onClick={() => open(() => navigation.openImportReview(tables.map(table => table.tableKey)))}>
          进入日常复盘
        </Button>
        <Button size="small" onClick={() => open(() => navigation.openImportFollowUpTable(module, readOnly ? undefined : 'tableFields'))}>
          {readOnly ? '查看数据源' : '检查字段'}
        </Button>
        <Button size="small" onClick={() => open(() => navigation.openImportFollowUpRelationships(module))}>查看关联</Button>
        {!readOnly && <Button size="small" onClick={() => open(() => navigation.createPivotViewFromSource(module))}>新建透视视图</Button>}
      </div>
      {views.length + pages.length > 0 && <div className="job-followup-actions">
        {views.map((view) => <Button size="small" key={view.viewKey} onClick={() => open(() => navigation.selectView(view))}>打开视图 · {view.name}</Button>)}
        {pages.map((page) => <Button size="small" key={page.key} onClick={() => open(() => navigation.selectDashboard(page.key))}>打开看板 · {page.name}</Button>)}
      </div>}
    </section>
  );
}
