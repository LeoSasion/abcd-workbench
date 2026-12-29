import { lazy, Suspense, useState } from 'react';
import { IconDownload } from '@douyinfe/semi-icons';

const CsvPairing = lazy(() => import('./CsvPairing'));

export function ViewExports({ busy, empty, range, download }: {
  busy: boolean; empty: boolean; range?: { title: string; label: string }; download: (bundle: boolean) => void;
}) {
  const [open, show] = useState(false);
  return <>
    <button type="button" className="table-action-button primary" aria-busy={busy} disabled={busy || empty}
      title={range?.title ?? '导出当前透视矩阵'} onClick={() => download(false)}>
      <IconDownload aria-hidden="true" /><span>{range?.label ?? '导出'}</span>
    </button>
    <button type="button" className="table-action-button" disabled={busy || empty}
      title={(range?.title ?? '下载当前矩阵') + '，含复算值和交接说明（ZIP）'} onClick={() => download(true)}>下载交接包</button>
    <button type="button" className="table-action-button" aria-haspopup="dialog" onClick={() => show(true)}>核对交接说明</button>
    {open && <Suspense fallback={<small role="status">正在打开…</small>}><CsvPairing close={() => show(false)} /></Suspense>}
  </>;
}
