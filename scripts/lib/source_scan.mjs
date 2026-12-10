import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const libDirectory = path.dirname(fileURLToPath(import.meta.url));

export const projectRoot = path.resolve(libDirectory, '..', '..');
export const frontendSourceRoot = path.join(projectRoot, 'frontend', 'src');

export function toPosix(value) {
  return value.replace(/\\/g, '/');
}

export function assertPhysicalInventoryRoot(root) {
  if (fs.lstatSync(path.resolve(root)).isSymbolicLink()) {
    throw new Error(`Source inventory root must be a physical directory (${root}).`);
  }
}

export function walkPhysicalFiles(root, includesName) {
  assertPhysicalInventoryRoot(root);
  const files = [];
  function visit(dir) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const fullPath = path.join(dir, entry.name);
      if (entry.isDirectory()) visit(fullPath);
      else if (entry.isFile() && includesName(entry.name)) files.push(fullPath);
    }
  }
  visit(root);
  return files;
}

export function walkSourceFiles(root, extensions) {
  return walkPhysicalFiles(root, (name) => extensions.has(path.extname(name).toLowerCase()));
}

export function readSourceFiles(root = frontendSourceRoot, extensions = new Set(['.tsx'])) {
  return walkSourceFiles(root, extensions).map((file) => ({
    file,
    relativeFile: toPosix(path.relative(projectRoot, file)),
    source: fs.readFileSync(file, 'utf8'),
  }));
}

export function lineNumberAt(source, index) {
  return source.slice(0, index).split(/\r?\n/).length;
}
