const requestTimeoutMs = Number(process.env.UI_AUDIT_REQUEST_TIMEOUT_MS || 10000);

export async function readAuditResponse(url, readResponse, options) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), requestTimeoutMs);
  try {
    const response = await fetch(url, { ...options, signal: controller.signal });
    return await readResponse(response);
  } catch (error) {
    if (error?.name === 'AbortError') {
      throw new Error(`Request timed out after ${requestTimeoutMs}ms: ${url}`);
    }
    throw error;
  } finally {
    clearTimeout(timer);
  }
}
