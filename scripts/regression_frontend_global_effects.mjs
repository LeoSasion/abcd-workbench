import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const files = [
  'frontend/src/App.tsx',
  'frontend/src/useMetadataActions.ts',
  'frontend/src/DashboardEditor.tsx',
  'frontend/src/useDashboardCanvasLifecycle.ts',
  'frontend/src/useDashboardWidgetShortcuts.ts',
  'frontend/src/useHorizontalPanelResize.ts',
  'frontend/src/useLatestRequest.ts',
  'frontend/src/FieldPicker.tsx',
  'frontend/index.html',
  'dashboard_server.py',
];

function lineRecords(relativePath) {
  return fs.readFileSync(path.join(projectRoot, relativePath), 'utf8').split(/\r?\n/).map((text, index) => ({
    file: relativePath,
    line: index + 1,
    text,
    trimmed: text.trim(),
  }));
}

function parseEventCall(text, methodName) {
  const pattern = new RegExp(`\\b(window|document)\\.(${methodName})\\(\\s*['"]([^'"]+)['"]\\s*,\\s*([A-Za-z0-9_]+)(?:\\s*,\\s*([^)]*))?\\)`);
  const match = text.match(pattern);
  if (!match) return null;
  return {
    target: match[1],
    methodName: match[2],
    eventName: match[3],
    handler: match[4],
    options: (match[5] ?? '').trim(),
  };
}

function eventKey(item) {
  const capture = /\btrue\b/.test(item.options) ? 'capture' : 'bubble';
  return `${item.target}:${item.eventName}:${item.handler}:${capture}`;
}

const findings = [];
const listenerAdds = [];
const listenerRemoves = [];
const rawListenerAdds = [];
const rawListenerRemoves = [];
let intervalCount = 0;
let clearIntervalCount = 0;
const timeoutRecords = [];
const clearTimeoutRecords = [];
let resizeObserverCount = 0;
let resizeObserverDisconnectCount = 0;
let bodyResizeClassAddCount = 0;
let bodyResizeClassRemoveCount = 0;
const appText = fs.readFileSync(path.join(projectRoot, 'frontend/src/App.tsx'), 'utf8');
const metadataActionsText = fs.readFileSync(path.join(projectRoot, 'frontend/src/useMetadataActions.ts'), 'utf8');
const dashboardDataFlowText = `${appText}\n${metadataActionsText}`;
const requestHookText = fs.readFileSync(path.join(projectRoot, 'frontend/src/useLatestRequest.ts'), 'utf8');
const fieldPickerText = fs.readFileSync(path.join(projectRoot, 'frontend/src/FieldPicker.tsx'), 'utf8');
const dashboardApiText = fs.readFileSync(path.join(projectRoot, 'frontend/src/dashboardApi.ts'), 'utf8');

