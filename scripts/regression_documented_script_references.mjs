import fs from 'fs';
import path from 'path';
import { execFileSync, spawnSync } from 'child_process';
import { fileURLToPath } from 'url';
import { parseArgs } from 'node:util';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const { values: { python } } = parseArgs({ options: { python: { type: 'string' } }, strict: false });
if (python !== undefined && (typeof python !== 'string' || python === '')) {
  throw new Error('--python requires a Python executable');
}
const requireGitSnapshot = process.argv.includes('--require-git-snapshot')
  || process.env.ABCD_REQUIRE_GIT_SNAPSHOT === '1';
const docsRoot = path.join(projectRoot, 'docs');
const docsIndexPath = path.join(docsRoot, 'README.md');
const cliPath = path.join(projectRoot, 'bi_cli.py');
const cliArgumentsPath = path.join(projectRoot, 'cli_arguments.py');
const cliSkillPath = path.join(projectRoot, '.agents', 'skills', 'cli-agent', 'SKILL.md');
const codingAgentSkillPath = path.join(projectRoot, '.agents', 'skills', 'coding-agent', 'SKILL.md');
const webAgentSkillPath = path.join(projectRoot, '.agents', 'skills', 'web-agent', 'SKILL.md');
const codingAgentPasswordMaintenancePath = path.join(
  projectRoot,
  'scripts',
  'coding_agent_manage_user_workspace_password.py',
);
const codingAgentStorageMigrationPath = path.join(
  projectRoot,
  'scripts',
  'coding_agent_migrate_workspace_storage.py',
);
const requiredSharedSkillPaths = [
  codingAgentSkillPath,
  cliSkillPath,
  webAgentSkillPath,
];
const removedLegacySkillPaths = [
  path.join(projectRoot, '.codex', 'skills', 'ide-work', 'SKILL.md'),
  path.join(projectRoot, 'skills', 'any-ai2bi-cli', 'SKILL.md'),
  path.join(projectRoot, 'skills', 'apparel-ecommerce-semantic-layer', 'SKILL.md'),
  path.join(projectRoot, 'domain_enhancement_packs', 'apparel-ecommerce', 'manifest.json'),
  path.join(projectRoot, 'scripts', 'ide_manage_user_workspace_password.py'),
];
const forbiddenHarnessCliCommands = ['reset-user-workspace-password'];
const jushuitanScriptPath = path.join(projectRoot, 'scripts', 'jushuitan_export_automation.mjs');
const jushuitanRunbookPath = path.join(docsRoot, 'runbooks', 'jushuitan-export.md');
const jushuitanImportsReferencePath = path.join(docsRoot, 'reference', 'cli', 'imports.md');
const jushuitanPausedCode = 'JUSHUITAN_EXECUTOR_PAUSED';
const supportedExtensions = new Set(['.md', '.yaml', '.yml', '.txt']);
const ignoredDirectories = new Set([
  '.codegraph',
  '.git',
  '.impeccable',
  '.report_deps',
  '.vendor',
  '__pycache__',
  'backups',
  'dashboard',
  'dist',
  'exports',
  'node_modules',
  'reports',
  'tmp',
  'workspaces',
  '真实数据',
]);
const scriptReferencePattern = /(?:^|[\s`"'([])(?:\.?[\\/])?(scripts[\\/][A-Za-z0-9_.\\/ -]+?\.(?:mjs|js|py|ps1))/g;
const scriptExtensions = new Set(['.mjs', '.js', '.py', '.ps1']);
const orchestrationFiles = [
  path.join(projectRoot, 'scripts', 'run_regression_checks.ps1'),
  path.join(projectRoot, 'scripts', 'run_quality_checks.ps1'),
  path.join(projectRoot, 'scripts', 'deploy_frontend.ps1'),
  path.join(projectRoot, 'scripts', 'restart_dashboard_server.ps1'),
  path.join(projectRoot, 'scripts', 'start_douyin_bridge.ps1'),
].filter((file) => fs.existsSync(file));

function toPosix(value) {
  return value.replace(/\\/g, '/');
}

function loadGitIndexSnapshot() {
  const result = spawnSync('git', ['ls-files', '--cached', '-z'], {
    cwd: projectRoot,
    encoding: 'utf8',
    maxBuffer: 4 * 1024 * 1024,
    windowsHide: true,
  });
  if (result.status !== 0) {
    return {
      error: {
        status: result.status,
        message: result.error?.message || null,
        stderr: result.stderr || '',
      },
      files: new Set(),
    };
  }
  return {
    error: null,
    files: new Set(
      String(result.stdout || '')
        .split('\0')
        .filter(Boolean)
        .map((file) => toPosix(file)),
    ),
  };
}

function gitSnapshotContains(snapshot, targetPath) {
  const relative = toPosix(path.relative(projectRoot, targetPath));
  if (!relative || relative.startsWith('../')) return false;
  if (fs.statSync(targetPath).isDirectory()) {
    const prefix = `${relative.replace(/\/+$/, '')}/`;
    return Array.from(snapshot.files).some((file) => file.startsWith(prefix));
  }
  return snapshot.files.has(relative);
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function lineNumberAt(text, index) {
  return text.slice(0, index).split('\n').length;
}

function walkFiles(dir, result = []) {
  if (!fs.existsSync(dir)) return result;
  for (const name of fs.readdirSync(dir)) {
    const fullPath = path.join(dir, name);
    const stat = fs.statSync(fullPath);
    if (stat.isDirectory()) {
      if (ignoredDirectories.has(name)) continue;
      walkFiles(fullPath, result);
    } else if (supportedExtensions.has(path.extname(fullPath).toLowerCase())) {
      result.push(fullPath);
    }
  }
  return result;
}

function maskFencedMarkdown(text) {
  const parts = text.split(/(\r?\n)/);
  let fence = null;
  for (let index = 0; index < parts.length; index += 2) {
    const line = parts[index];
    const marker = line.match(/^[ \t]{0,3}(`{3,}|~{3,})/);
    if (marker && !fence) {
      fence = { char: marker[1][0], length: marker[1].length };
      parts[index] = ' '.repeat(line.length);
      continue;
    }
    if (marker && fence && marker[1][0] === fence.char && marker[1].length >= fence.length) {
      fence = null;
      parts[index] = ' '.repeat(line.length);
      continue;
    }
    if (fence) parts[index] = ' '.repeat(line.length);
  }
  return parts.join('');
}

