import { useState } from 'react';
import Button from './Button';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconUpload } from '@douyinfe/semi-icons';
import { AppDialogFrame } from './AppDialogFrame';
import { formatCompactNumber } from './dashboardModel';
import { executeTalentImport, previewTalentImport } from './talentImportApi';
import type { TalentFieldMapping, TalentImportResponse } from './talentApiTypes';
import { useMetadataActionChannel } from './useMetadataActionChannel';
import { getPayloadRequestScope } from './workspaceClient';
import type { DashboardDataPayload } from './types';
import { useDelayedLoading } from './useDelayedLoading';

const EMPTY_MAPPING: TalentFieldMapping = { talentId: '', nickname: '', videoAccount: '' };
type Decision = 'keep' | 'overwrite' | 'abort';

export function TalentImportDialog({ open, payload, onClose, onImported }: {
  open: boolean;
  payload: DashboardDataPayload;
  onClose: () => void;
  onImported: (response: TalentImportResponse) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof previewTalentImport>> | null>(null);
  const [mapping, setMapping] = useState<TalentFieldMapping>(EMPTY_MAPPING);
  const [decision, setDecision] = useState<Decision>('keep');
  const [busy, setBusy] = useState(false);
  const executeBusy = busy && Boolean(preview);
  const showPreviewProgress = useDelayedLoading(busy && !preview);
  const request = useMetadataActionChannel(setBusy);
  const requestScope = getPayloadRequestScope(payload);
  const reset = () => {
    request.cancel();
    setFile(null); setPreview(null); setMapping(EMPTY_MAPPING); setDecision('keep');
  };

  function loadPreview(nextFile: File, nextMapping: TalentFieldMapping) {
    setPreview(null);
    return request.run(requestScope, (options) => previewTalentImport(nextFile, nextMapping, options), (result) => {
      setPreview(result); setMapping(result.fieldMapping); setDecision('keep');
    }, '达人文件预览失败', setBusy, false, 'talent-import-preview');
  }

  async function executeImport() {
    if (!file || !preview || preview.stats.fileConflicts > 0 || !mapping.talentId || JSON.stringify(mapping) !== JSON.stringify(preview.fieldMapping)) return;
    await request.run(requestScope,
      (options) => executeTalentImport(file, preview.previewToken, mapping, decision, options),
      (response) => {
        onImported(response);
        Toast.success(`已导入 ${response.importResult.importedRows} 行，新增 ${response.importResult.insertedRows} 条，更新 ${response.importResult.updatedRows} 条`);
        reset(); onClose();
      }, '达人文件导入失败', setBusy, false, 'talent-import');
  }

  if (!open) return null;
  const previewCurrent = Boolean(preview && JSON.stringify(mapping) === JSON.stringify(preview.fieldMapping));
  const close = () => { reset(); onClose(); };
  const setField = (key: keyof TalentFieldMapping, value: string) => setMapping((current) => ({ ...current, [key]: value }));
  return (
    <AppDialogFrame ariaLabel="导入达人映射" eyebrow="达人ID管理" title="导入达人映射" busy={busy} onClose={close} actions={<><Button disabled={busy} onClick={close}>取消</Button><Button theme="solid" loading={executeBusy} disabled={busy || !file || !previewCurrent || !mapping.talentId || Boolean(preview?.stats.fileConflicts)} onClick={() => void executeImport()}>确认导入</Button></>}>
      <div className="app-modal-note">默认保留已有值并补齐空值，只有显式选择“覆盖冲突值”才会替换现有达人映射。</div>
      <label className="upload-box talent-import-upload"><IconUpload /><span>{file?.name ?? '选择 CSV / Excel 工作簿'}</span><small>{showPreviewProgress ? '正在检测字段、重复项和冲突…' : '预览不会写入数据'}</small><input type="file" accept=".csv,.xls,.xlsx,.xlsm,.xlsb" hidden disabled={busy} onChange={(event) => { const next = event.currentTarget.files?.[0]; event.currentTarget.value = ''; if (next) { setFile(next); setMapping(EMPTY_MAPPING); void loadPreview(next, EMPTY_MAPPING); } }} /></label>
      {preview && <>
        <div className="talent-import-mapping">
          {([['talentId', '达人ID（必填）'], ['nickname', '达人昵称（可选）'], ['videoAccount', '视频账号（可选）']] as const).map(([key, label]) => <label key={key}><span>{label}</span><select value={mapping[key]} disabled={busy} onChange={(event) => setField(key, event.currentTarget.value)}><option value="">{key === 'talentId' ? '请选择字段' : '不导入'}</option>{preview.headers.map((header) => <option key={header} value={header}>{header}</option>)}</select></label>)}
          <Button size="small" disabled={busy || !file || !mapping.talentId || previewCurrent} onClick={() => file && void loadPreview(file, mapping)}>{previewCurrent ? '映射已预览' : '按当前映射重新预览'}</Button>
        </div>
        <div className="talent-import-stats">
          {[['来源行', preview.stats.sourceRows], ['有效达人', preview.stats.uniqueTalentIds], ['新增达人', preview.stats.newTalentIds], ['补齐空值', preview.stats.fillEmptyValues], ['冲突值', preview.stats.conflicts], ['文件内重复', preview.stats.fileDuplicateRows]].map(([label, value]) => <article key={String(label)}><span>{label}</span><strong>{formatCompactNumber(Number(value))}</strong></article>)}
        </div>
        {(preview.stats.invalidRows > 0 || preview.stats.fileConflicts > 0) && <div className="app-modal-warning">另有 {preview.stats.invalidRows} 行无效数据、{preview.stats.fileConflicts} 项文件内冲突。文件内同一达人同一字段存在不同值时，必须先修正文件并重新预览，不能通过保留或覆盖策略静默选择。</div>}
        {preview.conflicts.length > 0 && <div className="talent-import-conflicts"><strong>发现 {preview.conflicts.length} 项已有值冲突</strong>{preview.conflicts.slice(0, 6).map((item, index) => <div key={`${item.talentId}-${item.field}-${index}`}><b>{item.talentId}</b><span>{item.field}</span><del>{item.existingValue || '空值'}</del><i>→</i><ins>{item.incomingValue || '空值'}</ins></div>)}{preview.conflicts.length > 6 && <small>另有 {preview.conflicts.length - 6} 项，将使用同一处理方式。</small>}</div>}
        <div className="talent-import-decisions" role="radiogroup" aria-label="冲突处理方式">
          {([['keep', '保留已有并补空'], ['overwrite', '覆盖冲突值'], ['abort', '有冲突则终止']] as const).map(([value, label]) => <button key={value} type="button" role="radio" aria-checked={decision === value} className={decision === value ? 'active' : ''} disabled={busy} onClick={() => setDecision(value)}>{label}</button>)}
        </div>
        {!previewCurrent && <div className="app-modal-warning">字段映射已变化，请重新预览后再导入。</div>}
      </>}
    </AppDialogFrame>
  );
}
