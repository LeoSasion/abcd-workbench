import type { ImportFolderCopyReceipt } from './importFolderApi';
import type { ImportUploadReceipt } from './importApi';
import type { ModuleImportResult } from './types';

export type BatchImportFileStatus =
  | 'waiting'
  | 'uploading'
  | 'analyzing'
  | 'ready'
  | 'creating'
  | 'appending'
  | 'succeeded'
  | 'failed'
  | 'canceled';

export type BatchImportFileItem = {
  id: string;
  file: File;
  status: BatchImportFileStatus;
  message: string;
  headers: string[];
  groupIndex: number | null;
  upload: ImportUploadReceipt | null;
  previewJobKey: string;
  appendJobKey?: string;
  planDigest: string;
  result: ModuleImportResult | null;
};

export type BatchImportGroup = {
  groupIndex: number;
  headers: string[];
  fileIds: string[];
  tableKey: string;
  tableName: string;
  importedRows: number;
};

export type BatchImportFolderOptions = {
  rootName: string;
  allFiles: File[];
  copyToProject: boolean;
};

export type BatchImportState = {
  phase: 'ready' | 'running' | 'succeeded' | 'failed' | 'outcome-unknown' | 'canceled';
  items: BatchImportFileItem[];
  groups: BatchImportGroup[];
  error: string;
  folderCopy: ImportFolderCopyReceipt | null;
  folderCopyMessage: string;
  startedAt: number;
  elapsedMs: number;
};

export function batchFileRelativePath(file: File): string {
  return String(file.webkitRelativePath || file.name).replace(/\\/g, '/');
}

export function createBatchItem(file: File, index: number): BatchImportFileItem {
  return {
    id: `${index}:${batchFileRelativePath(file)}:${file.size}:${file.lastModified}`,
    file,
    status: 'waiting',
    message: '等待处理',
    headers: [],
    groupIndex: null,
    upload: null,
    previewJobKey: '',
    planDigest: '',
    result: null,
  };
}

export function batchGroupSourceName(files: File[], rootName: string, groupIndex: number): string {
  if (!rootName) return '';
  const candidates = new Set(files.map((file) => {
    const parts = batchFileRelativePath(file).split('/').filter(Boolean);
    const relativeParts = parts[0] === rootName ? parts.slice(1) : parts;
    return relativeParts.slice(0, -1)[0] || rootName;
  }));
  return candidates.size === 1 ? [...candidates][0] : `${rootName}·同类组${groupIndex}`;
}

export function batchHeaderSignature(headers: string[]): string {
  return JSON.stringify([...headers].map((header) => header.trim()).sort());
}

export function groupBatchImportItems(items: BatchImportFileItem[]): Array<{
  groupIndex: number;
  headers: string[];
  itemIndexes: number[];
  desiredName?: string;
}> {
  const groups = new Map<string, { groupIndex: number; headers: string[]; itemIndexes: number[] }>();
  items.forEach((item, itemIndex) => {
    const signature = batchHeaderSignature(item.headers);
    const existing = groups.get(signature);
    if (existing) existing.itemIndexes.push(itemIndex);
    else groups.set(signature, {
      groupIndex: groups.size + 1,
      headers: [...item.headers],
      itemIndexes: [itemIndex],
    });
  });
  return [...groups.values()];
}
