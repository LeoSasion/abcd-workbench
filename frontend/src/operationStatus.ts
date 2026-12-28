const OPERATION_STATUS_PHASE = {
  queued: 'active',
  running: 'active',
  canceling: 'active',
  succeeded: 'success',
  failed: 'failure',
  canceled: 'failure',
  'timed-out': 'failure',
} as const;

export type OperationReceiptStatus = keyof typeof OPERATION_STATUS_PHASE;

const phases = new Map<unknown, string>(Object.entries(OPERATION_STATUS_PHASE));

export function isOperationReceiptStatus(status: unknown): status is OperationReceiptStatus {
  return phases.has(status);
}

export function isActiveOperationStatus(status: unknown): boolean {
  return phases.get(status) === 'active';
}

export function isUnsuccessfulTerminalOperationStatus(status: unknown): boolean {
  return phases.get(status) === 'failure';
}

export const isStoppedQuery = (status: unknown) =>
  isUnsuccessfulTerminalOperationStatus(status) || status === 'cancel-accepted' || status === 'stopped-locally';

export function isTerminalOperationStatus(status: unknown): boolean {
  const phase = phases.get(status);
  return phase === 'success' || phase === 'failure';
}
