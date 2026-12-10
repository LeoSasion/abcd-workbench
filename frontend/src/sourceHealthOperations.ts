import Toast from '@douyinfe/semi-ui/lib/es/toast';
import type { OperationReceipt, ScopedRequestOptions } from './types';
import type { useOperationRequest } from './useOperationRequest';
import { isCurrentWorkspaceRequestScope, type WorkspaceRequestScope } from './workspaceClient';

export async function runSourceHealthOperation<Result extends { operation: OperationReceipt }>(
  request: Pick<ReturnType<typeof useOperationRequest>, 'begin' | 'canPublish' | 'complete' | 'fail'>,
  requestScope: WorkspaceRequestScope | undefined,
  execute: (options: ScopedRequestOptions) => Promise<Result>,
  publish: (result: Result, scope: WorkspaceRequestScope) => void,
  failure: string,
) {
  if (!requestScope || !isCurrentWorkspaceRequestScope(requestScope)) return;
  const lease = request.begin(requestScope);
  try {
    const result = await execute({ signal: lease.controller.signal, operationKey: lease.operationKey, requestScope });
    if (!request.canPublish(lease)) return;
    publish(result, requestScope);
    request.complete(lease, result.operation);
  } catch (error) {
    if (!request.canPublish(lease)) return;
    request.fail(lease, error, failure);
    Toast.error(error instanceof Error ? error.message : failure);
  }
}
