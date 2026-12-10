// Leave transport capacity for cancellation, receipts and other interactive requests.
const MAX_QUERY_REQUESTS = 4;
const pending = new Set<() => void>();
let active = 0;

function drain() {
  while (active < MAX_QUERY_REQUESTS && pending.size) {
    const start = pending.values().next().value!;
    pending.delete(start);
    start();
  }
}

// apiClient has already captured both workspace keys and authentication headers.
// Each query retains its own response and cancellation, even behind a slow query.
export function batchTableQuery(endpoint: string, init: RequestInit, send: typeof fetch): Promise<Response> {
  return new Promise((resolve, reject) => {
    const abort = () => {
      pending.delete(start);
      reject(new DOMException('请求已取消', 'AbortError'));
    };
    const start = async () => {
      init.signal?.removeEventListener('abort', abort);
      if (init.signal?.aborted) { abort(); return; }
      active++;
      try { resolve(await send(endpoint, init)); }
      catch (error) { reject(error); }
      finally {
        active--;
        drain();
      }
    };
    if (init.signal?.aborted) { abort(); return; }
    init.signal?.addEventListener('abort', abort, { once: true });
    pending.add(start);
    queueMicrotask(drain);
  });
}
