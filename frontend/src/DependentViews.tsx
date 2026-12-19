import type { DependentView } from './types';

export function DependentViews({ views }: { views?: DependentView[] }) {
  if (!views?.length) return null;
  return <section className="dependent-views" aria-label="受影响的视图">
    <strong>{views.length} 个视图使用这条关系补入的字段</strong>
    <p>变更后，视图及引用它们的看板明细可能改变结果或缺少字段。现有视图配置会保留。</p>
    <ul>{views.map(view => <li key={view.viewKey}>
      <b>{view.name}</b><span>{view.fields.join('、')}</span>
    </li>)}</ul>
  </section>;
}
