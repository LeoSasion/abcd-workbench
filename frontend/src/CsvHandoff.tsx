import { useId, useState } from 'react';
import Button from './Button';
import type { CsvDelivery } from './csvDelivery';
import { downloadText } from './fileDownload';
import type { useOperationRequest } from './useOperationRequest';

// Pair the note with the successful receipt. Abandoning or starting another
// export must never leave the previous note attached to a new result.
export function useCsvDelivery(request: ReturnType<typeof useOperationRequest>) {
  const noticeId = useId();
  const [note, deliver] = useState<CsvDelivery | null>(null);
  const delivery = note && request.status === 'succeeded' && request.receipt?.operationKey === note.operationKey
    ? <div className="csv-handoff" role="status">
      <span>{note.summary}</span>
      <Button size="small" onClick={() => downloadText(note.filename, note.text)} title={note.filename + '.txt'}>下载交接说明</Button>
    </div> : null;
  return { ...request, deliver, delivery, noticeId };
}
