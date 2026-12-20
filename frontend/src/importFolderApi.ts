import { isObject, parseJsonResponse, postJson, request, type JsonContract } from './apiClient';
import { importUploadHeaders } from './importApi';
import type { ScopedRequestOptions } from './types';

export type ImportFolderCopyReceipt = {
  schema: 'abcd.import-folder-copy.v1' | string;
  copyKey: string;
  rootName: string;
  status: 'copying' | 'ready' | 'canceled' | string;
  expectedFiles: number;
  expectedBytes: number;
  copiedFiles: number;
  copiedBytes: number;
  projectPath: string;
  manifestPath: string;
  createdAt: string;
  updatedAt: string;
  expiresAt?: string;
  cleanupAccepted?: boolean;
  deleted?: boolean;
};

type CopyResult = { folderCopy: ImportFolderCopyReceipt };

function copyReceipt(key?: string, requireReady = false): JsonContract {
  return value => {
    const copy = isObject(value) && value.folderCopy;
    if (!isObject(copy) || typeof copy.copyKey !== 'string' || !copy.copyKey.trim() || (key && key !== copy.copyKey)) return false;
    if (copy.status === 'copying') return !requireReady;
    return copy.status === 'ready' && typeof copy.projectPath === 'string' && !!copy.projectPath.trim()
      && Number.isSafeInteger(copy.expectedFiles) && Number(copy.expectedFiles) > 0 && copy.expectedFiles === copy.copiedFiles
      && Number.isSafeInteger(copy.expectedBytes) && Number(copy.expectedBytes) >= 0 && copy.expectedBytes === copy.copiedBytes;
  };
}

export async function createImportFolderCopy(
  payload: { rootName: string; expectedFiles: number; expectedBytes: number; requestKey: string },
  options: ScopedRequestOptions = {},
): Promise<CopyResult> {
  return postJson('/api/import-folder-copies', payload, options, '文件夹副本创建失败', copyReceipt());
}

export async function copyImportUploadToFolder(
  copyKey: string,
  payload: { uploadToken: string; relativePath: string },
  options: ScopedRequestOptions = {},
): Promise<CopyResult> {
  return postJson(
    `/api/import-folder-copies/${encodeURIComponent(copyKey)}/from-upload`,
    payload,
    options,
    '导入文件复制失败', copyReceipt(copyKey),
  );
}

export async function uploadImportFolderCopyFile(
  copyKey: string,
  file: File,
  relativePath: string,
  options: ScopedRequestOptions = {},
): Promise<CopyResult> {
  const headers = importUploadHeaders(options.operationKey, { 'X-BI-Relative-Path': encodeURIComponent(relativePath) });
  const response = await request(`/api/import-folder-copies/${encodeURIComponent(copyKey)}/files`, {
    method: 'POST',
    headers,
    body: file,
    signal: options.signal,
  }, '文件夹副本文件上传失败', { scope: options.requestScope });
  return parseJsonResponse(response, '文件夹副本文件上传失败', copyReceipt(copyKey));
}

export async function completeImportFolderCopy(
  copyKey: string,
  options: ScopedRequestOptions = {},
): Promise<CopyResult> {
  return postJson(
    `/api/import-folder-copies/${encodeURIComponent(copyKey)}/complete`,
    {},
    options,
    '文件夹副本封存失败', copyReceipt(copyKey, true),
  );
}

export async function cancelImportFolderCopy(
  copyKey: string,
  options: ScopedRequestOptions = {},
): Promise<CopyResult> {
  return postJson(
    `/api/import-folder-copies/${encodeURIComponent(copyKey)}/cancel`,
    {},
    options,
    '文件夹副本清理失败',
  );
}
