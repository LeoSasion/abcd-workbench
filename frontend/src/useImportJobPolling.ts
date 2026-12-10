import { useEffect, useMemo, useState } from 'react';

import { fetchImportJob, importJobIsTerminal, type ImportJobEnvelope } from './importApi';
import { jobImportResult, jobIsActive } from './importJobModel';
import type { ImportJobLog } from './types';
import { hasSameScope, isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

export function useImportJobPolling(
  rows: ImportJobLog[] | undefined,
  onRefresh: (scope: WorkspaceRequestScope) => Promise<unknown>,
) {
  const [durableUpdates, setDurableUpdates] = useState<Record<string, ImportJobEnvelope>>({});
  const jobs = useMemo(() => (rows ?? []).map((job) => {
    const update = durableUpdates[job.jobKey];
    if (!update || !hasSameScope(update.job, job.requestScope)) return job;
    const rawResult = update.job.result ?? job.result;
    const result = update.importResult ?? jobImportResult({ result: rawResult });
    return {
      ...job,
      ...update.job,
      result: rawResult,
      filename: job.filename || result?.filename || '',
      tableKey: update.job.tableKey || job.tableKey || result?.tableKey || '',
      moduleKey: job.moduleKey || result?.moduleKey || '',
      tableName: job.tableName || result?.tableName || '',
      errorMessage: update.job.error?.message || job.errorMessage,
    };
  }), [durableUpdates, rows]);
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
          let reachedTerminal = false;
          const updates = settled.flatMap((entry) => {
            if (entry.status !== 'fulfilled' || !hasSameScope(entry.value.job, scope)) return [];
            const { job } = entry.value;
            reachedTerminal ||= importJobIsTerminal(job.status);
            return [[job.jobKey, entry.value] as const];
          });
          if (updates.length) setDurableUpdates((current) => ({ ...current, ...Object.fromEntries(updates) }));
          if (reachedTerminal) void onRefresh(scope).catch(() => undefined);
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
  return jobs;
}
