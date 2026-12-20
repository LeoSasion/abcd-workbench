import { useCallback, useEffect, useRef, useState } from 'react';

import { abortableDelay } from './abortableDelay';
import { ApiResponseError } from './apiClient';
import {
  acquireDurableWebAgentEventRequestId,
  settleDurableWebAgentEventRequest,
  type DurableWebAgentEventIdentity,
} from './aiAssistantState';
import { isTerminalOperationStatus } from './operationStatus';
import {
  cancelWebAgentRun,
  createWebAgentRun,
  fetchWebAgentRun,
  type WebAgentRunRequest,
  type WebAgentRunResponse,
} from './webAgentApi';
import type { AgentRunEvent, AgentRunRecord, WebAgentWorkflowState } from './types';
import type { WorkspaceRequestScope } from './workspaceClient';

export type WebAgentRunOutcome = {
  run: AgentRunRecord;
  workflow: WebAgentWorkflowState | null;
};

// Local observation and server execution are independent. Losing the poll
// never implies that a durable task failed or that its action can be replayed.
export type RunPhase = 'idle' | 'submitting' | 'polling' | 'canceling' | 'draining' | 'interrupted';

function cancelPending(run: AgentRunRecord) {
  return run.status === 'canceling' || Boolean(run.cancelRequested);
}

type WebAgentRequest = {
  controller: AbortController;
  durable: boolean;
  options: { signal: AbortSignal; requestScope: WorkspaceRequestScope };
  canceling?: boolean;
  finalReceipt?: AgentRunRecord;
};
type DurableActionRequest = DurableWebAgentEventIdentity
  & Omit<WebAgentRunRequest, keyof DurableWebAgentEventIdentity | 'requestId'>;

