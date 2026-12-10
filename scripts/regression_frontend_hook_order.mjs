import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const appPath = path.join(projectRoot, 'frontend', 'src', 'App.tsx');
const appText = fs.readFileSync(appPath, 'utf8');
const lines = appText.split(/\r?\n/);

function findLineIndex(pattern, startIndex = 0) {
  const index = lines.findIndex((line, lineIndex) => lineIndex >= startIndex && pattern.test(line));
  if (index < 0) throw new Error(`Cannot find required pattern: ${pattern}`);
  return index;
}

function updateBraceDepth(line, currentDepth) {
  const stripped = line
    .replace(/`(?:\\.|[^`])*`/g, '``')
    .replace(/'(?:\\.|[^'])*'/g, "''")
    .replace(/"(?:\\.|[^"])*"/g, '""')
    .replace(/\/\/.*$/, '');
  let depth = currentDepth;
  for (const char of stripped) {
    if (char === '{') depth += 1;
    if (char === '}') depth -= 1;
  }
  return depth;
}

const appStartIndex = findLineIndex(/^export default function App\(\) \{/);
let depth = 0;
const appRecords = [];
let appEndIndex = lines.length - 1;

for (let index = appStartIndex; index < lines.length; index += 1) {
  const beforeDepth = depth;
  depth = updateBraceDepth(lines[index], depth);
  appRecords.push({
    line: index + 1,
    text: lines[index],
    trimmed: lines[index].trim(),
    beforeDepth,
    afterDepth: depth,
  });
  if (index > appStartIndex && depth === 0) {
    appEndIndex = index;
    break;
  }
}

const topLevelRecords = appRecords.filter((record) => record.beforeDepth === 1);
const loadingGuard = topLevelRecords.find((record) => /^if\s*\(\s*loading\s*\)\s*\{/.test(record.trimmed));
const missingPayloadGuard = topLevelRecords.find((record) => /^if\s*\(\s*!\s*payload\s*\)\s*\{/.test(record.trimmed));
const firstEarlyGuardLine = Math.min(
  loadingGuard?.line ?? Number.POSITIVE_INFINITY,
  missingPayloadGuard?.line ?? Number.POSITIVE_INFINITY,
);

const hookPattern = /\b(useState|useEffect|useMemo|useCallback|useRef|useReducer|useDeferredValue|useTransition|useId|useImperativeHandle|useLayoutEffect|useSyncExternalStore)\s*\(/;
const hookCallsAfterEarlyGuard = Number.isFinite(firstEarlyGuardLine)
  ? topLevelRecords
    .filter((record) => record.line > firstEarlyGuardLine && hookPattern.test(record.trimmed))
    .map((record) => ({ line: record.line, text: record.trimmed }))
  : [];

const findings = [];
if (!loadingGuard) {
  findings.push({
    rule: 'missing-loading-early-return-guard',
    detail: 'App should keep an explicit loading early return so the hook-order guard has a stable boundary.',
  });
}
if (!missingPayloadGuard) {
  findings.push({
    rule: 'missing-payload-early-return-guard',
    detail: 'App should keep an explicit missing-payload early return so the hook-order guard has a stable boundary.',
  });
}
for (const record of hookCallsAfterEarlyGuard) {
  findings.push({
    rule: 'hook-after-app-early-return',
    line: record.line,
    text: record.text,
    detail: 'Top-level React hooks in App must be declared before loading/payload early returns to avoid React error #310.',
  });
}

const payload = {
  ok: findings.length === 0,
  file: path.relative(projectRoot, appPath),
  appStartLine: appStartIndex + 1,
  appEndLine: appEndIndex + 1,
  loadingGuardLine: loadingGuard?.line ?? null,
  missingPayloadGuardLine: missingPayloadGuard?.line ?? null,
  topLevelHookCallsAfterEarlyGuard: hookCallsAfterEarlyGuard,
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
