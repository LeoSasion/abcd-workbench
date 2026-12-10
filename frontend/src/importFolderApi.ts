import { parseJsonResponse, postJson, request } from './apiClient';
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

export async function createImportFolderCopy(
  payload: { rootName: string; expectedFiles: number; expectedBytes: number; requestKey: string },
  options: ScopedRequestOptions = {},
): Promise<{ folderCopy: ImportFolderCopyReceipt }> {
  return await postJson('/api/import-folder-copies', payload, options, '文件夹副本创建失败');
}

export async function copyImportUploadToFolder(
  copyKey: string,
  payload: { uploadToken: string; relativePath: string },
  options: ScopedRequestOptions = {},
): Promise<{ folderCopy: ImportFolderCopyReceipt }> {
  return await postJson(
    `/api/import-folder-copies/${encodeURIComponent(copyKey)}/from-upload`,
    payload,
    options,
    '导入文件复制失败',
  );
}

export async function uploadImportFolderCopyFile(
  copyKey: string,
  file: File,
  relativePath: string,
  options: ScopedRequestOptions = {},
): Promise<{ folderCopy: ImportFolderCopyReceipt }> {
  const headers = new Headers({
    'Content-Type': 'application/octet-stream',
    'X-BI-Relative-Path': encodeURIComponent(relativePath),
  });
  if (options.operationKey) {
    headers.set('X-BI-Operation-Key', options.operationKey);
    headers.set('X-BI-Request-Key', options.operationKey);
  }
  const response = await request(`/api/import-folder-copies/${encodeURIComponent(copyKey)}/files`, {
    method: 'POST',
    headers,
    body: file,
    signal: options.signal,
  }, '文件夹副本文件上传失败', { scope: options.requestScope });
  return parseJsonResponse(response, '文件夹副本文件上传失败');
}

export async function completeImportFolderCopy(
  copyKey: string,
  options: ScopedRequestOptions = {},
): Promise<{ folderCopy: ImportFolderCopyReceipt }> {
  return await postJson(
    `/api/import-folder-copies/${encodeURIComponent(copyKey)}/complete`,
    {},
    options,
    '文件夹副本封存失败',
  );
}

export async function cancelImportFolderCopy(
  copyKey: string,
  options: ScopedRequestOptions = {},
): Promise<{ folderCopy: ImportFolderCopyReceipt }> {
  return await postJson(
    `/api/import-folder-copies/${encodeURIComponent(copyKey)}/cancel`,
    {},
    options,
    '文件夹副本清理失败',
  );
}