export function useWebAgentRuns(requestScope?: WorkspaceRequestScope) {
  const [phase, setPhase] = useState<RunPhase>('idle');
  const [run, setRun] = useState<AgentRunRecord | null>(null);
  const [workflow, setWorkflow] = useState<WebAgentWorkflowState | null>(null);
  const [events, setEvents] = useState<AgentRunEvent[]>([]);
  const requestRef = useRef<WebAgentRequest | null>(null);
  const runRef = useRef<AgentRunRecord | null>(null);

  const assignRun = useCallback((next: AgentRunRecord | null) => {
    runRef.current = next;
    setRun(next);
  }, []);

  const stopPolling = useCallback((unmount = false) => {
    const request = requestRef.current;
    if (unmount && request?.durable) return;
    requestRef.current = null;
    request?.controller.abort();
  }, []);

  useEffect(() => () => stopPolling(true), [stopPolling]);

  const begin = useCallback((durable = false) => {
    if (!requestScope) throw new Error('当前工作区尚未加载');
    stopPolling();
    const controller = new AbortController();
    return requestRef.current = { controller, durable, options: { signal: controller.signal, requestScope } };
  }, [requestScope, stopPolling]);

  const poll = useCallback(async (initialRun: AgentRunRecord, request: WebAgentRequest): Promise<AgentRunRecord> => {
    const { options } = request;
    let current = initialRun;
    let sequence = 0;
    let hasBacklog = false;
    while (hasBacklog || !isTerminalOperationStatus(current.status)) {
      options.signal.throwIfAborted();
      const update = await fetchWebAgentRun(current.runKey, sequence, options).catch((error: unknown) => {
        options.signal.throwIfAborted();
        if (!isTerminalOperationStatus(current.status)) throw error;
        return null;
      });
      options.signal.throwIfAborted();
      if (!update) {
        assignRun(current);
        break;
      }
      // Once a terminal result has arrived, later pages may only contribute events.
      if (!isTerminalOperationStatus(current.status)) current = update.agentRun;
      const terminal = isTerminalOperationStatus(current.status);
      const deliveredSequence = Math.max(sequence, ...update.events.map((event) => event.sequence));
      hasBacklog = deliveredSequence > sequence && deliveredSequence < current.lastSequence;
      sequence = deliveredSequence;
      // Keep the controls busy until paging ends, while avoiding canceling an already settled run.
      if (terminal && hasBacklog) {
        runRef.current = current;
        setPhase('draining');
      } else {
        assignRun(current);
        if (!terminal && cancelPending(current)) setPhase('canceling');
      }
      if (update.events.length) {
        setEvents((existing) => {
          const bySequence = new Map(existing.map((event) => [event.sequence, event]));
          update.events.forEach((event) => bySequence.set(event.sequence, event));
          return Array.from(bySequence.values()).sort((left, right) => left.sequence - right.sequence);
        });
      }
      if (hasBacklog || terminal) continue;
      await abortableDelay(options.signal, document.visibilityState === 'hidden' ? 2000 : 600, 'Aborted');
    }
    return current;
  }, [assignRun]);

  const observe = useCallback(async (request: WebAgentRequest, initial: AgentRunRecord): Promise<WebAgentRunOutcome> => {
    assignRun(initial);
    setPhase(cancelPending(initial) ? 'canceling' : 'polling');
    let current: AgentRunRecord;
    try {
      current = await poll(initial, request);
    } catch (error) {
      // A terminal cancel response can finish the read while a GET is in flight.
      if (requestRef.current !== request) throw error;
      if (!request.finalReceipt) {
        requestRef.current = null;
        setPhase('interrupted');
        throw error;
      }
      current = request.finalReceipt;
    }
    if (requestRef.current !== request) throw new DOMException('Aborted', 'AbortError');
    requestRef.current = null;
    assignRun(current);
    setPhase('idle');
    const nextWorkflow = current.result.workflow ?? current.result.agentAsk?.workflow ?? null;
    setWorkflow(nextWorkflow);
    return { run: current, workflow: nextWorkflow };
  }, [assignRun, poll]);

  const start = useCallback(async (payload: WebAgentRunRequest): Promise<WebAgentRunOutcome> => {
    const durableEvent = payload.eventType === 'confirm-action' || payload.eventType === 'action-result';
    const request = begin(durableEvent);
    const { options } = request;
    setPhase('submitting');
    setEvents([]);
    assignRun(null);
    setWorkflow(null);
    let created: WebAgentRunResponse;
    try {
      created = await createWebAgentRun(payload, options).catch((error: unknown) => {
        options.signal.throwIfAborted();
        const responseUnknown = !(error instanceof ApiResponseError);
        if (!durableEvent || !responseUnknown) throw error;
        return createWebAgentRun(payload, options);
      });
      options.signal.throwIfAborted();
    } catch (error) {
      options.signal.throwIfAborted();
      if (requestRef.current === request) {
        requestRef.current = null;
        setPhase('idle');
      }
      throw error;
    }
    setWorkflow(created.workflow);
    return observe(request, created.agentRun);
  }, [assignRun, begin, observe]);

  const restore = useCallback(async (existingRun: AgentRunRecord): Promise<WebAgentRunOutcome> => {
    const request = begin();
    setEvents([]);
    setWorkflow(existingRun.result.workflow ?? existingRun.result.agentAsk?.workflow ?? null);
    return observe(request, existingRun);
  }, [begin, observe]);

  async function startDurable({ workflowKey, ...event }: DurableActionRequest): Promise<WebAgentRunOutcome> {
    if (!requestScope) throw new Error('当前工作区尚未加载');
    const requestId = acquireDurableWebAgentEventRequestId({ ...event, workflowKey }, requestScope);
    const outcome = await start({ ...event, requestId });
    if (isTerminalOperationStatus(outcome.run.status)) settleDurableWebAgentEventRequest(requestId, requestScope);
    return outcome;
  }

  const cancel = useCallback(async () => {
    const request = requestRef.current;
    const current = runRef.current;
    if (!request || request.canceling || !current || cancelPending(current)
      || isTerminalOperationStatus(current.status)) return false;
    request.canceling = true;
    setPhase('canceling');
    try {
      const canceled = await cancelWebAgentRun(current.runKey, { requestScope: request.options.requestScope });
      if (requestRef.current !== request || isTerminalOperationStatus(runRef.current?.status)) return false;
      if (isTerminalOperationStatus(canceled.status)) {
        request.finalReceipt = canceled;
        request.controller.abort();
        return false;
      }
      if (!cancelPending(canceled)) throw new Error('尚未确认取消请求，正在继续查询进度');
      assignRun(canceled);
      return true;
    } catch (error) {
      if (requestRef.current !== request || isTerminalOperationStatus(runRef.current?.status)) return false;
      request.canceling = false;
      setPhase(runRef.current && cancelPending(runRef.current) ? 'canceling' : 'polling');
      throw error;
    }
  }, [assignRun]);

  const reset = useCallback(() => {
    stopPolling();
    setPhase('idle');
    assignRun(null);
    setWorkflow(null);
    setEvents([]);
  }, [assignRun, stopPolling]);

  return {
    run,
    workflow,
    events,
    phase,
    progressHint: phase === 'submitting' ? '正在提交请求' : phase === 'canceling' ? '正在取消，请等待任务回执'
      : phase === 'draining' ? '任务已结束，正在读取剩余记录' : '',
    busy: phase !== 'idle' && phase !== 'interrupted',
    canCancel: phase === 'polling' && Boolean(run && !cancelPending(run)
      && !isTerminalOperationStatus(run.status)),
    start,
    startDurable,
    restore,
    cancel,
    reset,
  };
}
