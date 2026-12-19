import { useEffect, useMemo, useRef, useState } from 'react';
import Button from './Button';
import GroupedImportPanel from './GroupedImportPanel';
import Toast from '@douyinfe/semi-ui/lib/es/toast';
import { IconAlertTriangle, IconFile, IconTickCircle, IconUpload } from '@douyinfe/semi-icons';

import { AppDialogFrame } from './AppDialogFrame';
import { formatCompactNumber } from './dashboardModel';
import { ImportTaskError } from './OperationFeedback';
import { batchFileRelativePath, type BatchImportFileStatus } from './batchImportModel';
import { useBatchImportTask } from './useBatchImportTask';
import type { WorkspaceRequestScope } from './workspaceClient';

export type BatchFolderSelection = {
  mode: 'folder';
  rootName: string;
  importFiles: File[];
  allFiles: File[];
  requestScope?: WorkspaceRequestScope;
};

const STATUS_LABELS: Record<BatchImportFileStatus, string> = {
  waiting: '等待处理',
  uploading: '正在上传',
  analyzing: '正在识别表头',
  ready: '已完成分组',
  creating: '正在新建数据源',
  appending: '正在连续追加',
  succeeded: '导入完成',
  failed: '处理失败',
  canceled: '未继续处理',
};

function formatElapsed(elapsedMs: number): string {
  const totalSeconds = Math.max(0, Math.floor(elapsedMs / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return minutes ? `${minutes} 分 ${seconds} 秒` : `${seconds} 秒`;
}

export function BatchImportFlow({
  existingTableCount, displayedScope, onActivated, onExit, onActivityChange,
  onRefreshDashboardData, renderAnalysis, initialSelection = null,
}: {
  existingTableCount: number;
  displayedScope?: WorkspaceRequestScope;
  onActivated: () => void;
  onExit: () => void;
  onActivityChange: (blocked: boolean) => void;
  onRefreshDashboardData: (scope: WorkspaceRequestScope) => Promise<void>;
  renderAnalysis: (tableKeys: string[]) => React.ReactNode;
  initialSelection?: BatchFolderSelection | null;
}) {
  const [grouped, setGrouped] = useState(false);
  const [groupLocked, setGroupLocked] = useState(false);
  const [warningOpen, setWarningOpen] = useState(true);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const task = useBatchImportTask(displayedScope, groupLocked);
  const busy = task.phase === 'running';
  const hasStarted = task.startedAt > 0;
  const totalBytes = useMemo(() => (initialSelection?.importFiles ?? task.items.map(item => item.file)).reduce((sum, f) => sum + f.size, 0), [initialSelection, task.items]);
  const completedFiles = task.items.filter((item) => item.status === 'succeeded').length;
  const importedRows = task.groups.reduce((total, group) => total + group.importedRows, 0);
  const workspaceEligible = existingTableCount === 0 || hasStarted;
  useEffect(() => {
    onActivityChange(task.exitBlocked);
    return () => onActivityChange(false);
  }, [onActivityChange, task.exitBlocked]);
  const requestExit = async () => {
    if (!task.canRelease) return;
    if (!(await task.release())) {
      Toast.error('预留释放未确认，请重试。');
      return;
    }
    if (completedFiles && task.phase !== 'succeeded' && task.requestScope && task.canPublish()) {
      try { await onRefreshDashboardData(task.requestScope); } catch { if (task.canPublish()) Toast.warning('请刷新核对已导入的文件。'); }
    }
    onExit();
  };
  const closeWarning = () => {
    if (task.items.length) setWarningOpen(false);
    else void requestExit();
  };

  const handleFileSelection = (files: File[], copyToProject = false) => {
    if (existingTableCount > 0) return Toast.error('请在空白工作区批量导入。');
    if (!initialSelection && files.length < 2) return Toast.warning('请至少选择 2 个文件，或改用单文件上传。');
    setGrouped(!copyToProject && files.length >= 2 && files.length <= 200);
    if (initialSelection) {
      const { requestScope, rootName, allFiles } = initialSelection;
      task.replaceFiles(files, requestScope, { rootName, allFiles, copyToProject });
    } else task.replaceFiles(files, displayedScope);
    setWarningOpen(false);
    onActivated();
  };

  const confirmFolderSelection = (copyToProject: boolean) => {
    if (initialSelection) handleFileSelection(initialSelection.importFiles, copyToProject);
  };

  const runBatch = async () => {
    if (!workspaceEligible) return;
    const result = await task.run();
    if (!result?.canPublish()) return;
    try {
      await onRefreshDashboardData(result.requestScope);
      if (result.canPublish()) {
        Toast.success(`批量导入完成：${task.items.length} 个文件已归并为 ${result.groups.length} 个数据源。`);
      }
    } catch {
      if (result.canPublish()) Toast.warning('已导入，请刷新页面，勿重复导入。');
    }
  };

  return (
    <>
      {warningOpen && (
        <AppDialogFrame
          ariaLabel="批量首次导入警告"
          eyebrow="高风险导入规则"
          title={initialSelection ? '确认文件夹首次批量导入' : '确认批量首次导入'}
          modalClassName="batch-import-warning-dialog"
          onClose={closeWarning}
          actions={(
            <>
              <Button onClick={closeWarning}>取消</Button>
              {initialSelection && (
                <Button
                  theme="solid"
                  type="primary"
                  disabled={existingTableCount > 0}
                  onClick={() => confirmFolderSelection(false)}
                >
                  仅链接，文件夹在原路径
                </Button>
              )}
              <Button
                theme="solid"
                type="danger"
                icon={<IconUpload aria-hidden="true" />}
                disabled={existingTableCount > 0}
                onClick={() => initialSelection ? confirmFolderSelection(true) : inputRef.current?.click()}
              >
                {initialSelection ? '导入文件夹副本到项目' : '确认规则并选择文件'}
              </Button>
            </>
          )}
        >
          <div className="batch-import-warning" role="alert">
            <IconAlertTriangle aria-hidden="true" />
            <div>
              <strong>仅适用于新工作区首次批量导入</strong>
              {initialSelection && (
                <p>“{initialSelection.rootName}”共 {initialSelection.allFiles.length} 个文件，可导入 {initialSelection.importFiles.length} 个 CSV/Excel 文件，共 {formatCompactNumber(totalBytes)} 字节。</p>
              )}
              <p>按完整字段集合分组，忽略字段顺序。每组建一张表，按文件夹顺序连续追加，不查重、不覆盖。</p>
              {initialSelection && (
                <p>副本另占 {formatCompactNumber(initialSelection.allFiles.reduce((total, file) => total + file.size, 0))} 字节，保留目录结构，不进 Git，不重复导入。</p>
              )}
              <p>整批导入先核对分组，失败整批回滚。保存副本或超过 200 个文件时逐个导入，失败时保留已完成的数据源。</p>
            </div>
          </div>
          {existingTableCount > 0 && (
            <div className="batch-import-ineligible" role="status">
              已有 {existingTableCount} 个数据源，请新建空白工作区。
            </div>
          )}
          {!initialSelection && (
            <input
              ref={inputRef}
              className="batch-import-file-input"
              type="file"
              accept=".csv,.xls,.xlsx,.xlsm,.xlsb"
              multiple
              aria-label="选择多个 CSV 或 Excel 工作簿"
              onChange={(event) => {
                const files = Array.from(event.currentTarget.files ?? []);
                event.currentTarget.value = '';
                if (files.length) handleFileSelection(files);
              }}
            />
          )}
        </AppDialogFrame>
      )}

      {!warningOpen && grouped && <GroupedImportPanel task={task} exit={onExit} block={setGroupLocked}
        analysis={renderAnalysis} refresh={onRefreshDashboardData} serial={() => setGrouped(false)} />}
      {!warningOpen && !grouped && (
        <section className="batch-import-flow" aria-label="批量首次导入">
          <header className="batch-import-head">
            <div>
              <span>{initialSelection ? `文件夹首次批量导入 · ${initialSelection.rootName}` : '首次批量导入'}</span>
              <strong>{task.items.length} 个文件 · {formatCompactNumber(totalBytes)} 字节</strong>
            </div>
            <div className="batch-import-head-actions">
              {!hasStarted && initialSelection && <Button disabled={busy} onClick={requestExit}>重新选择文件夹</Button>}
              {!hasStarted && <Button disabled={busy} onClick={() => setWarningOpen(true)}>{initialSelection ? '更改副本选项' : '重新选择'}</Button>}
              <Button disabled={!task.canRelease} onClick={requestExit}>{task.exitBlocked ? '释放预留并返回' : '返回单文件'}</Button>
            </div>
          </header>

          <div className="batch-import-rule-summary">
            <strong>执行口径</strong>
            <span>同表头连续追加且保留重复记录；不同表头分别新建数据源。</span>
          </div>
          {!workspaceEligible && (
            <div className="batch-import-ineligible" role="status">
              工作区已有数据源，无法开始导入。
            </div>
          )}
          <ImportTaskError message={task.error} uncertain={task.phase === 'outcome-unknown'} />

          {task.folderCopyMessage && (
            <div className={`batch-import-copy-status ${task.folderCopy?.status === 'ready' ? 'ready' : ''}`} role="status">
              <strong>{task.folderCopy?.status === 'ready' ? '文件夹副本已封存' : '正在复制文件夹副本'}</strong>
              <span>{task.folderCopyMessage}</span>
            </div>
          )}

          {task.phase === 'succeeded' && (
            <div className="batch-import-success" role="status">
              <IconTickCircle aria-hidden="true" />
              <div>
                <strong>批量导入完成</strong>
                <span>{task.items.length} 个文件归并为 {task.groups.length} 个数据源，共导入 {formatCompactNumber(importedRows)} 行。</span>
              </div>
            </div>
          )}

          {task.phase === 'succeeded' && task.canPublish() && renderAnalysis(task.groups.map((group) => group.tableKey))}
          <div className="batch-import-file-list">
            {task.items.map((item, index) => (
              <article key={item.id} className={`batch-import-file ${item.status}`}>
                <IconFile aria-hidden="true" />
                <div className="batch-import-file-main">
                  <strong>{index + 1}. {batchFileRelativePath(item.file)}</strong>
                  <span>{formatCompactNumber(item.file.size)} 字节{item.headers.length ? ` · ${item.headers.length} 字段` : ''}{item.groupIndex ? ` · 同类组 ${item.groupIndex}` : ''}</span>
                  <small>{item.message}</small>
                </div>
                <div className="batch-import-file-status">
                  <span>{STATUS_LABELS[item.status]}</span>
                  {item.result && <strong>{formatCompactNumber(item.result.importedRows)} 行</strong>}
                </div>
              </article>
            ))}
          </div>

          {task.groups.length > 0 && (
            <div className="batch-import-group-results">
              {task.groups.map((group) => (
                <article key={group.groupIndex}>
                  <span>同类组 {group.groupIndex}</span>
                  <strong>{group.tableName}</strong>
                  <small>{group.fileIds.length} 个文件 · {group.headers.length} 字段 · {formatCompactNumber(group.importedRows)} 行</small>
                </article>
              ))}
            </div>
          )}

          {busy && (
            <div className="batch-import-live-status" role="status" aria-live="polite">
              <span>正在连续处理第 {Math.min(completedFiles + 1, task.items.length)} / {task.items.length} 个文件</span>
              <strong>已用时 {formatElapsed(task.elapsedMs)}</strong>
              <small>当前阶段没有可验证的精确百分比；状态会在上传、识别表头、新建和追加之间更新。</small>
            </div>
          )}

          <footer className="batch-import-actions">
            {busy ? (
              <Button type="danger" onClick={task.cancel}>停止后续导入</Button>
            ) : task.phase === 'ready' || task.phase === 'outcome-unknown' ? (
              <Button
                theme="solid"
                type="primary"
                icon={<IconUpload aria-hidden="true" />}
                disabled={task.items.length < (initialSelection ? 1 : 2) || !workspaceEligible}
                onClick={runBatch}
              >
                {task.completing ? '核对完成回执' : hasStarted ? '使用原批次继续核对并重试' : '开始批量导入'}
              </Button>
            ) : null}
          </footer>
        </section>
      )}
    </>
  );
}
