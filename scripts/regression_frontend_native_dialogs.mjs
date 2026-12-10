import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const sourceRoot = path.join(projectRoot, 'frontend', 'src');
const extensions = new Set(['.ts', '.tsx']);

function walk(dir, result = []) {
  for (const name of fs.readdirSync(dir)) {
    const fullPath = path.join(dir, name);
    const stat = fs.statSync(fullPath);
    if (stat.isDirectory()) walk(fullPath, result);
    else if (extensions.has(path.extname(fullPath))) result.push(fullPath);
  }
  return result;
}

const forbiddenPatterns = [
  { name: 'window.confirm', pattern: /\bwindow\.confirm\s*\(/ },
  { name: 'window.alert', pattern: /\bwindow\.alert\s*\(/ },
  { name: 'window.prompt', pattern: /\bwindow\.prompt\s*\(/ },
  { name: 'confirm', pattern: /(^|[^\w.])confirm\s*\(/ },
  { name: 'alert', pattern: /(^|[^\w.])alert\s*\(/ },
  { name: 'prompt', pattern: /(^|[^\w.])prompt\s*\(/ },
];

const findings = [];
for (const file of walk(sourceRoot)) {
  const rel = path.relative(projectRoot, file).replace(/\\/g, '/');
  const lines = fs.readFileSync(file, 'utf8').split(/\r?\n/);
  lines.forEach((line, index) => {
    for (const rule of forbiddenPatterns) {
      if (rule.pattern.test(line)) {
        findings.push({
          file: rel,
          line: index + 1,
          rule: rule.name,
          text: line.trim(),
        });
      }
    }
  });
}

if (findings.length) {
  console.error(JSON.stringify({
    ok: false,
    message: 'Frontend should use themed in-app dialogs instead of native browser dialogs.',
    findings,
  }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({
  ok: true,
  filesScanned: walk(sourceRoot).length,
  forbidden: forbiddenPatterns.map((item) => item.name),
}, null, 2));
