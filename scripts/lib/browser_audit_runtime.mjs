import { homedir } from 'node:os';
import { existsSync, readdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';

const bundledNodeModules = path.join(homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'node', 'node_modules');

function newestPnpmPlaywrightPath() {
  try {
    const pnpmDir = path.join(bundledNodeModules, '.pnpm');
    const directoryName = readdirSync(pnpmDir)
      .filter((name) => /^playwright@\d/i.test(name))
      .sort((a, b) => b.localeCompare(a, undefined, { numeric: true }))
      .at(0);
    return directoryName ? path.join(pnpmDir, directoryName, 'node_modules', 'playwright') : '';
  } catch {
    return '';
  }
}

export function loadAuditPlaywright(entryUrl) {
  const require = createRequire(entryUrl);
  const candidates = [
    process.env.PLAYWRIGHT_PACKAGE,
    path.join(bundledNodeModules, 'playwright'),
    newestPnpmPlaywrightPath(),
    'playwright',
  ].filter(Boolean);
  const errors = [];
  for (const candidate of candidates) {
    try {
      return require(candidate);
    } catch (error) {
      errors.push(`${candidate}: ${error.message}`);
    }
  }
  throw new Error(`Cannot load Playwright. Tried: ${errors.join(' | ')}`);
}

export function findAuditBrowserExecutable() {
  return process.env.UI_AUDIT_BROWSER
    || [
      'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
      'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
      path.join(process.env.LOCALAPPDATA || '', 'Google\\Chrome\\Application\\chrome.exe'),
      'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
      'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    ].find((candidate) => candidate && existsSync(candidate));
}
