import { throws } from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { assert, assertFiniteBudgets } from './lib/regression_assertions.mjs';

assertFiniteBudgets({ zeroLimit: 0, gzipLimit: 835.5 });
for (const limit of [NaN, Infinity, -Infinity]) {
  throws(() => assertFiniteBudgets({ limit }), /Budget limits must be finite numbers \(limit\)/);
}

const scriptsRoot = import.meta.dirname;
const helperPath = path.join(scriptsRoot, 'lib', 'regression_assertions.mjs');
const currentFile = path.basename(import.meta.filename);
const helperSource = fs.readFileSync(helperPath, 'utf8');
const scriptFiles = fs.readdirSync(scriptsRoot)
  .filter((name) => name.endsWith('.mjs') && name !== currentFile)
  .map((name) => path.join(scriptsRoot, name));

const forbiddenDefinitions = [
  { pattern: /\bfunction\s+assert\s*\(/, name: 'assert' },
  { pattern: /\bfunction\s+requirePattern\s*\(/, name: 'requirePattern' },
  { pattern: /\bfunction\s+forbidPattern\s*\(/, name: 'forbidPattern' },
];
const findings = [];

for (const file of scriptFiles) {
  const source = fs.readFileSync(file, 'utf8');
  for (const definition of forbiddenDefinitions) {
    if (definition.pattern.test(source)) {
      findings.push({ file: path.basename(file), duplicate: definition.name });
    }
  }
}

assert(helperSource.includes('export function assert('), 'Shared regression helper must export assert().');
assert(helperSource.includes('export function createPatternRequirement('), 'Shared regression helper must export createPatternRequirement().');
assert(helperSource.includes('export function createPatternForbidder('), 'Shared regression helper must export createPatternForbidder().');
assert(findings.length === 0, `Regression scripts contain local shared assertion definitions: ${JSON.stringify(findings)}`);

console.log(JSON.stringify({
  ok: true,
  checkedScripts: scriptFiles.length,
  helper: path.relative(path.resolve(scriptsRoot, '..'), helperPath).replace(/\\/g, '/'),
  findings,
}, null, 2));