function extractMarkdownLinks(text) {
  const scanText = maskFencedMarkdown(text);
  const links = [];
  let cursor = 0;
  while (cursor < scanText.length) {
    const opener = scanText.indexOf('](', cursor);
    if (opener === -1) break;
    let depth = 1;
    let index = opener + 2;
    let escaped = false;
    for (; index < scanText.length; index += 1) {
      const char = scanText[index];
      if (escaped) {
        escaped = false;
        continue;
      }
      if (char === '\\') {
        escaped = true;
        continue;
      }
      if (char === '(') depth += 1;
      if (char === ')') {
        depth -= 1;
        if (depth === 0) break;
      }
    }
    if (depth === 0) {
      links.push({
        rawTarget: scanText.slice(opener + 2, index).trim(),
        index: opener + 2,
      });
      cursor = index + 1;
    } else {
      cursor = opener + 2;
    }
  }

  for (const match of scanText.matchAll(/^[ \t]{0,3}\[[^\]]+\]:[ \t]*(?:<([^>]+)>|(\S+))/gm)) {
    links.push({
      rawTarget: (match[1] || match[2] || '').trim(),
      index: match.index,
    });
  }
  return links;
}

function markdownDestination(rawTarget) {
  const trimmed = rawTarget.trim();
  if (!trimmed) return '';
  if (trimmed.startsWith('<')) {
    const closing = trimmed.indexOf('>');
    return closing === -1 ? trimmed.slice(1) : trimmed.slice(1, closing);
  }
  const titleBoundary = trimmed.search(/\s+(?=["'(])/);
  return titleBoundary === -1 ? trimmed : trimmed.slice(0, titleBoundary);
}

function safeDecodeUriComponent(value) {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

function splitDocumentTarget(rawTarget) {
  const destination = markdownDestination(rawTarget);
  const hashIndex = destination.indexOf('#');
  const pathPart = hashIndex === -1 ? destination : destination.slice(0, hashIndex);
  const fragment = hashIndex === -1 ? '' : safeDecodeUriComponent(destination.slice(hashIndex + 1));
  return {
    destination,
    pathPart: safeDecodeUriComponent(pathPart.split('?', 1)[0]),
    fragment,
  };
}

function stripHeadingMarkup(value) {
  return value
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#(?:39|x27);/gi, "'")
    .replace(/<[^>]+>/g, '')
    .replace(/!\[([^\]]*)\]\([^)]+\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/[`*_~]/g, '')
    .trim();
}

function githubHeadingSlug(value) {
  const normalized = stripHeadingMarkup(value).normalize('NFKC').toLowerCase();
  let slug = '';
  for (const char of normalized) {
    if (char === '-' || char === '_' || /\s/u.test(char)) {
      slug += char;
      continue;
    }
    if (/[\p{L}\p{N}\p{M}]/u.test(char)) {
      slug += char;
    }
  }
  return slug.replace(/\s+/gu, '-');
}

const markdownAnchorCache = new Map();

function markdownAnchors(filePath) {
  if (markdownAnchorCache.has(filePath)) return markdownAnchorCache.get(filePath);
  const text = fs.readFileSync(filePath, 'utf8');
  const anchors = new Set();
  const duplicateCounts = new Map();
  const addHeading = (headingText) => {
    const baseSlug = githubHeadingSlug(headingText);
    const duplicateCount = duplicateCounts.get(baseSlug) || 0;
    const slug = duplicateCount === 0 ? baseSlug : `${baseSlug}-${duplicateCount}`;
    duplicateCounts.set(baseSlug, duplicateCount + 1);
    anchors.add(slug);
  };
  const visibleText = maskFencedMarkdown(text);
  const visibleLines = visibleText.split(/\r?\n/);
  for (const match of visibleText.matchAll(
    /<(?:a|span|div|h[1-6])\b[^>]*\bid\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))[^>]*>/gi,
  )) {
    anchors.add(match[1] || match[2] || match[3]);
  }

  for (let index = 0; index < visibleLines.length; index += 1) {
    const line = visibleLines[index];
    if (!line) continue;
    const match = line.match(/^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*$/);
    if (match) {
      addHeading(match[1].replace(/[ \t]+#+[ \t]*$/, ''));
      continue;
    }
    if (
      line.trim()
      && index + 1 < visibleLines.length
      && /^[ \t]{0,3}(?:=+|-+)[ \t]*$/.test(visibleLines[index + 1])
    ) {
      addHeading(line.trim());
      index += 1;
    }
  }
  markdownAnchorCache.set(filePath, anchors);
  return anchors;
}

function resolveMarkdownLink(sourceFile, rawTarget) {
  const { destination, pathPart, fragment } = splitDocumentTarget(rawTarget);
  if (!destination) {
    return { ignored: true };
  }
  if (/^[A-Za-z]:[\\/]/.test(pathPart) || path.isAbsolute(pathPart)) {
    return { outsideProject: true, destination, fragment };
  }
  if (/^[a-z][a-z0-9+.-]*:/i.test(destination)) {
    return { ignored: true };
  }
  const targetPath = pathPart
    ? path.resolve(path.dirname(sourceFile), pathPart.replace(/[\\/]/g, path.sep))
    : sourceFile;
  const relativeTarget = path.relative(projectRoot, targetPath);
  if (relativeTarget.startsWith('..') || path.isAbsolute(relativeTarget)) {
    return { outsideProject: true, destination, fragment, targetPath };
  }
  return { targetPath, destination, fragment };
}

function requiredDocsNavigationFiles(markdownFiles) {
  return markdownFiles.filter((file) => {
    const relative = toPosix(path.relative(projectRoot, file));
    if (!relative.startsWith('docs/') || relative === 'docs/README.md') return false;
    if (relative.startsWith('docs/archive/') && relative !== 'docs/archive/README.md') return false;
    return true;
  });
}

function navigationExclusionReason(file) {
  const relative = toPosix(path.relative(projectRoot, file));
  if (relative === 'docs/README.md') return 'navigation-index-itself';
  if (relative.startsWith('docs/archive/') && relative !== 'docs/archive/README.md') {
    return 'delegated-to-docs/archive/README.md';
  }
  return null;
}

const authoritativeRootMarkdown = new Set(['AGENTS.md', 'README.md', 'PRODUCT.md', 'DESIGN.md']);
const forbiddenRuntimeSnapshotPatterns = [
  {
    rule: 'dated-runtime-snapshot',
    pattern: /截至\s*20\d{2}(?:[-/.年]\d{1,2}){0,2}[^\n。]{0,240}(?:网站回归|接口回归|运行(?:时)?|回归|沙盒|数据(?:量|状态|快照)|资产(?:数量|状态)|看板(?:数量|状态)|表(?:键|数量|行数|结构|数据))/gu,
  },
  {
    rule: 'current-sandbox-table-inventory',
    pattern: /当前(?:正式)?沙盒[^\n。]{0,240}(?:只有|共有|现有|包含)[^\n。]{0,160}(?:[零一二三四五六七八九十百]+|\d[\d,]*)\s*张?表/gu,
  },
  {
    rule: 'current-sandbox-row-count',
    pattern: /当前(?:正式)?沙盒[^\n。]{0,240}(?:共有|现有|包含|为)?\s*\d[\d,]*(?:\.\d+)?\s*(?:行|条(?:记录)?)/gu,
  },
  {
    rule: 'current-sandbox-asset-key',
    pattern: /当前(?:正式)?沙盒[^\n。]{0,240}(?:表键|tableKey|dashboardKey|看板键)\s*(?:为|是|[:=])\s*`?[^`\s，。]{2,}/giu,
  },
];

function isAuthoritativeMarkdown(file) {
  const relative = toPosix(path.relative(projectRoot, file));
  if (authoritativeRootMarkdown.has(relative)) return true;
  if (relative.startsWith('docs/') && !relative.startsWith('docs/archive/')) return true;
  return /^\.agents\/skills\/[^/]+\/.*\.md$/.test(relative);
}

function findForbiddenRuntimeSnapshots(markdownFiles) {
  const findings = [];
  for (const file of markdownFiles.filter(isAuthoritativeMarkdown)) {
    const relative = toPosix(path.relative(projectRoot, file));
    const text = fs.readFileSync(file, 'utf8');
    for (const { rule, pattern } of forbiddenRuntimeSnapshotPatterns) {
      pattern.lastIndex = 0;
      for (const match of text.matchAll(pattern)) {
        findings.push({
          file: relative,
          line: lineNumberAt(text, match.index),
          rule,
          excerpt: match[0],
        });
      }
    }
  }
  return findings;
}

function parseCliHelpCommands(helpText) {
  const groups = Array.from(helpText.matchAll(/\{([a-z][a-z0-9-]*(?:,[a-z][a-z0-9-]*)+)\}/gi))
    .map((match) => match[1].split(','))
    .sort((left, right) => right.length - left.length);
  return groups[0] || [];
}

function checkJushuitanPausedContract() {
  const missingConfigPath = path.join(projectRoot, 'scripts', '.jushuitan-paused-contract-missing.json');
  const execution = spawnSync(
    process.execPath,
    [jushuitanScriptPath, '--config', missingConfigPath, '--dry-run'],
    {
      cwd: projectRoot,
      encoding: 'utf8',
      maxBuffer: 1024 * 1024,
      windowsHide: true,
    },
  );
  const help = spawnSync(process.execPath, [jushuitanScriptPath, '--help'], {
    cwd: projectRoot,
    encoding: 'utf8',
    maxBuffer: 1024 * 1024,
    windowsHide: true,
  });
  const output = `${execution.stdout || ''}\n${execution.stderr || ''}`;
  const helpOutput = `${help.stdout || ''}\n${help.stderr || ''}`;
  const runbookText = fs.readFileSync(jushuitanRunbookPath, 'utf8');
  const importsReferenceText = fs.readFileSync(jushuitanImportsReferencePath, 'utf8');
  const indexText = fs.readFileSync(docsIndexPath, 'utf8');
  const findings = [];
  if (fs.existsSync(missingConfigPath)) findings.push('pause probe config path unexpectedly exists');
  if (execution.status === 0) findings.push('direct executor unexpectedly succeeded');
  if (!output.includes(jushuitanPausedCode)) findings.push('direct executor did not return the stable pause code');
  if (/ENOENT|no such file/i.test(output)) findings.push('direct executor read config before enforcing the pause');
  if (help.status !== 0 || !helpOutput.includes(jushuitanPausedCode)) {
    findings.push('--help must remain available and disclose the pause code');
  }
  if (!runbookText.includes('状态：暂停') || !runbookText.includes(jushuitanPausedCode)) {
    findings.push('Jushuitan runbook does not declare the current paused state');
  }
  if (/node\s+scripts[\\/]jushuitan_export_automation\.mjs\s+--config/i.test(runbookText)) {
    findings.push('Jushuitan runbook still instructs users to execute the paused script');
  }
  if (!importsReferenceText.includes('聚水潭导出采集') || !importsReferenceText.includes('当前暂停')) {
    findings.push('CLI import reference does not preserve the Jushuitan pause boundary');
  }
  if (!indexText.includes('聚水潭采集（暂停）')) {
    findings.push('documentation index does not label Jushuitan collection as paused');
  }
  return {
    ok: findings.length === 0,
    code: jushuitanPausedCode,
    directExitStatus: execution.status,
    helpExitStatus: help.status,
    findings,
  };
}

const files = walkFiles(projectRoot);
const markdownFiles = files.filter((file) => path.extname(file).toLowerCase() === '.md');
const gitIndexSnapshot = requireGitSnapshot
  ? loadGitIndexSnapshot()
  : { error: null, files: new Set() };
const references = [];
const missing = [];
const missingDocumentLinks = [];
const missingMarkdownAnchors = [];
const outsideProjectDocumentLinks = [];
const untrackedDocumentLinkTargets = [];
const untrackedDocumentLinkKeys = new Set();
const documentedScripts = new Set();

for (const file of files) {
  const relFile = toPosix(path.relative(projectRoot, file));
  const fileText = fs.readFileSync(file, 'utf8');
  const lines = fileText.split(/\r?\n/);
  lines.forEach((line, index) => {
    for (const match of line.matchAll(scriptReferencePattern)) {
      const scriptPath = toPosix(match[1]).replace(/\/+/g, '/');
      const absoluteScriptPath = path.join(projectRoot, ...scriptPath.split('/'));
      const reference = {
        file: relFile,
        line: index + 1,
        script: scriptPath,
      };
      references.push(reference);
      documentedScripts.add(scriptPath);
      if (!fs.existsSync(absoluteScriptPath)) {
        missing.push(reference);
      }
    }
  });
  if (path.extname(file).toLowerCase() !== '.md') continue;
  for (const link of extractMarkdownLinks(fileText)) {
    const resolved = resolveMarkdownLink(file, link.rawTarget);
    const line = lineNumberAt(fileText, link.index);
    if (resolved.ignored) continue;
    if (resolved.outsideProject) {
      outsideProjectDocumentLinks.push({
        file: relFile,
        line,
        target: resolved.destination,
      });
      continue;
    }
    if (!fs.existsSync(resolved.targetPath)) {
      missingDocumentLinks.push({
        file: relFile,
        line,
        target: resolved.destination,
      });
      continue;
    }
    if (
      requireGitSnapshot
      && gitIndexSnapshot.error === null
      && !gitSnapshotContains(gitIndexSnapshot, resolved.targetPath)
    ) {
      const target = toPosix(path.relative(projectRoot, resolved.targetPath));
      const findingKey = `${relFile}:${line}:${target}`;
      if (!untrackedDocumentLinkKeys.has(findingKey)) {
        untrackedDocumentLinkKeys.add(findingKey);
        untrackedDocumentLinkTargets.push({ file: relFile, line, target });
      }
    }
    if (
      resolved.fragment
      && path.extname(resolved.targetPath).toLowerCase() === '.md'
      && !markdownAnchors(resolved.targetPath).has(resolved.fragment)
    ) {
      missingMarkdownAnchors.push({
        file: relFile,
        line,
        target: resolved.destination,
        fragment: resolved.fragment,
        targetFile: toPosix(path.relative(projectRoot, resolved.targetPath)),
      });
    }
  }
}

const orchestrationText = orchestrationFiles
  .map((file) => fs.readFileSync(file, 'utf8').replace(/\\/g, '/'))
  .join('\n');
const scriptInventory = fs.readdirSync(path.join(projectRoot, 'scripts'))
  .filter((name) => scriptExtensions.has(path.extname(name).toLowerCase()))
  .map((name) => `scripts/${name}`)
  .sort();
const orphanScripts = scriptInventory.filter((scriptPath) => {
  if (documentedScripts.has(scriptPath)) return false;
  if (orchestrationText.includes(scriptPath)) return false;
  return !orchestrationText.includes(scriptPath.replace('scripts/', 'scripts\\'));
});

const uniqueScripts = Array.from(new Set(references.map((item) => item.script))).sort();
const cliSource = fs.readFileSync(cliArgumentsPath, 'utf8');
const cliDocumentationPaths = [
  cliSkillPath,
  ...markdownFiles.filter((file) => {
    const relative = toPosix(path.relative(projectRoot, file));
    if (relative.startsWith('.agents/skills/cli-agent/references/')) return true;
    if (!relative.startsWith('docs/')) return false;
    return relative.startsWith('docs/reference/cli/')
      || /^agent_cli_[a-z]+\.md$/i.test(path.basename(file));
  }),
].filter((file, index, all) => fs.existsSync(file) && all.indexOf(file) === index).sort();
const missingCliDocumentationFiles = fs.existsSync(cliSkillPath)
  ? []
  : [toPosix(path.relative(projectRoot, cliSkillPath))];
const missingSharedSkillFiles = requiredSharedSkillPaths
  .filter((file) => !fs.existsSync(file))
  .map((file) => toPosix(path.relative(projectRoot, file)));
const legacySkillPathsStillPresent = removedLegacySkillPaths
  .filter((file) => fs.existsSync(file))
  .map((file) => toPosix(path.relative(projectRoot, file)));
const cliDocumentation = cliDocumentationPaths
  .map((file) => fs.readFileSync(file, 'utf8'))
  .join('\n');
const unsafeWorkspaceDeleteExamples = cliDocumentationPaths.flatMap((file) => (
  fs.readFileSync(file, 'utf8')
    .split(/\r?\n/)
    .map((line, index) => ({
      file: toPosix(path.relative(projectRoot, file)),
      line: index + 1,
      text: line.trim(),
    }))
    .filter((item) => item.text.includes('delete-workspace')
      && item.text.includes('--yes')
      && !item.text.includes('--confirm-name'))
));
const cliSourceCommands = Array.from(cliSource.matchAll(/subparsers\.add_parser\(\s*["']([^"']+)["']/g))
  .map((match) => match[1])
  .filter((command, index, all) => all.indexOf(command) === index)
  .sort();
const pythonExecutable = python ?? (process.env.ABCD_PYTHON || process.env.PYTHON_EXECUTABLE || 'python');
const cliHelpResult = spawnSync(pythonExecutable, [cliPath, '--help'], {
  cwd: projectRoot,
  encoding: 'utf8',
  maxBuffer: 4 * 1024 * 1024,
  windowsHide: true,
});
const cliHelpError = cliHelpResult.status === 0
  ? null
  : {
      executable: pythonExecutable,
      status: cliHelpResult.status,
      error: cliHelpResult.error?.message || null,
      stderr: cliHelpResult.stderr || '',
    };
const cliHelpCommands = cliHelpError
  ? []
  : parseCliHelpCommands(`${cliHelpResult.stdout || ''}\n${cliHelpResult.stderr || ''}`).sort();
const missingFromCliHelp = cliSourceCommands.filter((command) => !cliHelpCommands.includes(command));
const unexpectedCliHelpCommands = cliHelpCommands.filter((command) => !cliSourceCommands.includes(command));
const forbiddenHarnessCliExposures = forbiddenHarnessCliCommands.filter(
  (command) => cliSourceCommands.includes(command) || cliHelpCommands.includes(command),
);
const undocumentedCliCommands = cliHelpCommands.filter(
  (command) => !new RegExp(`\`${escapeRegExp(command)}\``).test(cliDocumentation),
);
const cliSkillText = fs.existsSync(cliSkillPath) ? fs.readFileSync(cliSkillPath, 'utf8') : '';
const codingAgentSkillText = fs.existsSync(codingAgentSkillPath)
  ? fs.readFileSync(codingAgentSkillPath, 'utf8')
  : '';
const webAgentSkillText = fs.existsSync(webAgentSkillPath)
  ? fs.readFileSync(webAgentSkillPath, 'utf8')
  : '';
const agentLayerDependencyContract = {
  ok: codingAgentSkillText.includes('../cli-agent/SKILL.md')
    && codingAgentSkillText.includes('../web-agent/SKILL.md')
    && codingAgentSkillText.includes('CodingAgent 可以按任务向下使用 CLIAgent 和 WebAgent')
    && cliSkillText.includes('../web-agent/SKILL.md')
    && cliSkillText.includes('Never load or invoke CodingAgent.')
    && webAgentSkillText.includes('WebAgent cannot invoke CodingAgent or CLIAgent privileges.'),
  codingAgentSkill: toPosix(path.relative(projectRoot, codingAgentSkillPath)),
  cliAgentSkill: toPosix(path.relative(projectRoot, cliSkillPath)),
  webAgentSkill: toPosix(path.relative(projectRoot, webAgentSkillPath)),
};
const codingAgentPasswordAuthorityContract = {
  ok: fs.existsSync(codingAgentPasswordMaintenancePath)
    && codingAgentSkillText.includes('scripts/coding_agent_manage_user_workspace_password.py')
    && cliSkillText.includes('The CLI does not provide user-workspace gate password update, clear, or forgotten-password recovery.')
    && cliSkillText.includes('scripts/coding_agent_manage_user_workspace_password.py')
    && !cliSkillText.includes('`reset-user-workspace-password`'),
  maintenanceScript: toPosix(path.relative(projectRoot, codingAgentPasswordMaintenancePath)),
  codingAgentSkill: toPosix(path.relative(projectRoot, codingAgentSkillPath)),
  cliAgentSkill: toPosix(path.relative(projectRoot, cliSkillPath)),
};
const storageMigrationForbiddenTokens = [
  'coding_agent_migrate_workspace_storage',
  'prepare_workspace_duckdb_candidate',
  'activate_workspace_duckdb_candidate',
  'rollback_workspace_duckdb_activation',
];
const storageMigrationForbiddenExposureFiles = [
  cliPath,
  cliArgumentsPath,
  cliSkillPath,
  webAgentSkillPath,
  path.join(projectRoot, 'dashboard_server.py'),
  ...files.filter((file) => {
    const relative = toPosix(path.relative(projectRoot, file));
    return relative.startsWith('web_agent/') && relative.endsWith('.py');
  }),
];
const storageMigrationForbiddenExposures = storageMigrationForbiddenExposureFiles.flatMap((file) => {
  if (!fs.existsSync(file)) return [];
  const text = fs.readFileSync(file, 'utf8');
  return storageMigrationForbiddenTokens
    .filter((token) => text.includes(token))
    .map((token) => ({
      file: toPosix(path.relative(projectRoot, file)),
      token,
    }));
});
const codingAgentStorageMigrationAuthorityContract = {
  ok: fs.existsSync(codingAgentStorageMigrationPath)
    && codingAgentSkillText.includes('scripts/coding_agent_migrate_workspace_storage.py')
    && storageMigrationForbiddenExposures.length === 0,
  maintenanceScript: toPosix(path.relative(projectRoot, codingAgentStorageMigrationPath)),
  codingAgentSkill: toPosix(path.relative(projectRoot, codingAgentSkillPath)),
  forbiddenExposures: storageMigrationForbiddenExposures,
};
const docsIndexText = fs.readFileSync(docsIndexPath, 'utf8');
const docsIndexLinkedFiles = new Set(
  extractMarkdownLinks(docsIndexText)
    .map((link) => resolveMarkdownLink(docsIndexPath, link.rawTarget))
    .filter((resolved) => resolved.targetPath && fs.existsSync(resolved.targetPath))
    .map((resolved) => path.resolve(resolved.targetPath)),
);
const requiredNavigationFiles = requiredDocsNavigationFiles(markdownFiles);
const missingDocsNavigation = requiredNavigationFiles
  .filter((file) => !docsIndexLinkedFiles.has(path.resolve(file)))
  .map((file) => toPosix(path.relative(projectRoot, file)))
  .sort();
const docsNavigationExclusions = markdownFiles
  .map((file) => ({
    file: toPosix(path.relative(projectRoot, file)),
    reason: navigationExclusionReason(file),
  }))
  .filter((item) => item.reason);
const jushuitanPausedContract = checkJushuitanPausedContract();
const forbiddenRuntimeSnapshots = findForbiddenRuntimeSnapshots(markdownFiles);
// Validate the reviewed index. Unassigned source clues remain advisory.
const stateMachineIndex = JSON.parse(execFileSync(process.execPath, ['scripts/inspect_state_machines.mjs'], {
  cwd: projectRoot, encoding: 'utf8', windowsHide: true,
}));
const payload = {
  ok: missing.length === 0
    && missingDocumentLinks.length === 0
    && missingMarkdownAnchors.length === 0
    && outsideProjectDocumentLinks.length === 0
    && (!requireGitSnapshot || (
      gitIndexSnapshot.error === null
      && untrackedDocumentLinkTargets.length === 0
    ))
    && orphanScripts.length === 0
    && missingSharedSkillFiles.length === 0
    && legacySkillPathsStillPresent.length === 0
    && cliHelpError === null
    && missingCliDocumentationFiles.length === 0
    && missingFromCliHelp.length === 0
    && unexpectedCliHelpCommands.length === 0
    && forbiddenHarnessCliExposures.length === 0
    && undocumentedCliCommands.length === 0
    && unsafeWorkspaceDeleteExamples.length === 0
    && agentLayerDependencyContract.ok
    && codingAgentPasswordAuthorityContract.ok
    && codingAgentStorageMigrationAuthorityContract.ok
    && missingDocsNavigation.length === 0
    && jushuitanPausedContract.ok
    && forbiddenRuntimeSnapshots.length === 0,
  scannedFiles: files.length,
  referenceCount: references.length,
  uniqueScriptCount: uniqueScripts.length,
  uniqueScripts,
  scriptInventoryCount: scriptInventory.length,
  cliCommandCount: cliHelpCommands.length,
  cliSourceCommandCount: cliSourceCommands.length,
  cliHelpExecutable: pythonExecutable,
  cliDocumentationFiles: cliDocumentationPaths.map((file) => toPosix(path.relative(projectRoot, file))),
  missingCliDocumentationFiles,
  missingSharedSkillFiles,
  legacySkillPathsStillPresent,
  missing,
  missingDocumentLinks,
  missingMarkdownAnchors,
  outsideProjectDocumentLinks,
  requireGitSnapshot,
  gitIndexError: gitIndexSnapshot.error,
  untrackedDocumentLinkTargets,
  orphanScripts,
  cliHelpError,
  missingFromCliHelp,
  unexpectedCliHelpCommands,
  forbiddenHarnessCliCommands,
  forbiddenHarnessCliExposures,
  undocumentedCliCommands,
  unsafeWorkspaceDeleteExamples,
  agentLayerDependencyContract,
  codingAgentPasswordAuthorityContract,
  codingAgentStorageMigrationAuthorityContract,
  docsNavigationRequiredCount: requiredNavigationFiles.length,
  docsNavigationExclusions,
  missingDocsNavigation,
  stateMachineIndex,
  jushuitanPausedContract,
  authoritativeRuntimeSnapshotScope: [
    'AGENTS.md, README.md, PRODUCT.md, DESIGN.md',
    'docs/**/*.md except docs/archive/**',
    '.agents/skills/**/*.md',
  ],
  forbiddenRuntimeSnapshots,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
