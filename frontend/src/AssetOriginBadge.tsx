export function AssetOriginBadge({ createdBy }: {
  createdBy?: string;
}) {
  const isAgent = createdBy === 'agent';
  const label = isAgent ? 'AI创建' : '人工创建';
  return (
    <span
      className={isAgent ? 'asset-origin-badge ai' : 'asset-origin-badge manual'}
      title={label}
    >
      {label}
    </span>
  );
}
