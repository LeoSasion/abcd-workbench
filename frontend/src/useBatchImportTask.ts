import { useCallback, useEffect, useRef, useState } from 'react';

import {
  cancelFirstImportBatch,
  cancelImportJob,
  commitImportJob,
  completeFirstImportBatch,
  createImportJob,
  reserveFirstImportBatch,
  uploadImportFile,
  type ImportJobEnvelope,
} from './importApi';
import {
  batchFileRelativePath,
  batchGroupSourceName,
  batchHeaderSignature,
  createBatchItem,
  groupBatchImportItems,
  type BatchImportFileItem,
  type BatchImportFileStatus,
  type BatchImportFolderOptions,
  type BatchImportGroup,
  type BatchImportState,
} from './batchImportModel';
import { jobError, settleImportJob } from './importJobModel';
import { createOperationKey } from './operationApi';
import { updateNavigationModule } from './sourceApi';
import { stableMutationErrorMessage, stableMutationFailureOutcome } from './useLatestRequest';
import { hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

export type BatchImportPhase = BatchImportState['phase'];

const INITIAL_BATCH: BatchImportState = {
  phase: 'ready', items: [], groups: [], error: '', folderCopy: null, folderCopyMessage: '', startedAt: 0, elapsedMs: 0,
};
type BatchSelection = {
  batchKey: string;
  requestScope?: WorkspaceRequestScope;
  folderOptions: BatchImportFolderOptions | null;
  reserved: boolean;
};

function requestKey(batchKey: string, stage: string, index: number): string {
  return `${batchKey}:${stage}:${index}`;
}

function terminalJobError(envelope: ImportJobEnvelope, fallback: string): Error {
  return new Error(jobError(envelope, fallback));
}

export function useBatchImportTask(displayedScope?: WorkspaceRequestScope) {
  const [state, setState] = useState(INITIAL_BATCH);
  const displayedScopeRef = useRef(displayedScope);
  displayedScopeRef.current = displayedScope;
  const controllerRef = useRef<AbortController | null>(null);
  const batchRef = useRef<BatchSelection | null>(null);
  const currentJobKeyRef = useRef('');
  const cancelRequestedRef = useRef(false);
  const cancelOutcomeUnknownRef = useRef(false);
  const businessMutationInFlightRef = useRef(false);

  const replaceFiles = useCallback((files: File[], requestScope?: WorkspaceRequestScope, folderOptions: BatchImportFolderOptions | null = null) => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    currentJobKeyRef.current = '';
    cancelRequestedRef.current = false;
    cancelOutcomeUnknownRef.current = false;
    businessMutationInFlightRef.current = false;
    batchRef.current = { batchKey: createOperationKey('batch-import'), requestScope, folderOptions, reserved: false };
    setState({ ...INITIAL_BATCH, items: files.map(createBatchItem) });
  }, []);

  const run = useCallback(async () => {
    const batch = batchRef.current;
    if (!batch || state.items.length < (batch.folderOptions ? 1 : 2) || state.phase === 'running') return null;
    const { batchKey, requestScope, folderOptions } = batch;
    const canPublish = () => requestScope && hasSameScope(requestScope, displayedScopeRef.current) && isCurrentWorkspaceRequestScope(requestScope);
    if (!requestScope || (!state.startedAt && !canPublish())) {
      setState((current) => ({ ...current, error: '工作区已切换，请重新选择文件' }));
      return null;
    }
    controllerRef.current?.abort();
    const controller = new AbortController();
    const options = (stage: string, index: number) => ({ signal: controller.signal, operationKey: requestKey(batchKey, stage, index), requestScope });
    controllerRef.current = controller;
    cancelRequestedRef.current = false;
    cancelOutcomeUnknownRef.current = false;
    businessMutationInFlightRef.current = false;
    const retainedGroups = state.groups.map((group) => ({ ...group, fileIds: [...group.fileIds] }));
    let workingItems: BatchImportFileItem[] = state.items.map((item) => (
      item.status === 'succeeded' && item.result
        ? { ...item, headers: [...item.headers] }
        : {
          ...item,
          status: 'waiting' as BatchImportFileStatus,
          message: '等待处理',
          headers: [],
          groupIndex: null,
          upload: null,
          previewJobKey: '',
          planDigest: '',
          result: null,
        }
    ));
    const patchItem = (index: number, patch: Partial<BatchImportFileItem>) => {
      workingItems = workingItems.map((item, itemIndex) => itemIndex === index ? { ...item, ...patch } : item);
      setState((current) => ({ ...current, items: workingItems }));
    };
    const settle = async (job: ImportJobEnvelope, index: number, status: BatchImportFileStatus) => {
      currentJobKeyRef.current = job.job.jobKey;
      const final = await settleImportJob(job, controller.signal, (envelope) => patchItem(index, {
        status,
        message: envelope.job.message || (status === 'analyzing' ? '正在识别表头' : '正在导入'),
      }));
      currentJobKeyRef.current = '';
      return final;
    };
    let folderCopyApi: typeof import('./importFolderApi') | null = null;
    let folderCopy: BatchImportState['folderCopy'] = folderOptions?.copyToProject ? state.folderCopy : null;
    const cleanupPendingPreviews = async () => {
      for (let index = 0; index < workingItems.length; index += 1) {
        const item = workingItems[index];
        if (!item.previewJobKey || item.status === 'succeeded') continue;
        try {
          const cleanupKey = requestKey(batchKey, 'cleanup', index);
          await cancelImportJob(item.previewJobKey, { operationKey: cleanupKey, requestScope });
        } catch {
          // A known batch failure remains the primary result.  Expiry cleanup
          // will reclaim previews that could not be canceled here.
        }
      }
    };
    setState((current) => ({
      ...current,
      phase: 'running',
      items: workingItems,
      groups: retainedGroups,
      error: '',
      folderCopy: folderOptions?.copyToProject ? state.folderCopy : null,
      folderCopyMessage: folderOptions?.copyToProject ? '正在准备项目内文件夹副本' : '',
      startedAt: Date.now(),
      elapsedMs: 0,
    }));
    try {
      const reservation = options('reserve', 0);
      businessMutationInFlightRef.current = true;
      const reserved = await reserveFirstImportBatch(
        { batchKey, requestKey: reservation.operationKey },
        reservation,
      );
      businessMutationInFlightRef.current = false;
      batch.reserved = ['reserved', 'active'].includes(reserved.batch.status);
      if (folderOptions?.copyToProject) {
        folderCopyApi = await import('./importFolderApi');
        const copyRequest = options('folder-copy', 0);
        const createdCopy = await folderCopyApi.createImportFolderCopy({
          rootName: folderOptions.rootName,
          expectedFiles: folderOptions.allFiles.length,
          expectedBytes: folderOptions.allFiles.reduce((total, file) => total + file.size, 0),
          requestKey: copyRequest.operationKey,
        }, copyRequest);
        folderCopy = createdCopy.folderCopy;
        setState((current) => ({
          ...current,
          folderCopy,
          folderCopyMessage: `正在复制“${folderOptions.rootName}”的完整文件结构`,
        }));
      }
      const groupReceipts: BatchImportGroup[] = retainedGroups;
      const groupsBySignature = new Map(
        groupReceipts.map((group) => [batchHeaderSignature(group.headers), group] as const),
      );
      let nextGroupIndex = groupReceipts.reduce((maximum, group) => Math.max(maximum, group.groupIndex), 0) + 1;
      const publishGroups = () => {
        setState((current) => ({ ...current, groups: groupReceipts.map((group) => ({ ...group })) }));
      };
      for (let index = 0; index < workingItems.length; index += 1) {
        if (cancelRequestedRef.current) throw new DOMException('批量导入已取消', 'AbortError');
        const item = workingItems[index];
        if (item.status === 'succeeded' && item.result) continue;
        patchItem(index, { status: 'uploading', message: `正在上传第 ${index + 1} / ${workingItems.length} 个文件` });
        const uploadResponse = await uploadImportFile(item.file, options('upload', index));
        if (folderCopy && folderOptions && folderCopyApi) {
          const copied = await folderCopyApi.copyImportUploadToFolder(folderCopy.copyKey, {
            uploadToken: uploadResponse.upload.uploadToken,
            relativePath: batchFileRelativePath(item.file),
          }, options('folder-copy-data', index));
          folderCopy = copied.folderCopy;
          setState((current) => ({ ...current, folderCopy }));
        }
        patchItem(index, { upload: uploadResponse.upload, status: 'analyzing', message: '正在封存文件并识别表头' });
        const previewRequest = options('inspect', index);
        const created = await createImportJob({
          uploadToken: uploadResponse.upload.uploadToken,
          execution: 'preview',
          action: 'create',
          batchKey,
          requestKey: previewRequest.operationKey,
        }, previewRequest);
        const analyzed = await settle(created, index, 'analyzing');
        if (!['preview-ready', 'succeeded'].includes(analyzed.job.status)) {
          throw terminalJobError(analyzed, `${item.file.name} 表头识别失败`);
        }
        const preview = analyzed.preview ?? analyzed.job.preview;
        if (!preview?.headers.length) throw new Error(`${item.file.name} 没有可导入字段`);
        const headers = [...preview.headers];
        const signature = batchHeaderSignature(headers);
        let group = groupsBySignature.get(signature);
        const groupIndex = group?.groupIndex ?? nextGroupIndex++;
        patchItem(index, {
          status: 'ready',
          message: `已识别 ${headers.length} 个字段`,
          headers,
          groupIndex,
          previewJobKey: analyzed.job.jobKey,
          planDigest: analyzed.job.planDigest,
        });

        if (!group) {
          patchItem(index, { status: 'creating', message: `正在新建第 ${groupIndex} 个数据源` });
          let createdEnvelope = analyzed;
          if (!(analyzed.job.status === 'succeeded' && analyzed.importResult)) {
            if (!analyzed.job.planDigest) throw new Error(`${item.file.name} 缺少封存计划摘要`);
            const commitRequest = options('create', groupIndex);
            currentJobKeyRef.current = analyzed.job.jobKey;
            businessMutationInFlightRef.current = true;
            const committed = await commitImportJob(analyzed.job.jobKey, {
              planDigest: analyzed.job.planDigest,
              requestKey: commitRequest.operationKey,
            }, commitRequest);
            businessMutationInFlightRef.current = false;
            createdEnvelope = await settle(committed, index, 'creating');
          }
          if (createdEnvelope.job.status !== 'succeeded' || !createdEnvelope.importResult) {
            throw terminalJobError(createdEnvelope, `${item.file.name} 新建数据源失败`);
          }
          const result = createdEnvelope.importResult;
          group = {
            groupIndex,
            headers,
            fileIds: [item.id],
            tableKey: result.tableKey,
            tableName: result.tableName,
            importedRows: Number(result.importedRows || 0),
          };
          groupsBySignature.set(signature, group);
          groupReceipts.push(group);
          publishGroups();
          patchItem(index, {
            status: 'succeeded',
            message: `已新建数据源“${result.tableName}”`,
            result,
          });
          continue;
        }

        const upload = workingItems[index].upload;
        if (!upload) throw new Error(`${item.file.name} 缺少上传回执`);
        patchItem(index, {
          status: 'appending',
          message: `正在追加到“${group.tableName}”；不做去重`,
        });
        const appendRequest = options('append', index);
        businessMutationInFlightRef.current = true;
        const appendCreated = await createImportJob({
          uploadToken: upload.uploadToken,
          execution: 'direct',
          action: 'append',
          tableKey: group.tableKey,
          batchKey,
          requestKey: appendRequest.operationKey,
        }, appendRequest);
        businessMutationInFlightRef.current = false;
        const appended = await settle(appendCreated, index, 'appending');
        if (appended.job.status !== 'succeeded' || !appended.importResult) {
          throw terminalJobError(appended, `${item.file.name} 连续追加失败`);
        }
        const appendedRows = Number(appended.importResult.importedRows || 0);
        const updatedGroup = {
          ...group,
          fileIds: [...group.fileIds, item.id],
          importedRows: group.importedRows + appendedRows,
        };
        const groupPosition = groupReceipts.findIndex((candidate) => candidate.groupIndex === groupIndex);
        groupReceipts[groupPosition] = updatedGroup;
        groupsBySignature.set(signature, updatedGroup);
        publishGroups();
        patchItem(index, {
          status: 'succeeded',
          message: '已连续追加；未去重',
          result: appended.importResult,
        });

        // The completed append and its inspection job share one staging table.
        // Cancel the now-redundant preview immediately so the backend can drop
        // that table before the next large file is parsed.
        try {
          const cleanupKey = requestKey(batchKey, 'cleanup', index);
          await cancelImportJob(analyzed.job.jobKey, { operationKey: cleanupKey, requestScope });
        } catch {
          // The business append is already durable.  TTL cleanup remains a
          // fallback and must not turn it into a reported import failure.
        }
      }

      if (folderCopy && folderOptions && folderCopyApi) {
        const importFiles = new Set(workingItems.map((item) => item.file));
        const copyOnlyFiles = folderOptions.allFiles.filter((file) => !importFiles.has(file));
        for (let index = 0; index < copyOnlyFiles.length; index += 1) {
          const file = copyOnlyFiles[index];
          setState((current) => ({
            ...current,
            folderCopyMessage: `正在复制附带文件 ${index + 1} / ${copyOnlyFiles.length}`,
          }));
          const copied = await folderCopyApi.uploadImportFolderCopyFile(
            folderCopy.copyKey,
            file,
            batchFileRelativePath(file),
            options('folder-copy-only', index),
          );
          folderCopy = copied.folderCopy;
        }
        const completed = await folderCopyApi.completeImportFolderCopy(folderCopy.copyKey, options('folder-copy-complete', 0));
        folderCopy = completed.folderCopy;
        setState((current) => ({
          ...current,
          folderCopy,
          folderCopyMessage: `文件夹副本已保存至 ${folderCopy?.projectPath || ''}`,
        }));
      }

      const grouped = groupBatchImportItems(workingItems);
      const usedNames = new Map<string, number>();
      grouped.forEach((group) => {
        const desiredBase = batchGroupSourceName(
          group.itemIndexes.map((itemIndex) => workingItems[itemIndex].file),
          folderOptions?.rootName || '',
          group.groupIndex,
        );
        if (!desiredBase) return;
        const used = usedNames.get(desiredBase) || 0;
        usedNames.set(desiredBase, used + 1);
        group.desiredName = used ? `${desiredBase}（${used + 1}）` : desiredBase;
      });
      grouped.forEach((group) => {
        group.itemIndexes.forEach((itemIndex) => patchItem(itemIndex, { groupIndex: group.groupIndex }));
      });
      for (const group of grouped) {
        const receiptIndex = groupReceipts.findIndex((candidate) => candidate.groupIndex === group.groupIndex);
        const receipt = groupReceipts[receiptIndex];
        if (!receipt) throw new Error(`同类组 ${group.groupIndex} 缺少导入回执`);
        const firstResult = group.itemIndexes
          .map((itemIndex) => workingItems[itemIndex].result)
          .find((result) => result?.tableKey === receipt.tableKey);
        if (group.desiredName && group.desiredName !== receipt.tableName && firstResult?.moduleKey) {
          businessMutationInFlightRef.current = true;
          await updateNavigationModule(firstResult.moduleKey, {
            action: 'update',
            name: group.desiredName,
          }, options('rename', group.groupIndex));
          businessMutationInFlightRef.current = false;
          const renamedReceipt = { ...receipt, tableName: group.desiredName };
          groupReceipts[receiptIndex] = renamedReceipt;
          groupsBySignature.set(batchHeaderSignature(group.headers), renamedReceipt);
          publishGroups();
          group.itemIndexes.forEach((itemIndex) => {
            if (workingItems[itemIndex].status === 'succeeded') {
              patchItem(itemIndex, { message: `已导入数据源“${group.desiredName}”` });
            }
          });
        }
      }
      businessMutationInFlightRef.current = true;
      await completeFirstImportBatch(batchKey, options('complete', 0));
      businessMutationInFlightRef.current = false;
      batch.reserved = false;
      controllerRef.current = null;
      setState((current) => ({ ...current, phase: 'succeeded', groups: groupReceipts, folderCopy, error: '' }));
      return { groups: groupReceipts, requestScope, canPublish };
    } catch (error) {
      currentJobKeyRef.current = '';
      controllerRef.current = null;
      businessMutationInFlightRef.current = false;
      const aborted = error instanceof DOMException && error.name === 'AbortError';
      const resumeFolderCopyMessage = (current: string) => folderCopy && folderCopy.status !== 'ready'
        ? '项目内文件夹副本进度已保留；使用原批次可继续复制'
        : current;
      if (aborted && cancelOutcomeUnknownRef.current) {
        setState((current) => ({
          ...current,
          phase: 'outcome-unknown',
          error: '停止请求的结果暂时未知。请保留当前文件，使用原批次核对，勿重新选择文件。',
        }));
        return null;
      }
      if (aborted || cancelRequestedRef.current) {
        await cleanupPendingPreviews();
        setState((current) => ({
          ...current,
          phase: 'canceled',
          error: '批量导入已停止；已完成的数据源仍然保留，请在任务中心核对。',
          folderCopyMessage: resumeFolderCopyMessage(current.folderCopyMessage),
          items: current.items.map((item) => item.status === 'succeeded'
            ? item
            : { ...item, status: 'canceled', message: '未继续处理' }),
        }));
        return null;
      }
      const outcome = stableMutationFailureOutcome(error);
      if (outcome !== 'unknown') {
        await cleanupPendingPreviews();
      }
      const message = outcome === 'unknown'
        ? stableMutationErrorMessage(error, '批量导入')
        : error instanceof Error ? error.message : '批量导入失败';
      setState((current) => ({
        ...current,
        phase: outcome === 'unknown' ? 'outcome-unknown' : 'failed',
        error: outcome === 'unknown'
          ? `${message} 请保留当前文件，使用同一批次重试或到任务中心核对。`
          : message,
        folderCopyMessage: resumeFolderCopyMessage(current.folderCopyMessage),
        items: current.items.map((item) => ['uploading', 'analyzing', 'creating', 'appending'].includes(item.status)
          ? { ...item, status: 'failed', message }
          : item),
      }));
      return null;
    }
  }, [state.folderCopy, state.groups, state.items, state.phase, state.startedAt]);

  const cancel = useCallback(async () => {
    const batch = batchRef.current;
    if (!batch || state.phase !== 'running') return;
    cancelRequestedRef.current = true;
    const jobKey = currentJobKeyRef.current;
    if (jobKey) {
      try {
        const { batchKey, requestScope } = batch;
        const cancelKey = requestKey(batchKey, 'cancel', 0);
        await cancelImportJob(jobKey, { operationKey: cancelKey, requestScope });
      } catch {
        cancelOutcomeUnknownRef.current = true;
        controllerRef.current?.abort();
      }
      return;
    }
    if (businessMutationInFlightRef.current) cancelOutcomeUnknownRef.current = true;
    controllerRef.current?.abort();
  }, [state.phase]);

  const release = useCallback(async (): Promise<boolean> => {
    if (state.phase === 'running' || state.phase === 'outcome-unknown') return false;
    controllerRef.current?.abort();
    const batch = batchRef.current;
    if (!batch) return true;
    const { batchKey, requestScope } = batch;
    if (batch.reserved) {
      try {
        const releaseKey = requestKey(batchKey, 'release', 0);
        const released = await cancelFirstImportBatch(batchKey, { operationKey: releaseKey, requestScope });
        if (!['canceled', 'completed'].includes(released.batch.status)) return false;
        batch.reserved = false;
      } catch {
        return false;
      }
    }
    if (state.folderCopy && state.folderCopy.status !== 'ready') {
      try {
        const folderCopyApi = await import('./importFolderApi');
        const cleanupKey = requestKey(batchKey, 'folder-copy-cancel', 0);
        await folderCopyApi.cancelImportFolderCopy(
          state.folderCopy.copyKey,
          { operationKey: cleanupKey, requestScope },
        );
      } catch {
        // The business reservation is already released.  The durable folder
        // copy expires independently and must not trap the user in the panel.
      }
    }
    return true;
  }, [state.folderCopy, state.phase]);

  useEffect(() => {
    if (!state.startedAt || state.phase !== 'running') return undefined;
    const timer = window.setInterval(() => {
      setState((current) => ({ ...current, elapsedMs: Date.now() - current.startedAt }));
    }, 500);
    return () => window.clearInterval(timer);
  }, [state.phase, state.startedAt]);

  useEffect(() => {
    if (state.phase !== 'running' && state.phase !== 'outcome-unknown') return undefined;
    const blockUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', blockUnload);
    return () => window.removeEventListener('beforeunload', blockUnload);
  }, [state.phase]);

  useEffect(() => () => controllerRef.current?.abort(), []);

  return {
    ...state,
    exitBlocked: state.phase === 'running' || state.phase === 'outcome-unknown',
    replaceFiles,
    run,
    cancel,
    release,
  };
}
