import crypto from 'crypto';
import fs from 'fs/promises';
import path from 'path';
import { fileURLToPath } from 'url';
import { assert } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const distDir = path.join(projectRoot, 'frontend', 'dist');
const deployedDir = path.join(projectRoot, 'dashboard');
const dashboardServerPath = path.join(projectRoot, 'dashboard_server.py');
const deployScriptPath = path.join(projectRoot, 'scripts', 'deploy_frontend.ps1');

async function listFiles(root) {
  const entries = [];
  async function walk(dir) {
    const children = await fs.readdir(dir, { withFileTypes: true });
    for (const child of children) {
      const fullPath = path.join(dir, child.name);
      if (child.isDirectory()) {
        await walk(fullPath);
      } else if (child.isFile()) {
        entries.push(path.relative(root, fullPath).replace(/\\/g, '/'));
      }
    }
  }
  await walk(root);
  return entries.sort();
}

async function hashFile(filePath) {
  const bytes = await fs.readFile(filePath);
  return crypto.createHash('sha256').update(bytes).digest('hex');
}

const [distFiles, deployedFiles, dashboardServerSource, deployScriptSource] = await Promise.all([
  listFiles(distDir),
  listFiles(deployedDir),
  fs.readFile(dashboardServerPath, 'utf8'),
  fs.readFile(deployScriptPath, 'utf8'),
]);

const distSet = new Set(distFiles);
const deployedSet = new Set(deployedFiles);
const missingInDeploy = distFiles.filter((file) => !deployedSet.has(file));
const extraInDeploy = deployedFiles.filter((file) => !distSet.has(file));
const distRootEntries = [...new Set(distFiles.map((file) => file.split('/')[0]))].sort();

assert(
  JSON.stringify(distRootEntries) === JSON.stringify(['assets', 'favicon.svg', 'index.html']),
  `frontend/dist must contain only assets/, favicon.svg, and index.html at its root; found: ${distRootEntries.join(', ')}`,
);
assert(missingInDeploy.length === 0, `dashboard is missing built files: ${missingInDeploy.slice(0, 12).join(', ')}`);
assert(extraInDeploy.length === 0, `dashboard has stale extra files: ${extraInDeploy.slice(0, 12).join(', ')}`);

const mismatches = [];
for (const file of distFiles) {
  const [distHash, deployedHash] = await Promise.all([
    hashFile(path.join(distDir, file)),
    hashFile(path.join(deployedDir, file)),
  ]);
  if (distHash !== deployedHash) {
    mismatches.push(file);
    if (mismatches.length >= 12) break;
  }
}

assert(mismatches.length === 0, `dashboard has stale file contents: ${mismatches.join(', ')}`);

const legacyReferenceChecks = [
  {
    file: 'dashboard_server.py',
    source: dashboardServerSource,
    patterns: [
      { label: 'legacy /next URL route', pattern: /["']\/next(?:\/index\.html|\/)?["']/ },
      { label: 'legacy DASHBOARD_DIR/next path', pattern: /DASHBOARD_DIR\s*\/\s*["']next["']/ },
    ],
  },
  {
    file: 'scripts/deploy_frontend.ps1',
    source: deployScriptSource,
    patterns: [
      { label: 'legacy dashboard/next deployment target', pattern: /dashboard[\\/]next/i },
      { label: 'legacy dashboard directory joined with next', pattern: /Join-Path\s+\$dashboard(?:Dir|Root)?\s+["']next["']/i },
    ],
  },
];

for (const check of legacyReferenceChecks) {
  for (const { label, pattern } of check.patterns) {
    assert(!pattern.test(check.source), `${check.file} still contains ${label}.`);
  }
}

console.log(JSON.stringify({
  ok: true,
  dist: path.relative(projectRoot, distDir),
  deployed: path.relative(projectRoot, deployedDir),
  fileCount: distFiles.length,
  rootEntries: distRootEntries,
  legacyReferenceChecks: legacyReferenceChecks.map((check) => check.file),
}, null, 2));
