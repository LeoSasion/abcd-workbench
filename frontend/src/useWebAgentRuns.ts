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

type WebAgentRequest = { controller: AbortController; durable: boolean; options: { signal: AbortSignal; requestScope: WorkspaceRequestScope } };
type DurableActionRequest = DurableWebAgentEventIdentity
  & Omit<WebAgentRunRequest, keyof DurableWebAgentEventIdentity | 'requestId'>;

export function useWebAgentRuns(requestScope?: WorkspaceRequestScope) {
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

  const poll = useCallback(async (initialRun: AgentRunRecord, request: WebAgentRequest): Promise<WebAgentRunOutcome> => {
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
      current = update.agentRun;
      const terminal = isTerminalOperationStatus(current.status);
      const deliveredSequence = Math.max(sequence, ...update.events.map((event) => event.sequence));
      hasBacklog = deliveredSequence > sequence && deliveredSequence < current.lastSequence;
      sequence = deliveredSequence;
      // Keep the controls busy until paging ends, while avoiding canceling an already settled run.
      if (terminal && hasBacklog) runRef.current = current;
      else assignRun(current);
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
    if (requestRef.current === request) requestRef.current = null;
    const nextWorkflow = current.result.workflow ?? current.result.agentAsk?.workflow ?? null;
    setWorkflow(nextWorkflow);
    return { run: current, workflow: nextWorkflow };
  }, [assignRun]);

  const start = useCallback(async (payload: WebAgentRunRequest): Promise<WebAgentRunOutcome> => {
    const durableEvent = payload.eventType === 'confirm-action' || payload.eventType === 'action-result';
    const request = begin(durableEvent);
    const { options } = request;
    setEvents([]);
    let created: WebAgentRunResponse;
    try {
      created = await createWebAgentRun(payload, options);
    } catch (error) {
      const responseUnknown = !options.signal.aborted && !(error instanceof ApiResponseError);
      if (!durableEvent || !responseUnknown) throw error;
      created = await createWebAgentRun(payload, options);
    }
    options.signal.throwIfAborted();
    setWorkflow(created.workflow);
    assignRun(created.agentRun);
    return poll(created.agentRun, request);
  }, [assignRun, begin, poll]);

  const restore = useCallback(async (existingRun: AgentRunRecord): Promise<WebAgentRunOutcome> => {
    setEvents([]);
    assignRun(existingRun);
    const existingWorkflow = existingRun.result.workflow ?? existingRun.result.agentAsk?.workflow ?? null;
    setWorkflow(existingWorkflow);
    if (isTerminalOperationStatus(existingRun.status)) return { run: existingRun, workflow: existingWorkflow };
    return poll(existingRun, begin());
  }, [assignRun, begin, poll]);

  async function startDurable({ workflowKey, ...event }: DurableActionRequest): Promise<WebAgentRunOutcome> {
    if (!requestScope) throw new Error('当前工作区尚未加载');
    const requestId = acquireDurableWebAgentEventRequestId({ ...event, workflowKey }, requestScope);
    const outcome = await start({ ...event, requestId });
    if (isTerminalOperationStatus(outcome.run.status)) settleDurableWebAgentEventRequest(requestId, requestScope);
    return outcome;
  }

  const cancel = useCallback(async () => {
    const current = runRef.current;
    if (!requestScope || !current || isTerminalOperationStatus(current.status)) return;
    const canceled = await cancelWebAgentRun(current.runKey, { requestScope });
    assignRun(canceled);
  }, [assignRun, requestScope]);

  const reset = useCallback(() => {
    stopPolling();
    assignRun(null);
    setWorkflow(null);
    setEvents([]);
  }, [assignRun, stopPolling]);

  return {
    run,
    workflow,
    events,
    busy: Boolean(run && !isTerminalOperationStatus(run.status)),
    start,
    startDurable,
    restore,
    cancel,
    reset,
  };
}
