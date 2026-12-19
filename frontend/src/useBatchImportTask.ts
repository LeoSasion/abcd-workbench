import { useCallback, useEffect, useRef, useState } from 'react';

import {
  cancelFirstImportBatch,
  cancelImportJob,
  commitImportJob,
  completeFirstImportBatch,
  createImportJob,
  fetchImportJob,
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
import { ApiResponseError } from './apiErrors';
import { stableMutationFailureOutcome } from './useLatestRequest';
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

class FailedImportJob extends Error {}

function terminalJobError(envelope: ImportJobEnvelope, fallback: string): Error {
  const message = jobError(envelope, fallback);
  return ['failed', 'canceled', 'preview-stale'].includes(envelope.job.status)
    ? new FailedImportJob(message) : new Error(message);
}

export function useBatchImportTask(displayedScope?: WorkspaceRequestScope, groupLocked = false) {
  const [state, setState] = useState(INITIAL_BATCH);
  const displayedScopeRef = useRef(displayedScope);
  displayedScopeRef.current = displayedScope;
  const controllerRef = useRef<AbortController | null>(null);
  const batchRef = useRef<BatchSelection | null>(null);
  const currentJobKeyRef = useRef('');
  const cancelRequestedRef = useRef(false);
  const cancelOutcomeUnknownRef = useRef(false);
  const completingRef = useRef(false);
  const businessMutationInFlightRef = useRef(false);

  const replaceFiles = useCallback((files: File[], requestScope?: WorkspaceRequestScope, folderOptions: BatchImportFolderOptions | null = null) => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    currentJobKeyRef.current = '';
    cancelRequestedRef.current = false;
    cancelOutcomeUnknownRef.current = false;
    businessMutationInFlightRef.current = false;
    completingRef.current = false;
    batchRef.current = { batchKey: createOperationKey('batch-import'), requestScope, folderOptions, reserved: false };
    setState({ ...INITIAL_BATCH, items: files.map(createBatchItem) });
  }, []);

  const selection = batchRef.current;
  const canPublish = useCallback(() => Boolean(
    selection?.requestScope && batchRef.current === selection
    && hasSameScope(selection.requestScope, displayedScopeRef.current)
    && isCurrentWorkspaceRequestScope(selection.requestScope)
  ), [selection]);

  async function groupUpload(index: number, signal: AbortSignal) {
    const requestScope = selection?.requestScope;
    if (!requestScope || !canPublish()) throw new Error('工作区已切换，请重新选择文件');
    const item = state.items[index];
    if (item.upload) return item.upload;
    const operationKey = requestKey(selection.batchKey, 'upload', index);
    const { upload } = await uploadImportFile(item.file, { signal, operationKey, requestScope });
    if (!canPublish()) throw new Error('工作区已切换，请重新选择文件');
    setState(s => ({ ...s, items: s.items.map(it => it === item ? { ...it, upload } : it) }));
    return upload;
  }

  const run = useCallback(async () => {
    if (!selection || controllerRef.current || !['ready', 'outcome-unknown'].includes(state.phase)) return null;
    const { batchKey, requestScope, folderOptions } = selection;
    if (state.items.length < (folderOptions ? 1 : 2)) return null;
    if (!requestScope || (!state.startedAt && !canPublish())) {
      setState((current) => ({ ...current, error: '工作区已切换，请重新选择文件' }));
      return null;
    }
    const controller = new AbortController();
    const { signal } = controller;
    const options = (stage: string, index: number) => ({ signal, operationKey: requestKey(batchKey, stage, index), requestScope });
    controllerRef.current = controller;
    cancelRequestedRef.current = false;
    cancelOutcomeUnknownRef.current = false;
    businessMutationInFlightRef.current = false;
    const retainedGroups = state.groups.map((group) => ({ ...group, fileIds: [...group.fileIds] }));
    let workingItems = state.items;
    let transferring = false;
    const patchItem = (index: number, patch: Partial<BatchImportFileItem>) => {
      workingItems = workingItems.map((item, itemIndex) => itemIndex === index ? { ...item, ...patch } : item);
      setState((current) => ({ ...current, items: workingItems }));
    };
    const settle = async (initial: ImportJobEnvelope, index: number, status: BatchImportFileStatus) => {
      currentJobKeyRef.current = initial.job.jobKey;
      const result = await settleImportJob(initial, signal, ({ job }) => patchItem(index, {
        status,
        message: job.message || (status === 'analyzing' ? '正在识别表头' : '正在导入'),
      }));
      currentJobKeyRef.current = '';
      return result;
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
          // 取消失败的预览由到期清理回收。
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
    const finishBatch = async () => {
      completingRef.current = true;
      businessMutationInFlightRef.current = true;
      const { batch } = await completeFirstImportBatch(batchKey, options('complete', 0));
      if (batch.status !== 'completed' || batch.batchKey !== batchKey) throw new Error('未收到本批次完成回执');
      completingRef.current = false;
      businessMutationInFlightRef.current = false;
      selection.reserved = false;
      controllerRef.current = null;
      setState((current) => ({ ...current, phase: 'succeeded', groups: retainedGroups, folderCopy, error: '' }));
      return { groups: retainedGroups, requestScope, canPublish };
    };
    try {
      // 完成回执丢失时仅重放完成请求。
      if (completingRef.current) return await finishBatch();
      if (!selection.reserved) {
        const reserveKey = requestKey(batchKey, 'reserve', 0);
        businessMutationInFlightRef.current = true;
        const { batch } = await reserveFirstImportBatch(
          { batchKey, requestKey: reserveKey },
          { signal, operationKey: reserveKey, requestScope },
        );
        businessMutationInFlightRef.current = false;
        if (batch.batchKey !== batchKey || !['reserved', 'active'].includes(batch.status)) throw new Error('批次预留未确认');
        selection.reserved = true;
      }
      if (folderOptions?.copyToProject) folderCopyApi = await import('./importFolderApi');
      if (folderCopyApi && folderOptions && !folderCopy) {
        transferring = true;
        const createCopyKey = requestKey(batchKey, 'folder-copy', 0);
        const createdCopy = await folderCopyApi.createImportFolderCopy({
          rootName: folderOptions.rootName,
          expectedFiles: folderOptions.allFiles.length,
          expectedBytes: folderOptions.allFiles.reduce((total, file) => total + file.size, 0),
          requestKey: createCopyKey,
        }, { signal, operationKey: createCopyKey, requestScope });
        folderCopy = createdCopy.folderCopy;
        transferring = false;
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
        transferring = true;
        const uploadResponse = item.upload ? { upload: item.upload } : await uploadImportFile(item.file, options('upload', index));
        if (!item.upload && folderCopy && folderOptions && folderCopyApi) {
          const copyKey = requestKey(batchKey, 'folder-copy-data', index);
          const copied = await folderCopyApi.copyImportUploadToFolder(folderCopy.copyKey, {
            uploadToken: uploadResponse.upload.uploadToken,
            relativePath: batchFileRelativePath(item.file),
          }, { signal, operationKey: copyKey, requestScope });
          folderCopy = copied.folderCopy;
          setState((current) => ({ ...current, folderCopy }));
        }
        transferring = false;
        patchItem(index, { upload: uploadResponse.upload, status: 'analyzing', message: '正在封存文件并识别表头' });
        const previewKey = requestKey(batchKey, 'inspect', index);
        const created = item.previewJobKey
          ? await fetchImportJob(item.previewJobKey, { signal, requestScope })
          : await createImportJob({
            uploadToken: uploadResponse.upload.uploadToken,
            execution: 'preview',
            action: 'create',
            batchKey,
            requestKey: previewKey,
          }, { signal, operationKey: previewKey, requestScope });
        patchItem(index, { previewJobKey: created.job.jobKey });
        const analyzed = await settle(created, index, 'analyzing');
        if (!item.appendJobKey && !['preview-ready', 'succeeded'].includes(analyzed.job.status)) {
          throw terminalJobError(analyzed, `${item.file.name} 表头识别失败`);
        }
        if (cancelRequestedRef.current && analyzed.job.status === 'preview-ready') {
          throw new DOMException('批量导入已取消', 'AbortError');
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
            const createKey = requestKey(batchKey, 'create', groupIndex);
            currentJobKeyRef.current = analyzed.job.jobKey;
            businessMutationInFlightRef.current = true;
            const committed = await commitImportJob(analyzed.job.jobKey, {
              planDigest: analyzed.job.planDigest,
              requestKey: createKey,
            }, { signal, operationKey: createKey, requestScope });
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

        patchItem(index, {
          status: 'appending',
          message: `正在追加到“${group.tableName}”；不做去重`,
        });
        const appendKey = requestKey(batchKey, 'append', index);
        businessMutationInFlightRef.current = true;
        const appendCreated = item.appendJobKey
          ? await fetchImportJob(item.appendJobKey, { signal, requestScope })
          : await createImportJob({
            uploadToken: uploadResponse.upload.uploadToken,
            execution: 'direct',
            action: 'append',
            tableKey: group.tableKey,
            batchKey,
            requestKey: appendKey,
          }, { signal, operationKey: appendKey, requestScope });
        businessMutationInFlightRef.current = false;
        patchItem(index, { appendJobKey: appendCreated.job.jobKey });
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

        // 追加后尽早释放与预览共享的暂存表。
        try {
          const cleanupKey = requestKey(batchKey, 'cleanup', index);
          await cancelImportJob(analyzed.job.jobKey, { operationKey: cleanupKey, requestScope });
        } catch {
          // 追加已落库，预览可到期清理。
        }
      }

      if (folderCopy && folderCopy.status !== 'ready' && folderOptions && folderCopyApi) {
        transferring = true;
        const importFiles = new Set(workingItems.map((item) => item.file));
        const copyOnlyFiles = folderOptions.allFiles.filter((file) => !importFiles.has(file));
        for (let index = 0; index < copyOnlyFiles.length; index += 1) {
          const file = copyOnlyFiles[index];
          const copyKey = requestKey(batchKey, 'folder-copy-only', index);
          setState((current) => ({
            ...current,
            folderCopyMessage: `正在复制附带文件 ${index + 1} / ${copyOnlyFiles.length}`,
          }));
          const copied = await folderCopyApi.uploadImportFolderCopyFile(
            folderCopy.copyKey,
            file,
            batchFileRelativePath(file),
            { signal, operationKey: copyKey, requestScope },
          );
          folderCopy = copied.folderCopy;
        }
        const completed = await folderCopyApi.completeImportFolderCopy(folderCopy.copyKey, options('folder-copy-complete', 0));
        folderCopy = completed.folderCopy;
        transferring = false;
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
          const renameKey = requestKey(batchKey, 'rename', group.groupIndex);
          businessMutationInFlightRef.current = true;
          await updateNavigationModule(firstResult.moduleKey, {
            action: 'update',
            name: group.desiredName,
          }, { signal, operationKey: renameKey, requestScope });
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
      return await finishBatch();
    } catch (error) {
      currentJobKeyRef.current = '';
      controllerRef.current = null;
      businessMutationInFlightRef.current = false;
      const canceled = cancelRequestedRef.current;
      const stopped = canceled && error instanceof DOMException && error.name === 'AbortError'
        && !cancelOutcomeUnknownRef.current && state.phase !== 'outcome-unknown';
      const refused = transferring && error instanceof ApiResponseError && error.status >= 400 && error.status < 500;
      const unknown = !stopped && !refused && !(error instanceof FailedImportJob)
        && stableMutationFailureOutcome(error) === 'unknown';
      if (!unknown) await cleanupPendingPreviews();
      const message = canceled && !unknown ? '已停止批量导入' : error instanceof Error ? error.message : '批量导入未完成';
      setState((current) => ({
        ...current,
        phase: unknown ? 'outcome-unknown' : canceled ? 'canceled' : 'failed',
        error: unknown ? `${message} 请保留当前文件，使用原批次核对。`
          : selection.reserved
            ? `${message}。请释放预留并返回。已写入的文件会保留，请到任务中心核对后仅导入未完成的文件。`
            : message,
        folderCopyMessage: folderCopy && folderCopy.status !== 'ready'
          ? unknown ? '已保留文件夹副本进度' : '释放预留会清理未完成的文件夹副本'
          : current.folderCopyMessage,
        items: current.items.map((item) => !['succeeded', 'waiting'].includes(item.status) && !unknown
          ? { ...item, status: canceled ? 'canceled' : 'failed', message }
          : item),
      }));
      return null;
    }
  }, [canPublish, selection, state.folderCopy, state.groups, state.items, state.phase, state.startedAt]);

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
    if (groupLocked || state.phase === 'running' || state.phase === 'outcome-unknown') return false;
    controllerRef.current?.abort();
    const selection = batchRef.current;
    if (!selection) return true;
    const { batchKey, requestScope } = selection;
    if (selection.reserved) {
      try {
        const releaseKey = requestKey(batchKey, 'release', 0);
        const released = await cancelFirstImportBatch(batchKey, { operationKey: releaseKey, requestScope });
        if (released.batch.batchKey !== batchKey || !['canceled', 'completed'].includes(released.batch.status)) return false;
      } catch (e) {
        if (!(e instanceof ApiResponseError && e.status === 404 && e.code === 'IMPORT_RUNTIME_NOT_FOUND'
          && e.committed === false)) return false;
      }
      selection.reserved = false;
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
        // 预留已释放，副本独立过期。
      }
    }
    return true;
  }, [groupLocked, state.folderCopy, state.phase]);

  useEffect(() => {
    if (!state.startedAt || state.phase !== 'running') return undefined;
    const timer = window.setInterval(() => {
      setState((current) => ({ ...current, elapsedMs: Date.now() - current.startedAt }));
    }, 500);
    return () => window.clearInterval(timer);
  }, [state.phase, state.startedAt]);

  const canRelease = !groupLocked && state.phase !== 'running' && state.phase !== 'outcome-unknown';
  const exitBlocked = !canRelease || selection?.reserved === true;
  useEffect(() => {
    if (!exitBlocked) return undefined;
    const blockUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', blockUnload);
    return () => window.removeEventListener('beforeunload', blockUnload);
  }, [exitBlocked]);

  useEffect(() => () => controllerRef.current?.abort(), []);

  return {
    ...state,
    exitBlocked,
    requestScope: selection?.requestScope,
    canPublish,
    canRelease,
    completing: completingRef.current,
    groupUpload,
    replaceFiles,
    run,
    cancel,
    release,
  };
}
