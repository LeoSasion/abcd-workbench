import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { assert } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const frontendRoot = path.join(projectRoot, 'frontend');

function readJson(relativePath) {
  return JSON.parse(fs.readFileSync(path.join(projectRoot, relativePath), 'utf8'));
}

const tsconfig = readJson('frontend/tsconfig.json');
const packageJson = readJson('frontend/package.json');
const viteConfig = fs.readFileSync(path.join(frontendRoot, 'vite.config.ts'), 'utf8');
const deployScript = fs.readFileSync(path.join(projectRoot, 'scripts', 'deploy_frontend.ps1'), 'utf8');
const compilerOptions = tsconfig.compilerOptions ?? {};

const requiredCompilerOptions = {
  strict: true,
  allowJs: false,
  noEmit: true,
  noUnusedLocals: true,
  noUnusedParameters: true,
  isolatedModules: true,
  moduleResolution: 'Bundler',
  jsx: 'react-jsx',
  useDefineForClassFields: true,
};

const mismatches = [];
for (const [key, expected] of Object.entries(requiredCompilerOptions)) {
  if (compilerOptions[key] !== expected) {
    mismatches.push(`compilerOptions.${key}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(compilerOptions[key])}`);
  }
}

assert(Array.isArray(tsconfig.include), 'tsconfig.include must be explicit.');
assert(tsconfig.include.length === 1 && tsconfig.include[0] === 'src', 'tsconfig.include should only include frontend/src.');
assert(Array.isArray(tsconfig.references), 'tsconfig.references must be explicit.');
assert(tsconfig.references.length === 0, 'tsconfig.references should stay empty unless the project is split into TS project references.');

const buildScript = packageJson.scripts?.build;
assert(buildScript === 'tsc -b && vite build', 'frontend build script must run TypeScript before Vite.');
assert(packageJson.scripts?.dev === 'vite --host 0.0.0.0 --port 5173', 'frontend dev script should keep LAN-accessible host and fixed port.');
assert(packageJson.scripts?.preview === 'vite preview --host 0.0.0.0 --port 4173', 'frontend preview script should keep LAN-accessible host and fixed port.');

assert(/base:\s*['"]\.\/['"]/.test(viteConfig), 'vite.config.ts must keep base: ./ so deployed static assets resolve correctly.');
assert(/host:\s*['"]0\.0\.0\.0['"]/.test(viteConfig), 'vite.config.ts dev server host must stay 0.0.0.0.');
assert(/port:\s*5173\b/.test(viteConfig), 'vite.config.ts dev server port must stay 5173.');
assert(/'\/api':\s*['"]http:\/\/127\.0\.0\.1:8765['"]/.test(viteConfig), 'vite.config.ts /api proxy must target the local dashboard server.');
assert(/chunkSizeWarningLimit:\s*600\b/.test(viteConfig), 'vite.config.ts chunk size warning limit should stay explicit.');

const buildInvocationIndex = deployScript.indexOf('npm run build');
const buildFailureCheckIndex = deployScript.indexOf('if ($LASTEXITCODE -ne 0)');
assert(buildInvocationIndex !== -1, 'deploy_frontend.ps1 must run the frontend build unless -SkipBuild is used.');
assert(
  buildFailureCheckIndex > buildInvocationIndex,
  'deploy_frontend.ps1 must fail immediately when npm run build returns a non-zero exit code.',
);
for (const deploymentMutation of [
  'Remove-Item -LiteralPath $targetDir',
  'New-Item -ItemType Directory -Force $targetDir',
  'Copy-Item -LiteralPath',
]) {
  const mutationIndex = deployScript.indexOf(deploymentMutation);
  assert(mutationIndex !== -1, `deploy_frontend.ps1 is missing expected deployment step: ${deploymentMutation}`);
  assert(
    mutationIndex > buildFailureCheckIndex,
    `deploy_frontend.ps1 must check the build result before deployment step: ${deploymentMutation}`,
  );
}

for (const chunkName of ['vendor-grid', 'vendor-zrender', 'vendor-echarts', 'vendor-semi', 'vendor-react']) {
  assert(viteConfig.includes(`'${chunkName}'`), `vite.config.ts should keep manual chunk ${chunkName}.`);
}

if (mismatches.length) {
  console.error(JSON.stringify({ ok: false, mismatches }, null, 2));
  process.exit(1);
}

console.log(JSON.stringify({
  ok: true,
  checked: {
    tsconfig: 'frontend/tsconfig.json',
    packageJson: 'frontend/package.json',
    viteConfig: 'frontend/vite.config.ts',
    deployScript: 'scripts/deploy_frontend.ps1',
  },
  compilerOptions: requiredCompilerOptions,
  scripts: {
    build: buildScript,
    dev: packageJson.scripts.dev,
    preview: packageJson.scripts.preview,
  },
}, null, 2));
