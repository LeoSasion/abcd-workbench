// Read-only index. The reviewed table owns the semantics. Source clues are for triage only.
import fs from 'node:fs';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { frontendSourceRoot, projectRoot, toPosix, walkSourceFiles } from './lib/source_scan.mjs';

const { values } = parseArgs({ options: { json: { type: 'boolean' } } });
const guide = path.join(projectRoot, 'docs/architecture/state-machines.md');
const relative = (file) => toPosix(path.relative(projectRoot, file));
const files = [
  ...fs.readdirSync(projectRoot, { withFileTypes: true })
    .filter((entry) => entry.isFile() && entry.name.endsWith('.py')).map((entry) => entry.name),
  ...walkSourceFiles(path.join(projectRoot, 'web_agent'), new Set(['.py'])).map(relative),
  ...walkSourceFiles(frontendSourceRoot, new Set(['.ts', '.tsx'])).map(relative),
  'frontend/index.html', 'scripts/douyin_auth_bridge.mjs', 'scripts/jushuitan_export_automation.mjs',
].sort();

const owners = new Map(files.map((file) => [file, []]));
let group = '';
const machines = [];
for (const line of fs.readFileSync(guide, 'utf8').split(/\r?\n/)) {
  if (line.startsWith('## ')) group = line.slice(3);
  if (!line.startsWith('| ')) continue;
  const [name, form, transitions, guard, links, extra] = line.slice(1, -1).split('|').map((cell) => cell.trim());
  if (name === '流程' || name.startsWith('---')) continue;
  const sources = Array.from(links?.matchAll(/\]\(([^)]+)\)/g) ?? [],
    ([, link]) => relative(path.resolve(path.dirname(guide), link)));
  if (!name || extra !== undefined || !group || !['隐式', '混合', '显式'].includes(form) || !transitions || !guard || !sources.length
    || sources.length !== new Set(sources).size || machines.some((item) => item.name === name)) throw new Error('状态机表行不完整或重复 ' + line);
  for (const file of sources) {
    if (!owners.has(file)) throw new Error('状态机引用了扫描范围外的源文件 ' + file);
    owners.get(file).push(name);
  }
  machines.push({ group, name, form, transitions, guard, sources });
}
if (!machines.length) throw new Error('未找到状态机表');

// These are syntactic signals, not proof that a transition exists or that all paths are covered.
const clues = [
  ['hook', /\buse(?:State|Reducer|LatestRequest|OperationRequest|DelayedLoading|LayoutEffect|Effect|Ref|SyncExternalStore)\b/],
  ['observer', /\b(?:AbortController|MutationObserver|IntersectionObserver|addEventListener|setTimeout|setInterval|ResizeObserver|requestAnimationFrame|focus)\b/],
  ['storage', /\b(?:localStorage|sessionStorage|pushState|replaceState|createObjectURL|revokeObjectURL)\b/],
  ['runtime', /\b(?:threading|lru_cache|ContextVar|contextmanager|cache)\b/],
  ['transition', /\b[A-Z_]*(?:STATUSES|STATES|STAGES|TRANSITIONS|ALLOWED_FROM)\b/],
  ['field', /['"](?:status|stage|state|phase|loginState|nextStep)['"]|\b(?:phase|status|state|stage|loginState|nextStep)\s*(?::|[!=]=)/],
  ['flag', /\b(?:\w*(?:Dirty|Busy|Confirming|InFlight|Pending)|busy|dirty|loading|saving|confirming|pending|locked|retryable|requiresReview|expiresAt|cancelRequested|committed)\b/],
];
const candidates = [];
for (const file of files) {
  const source = path.join(projectRoot, file);
  if (!fs.lstatSync(source).isFile()) throw new Error('缺少实体源文件 ' + file);
  const lines = fs.readFileSync(source, 'utf8').split(/\r?\n/);
  const hits = [];
  const signals = new Set();
  lines.forEach((line, index) => {
    for (const [kind, pattern] of clues) {
      if (!pattern.test(line)) continue;
      signals.add(kind);
      if (hits.at(-1) !== index + 1) hits.push(index + 1);
    }
  });
  if (hits.length) candidates.push({ file, hits, signals: [...signals], machines: owners.get(file) });
}
const unassigned = candidates.filter(({ machines }) => !machines.length).map(({ file }) => file);
const counts = Object.fromEntries(['隐式', '混合', '显式'].map((form) => [
  form, machines.filter((machine) => machine.form === form).length,
]));
const summary = {
  schema: 'abcd.state-machines.v1',
  fileCount: files.length, candidateCount: candidates.length, machineCount: machines.length, counts, unassigned,
};
console.log(JSON.stringify(values.json ? { ...summary, machines, candidates } : summary, null, 2));
