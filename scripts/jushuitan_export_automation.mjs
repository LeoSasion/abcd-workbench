import { homedir } from 'node:os';
import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import readline from 'node:readline/promises';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const defaultPlaywrightPackages = [
  path.join(homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'node', 'node_modules', '.pnpm', 'playwright@1.61.1', 'node_modules', 'playwright'),
  path.join(homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'node', 'node_modules', 'playwright'),
  path.join(homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'node', 'node_modules', '.pnpm', 'playwright@1.60.0', 'node_modules', 'playwright'),
];
const defaultChromePath = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const JUSHUITAN_EXECUTOR_PAUSED_CODE = 'JUSHUITAN_EXECUTOR_PAUSED';
const JUSHUITAN_EXECUTOR_PAUSED_MESSAGE = '聚水潭导出执行器当前暂停；只有用户明确恢复该方向并完成双工作区隔离后才能重新启用。';

function printUsage() {
  console.log(`${JUSHUITAN_EXECUTOR_PAUSED_CODE}: ${JUSHUITAN_EXECUTOR_PAUSED_MESSAGE}

Usage:
  node scripts\\jushuitan_export_automation.mjs --help
`);
}

function assertJushuitanExecutorEnabled() {
  const error = new Error(JUSHUITAN_EXECUTOR_PAUSED_MESSAGE);
  error.code = JUSHUITAN_EXECUTOR_PAUSED_CODE;
  throw error;
}

function parseArgs(argv) {
  const args = {
    config: '',
    dryRun: false,
    login: false,
    jobs: [],
    headless: false,
    keepOpen: false,
    timeoutMs: 60000,
    outputDir: '',
    profileDir: '',
    manualSignalDir: '',
    runId: '',
    manualTimeoutMs: 0,
    allowOutsideOutput: false,
    help: false,
  };
  for (let index = 0; index < argv.length; index += 1) {
    const item = argv[index];
    if (item === '--config') args.config = argv[++index] || '';
    else if (item === '--dry-run') args.dryRun = true;
    else if (item === '--login') args.login = true;
    else if (item === '--job') args.jobs.push(argv[++index] || '');
    else if (item === '--headless') args.headless = true;
    else if (item === '--keep-open') args.keepOpen = true;
    else if (item === '--timeout') args.timeoutMs = Number(argv[++index] || '60000');
    else if (item === '--output-dir') args.outputDir = argv[++index] || '';
    else if (item === '--profile-dir') args.profileDir = argv[++index] || '';
    else if (item === '--manual-signal-dir') args.manualSignalDir = argv[++index] || '';
    else if (item === '--run-id') args.runId = argv[++index] || '';
    else if (item === '--manual-timeout') args.manualTimeoutMs = Number(argv[++index] || '0');
    else if (item === '--allow-outside-output') args.allowOutsideOutput = true;
    else if (item === '--help' || item === '-h') args.help = true;
    else throw new Error(`Unknown argument: ${item}`);
  }
  return args;
}

function readJson(filePath) {
  return JSON.parse(fs.readFileSync(filePath, 'utf8'));
}

function writeJson(filePath, payload) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, `${JSON.stringify(payload, null, 2)}\n`, 'utf8');
}

function resolveProjectPath(value, fallback) {
  const raw = String(value || fallback || '').trim();
  if (!raw) return '';
  return path.isAbsolute(raw) ? path.resolve(raw) : path.resolve(projectRoot, raw);
}

function relativePath(value) {
  return path.relative(projectRoot, value).replace(/\\/g, '/');
}

function isUnder(child, parent) {
  const relative = path.relative(parent, child);
  return Boolean(relative) && !relative.startsWith('..') && !path.isAbsolute(relative);
}

function assertProjectLocal(label, value, allowOutsideOutput) {
  if (allowOutsideOutput) return;
  if (!isUnder(value, projectRoot)) {
    throw new Error(`${label} must stay inside the project by default: ${value}`);
  }
}

