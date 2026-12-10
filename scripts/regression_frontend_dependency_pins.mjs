import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const packagePath = path.join(projectRoot, 'frontend', 'package.json');
const lockPath = path.join(projectRoot, 'frontend', 'package-lock.json');

const packageJson = JSON.parse(fs.readFileSync(packagePath, 'utf8'));
const packageLock = JSON.parse(fs.readFileSync(lockPath, 'utf8'));
const lockRoot = packageLock.packages?.[''];

if (!lockRoot) {
  throw new Error('package-lock.json is missing the root package entry.');
}

const sections = ['dependencies', 'devDependencies'];
const floating = [];
const mismatches = [];
const floatingPattern = /^(latest|[*xX]|\^|~|>|<|>=|<=)/;

for (const section of sections) {
  const manifestDeps = packageJson[section] ?? {};
  const lockDeps = lockRoot[section] ?? {};
  for (const [name, version] of Object.entries(manifestDeps)) {
    if (floatingPattern.test(String(version))) {
      floating.push(`${section}.${name}=${version}`);
    }
    if (lockDeps[name] !== version) {
      mismatches.push(`${section}.${name}: package.json=${version}, package-lock=${lockDeps[name] ?? '<missing>'}`);
    }
  }
  for (const name of Object.keys(lockDeps)) {
    if (!(name in manifestDeps)) {
      mismatches.push(`${section}.${name}: package-lock has extra root dependency`);
    }
  }
}

if (floating.length || mismatches.length) {
  console.error(JSON.stringify({ ok: false, floating, mismatches }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({ ok: true, checkedSections: sections }, null, 2));
