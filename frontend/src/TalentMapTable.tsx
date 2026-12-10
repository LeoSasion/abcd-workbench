import Input from '@douyinfe/semi-ui/lib/es/input';

export type TalentEditableField = '达人昵称' | '视频账号';

export function TalentMapTable({
  rows,
  loading,
  onChange,
}: {
  rows: Array<Record<string, unknown>>;
  loading: boolean;
  onChange: (talentId: string, field: TalentEditableField, value: string) => void;
}) {
  return (
    <>
      <div className="talent-table-scroll-hint">左右滑动查看抖音昵称和达人昵称</div>
      <div className="compact-table-wrap talent-table-wrap" role="region" tabIndex={0} aria-label="达人映射表，可左右滚动查看完整字段">
        <table className="compact-table talent-table">
          <thead><tr><th>达人ID</th><th>视频账号</th><th>抖音昵称</th><th>达人昵称</th></tr></thead>
          <tbody>
            {rows.length ? rows.map((row) => {
              const talentId = String(row['达人ID'] ?? '');
              const douyinStatus = String(row['抖音同步状态'] ?? '');
              return (
                <tr key={talentId}>
                  <td title={talentId}>{talentId}</td>
                  <td><Input aria-label={`${talentId} 的视频账号`} value={String(row['视频账号'] ?? '')} onChange={(value) => onChange(talentId, '视频账号', value)} placeholder="输入或关联视频账号" /></td>
                  <td className="talent-douyin-cell"><strong>{String(row['抖音昵称'] ?? '') || '未同步'}</strong>{douyinStatus && <em>{douyinStatus}</em>}</td>
                  <td><Input aria-label={`${talentId} 的达人昵称`} value={String(row['达人昵称'] ?? '')} onChange={(value) => onChange(talentId, '达人昵称', value)} placeholder="输入达人昵称" /></td>
                </tr>
              );
            }) : <tr><td colSpan={4}>{loading ? <span className="loading-feedback">正在加载达人映射</span> : '暂无达人映射'}</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}
