import Button from './Button';

import { AppDialogFrame } from './AppDialogFrame';
import type { TalentSyncConflict } from './api';

export function TalentSyncConflictDialog({
  conflicts,
  sourceLabel,
  busy,
  onKeep,
  onOverwrite,
}: {
  conflicts: TalentSyncConflict[];
  sourceLabel: string;
  busy: boolean;
  onKeep: () => void;
  onOverwrite: () => void;
}) {
  if (!conflicts.length) return null;
  return (
    <AppDialogFrame
      ariaLabel="处理达人同步差异"
      eyebrow="同步差异"
      title={`发现 ${conflicts.length} 项不同值`}
      busy={busy}
      compact
      modalClassName="talent-conflict-dialog"
      onClose={onKeep}
      actions={<><Button disabled={busy} onClick={onKeep}>保留已有</Button><Button type="warning" theme="solid" loading={busy} onClick={onOverwrite}>覆盖已有</Button></>}
    >
      <div className="app-modal-warning">{sourceLabel}已完成读取，但以下字段与当前达人映射不同。请选择统一保留当前值，或用本次同步值覆盖。</div>
      <div className="talent-conflict-list" role="list">
        {conflicts.slice(0, 8).map((conflict) => (
          <div key={`${conflict.talentId}-${conflict.field}`} role="listitem">
            <strong>{conflict.talentId}</strong><span>{conflict.field}</span>
            <del title={conflict.existingValue}>{conflict.existingValue || '空值'}</del>
            <i aria-hidden="true">→</i>
            <ins title={conflict.incomingValue}>{conflict.incomingValue || '空值'}</ins>
          </div>
        ))}
        {conflicts.length > 8 && <p>另有 {conflicts.length - 8} 项差异，将使用同一选择。</p>}
      </div>
    </AppDialogFrame>
  );
}
