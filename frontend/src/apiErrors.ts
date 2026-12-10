import type { OperationReceipt } from './types';

export class ApiResponseError extends Error {
  code: string;
  operation: OperationReceipt | null;
  status: number;
  committed: boolean | null;

  constructor(
    message: string,
    code = '',
    operation: OperationReceipt | null = null,
    status = 0,
    committed: boolean | null = null,
  ) {
    super(message);
    this.name = 'ApiResponseError';
    this.code = code;
    this.operation = operation;
    this.status = status;
    this.committed = committed;
  }
}