for (const file of files) {
  for (const record of lineRecords(file)) {
    const hasAddEventListener = /\b(?:window|document)\.addEventListener\s*\(/.test(record.text);
    const hasRemoveEventListener = /\b(?:window|document)\.removeEventListener\s*\(/.test(record.text);
    if (hasAddEventListener) rawListenerAdds.push(record);
    if (hasRemoveEventListener) rawListenerRemoves.push(record);

    const add = parseEventCall(record.text, 'addEventListener');
    if (add) {
      const oneShot = /\bonce\s*:\s*true\b/.test(add.options);
      if (!oneShot) listenerAdds.push({ ...add, file: record.file, line: record.line, text: record.trimmed });
    } else if (hasAddEventListener && !/\bonce\s*:\s*true\b/.test(record.text)) {
      findings.push({
        rule: 'unparsed-event-listener-add',
        file: record.file,
        line: record.line,
        text: record.trimmed,
        detail: 'Non-once window/document.addEventListener calls must use a named handler so the cleanup pair can be verified.',
      });
    }
    const remove = parseEventCall(record.text, 'removeEventListener');
    if (remove) listenerRemoves.push({ ...remove, file: record.file, line: record.line, text: record.trimmed });
    else if (hasRemoveEventListener) {
      findings.push({
        rule: 'unparsed-event-listener-remove',
        file: record.file,
        line: record.line,
        text: record.trimmed,
        detail: 'window/document.removeEventListener calls must use the same named handler form as addEventListener.',
      });
    }

    if (/\bsetInterval\s*\(/.test(record.text) || /\bwindow\.setInterval\s*\(/.test(record.text)) intervalCount += 1;
    if (/\bclearInterval\s*\(/.test(record.text) || /\bwindow\.clearInterval\s*\(/.test(record.text)) clearIntervalCount += 1;
    if (/\bsetTimeout\s*\(/.test(record.text) || /\bwindow\.setTimeout\s*\(/.test(record.text)) {
      timeoutRecords.push(record);
    }
    if (/\bclearTimeout\s*\(/.test(record.text) || /\bwindow\.clearTimeout\s*\(/.test(record.text)) {
      clearTimeoutRecords.push(record);
    }
    if (/\bnew\s+ResizeObserver\s*\(/.test(record.text)) resizeObserverCount += 1;
    if (/\b\.disconnect\s*\(\s*\)/.test(record.text)) resizeObserverDisconnectCount += 1;
    if (/document\.body\.classList\.add\(['"]is-panel-resizing['"]\)/.test(record.text)) bodyResizeClassAddCount += 1;
    if (/document\.body\.classList\.remove\(['"]is-panel-resizing['"]\)/.test(record.text)) bodyResizeClassRemoveCount += 1;
  }
}

const removeKeys = new Set(listenerRemoves.map(eventKey));
for (const add of listenerAdds) {
  if (!removeKeys.has(eventKey(add))) {
    findings.push({
      rule: 'missing-remove-event-listener',
      file: add.file,
      line: add.line,
      event: `${add.target}.${add.eventName}`,
      handler: add.handler,
      text: add.text,
    });
  }
}

if (clearIntervalCount < intervalCount) {
  findings.push({
    rule: 'missing-clear-interval',
    detail: `Found ${intervalCount} setInterval calls but only ${clearIntervalCount} clearInterval calls.`,
  });
}
const schedulePositionTimerMatch = fieldPickerText.match(/const schedulePositionTimer = useCallback\([\s\S]*?\}, \[\]\);/);
const schedulePositionTimerBody = schedulePositionTimerMatch?.[0] ?? '';
const trackedPositionTimers =
  /const id = window\.setTimeout/.test(schedulePositionTimerBody) &&
  /positionTimerIdsRef\.current\.push\(id\)/.test(schedulePositionTimerBody) &&
  /positionTimerIdsRef\.current\.forEach\(\(id\) => window\.clearTimeout\(id\)\)/.test(fieldPickerText);
const unexpectedTimeouts = timeoutRecords.filter((record) => {
  if (
    record.file === 'frontend/src/FieldPicker.tsx' &&
    /const id = window\.setTimeout/.test(record.text) &&
    trackedPositionTimers
  ) {
    return false;
  }
  if (
    record.file === 'frontend/src/App.tsx' &&
    /window\.setTimeout\(\(\) => window\.location\.reload\(\),\s*600\)/.test(record.text)
  ) {
    return false;
  }
  return true;
});
if (unexpectedTimeouts.length > 0) {
  findings.push({
    rule: 'unexpected-set-timeout',
    detail: 'setTimeout calls must either be tracked/cleared by FilterFieldPicker positioning or be the documented one-shot reload after source deletion.',
    occurrences: unexpectedTimeouts.map((record) => ({
      file: record.file,
      line: record.line,
      text: record.trimmed,
    })),
  });
}
if (resizeObserverDisconnectCount < resizeObserverCount) {
  findings.push({
    rule: 'missing-resize-observer-disconnect',
    detail: `Found ${resizeObserverCount} ResizeObserver instances but only ${resizeObserverDisconnectCount} disconnect calls.`,
  });
}
if (bodyResizeClassRemoveCount < bodyResizeClassAddCount) {
  findings.push({
    rule: 'missing-body-resize-class-removal',
    detail: `Found ${bodyResizeClassAddCount} is-panel-resizing class additions but only ${bodyResizeClassRemoveCount} removals.`,
  });
}
if (!/positionFrameIdsRef/.test(fieldPickerText) || !/cancelAnimationFrame/.test(fieldPickerText)) {
  findings.push({
    rule: 'missing-popover-animation-frame-cleanup',
    detail: 'FilterFieldPicker deferred positioning must cancel queued requestAnimationFrame callbacks when it closes or unmounts.',
  });
}
if (!/positionTimerIdsRef/.test(fieldPickerText) || !/clearTimeout/.test(fieldPickerText)) {
  findings.push({
    rule: 'missing-popover-timeout-cleanup',
    detail: 'FilterFieldPicker deferred positioning must clear queued setTimeout callbacks when it closes or unmounts.',
  });
}
if (!/function\s+fetchDashboardData\(\s*options:\s*RequestOptions/.test(dashboardApiText)) {
  findings.push({
    rule: 'dashboard-data-api-missing-abort-signal',
    detail: 'fetchDashboardData should accept an AbortSignal so refreshes can cancel stale /api/dashboard-data requests.',
  });
}
if (!/const dashboardDataRequest = useLatestRequest\(\)/.test(appText)) {
  findings.push({
    rule: 'dashboard-data-missing-request-channel',
    detail: 'App should use the shared dashboard-data request channel to prevent stale responses from overwriting newer state.',
  });
}
const dashboardDataCalls = [...dashboardDataFlowText.matchAll(/\bawait fetch(?:AppBootstrap|DashboardData)\(([^;]*)\);/g)];
if (!/beginDashboardDataRequest/.test(dashboardDataFlowText)
  || dashboardDataCalls.length !== 3
  || !dashboardDataCalls.every(([, options]) => /\bsignal:\s*lease\.controller\.signal\b/.test(options))) {
  findings.push({
    rule: 'dashboard-data-refresh-not-using-abort-signal',
    detail: 'App dashboard-data loads and refreshes should go through beginDashboardDataRequest and pass controller.signal.',
  });
}
const dashboardDataBeginUsesRequestChannel = /const beginDashboardDataRequest = useCallback\([\s\S]*?const lease = [^;]*\bdashboardDataRequest\.begin\(\)[^;]*;[\s\S]*?return lease;/.test(metadataActionsText);
if (!dashboardDataBeginUsesRequestChannel || !/useEffect\(\(\) => cancel/.test(requestHookText)) {
  findings.push({
    rule: 'dashboard-data-missing-abort',
    detail: 'New dashboard-data requests and hook unmount should abort stale in-flight dashboard-data requests.',
  });
}

const payload = {
  ok: findings.length === 0,
  files,
  counts: {
    rawListenerAdds: rawListenerAdds.length,
    rawListenerRemoves: rawListenerRemoves.length,
    listenerAdds: listenerAdds.length,
    listenerRemoves: listenerRemoves.length,
    intervalCount,
    clearIntervalCount,
    timeoutCount: timeoutRecords.length,
    clearTimeoutCount: clearTimeoutRecords.length,
    trackedPositionTimers,
    resizeObserverCount,
    resizeObserverDisconnectCount,
    bodyResizeClassAddCount,
    bodyResizeClassRemoveCount,
    popoverFrameCleanup: /positionFrameIdsRef/.test(fieldPickerText) && /cancelAnimationFrame/.test(fieldPickerText),
    popoverTimerCleanup: /positionTimerIdsRef/.test(fieldPickerText) && /clearTimeout/.test(fieldPickerText),
    dashboardDataAbortSignal: /function\s+fetchDashboardData\(\s*options:\s*RequestOptions/.test(dashboardApiText),
    dashboardDataRequestLifecycle: /const dashboardDataRequest = useLatestRequest\(\)/.test(appText) && dashboardDataBeginUsesRequestChannel && /useEffect\(\(\) => cancel/.test(requestHookText),
  },
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
