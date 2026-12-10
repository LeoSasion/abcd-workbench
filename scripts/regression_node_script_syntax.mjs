import fs from 'fs';
import path from 'path';
import { spawnSync } from 'child_process';
import { fileURLToPath } from 'url';
import { assertPhysicalInventoryRoot, toPosix, walkPhysicalFiles } from './lib/source_scan.mjs';

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const scriptsDir = path.join(projectRoot, 'scripts');
const launchDirectory = process.argv[1] && path.dirname(path.resolve(process.argv[1]));
// Node resolves the module URL through links. Check a linked launch directory only when it leads to this scripts root.
if (launchDirectory && launchDirectory !== scriptsDir
    && fs.lstatSync(launchDirectory, { throwIfNoEntry: false })?.isSymbolicLink()
    && fs.realpathSync(launchDirectory) === fs.realpathSync(scriptsDir)) {
  assertPhysicalInventoryRoot(launchDirectory);
}
const scriptFiles = walkPhysicalFiles(scriptsDir, (name) => name.endsWith('.mjs')).sort();

const findings = [];

for (const file of scriptFiles) {
  const result = spawnSync(process.execPath, ['--check', file], {
    cwd: projectRoot,
    encoding: 'utf8',
    windowsHide: true,
  });
  if (result.status !== 0) {
    findings.push({
      file: toPosix(path.relative(projectRoot, file)),
      rule: 'node-script-syntax',
      detail: `${result.stderr || result.stdout || 'node --check failed'}`.trim(),
    });
  }
}

const payload = {
  ok: findings.length === 0,
  checkedDirectory: 'scripts',
  checkedCount: scriptFiles.length,
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
