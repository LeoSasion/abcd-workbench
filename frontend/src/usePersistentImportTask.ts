import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiResponseError } from './apiErrors';
import { cancelImportJob, commitImportJob, createImportJob, fetchImportJob, uploadImportFile, type ImportJobEnvelope, type ImportJobSpec, type ImportUploadReceipt } from './importApi';
import { fileSignature, INITIAL_STATE, isActivePhase, jobError, phaseFromStatus, settleImportJob, type ImportTaskState } from './importJobModel';
import { createOperationKey } from './operationApi';
import { stableMutationErrorMessage, stableMutationFailureOutcome } from './useLatestRequest';
import { getWorkspaceRequestScope, hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

type ImportRequest = {
  controller: AbortController;
  signal: AbortSignal;
  operationKey: string;
  requestScope: WorkspaceRequestScope;
  intent: string;
  specSignature: string;
  creating: boolean;
  retryUnknown: boolean;
  updateBatch?: ImportJobSpec['updateBatch'];
};
type FileImportSpec = Omit<ImportJobSpec, 'uploadToken' | 'execution' | 'requestKey'>;
type ScopedImportJob = WorkspaceRequestScope & { jobKey: string };

export function usePersistentImportTask() {
  const [state, setState] = useState<ImportTaskState>(INITIAL_STATE);
  const requestRef = useRef<ImportRequest | null>(null);
  const uploadRef = useRef<{ signature: string; upload: ImportUploadReceipt; requestScope: WorkspaceRequestScope; reuseUntil: number } | null>(null);
  const stableMutationRef = useRef<ImportRequest | null>(null);
  const currentJobRef = useRef<ScopedImportJob | null>(null);

  const detach = useCallback(() => {
    const request = requestRef.current;
    requestRef.current = null;
    request?.controller.abort();
  }, []);

  const beginRequest = useCallback((kind: string, specSignature: string, intent = '', scope?: WorkspaceRequestScope, retryUnknown = false) => {
    detach();
    const controller = new AbortController();
    const previous = stableMutationRef.current;
    const matching = previous?.intent === intent ? previous : null;
    const requestScope = scope ?? (retryUnknown ? matching?.requestScope : undefined) ?? getWorkspaceRequestScope();
    const operationKey = !intent ? '' : matching && hasSameScope(matching.requestScope, requestScope)
      ? matching.operationKey : createOperationKey(kind);
    const request: ImportRequest = { controller, signal: controller.signal, operationKey, requestScope, intent,
      specSignature, creating: false, retryUnknown, updateBatch: matching?.updateBatch };
    if (intent) stableMutationRef.current = request;
    requestRef.current = request;
    return request;
  }, [detach]);

  const ownsRequest = useCallback((request: ImportRequest) => (
    requestRef.current === request && !request.signal.aborted
  ), []);

  const updateEnvelope = useCallback((
    request: ImportRequest,
    envelope: ImportJobEnvelope,
    previewSpecSignature = '',
  ) => {
    if (!ownsRequest(request)) return;
    setState((current) => ({
      ...current,
      phase: phaseFromStatus(envelope.job.status),
      envelope,
      error: envelope.job.status === 'failed'
        ? jobError(envelope, '导入任务执行失败')
        : envelope.job.status === 'preview-stale'
          ? jobError(envelope, '预演结果已失效，请重新预演')
          : '',
      previewSpecSignature: envelope.job.status === 'preview-ready'
        ? previewSpecSignature
        : current.previewSpecSignature,
    }));
  }, [ownsRequest]);

  const startFileImport = useCallback(async (
    file: File | null,
    spec: FileImportSpec,
    execution: ImportJobSpec['execution'],
    request: ImportRequest,
    stagedToken?: string,
  ) => {
    const signature = file ? fileSignature(file) : '';
    let cached = uploadRef.current;
    if (file && (cached?.signature !== signature || !hasSameScope(cached.requestScope, request.requestScope)
      || (!request.retryUnknown && cached.reuseUntil <= Date.now()))) {
      const startedAt = Date.now();
      setState((current) => ({
        ...current,
        phase: 'uploading',
        envelope: null,
        error: '',
        startedAt,
        elapsedMs: 0,
      }));
      const { upload } = await uploadImportFile(file, request);
      if (!ownsRequest(request)) return null;
      // Server timestamps are local to the server. Use only their difference to retire a cached upload.
      const lifetime = Date.parse(upload.expiresAt) - Date.parse(upload.createdAt);
      cached = { signature, upload, requestScope: request.requestScope, reuseUntil: startedAt + lifetime };
      uploadRef.current = cached;
    }
    const upload = file ? cached?.upload ?? null : null;
    const uploadToken = upload?.uploadToken || stagedToken;
    if (!uploadToken) throw new Error('无法复用暂存文件，请重新选择。');
    setState((current) => ({ ...current, phase: 'planning', upload, error: '', startedAt: current.startedAt || Date.now() }));
    let initial: ImportJobEnvelope;
    request.creating = true;
    try {
      initial = await createImportJob({
        ...spec,
        uploadToken,
        execution,
        requestKey: request.operationKey,
      }, request);
    } finally {
      request.creating = false;
    }
    if (stableMutationRef.current?.operationKey === request.operationKey) currentJobRef.current = initial.job;
    return initial;
  }, [ownsRequest]);

  const settleRequest = useCallback(async (
    request: ImportRequest,
    initial: ImportJobEnvelope,
    kind: 'preview' | 'resume' | 'direct' | 'cancel',
    previewSpecSignature = request.specSignature,
  ) => {
    const envelope = await settleImportJob(
      initial,
      request.signal,
      (envelope) => updateEnvelope(request, envelope, previewSpecSignature),
    );
    if (!ownsRequest(request)) return null;
    if (kind === 'direct' && envelope.job.status === 'succeeded' && !envelope.importResult) {
      throw new Error('任务缺少结果回执，请到任务中心核对。');
    }
    requestRef.current = null;
    if (kind !== 'resume' && (kind === 'preview' || envelope.job.status !== 'preview-stale')) {
      stableMutationRef.current = null;
    }
    return envelope;
  }, [ownsRequest, updateEnvelope]);

  const fail = useCallback((
    request: ImportRequest,
    error: unknown,
    fallback: string,
    actionLabel?: string,
  ) => {
    if ((error instanceof DOMException && error.name === 'AbortError') || !ownsRequest(request)) return null;
    const uploadRefused = !uploadRef.current && !currentJobRef.current
      && error instanceof ApiResponseError && error.status >= 400 && error.status < 500;
    const outcome = actionLabel && !uploadRefused ? stableMutationFailureOutcome(error) : 'failed';
    setState((current) => ({
      ...current,
      phase: outcome === 'unknown' ? 'outcome-unknown' : 'failed',
      error: actionLabel && outcome === 'unknown'
        ? stableMutationErrorMessage(error, actionLabel)
        : error instanceof Error ? error.message : fallback,
      uncertainSpecSignature: actionLabel ? (outcome === 'unknown' ? request.specSignature : '') : current.uncertainSpecSignature,
    }));
    if (outcome !== 'unknown' && request.intent) stableMutationRef.current = null;
    requestRef.current = null;
    return null;
  }, [ownsRequest]);

  const preview = useCallback(async (
    file: File | null,
    spec: FileImportSpec,
    specSignature: string,
    fileScope: WorkspaceRequestScope | undefined,
  ): Promise<ImportJobEnvelope | null> => {
    const job = file ? null : state.envelope?.job;
    const retryUnknown = state.phase === 'outcome-unknown';
    const knownJob = retryUnknown && state.intent === 'preview' ? currentJobRef.current : null;
    if (knownJob && (stableMutationRef.current?.specSignature !== specSignature
      || !isCurrentWorkspaceRequestScope(knownJob))) return null;
    if (!file && !knownJob && (!job || job.status !== 'preview-ready' || !job.planDigest
      || job.action !== 'merge' || spec.action !== 'merge' || job.tableKey !== spec.tableKey
      || job.conflictRule !== spec.conflictRule || !fileScope || !hasSameScope(job, fileScope)
      || !isCurrentWorkspaceRequestScope(job)
      || !(state.envelope?.preview ?? job.preview)?.customRulePreview?.mergePlan?.review?.shopCheck?.blocked)) return null;
    const intent = knownJob ? stableMutationRef.current!.intent : `preview:${file ? fileSignature(file) : job?.jobKey}:${specSignature}`;
    if (!retryUnknown) currentJobRef.current = null;
    const request = beginRequest('import-preview', specSignature, intent, retryUnknown ? undefined : fileScope, retryUnknown);
    if (!retryUnknown) {
      const previous = state.envelope?.job;
      const batch = spec.updateBatch ?? job?.updateBatch;
      request.updateBatch = batch && previous?.updateBatch?.batchKey === batch.batchKey
        && previous.tableKey === spec.tableKey && hasSameScope(request.requestScope, previous)
        ? { ...batch, replacesJobKey: previous.jobKey } : batch;
    }
    setState((current) => ({ ...current, intent: 'preview' }));
    try {
      const planned = request.updateBatch ? { ...spec, updateBatch: request.updateBatch } : spec;
      const initial = knownJob ? await fetchImportJob(knownJob.jobKey, request)
        : await startFileImport(file, planned, 'preview', request, job?.uploadToken);
      if (!initial) return null;
      return await settleRequest(request, initial, 'preview');
    } catch (error) {
      return fail(request, error, '导入预演失败', '导入预演');
    }
  }, [beginRequest, fail, settleRequest, startFileImport, state.phase, state.envelope, state.intent]);

  const resumeSealedPreview = useCallback(async (
    jobKey: string,
    expectedPlanDigest: string,
    specSignature: string,
    requestScope?: WorkspaceRequestScope,
  ): Promise<ImportJobEnvelope | null> => {
    const request = beginRequest('import-preview-resume', specSignature, '', requestScope);
    currentJobRef.current = { jobKey, ...request.requestScope };
    setState((current) => ({
      ...current,
      phase: 'planning',
      intent: 'preview',
      envelope: null,
      error: '',
      startedAt: Date.now(),
      elapsedMs: 0,
    }));
    try {
      const initial = await fetchImportJob(jobKey, request);
      if (!ownsRequest(request)) return null;
      if (expectedPlanDigest && initial.job.planDigest !== expectedPlanDigest) {
        throw new Error('封存的导入计划已变化，请返回任务页刷新后重试。');
      }
      return await settleRequest(request, initial, 'resume');
    } catch (error) {
      return fail(request, error, '封存的导入计划加载失败');
    }
  }, [beginRequest, fail, ownsRequest, settleRequest]);

  const direct = useCallback(async (
    file: File | null,
    spec: FileImportSpec,
    specSignature: string,
    fileScope: WorkspaceRequestScope | undefined,
  ): Promise<ImportJobEnvelope | null> => {
    const retryUnknown = state.phase === 'outcome-unknown';
    const knownJob = retryUnknown ? currentJobRef.current : null;
    const previewEnvelope = state.envelope;
    const sealedJob = !knownJob && state.phase === 'preview-ready' && previewEnvelope?.job.status === 'preview-ready'
      && previewEnvelope.job.planDigest
      && state.previewSpecSignature === specSignature ? previewEnvelope.job : undefined;
    if (sealedJob && !isCurrentWorkspaceRequestScope(sealedJob)) return null;
    if (!knownJob && !sealedJob && !file) {
      setState((current) => ({ ...current, phase: 'failed', error: '当前没有可确认的封存导入计划，请重新选择文件。' }));
      return null;
    }
    const intent = knownJob
      ? stableMutationRef.current?.intent || `reconcile:${knownJob.jobKey}`
      : sealedJob ? `commit:${sealedJob.jobKey}:${sealedJob.planDigest}` : `direct:${fileSignature(file!)}:${specSignature}`;
    currentJobRef.current = knownJob ?? sealedJob ?? null;
    const request = beginRequest(knownJob ? 'import-reconcile' : 'import', specSignature, intent, currentJobRef.current ?? (retryUnknown ? undefined : fileScope), retryUnknown);
    try {
      let initial: ImportJobEnvelope;
      if (knownJob) {
        setState((current) => ({ ...current, error: '', startedAt: current.startedAt || Date.now() }));
        initial = await fetchImportJob(knownJob.jobKey, request);
      } else if (sealedJob) {
        const schemaChange = previewEnvelope?.preview?.schemaChange ?? previewEnvelope?.job.preview?.schemaChange;
        setState((current) => ({ ...current, phase: 'committing', intent: 'commit', error: '', startedAt: Date.now(), elapsedMs: 0 }));
        initial = await commitImportJob(sealedJob.jobKey, {
          planDigest: sealedJob.planDigest,
          requestKey: request.operationKey,
          ...(schemaChange?.confirmationRequired ? { confirmReplaceSchema: true } : {}),
        }, request);
      } else {
        setState((current) => ({ ...current, intent: 'direct' }));
        const started = await startFileImport(file!, spec, 'direct', request);
        if (!started) return null;
        initial = started;
      }
      return await settleRequest(request, initial, 'direct', (knownJob && state.previewSpecSignature) || specSignature);
    } catch (error) {
      return fail(request, error, knownJob ? '导入任务结果仍未确认' : '导入失败，任务结果仍可在任务中心核对', '导入');
    }
  }, [beginRequest, fail, settleRequest, startFileImport, state.envelope, state.phase, state.previewSpecSignature]);

  const cancel = useCallback(async () => {
    const job = currentJobRef.current;
    const activeSignature = requestRef.current?.specSignature ?? stableMutationRef.current?.specSignature ?? '';
    if (!job) {
      detach();
      if (stableMutationRef.current?.creating) {
        setState((current) => ({ ...current, phase: 'outcome-unknown', error: '取消结果未确认；请保持文件和规则，重试或到任务中心核对。', uncertainSpecSignature: activeSignature }));
        return null;
      }
      stableMutationRef.current = null;
      setState((current) => ({ ...current, phase: 'canceled', error: '' }));
      return null;
    }
    const request = beginRequest('import-cancel', state.uncertainSpecSignature || activeSignature || state.previewSpecSignature, '', job);
    try {
      const response = await cancelImportJob(job.jobKey, request);
      if (!ownsRequest(request)) return null;
      return await settleRequest(request, response, 'cancel', '');
    } catch (error) {
      return fail(request, error, '取消导入失败，任务仍可在任务中心核对', '取消导入');
    }
  }, [beginRequest, detach, fail, ownsRequest, settleRequest, state.previewSpecSignature, state.uncertainSpecSignature]);

  const resetForFile = useCallback((_file: File | null) => {
    detach();
    uploadRef.current = null;
    stableMutationRef.current = null;
    currentJobRef.current = null;
    setState(INITIAL_STATE);
  }, [detach]);

  useEffect(() => {
    if (!state.startedAt || !isActivePhase(state.phase)) return undefined;
    const timer = window.setInterval(() => {
      setState((current) => ({ ...current, elapsedMs: Date.now() - current.startedAt }));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [state.phase, state.startedAt]);

  useEffect(() => detach, [detach]);

  return {
    ...state,
    active: isActivePhase(state.phase),
    preview,
    resumeSealedPreview,
    direct,
    cancel,
    resetForFile,
  };
}