function localTimestamp(date = new Date()) {
  const pad = (value) => String(value).padStart(2, '0');
  return [
    date.getFullYear(),
    pad(date.getMonth() + 1),
    pad(date.getDate()),
    '-',
    pad(date.getHours()),
    pad(date.getMinutes()),
    pad(date.getSeconds()),
  ].join('');
}

function localDate(date = new Date()) {
  const pad = (value) => String(value).padStart(2, '0');
  return [date.getFullYear(), pad(date.getMonth() + 1), pad(date.getDate())].join('');
}

function sanitizeFilePart(value) {
  return String(value || '')
    .replace(/[<>:"/\\|?*\u0000-\u001F]/g, '_')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 160) || 'download';
}

function applyNameTemplate(template, job, suggestedFilename) {
  const safeSuggested = sanitizeFilePart(suggestedFilename || 'download.xlsx');
  const ext = path.extname(safeSuggested);
  const base = path.basename(safeSuggested, ext);
  const rendered = String(template || `${job.key}-{timestamp}-{suggested}`)
    .replaceAll('{jobKey}', sanitizeFilePart(job.key))
    .replaceAll('{jobName}', sanitizeFilePart(job.name || job.key))
    .replaceAll('{date}', localDate())
    .replaceAll('{timestamp}', localTimestamp())
    .replaceAll('{suggested}', base);
  const hasExtension = Boolean(path.extname(rendered));
  return sanitizeFilePart(hasExtension ? rendered : `${rendered}${ext || '.xlsx'}`);
}

function loadPlaywright() {
  const require = createRequire(import.meta.url);
  const packagePath = process.env.PLAYWRIGHT_PACKAGE || defaultPlaywrightPackages.find((item) => fs.existsSync(item)) || defaultPlaywrightPackages[0];
  return require(packagePath);
}

function chromeExecutablePath() {
  const configured = process.env.JUSHUITAN_BROWSER || process.env.CHROME_EXECUTABLE_PATH;
  if (configured && fs.existsSync(configured)) return configured;
  if (fs.existsSync(defaultChromePath)) return defaultChromePath;
  return undefined;
}

function jobKeySet(keys) {
  return new Set(keys.map((key) => String(key || '').trim()).filter(Boolean));
}

function normalizeConfig(config, args, configPath) {
  const downloadDir = resolveProjectPath(args.outputDir || config.downloadDir, 'exports/jushuitan');
  const profileDir = resolveProjectPath(args.profileDir || config.profileDir, 'tmp/jushuitan/browser-profile');
  const receiptDir = resolveProjectPath(config.receiptDir, path.join(downloadDir, 'receipts'));
  const manualSignalDir = resolveProjectPath(args.manualSignalDir || config.manualSignalDir, '');
  assertProjectLocal('downloadDir', downloadDir, args.allowOutsideOutput);
  assertProjectLocal('profileDir', profileDir, args.allowOutsideOutput);
  assertProjectLocal('receiptDir', receiptDir, args.allowOutsideOutput);
  if (manualSignalDir) assertProjectLocal('manualSignalDir', manualSignalDir, args.allowOutsideOutput);

  const selectedKeys = jobKeySet(args.jobs);
  const allJobs = Array.isArray(config.jobs) ? config.jobs : [];
  const jobs = selectedKeys.size ? allJobs.filter((job) => selectedKeys.has(String(job.key || ''))) : allJobs;
  const missingKeys = [...selectedKeys].filter((key) => !allJobs.some((job) => String(job.key || '') === key));
  if (!allJobs.length) throw new Error('Config has no jobs.');
  if (missingKeys.length) throw new Error(`Unknown job key(s): ${missingKeys.join(', ')}`);
  for (const job of jobs) {
    if (!job.key) throw new Error('Each job must include key.');
    if (!job.url && !config.entryUrl) throw new Error(`Job ${job.key} needs url or config.entryUrl.`);
    if (!job.download && !job.manualOnly) throw new Error(`Job ${job.key} needs download or manualOnly=true.`);
  }

  return {
    ...config,
    configPath,
    downloadDir,
    profileDir,
    receiptDir,
    manualSignalDir,
    runId: sanitizeFilePart(args.runId || config.runId || `jushuitan-${localTimestamp()}`),
    manualTimeoutMs: Number(args.manualTimeoutMs || config.manualTimeoutMs || 0),
    manualStepIndex: 0,
    jobs,
    timeoutMs: Number(config.timeoutMs || args.timeoutMs || 60000),
    slowMoMs: Number(config.slowMoMs || 0),
    login: {
      ...(config.login || {}),
      url: config.login?.url || config.entryUrl || jobs[0]?.url || '',
      waitSeconds: Number(config.login?.waitSeconds || 180),
    },
  };
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function manualSignalPath(config, name) {
  return path.join(config.manualSignalDir, name);
}

function writeManualStatus(config, payload) {
  if (!config.manualSignalDir) return;
  fs.mkdirSync(config.manualSignalDir, { recursive: true });
  const status = {
    runId: config.runId,
    updatedAt: new Date().toISOString(),
    ...payload,
  };
  writeJson(manualSignalPath(config, 'status.json'), status);
  console.log(JSON.stringify({ event: 'manual_status', ...status }));
}

function locator(page, selector) {
  if (!selector) throw new Error('Step selector is required.');
  return page.locator(selector).first();
}

async function waitForManualSignal(config, message) {
  config.manualStepIndex += 1;
  const token = `${config.runId}-${config.manualStepIndex}-${Date.now()}`;
  const continuePath = manualSignalPath(config, `continue-${token}.json`);
  writeManualStatus(config, {
    status: 'waiting_manual',
    token,
    stepIndex: config.manualStepIndex,
    message: message || 'Complete the manual step in the browser, then continue in the BI web app.',
  });
  const started = Date.now();
  while (!fs.existsSync(continuePath)) {
    if (config.manualTimeoutMs > 0 && Date.now() - started > config.manualTimeoutMs) {
      throw new Error(`Manual step timed out: ${message || token}`);
    }
    await sleep(1000);
  }
  writeManualStatus(config, {
    status: 'running',
    token,
    stepIndex: config.manualStepIndex,
    message: 'Manual step continued from BI web app.',
  });
}

async function waitForManual(message, config = {}) {
  if (config.manualSignalDir) {
    await waitForManualSignal(config, message);
    return;
  }
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  try {
    await rl.question(`${message || 'Complete the manual step in the browser, then press Enter here.'}\n`);
  } finally {
    rl.close();
  }
}

async function runStep(page, rawStep, defaultTimeoutMs, config = {}) {
  const step = typeof rawStep === 'string' ? { type: 'click', selector: rawStep } : rawStep;
  const type = String(step?.type || '').trim();
  const timeout = Number(step?.timeoutMs || defaultTimeoutMs);
  if (!type) throw new Error('Step type is required.');

  if (type === 'click') {
    await locator(page, step.selector).click({ timeout });
  } else if (type === 'fill') {
    await locator(page, step.selector).fill(String(step.value ?? ''), { timeout });
  } else if (type === 'press') {
    await locator(page, step.selector).press(String(step.key || 'Enter'), { timeout });
  } else if (type === 'select') {
    await locator(page, step.selector).selectOption(step.value, { timeout });
  } else if (type === 'check') {
    await locator(page, step.selector).check({ timeout });
  } else if (type === 'uncheck') {
    await locator(page, step.selector).uncheck({ timeout });
  } else if (type === 'hover') {
    await locator(page, step.selector).hover({ timeout });
  } else if (type === 'wait') {
    await page.waitForTimeout(Number(step.ms || 1000));
  } else if (type === 'waitForSelector') {
    await locator(page, step.selector).waitFor({ timeout, state: step.state || 'visible' });
  } else if (type === 'waitForText') {
    await page.getByText(String(step.text || ''), { exact: Boolean(step.exact) }).first().waitFor({ timeout });
  } else if (type === 'waitForUrl') {
    await page.waitForURL(step.pattern || step.url || '**', { timeout });
  } else if (type === 'manual') {
    await waitForManual(step.message, config);
  } else {
    throw new Error(`Unsupported step type: ${type}`);
  }
}

async function maybeWaitForLogin(page, config) {
  if (!config.login?.url) return;
  await page.goto(config.login.url, { waitUntil: 'domcontentloaded', timeout: config.timeoutMs });
  const waitMs = Number(config.login.waitSeconds || 180) * 1000;
  if (config.login.successSelector) {
    console.log(`Waiting for login success selector: ${config.login.successSelector}`);
    await locator(page, config.login.successSelector).waitFor({ timeout: waitMs, state: 'visible' });
    return;
  }
  if (config.login.successUrlPattern) {
    console.log(`Waiting for login success URL: ${config.login.successUrlPattern}`);
    await page.waitForURL(config.login.successUrlPattern, { timeout: waitMs });
    return;
  }
  await waitForManual('Log in to Jushuitan in the opened browser, then press Enter here.', config);
}

async function saveScreenshot(page, dir, jobKey, suffix) {
  const filePath = path.join(dir, 'screenshots', `${sanitizeFilePart(jobKey)}-${localTimestamp()}-${suffix}.png`);
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  await page.screenshot({ path: filePath, fullPage: true });
  return filePath;
}

async function runJob(page, config, job) {
  const startedAt = new Date().toISOString();
  const jobDownloadDir = path.join(config.downloadDir, sanitizeFilePart(job.key));
  fs.mkdirSync(jobDownloadDir, { recursive: true });
  const pageUrl = job.url || config.entryUrl;
  console.log(`Running job ${job.key}: ${job.name || job.key}`);
  await page.goto(pageUrl, { waitUntil: job.waitUntil || 'domcontentloaded', timeout: Number(job.timeoutMs || config.timeoutMs) });

  if (job.readySelector) {
    await locator(page, job.readySelector).waitFor({ timeout: Number(job.timeoutMs || config.timeoutMs), state: 'visible' });
  }

  for (const step of job.steps || []) {
    await runStep(page, step, Number(job.timeoutMs || config.timeoutMs), config);
  }

  if (job.manualOnly) {
    return {
      key: job.key,
      name: job.name || job.key,
      status: 'manualOnly',
      startedAt,
      endedAt: new Date().toISOString(),
      pageUrl: page.url(),
    };
  }

  const downloadConfig = job.download || {};
  const trigger = downloadConfig.trigger || downloadConfig;
  const timeout = Number(downloadConfig.timeoutMs || job.timeoutMs || config.timeoutMs);
  const downloadPromise = page.waitForEvent('download', { timeout });
  await runStep(page, trigger, timeout, config);
  const download = await downloadPromise;
  const suggested = download.suggestedFilename();
  const filename = applyNameTemplate(downloadConfig.saveAs, job, suggested);
  const targetPath = path.join(jobDownloadDir, filename);
  await download.saveAs(targetPath);
  const sizeBytes = fs.statSync(targetPath).size;
  const screenshot = job.captureAfterDownload === false ? '' : await saveScreenshot(page, config.receiptDir, job.key, 'after-download');

  return {
    key: job.key,
    name: job.name || job.key,
    status: 'success',
    startedAt,
    endedAt: new Date().toISOString(),
    pageUrl: page.url(),
    suggestedFilename: suggested,
    filePath: targetPath,
    relativeFilePath: relativePath(targetPath),
    sizeBytes,
    screenshot: screenshot ? relativePath(screenshot) : '',
  };
}

async function main() {
  const argv = process.argv.slice(2);
  if (argv.includes('--help') || argv.includes('-h')) {
    printUsage();
    return;
  }
  assertJushuitanExecutorEnabled();

  const args = parseArgs(argv);
  if (!args.config) {
    printUsage();
    process.exit(2);
  }

  const configPath = resolveProjectPath(args.config);
  const config = normalizeConfig(readJson(configPath), args, configPath);
  const plan = {
    ok: true,
    configPath: relativePath(config.configPath),
    profileDir: relativePath(config.profileDir),
    downloadDir: relativePath(config.downloadDir),
    receiptDir: relativePath(config.receiptDir),
    jobs: config.jobs.map((job) => ({ key: job.key, name: job.name || job.key, url: job.url || config.entryUrl })),
  };
  if (args.dryRun) {
    console.log(JSON.stringify({ ...plan, dryRun: true }, null, 2));
    return;
  }

  fs.mkdirSync(config.profileDir, { recursive: true });
  fs.mkdirSync(config.downloadDir, { recursive: true });
  fs.mkdirSync(config.receiptDir, { recursive: true });
  if (config.manualSignalDir) {
    fs.mkdirSync(config.manualSignalDir, { recursive: true });
    writeManualStatus(config, { status: 'starting', message: 'Launching Jushuitan export automation.' });
  }

  const { chromium } = loadPlaywright();
  const context = await chromium.launchPersistentContext(config.profileDir, {
    headless: args.headless,
    executablePath: chromeExecutablePath(),
    acceptDownloads: true,
    slowMo: config.slowMoMs,
    viewport: config.viewport || { width: 1440, height: 960 },
    args: ['--no-first-run', '--no-default-browser-check'],
  });
  const page = context.pages()[0] || await context.newPage();
  page.setDefaultTimeout(config.timeoutMs);

  const receipt = {
    ok: true,
    startedAt: new Date().toISOString(),
    endedAt: '',
    configPath: relativePath(config.configPath),
    profileDir: relativePath(config.profileDir),
    downloadDir: relativePath(config.downloadDir),
    jobs: [],
  };

  try {
    if (args.login || config.login?.required) {
      await maybeWaitForLogin(page, config);
    }
    for (const job of config.jobs) {
      try {
        receipt.jobs.push(await runJob(page, config, job));
      } catch (error) {
        receipt.ok = false;
        const screenshot = await saveScreenshot(page, config.receiptDir, job.key || 'job', 'error').catch(() => '');
        receipt.jobs.push({
          key: job.key,
          name: job.name || job.key,
          status: 'failed',
          error: error.message,
          screenshot: screenshot ? relativePath(screenshot) : '',
          endedAt: new Date().toISOString(),
        });
        if (job.continueOnFailure !== true) break;
      }
    }
  } finally {
    receipt.endedAt = new Date().toISOString();
    const receiptPath = path.join(config.receiptDir, `jushuitan-export-${localTimestamp()}.json`);
    writeJson(receiptPath, { ...receipt, receiptPath: relativePath(receiptPath) });
    writeManualStatus(config, {
      status: receipt.ok ? 'completed' : 'failed',
      message: receipt.ok ? 'Jushuitan export automation completed.' : 'Jushuitan export automation failed.',
      receiptPath: relativePath(receiptPath),
    });
    console.log(JSON.stringify({ ...receipt, receiptPath: relativePath(receiptPath) }, null, 2));
    if (!args.keepOpen) await context.close();
  }

  if (!receipt.ok) process.exit(1);
}

main().catch((error) => {
  if (error?.code === JUSHUITAN_EXECUTOR_PAUSED_CODE) {
    console.error(JSON.stringify({
      ok: false,
      code: JUSHUITAN_EXECUTOR_PAUSED_CODE,
      message: JUSHUITAN_EXECUTOR_PAUSED_MESSAGE,
    }));
    process.exit(1);
  }
  console.error(error.stack || error.message || String(error));
  process.exit(1);
});
