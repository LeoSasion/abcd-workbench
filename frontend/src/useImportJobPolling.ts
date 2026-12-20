import { useEffect, useMemo, useRef, useState } from 'react';

import { fetchImportJob, type ImportJobEnvelope } from './importApi';
import { jobImportResult, jobIsActive } from './importJobModel';
import { importJobStopsPolling, shouldApplyJobUpdate } from './importJobStatus';
import type { ImportJobLog } from './types';
import { hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

type PollResult = Pick<ImportJobEnvelope, 'job' | 'importResult'>;

export function mergeImportProgress(job: ImportJobLog, update?: PollResult): ImportJobLog {
  if (!update || update.job.jobKey !== job.jobKey || !hasSameScope(update.job, job.requestScope)
    || !shouldApplyJobUpdate(job, update.job)) return job;
  const rawResult = update.job.result ?? job.result;
  const result = update.importResult ?? jobImportResult({ result: rawResult });
  const merged: ImportJobLog = {
    ...job,
    ...update.job,
    result: rawResult,
    filename: job.filename || result?.filename || '',
    tableKey: update.job.tableKey || job.tableKey || result?.tableKey || '',
    moduleKey: job.moduleKey || result?.moduleKey || '',
    tableName: job.tableName || result?.tableName || '',
    errorMessage: update.job.error?.message || '',
  };
  if (result) {
    for (const field of ['importedRows', 'insertedRows', 'overwrittenRows', 'updatedRows', 'skippedRows',
      'duplicateRowsInFile', 'emptyKeyRows', 'partialEmptyKeyRows', 'beforeRows', 'afterRows'] as const) {
      merged[field] = result[field] ?? job[field];
    }
  }
  return merged;
}

export function useImportJobPolling(
  rows: ImportJobLog[] | undefined,
  onRefresh: (scope: WorkspaceRequestScope) => Promise<unknown>,
) {
  const [durableUpdates, setDurableUpdates] = useState<Record<string, PollResult>>({});
  const [delayedScope, setDelayedScope] = useState<WorkspaceRequestScope>();
  const jobs = useMemo(() => (rows ?? []).map((job) => mergeImportProgress(job, durableUpdates[job.jobKey])),
    [durableUpdates, rows]);
  const latest = useRef(jobs);
  useEffect(() => { latest.current = jobs; }, [jobs]);
  // The server lists the scope's durable rows before its unscoped business history.
  const scope = rows?.[0]?.requestScope;
  const activeJobKeys = scope?.userWorkspaceKey && scope.workspaceKey
    ? jobs.filter((job) => hasSameScope(scope, job.requestScope) && jobIsActive(job)).map((job) => job.jobKey).sort().join('|')
    : '';
  useEffect(() => {
    if (!activeJobKeys || !scope) return undefined;
    const jobKeys = activeJobKeys.split('|');
    const controller = new AbortController();
    const { signal } = controller;
    const options = { requestScope: scope, signal };
    const isCurrent = () => !signal.aborted && isCurrentWorkspaceRequestScope(scope);
    let timer = 0;
    const poll = async () => {
      if (isCurrent()) {
        const settled = await Promise.allSettled(jobKeys.map((jobKey) => fetchImportJob(jobKey, options)));
        if (isCurrent()) {
          let stopped = false;
          const updates = settled.flatMap((entry) => {
            if (entry.status !== 'fulfilled' || !hasSameScope(entry.value.job, scope)) return [];
            const { job, importResult } = entry.value;
            const shown = latest.current.find(item => item.jobKey === job.jobKey && hasSameScope(scope, item.requestScope));
            if (!shown || !shouldApplyJobUpdate(shown, job)) return [];
            stopped ||= importJobStopsPolling(job.status);
            return [[job.jobKey, { job, importResult }] as const];
          });
          setDelayedScope(updates.length === jobKeys.length ? undefined : scope);
          if (updates.length) setDurableUpdates((current) => ({ ...current, ...Object.fromEntries(updates) }));
          if (stopped) void onRefresh(scope).catch(() => undefined);
        }
      }
      if (!signal.aborted) timer = window.setTimeout(poll, 1200);
    };
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [activeJobKeys, scope, onRefresh]);
  return { jobs, delayed: Boolean(activeJobKeys && scope && hasSameScope(scope, delayedScope)) };
}
