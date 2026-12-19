import fs from 'fs/promises';
import path from 'path';
import { fileURLToPath } from 'url';
import { findAuditBrowserExecutable, loadAuditPlaywright } from './lib/browser_audit_runtime.mjs';

const { chromium } = loadAuditPlaywright(import.meta.url);

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const flowCase = asString(process.env.UX_AGENT_FLOW_CASE).replace(/[^a-z0-9_-]+/gi, '-').replace(/^-+|-+$/g, '');
const outputDir = path.join(projectRoot, 'tmp', 'ai-assistant-action-ux-check', flowCase || 'default');
const baseUrl = normalizeBaseUrl(process.env.UX_AGENT_FLOW_URL || process.argv[2]);
const targetDashboardOverride = process.env.UX_AI_ASSISTANT_DASHBOARD || '';
const targetTableKey = process.env.UX_AGENT_TABLE;
const targetMetric = process.env.UX_AGENT_METRIC;
if (!targetTableKey || !targetMetric) throw new Error('请指定合成夹具的 UX_AGENT_TABLE 和 UX_AGENT_METRIC');
const expectedWidgetType = asString(process.env.UX_AGENT_EXPECTED_WIDGET_TYPE);
const browserExecutable = findAuditBrowserExecutable();

function normalizeBaseUrl(value) {
  const url = new URL(value || 'about:blank');
  if (url.protocol !== 'http:' || !['localhost', '127.0.0.1'].includes(url.hostname)
    || !url.port || url.port === '8765' || url.username || url.password) {
    throw new Error('请用 UX_AGENT_FLOW_URL 指定独立端口的本机合成夹具');
  }
  return url.origin + '/';
}

function asString(value, fallback = '') {
  return typeof value === 'string' ? value : fallback;
}

function urlFor(pathname) {
  return new URL(pathname, baseUrl).toString();
}

async function fetchJson(pathname, options = {}) {
  const headers = new Headers(options.headers);
  headers.set('X-BI-User-Workspace-Key', 'user-main');
  headers.set('X-BI-Workspace-Key', 'main');
  const response = await fetch(urlFor(pathname), { ...options, headers });
  if (!response.ok) {
    const text = await response.text().catch(() => '');
    throw new Error(`${pathname} returned ${response.status}: ${text || response.statusText}`);
  }
  return response.json();
}

function dashboardSnapshot(payload, dashboardKey) {
  const board = payload.config.dashboards.find(item => item.key === dashboardKey);
  const widgets = payload.config.dashboardModules
    .filter(module => (module.dashboardKey || 'default') === dashboardKey)
    .map(module => ({ id: module.moduleKey, type: module.chartType, sort: module.sort, config: module.config,
      title: module.title, source: module.domainEnhancementSource }));
  return { dashboardKey, name: board.name, width: board.canvasWidthMode, filters: board.filters,
    source: board.domainEnhancementSource, widgets };
}

function dashboardIsAgentManageable(dashboard, preferences) {
  if (dashboard.createdBy === 'agent' || dashboard.agentManaged === true) {
    return dashboard.agentManaged !== false && preferences.agentCanManageGeneratedAssets !== false;
  }
  return preferences.agentCanManageManualAssets === true;
}

function chooseTargetDashboard(payload) {
  const preferences = payload.config.preferences || {};
  const dashboards = payload.config.dashboards || [];
  if (targetDashboardOverride) {
    const requested = dashboards.find((item) => item.key === targetDashboardOverride || item.name === targetDashboardOverride);
    if (!requested) throw new Error(`Requested dashboard not found: ${targetDashboardOverride}`);
    if (!dashboardIsAgentManageable(requested, preferences)) {
      throw new Error(`Requested dashboard is not AI-manageable: ${requested.key}`);
    }
    return requested;
  }
  const manageable = dashboards.find((item) => dashboardIsAgentManageable(item, preferences));
  if (manageable) return manageable;
  throw new Error('No AI-manageable dashboard is available. Enable AI management for a dashboard or set UX_AI_ASSISTANT_DASHBOARD.');
}

function widgetIds(snapshot) {
  return new Set(snapshot.widgets.map((widget) => widget.id));
}

function isIgnoredConsole(text) {
  return /favicon|ResizeObserver loop|lottie|willReadFrequently/i.test(text);
}

async function waitForTopbar(page, label) {
  await page.waitForFunction((expected) => {
    const text = document.querySelector('.topbar-kicker')?.textContent || '';
    return text.includes(expected);
  }, label, { timeout: 10000 });
}

async function clickNav(page, label, readySelector) {
  const button = page.locator(`.left-rail .rail-button[title="${label}"]`).first();
  if (!(await button.count())) throw new Error(`Navigation button not found: ${label}`);
  await button.click();
  await waitForTopbar(page, label);
  if (readySelector) await page.locator(readySelector).first().waitFor({ state: 'visible', timeout: 10000 });
}

async function clickButtonContaining(page, scope, text, description) {
  const root = scope ? page.locator(scope).first() : page.locator('body');
  const button = root.locator('button, .semi-button').filter({ hasText: text }).first();
  if (!(await button.count())) throw new Error(`${description} not found: ${text}`);
  await button.click();
}

async function screenshot(page, name) {
  const file = path.join(outputDir, `${name}.png`);
  await page.screenshot({ path: file, fullPage: false });
  return {
    name,
    path: path.relative(projectRoot, file),
    absolutePath: file,
  };
}

async function restoreSnapshot(snapshot, version) {
  const { dashboardKey } = snapshot;
  const result = await fetchJson('/api/dashboard-versions/restore', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ dashboardKey, versionId: version.id }),
  });
  if (result.dashboardVersionRestore?.restoredVersion !== version.version) throw new Error('Wrong dashboard version restored');
  const restored = dashboardSnapshot(await fetchJson('/api/dashboard-data'), dashboardKey);
  if (JSON.stringify(restored) !== JSON.stringify(snapshot)) throw new Error('Dashboard configuration changed after version restore');
  return { ok: true, method: 'dashboard-version-restore', version: version.version };
}

async function main() {
  await fs.mkdir(outputDir, { recursive: true });
  for (const entry of await fs.readdir(outputDir, { withFileTypes: true })) {
    if (entry.isFile() && /\.(png|json)$/i.test(entry.name)) {
      await fs.rm(path.join(outputDir, entry.name), { force: true });
    }
  }

  const initialPayload = await fetchJson('/api/dashboard-data');
  const targetDashboard = chooseTargetDashboard(initialPayload);
  const prompt = process.env.UX_AGENT_PROMPT
    || `帮我在 ${targetDashboard.key} 仪表盘新增一个 ${targetTableKey} ${targetMetric} 指标卡`;
  const initialSnapshot = dashboardSnapshot(initialPayload, targetDashboard.key);
  const initialIds = widgetIds(initialSnapshot);
  const { versions } = await fetchJson(`/api/dashboard-versions?dashboardKey=${encodeURIComponent(targetDashboard.key)}`);
  const baseline = versions[0];
  if (!baseline) throw new Error('The synthetic dashboard must have a saved version before this check');

  const browser = await chromium.launch({
    headless: true,
    executablePath: browserExecutable,
  });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' });
  await page.route('**/*', route => route.request().url().startsWith(baseUrl) ? route.continue() : route.abort());
  const consoleIssues = [];
  const screenshots = [];
  const steps = [];
  let insertedWidgetId = '';
  let insertedWidgetType = '';
  let cleanupNeeded = false;
  let cleanupResult = null;

  page.on('console', (message) => {
    if (!['error', 'warning'].includes(message.type())) return;
    const text = message.text();
    if (!isIgnoredConsole(text)) {
      consoleIssues.push({ type: `console-${message.type()}`, text });
    }
  });
  page.on('pageerror', (error) => {
    consoleIssues.push({ type: 'page-error', text: error.stack || error.message });
  });

  try {
    await page.goto(baseUrl, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForSelector('.bi-shell', { timeout: 15000 });
    await page.evaluate(() => {
      localStorage.removeItem('biAgentAskKeepSession');
      localStorage.removeItem('biAgentActionLog');
    });
    steps.push({ name: 'open-app', ok: true, url: page.url(), title: await page.title() });

    await clickNav(page, '工作流');
    steps.push({ name: 'open-workflow', ok: true });
    await clickNav(page, '数据源', '.source-workspace');
    steps.push({ name: 'open-sources', ok: true });
    await clickNav(page, '仪表盘', '.canvas-frame');
    steps.push({ name: 'open-dashboards', ok: true });
    screenshots.push(await screenshot(page, '01-dashboard'));

    await clickButtonContaining(page, '.topbar-actions', 'AI 助手', 'AI assistant button');
    await page.locator('.agent-ask-panel').waitFor({ state: 'visible', timeout: 10000 });
    await page.fill('.agent-prompt-input', prompt);
    steps.push({ name: 'open-ai-assistant', ok: true, prompt });

    await clickButtonContaining(page, '.agent-actions', '生成分析计划', 'Generate plan button');
    const addWidgetDraft = page.locator('.agent-operation-draft-card').filter({ hasText: 'add-widget' }).first();
    await page.waitForFunction(() => {
      const hasDraft = Array.from(document.querySelectorAll('.agent-operation-draft-card'))
        .some((node) => (node.textContent || '').includes('add-widget'));
      const hasMatchGate = Boolean(document.querySelector('.agent-match-section'))
        && (document.body.innerText || '').includes('确认匹配并继续');
      return hasDraft || hasMatchGate;
    }, null, { timeout: 90000 });
    const matchConfirmButton = page.locator('.agent-match-section button').filter({ hasText: '确认匹配并继续' }).first();
    if (await matchConfirmButton.isVisible().catch(() => false)) {
      const dashboardSelect = page
        .locator('.agent-match-section article')
        .filter({ hasText: '仪表盘' })
        .locator('select.agent-match-select')
        .first();
      if (await dashboardSelect.isVisible().catch(() => false)) {
        try {
          await dashboardSelect.selectOption(targetDashboard.key);
        } catch {
          await dashboardSelect.selectOption({ label: targetDashboard.name });
        }
      }
      const matchText = ((await page.locator('.agent-match-section').first().textContent()) || '').replace(/\s+/g, ' ').trim();
      steps.push({ name: 'confirm-ai-assistant-match', ok: true, matchText: matchText.slice(0, 500) });
      await matchConfirmButton.click();
      await addWidgetDraft.waitFor({ state: 'visible', timeout: 90000 });
    } else {
      await addWidgetDraft.waitFor({ state: 'visible', timeout: 90000 });
    }
    const draftCard = page.locator('.agent-operation-draft-card').filter({ hasText: 'add-widget' }).first();
    const draftText = (await draftCard.textContent()) || '';
    if (!draftText.includes('插入到看板')) throw new Error('Insert-widget draft did not expose 插入到看板');
    screenshots.push(await screenshot(page, '02-ai-assistant-draft'));
    steps.push({ name: 'generate-insert-widget-draft', ok: true });

    await draftCard.locator('button.agent-run-button').click();
    await page.waitForFunction(() => {
      const button = document.querySelector('.agent-operation-draft-card.confirming button.agent-run-button');
      return button?.textContent?.includes('确认执行');
    }, null, { timeout: 10000 });
    steps.push({ name: 'first-confirm-click', ok: true });

    const write = page.waitForResponse(response =>
      response.request().method() === 'POST'
        && (response.url() === urlFor('/api/dashboard-modules') || !response.ok()));
    await page.locator('.agent-operation-draft-card.confirming button.agent-run-button').click();
    const committed = await write;
    if (!committed.ok()) {
      const failure = await committed.json().catch(() => ({}));
      throw new Error(`${new URL(committed.url()).pathname} returned ${committed.status()} ${failure.code || ''} ${failure.error || ''}`);
    }
    cleanupNeeded = true;
    await page.locator('.agent-execution-result.success').filter({ hasText: '已完成' }).first().waitFor({ state: 'visible', timeout: 30000 });
    await page.locator('.agent-history-open-button').filter({ hasText: '操作记录' }).first().waitFor({ state: 'visible', timeout: 10000 });
    steps.push({ name: 'execute-insert-widget', ok: true });
    steps.push({ name: 'record-ai-assistant-action-log', ok: true });

    const insertedPayload = await fetchJson('/api/dashboard-data');
    const originals = payload => payload.config.dashboardModules.filter(module =>
      (module.dashboardKey || 'default') === targetDashboard.key && initialIds.has(module.moduleKey));
    if (JSON.stringify(originals(initialPayload)) !== JSON.stringify(originals(insertedPayload))) {
      throw new Error('Inserting a widget changed previously saved dashboard modules');
    }
    const insertedSnapshot = dashboardSnapshot(insertedPayload, targetDashboard.key);
    const insertedWidgetConfig = insertedSnapshot.widgets.find((widget) => !initialIds.has(widget.id));
    insertedWidgetId = insertedWidgetConfig?.id || '';
    insertedWidgetType = insertedWidgetConfig?.type || '';
    if (!insertedWidgetId) throw new Error('Inserted widget was not found in dashboard-data after execution');
    if (expectedWidgetType && insertedWidgetType !== expectedWidgetType) {
      throw new Error(`Unexpected inserted widget type: expected=${expectedWidgetType}, actual=${insertedWidgetType}`);
    }
    if (insertedSnapshot.widgets.length !== initialSnapshot.widgets.length + 1) {
      throw new Error(`Unexpected widget count after insert: before=${initialSnapshot.widgets.length}, after=${insertedSnapshot.widgets.length}`);
    }

    await clickButtonContaining(page, '.agent-execution-result', '打开看板', 'Open dashboard button');
    await page.locator('.agent-ask-panel').waitFor({ state: 'hidden', timeout: 10000 });
    steps.push({ name: 'open-dashboard-closes-ai-assistant-panel', ok: true });
    await page.locator(`[data-widget-id="${insertedWidgetId}"].agent-highlighted-widget`).waitFor({ state: 'visible', timeout: 15000 });
    if (await page.locator('.canvas-frame.preview-mode').isVisible()) {
      await page.locator('.workspace-toolbar').getByRole('button', { name: '编辑', exact: true }).click();
    }
    await page.locator('.canvas-frame.edit-mode').waitFor({ state: 'visible', timeout: 10000 });
    await page.locator(`[data-widget-id="${insertedWidgetId}"] .widget-card.editable`).waitFor({ state: 'visible', timeout: 10000 });
    await page.locator('.save-state-pill').filter({ hasText: '已保存' }).first().waitFor({ state: 'visible', timeout: 10000 });
    screenshots.push(await screenshot(page, '03-located-widget'));
    steps.push({ name: 'locate-editable-inserted-widget', ok: true, widgetId: insertedWidgetId });

    const insertedWidget = page.locator(`[data-widget-id="${insertedWidgetId}"]`);
    await insertedWidget.scrollIntoViewIfNeeded();
    await page.waitForFunction((selector) => {
      const widget = document.querySelector(selector);
      if (!(widget instanceof HTMLElement)) return false;
      const box = widget.getBoundingClientRect();
      const target = document.elementFromPoint(box.left + box.width / 2, box.top + box.height * 0.58);
      return Boolean(target?.closest(selector));
    }, `[data-widget-id="${insertedWidgetId}"]`, { timeout: 10000 });
    const beforeDragBox = await insertedWidget.boundingBox();
    if (!beforeDragBox) throw new Error('Inserted widget does not have a draggable bounding box');
    const dragStart = { x: beforeDragBox.x + beforeDragBox.width / 2, y: beforeDragBox.y + beforeDragBox.height * 0.58 };
    const dragTarget = {
      x: Math.max(24, dragStart.x - beforeDragBox.width - 16),
      y: Math.max(160, dragStart.y - beforeDragBox.height - 28),
    };
    await page.mouse.move(dragStart.x, dragStart.y);
    await page.mouse.down();
    await page.waitForTimeout(120);
    await page.mouse.move(dragTarget.x, dragTarget.y, { steps: 10 });
    const dragActivated = await insertedWidget.evaluate((element) => element.classList.contains('react-draggable-dragging'));
    await page.waitForTimeout(120);
    await page.mouse.up();
    const afterDragBox = await insertedWidget.boundingBox();
    const deltaX = afterDragBox ? afterDragBox.x - beforeDragBox.x : 0;
    const deltaY = afterDragBox ? afterDragBox.y - beforeDragBox.y : 0;
    if (!dragActivated || !afterDragBox || Math.max(Math.abs(deltaX), Math.abs(deltaY)) < 20) {
      throw new Error(`AI-inserted widget did not move when dragged from the card body (activated=${dragActivated}, delta=${Math.round(deltaX)},${Math.round(deltaY)})`);
    }
    steps.push({ name: 'drag-ai-widget-from-card-body', ok: true, deltaX: Math.round(deltaX), deltaY: Math.round(deltaY) });

    const saveButton = page.locator('.workspace-toolbar button[aria-label="保存改动"]').first();
    await saveButton.waitFor({ state: 'visible', timeout: 10000 });
    await saveButton.click();
    await page.locator('.save-state-pill').filter({ hasText: '已保存' }).first().waitFor({ state: 'visible', timeout: 30000 });
    steps.push({ name: 'save-edited-dashboard', ok: true });

    await clickButtonContaining(page, '.topbar-actions', 'AI 助手', 'AI assistant button');
    await page.locator('.agent-ask-panel').waitFor({ state: 'visible', timeout: 10000 });
    await clickButtonContaining(page, '.agent-ask-panel', '操作记录', 'AI assistant history button');
    await page.locator('.semi-sidesheet-title').filter({ hasText: 'AI 操作记录' }).first().waitFor({ state: 'visible', timeout: 10000 });
    await page.locator('.agent-sheet-back-button').first().waitFor({ state: 'visible', timeout: 10000 });
    if (await page.locator('.agent-history-page button').filter({ hasText: '返回' }).count()) {
      throw new Error('AI assistant history page should use the header back icon instead of an inline 返回 button');
    }
    steps.push({ name: 'show-ai-assistant-history-header', ok: true });
    const historyRow = page.locator('.agent-history-row').filter({ hasText: '服务端已验证' }).first();
    await historyRow.waitFor({ state: 'visible', timeout: 10000 });
    if (await historyRow.getByRole('button', { name: '撤销' }).count()) throw new Error('Action log must not execute undo actions');
    screenshots.push(await screenshot(page, '04-verified-history'));
    steps.push({ name: 'verify-read-only-history', ok: true });
    await clickButtonContaining(page, '.agent-history-page', '清空历史记录', 'Clear agent history button');
    await page.locator('.agent-history-page').filter({ hasText: '暂无 AI 操作记录' }).first().waitFor({ state: 'visible', timeout: 10000 });
    steps.push({ name: 'clear-ai-assistant-action-history', ok: true });
    await page.keyboard.press('Escape');
    await page.locator('.agent-history-page').waitFor({ state: 'hidden', timeout: 10000 });
    await page.locator('.workspace-toolbar h1').filter({ hasText: targetDashboard.name }).waitFor({ timeout: 15000 });
    await page.getByRole('button', { name: '看板版本历史' }).click();
    const target = page.locator('.dashboard-version-list article').filter({
      has: page.getByText(`v${baseline.version}`, { exact: true }),
    });
    const openPreview = async () => {
      const waiting = page.waitForResponse(r => new URL(r.url()).searchParams.get('previewVersionId') === String(baseline.id));
      await target.getByRole('button', { name: '预览恢复' }).click();
      const result = await (await waiting).json();
      if (result.dashboardKey !== targetDashboard.key || result.versionId !== baseline.id || result.removedCount !== 1
        || result.currentCount !== initialIds.size + 1 || result.targetCount !== initialIds.size) {
        throw new Error('Unexpected dashboard restore preview');
      }
      await page.locator('.dashboard-restore-impact').filter({ hasText: result.removed[0] }).waitFor({ timeout: 10000 });
      return result.currentSignature;
    };
    const signature = await openPreview();
    screenshots.push(await screenshot(page, '05-restore-impact'));
    await page.locator('.semi-modal').getByRole('button', { name: '取消', exact: true }).click();
    await page.locator('.dashboard-restore-impact').waitFor({ state: 'hidden' });
    if (signature !== await openPreview()) throw new Error('Read-only preview changed the saved board');
    steps.push({ name: 'preview-and-cancel-version-restore', ok: true });
    const response = page.waitForResponse(r => new URL(r.url()).pathname === '/api/dashboard-versions/restore');
    await page.getByRole('button', { name: '确认恢复', exact: true }).click();
    const restored = await response;
    if (restored.request().postDataJSON().expectedCurrentSignature !== signature
      || (await restored.json()).dashboardVersionRestore?.restoredVersion !== baseline.version) {
      throw new Error('Restore did not apply the previewed version');
    }
    cleanupNeeded = false;
    const actual = dashboardSnapshot(await fetchJson('/api/dashboard-data'), targetDashboard.key);
    if (JSON.stringify(actual) !== JSON.stringify(initialSnapshot)) throw new Error('Dashboard changed after UI restore');
    cleanupResult = { ok: true, method: 'dashboard-version-restore', version: baseline.version };
    steps.push({ name: 'restore-exact-dashboard-version', ...cleanupResult });

    return {
      ok: consoleIssues.length === 0,
      baseUrl,
      dashboardKey: targetDashboard.key,
      dashboardName: targetDashboard.name,
      tableKey: targetTableKey,
      metric: targetMetric,
      beforeWidgetCount: initialSnapshot.widgets.length,
      insertedWidgetId,
      insertedWidgetType,
      expectedWidgetType,
      steps,
      consoleIssues,
      screenshots,
      cleanupResult,
      browser: 'playwright',
      browserExecutable: browserExecutable || 'bundled/default',
    };
  } catch (error) {
    screenshots.push(await screenshot(page, 'failure'));
    if (cleanupNeeded) {
      try {
        cleanupResult = await restoreSnapshot(initialSnapshot, baseline);
      } catch (cleanupError) {
        cleanupResult = {
          ok: false,
          method: 'dashboard-version-restore',
          error: cleanupError instanceof Error ? cleanupError.message : String(cleanupError),
        };
      }
    }
    return {
      ok: false,
      baseUrl,
      dashboardKey: targetDashboard.key,
      dashboardName: targetDashboard.name,
      tableKey: targetTableKey,
      metric: targetMetric,
      beforeWidgetCount: initialSnapshot.widgets.length,
      insertedWidgetId,
      insertedWidgetType,
      expectedWidgetType,
      steps,
      consoleIssues,
      screenshots,
      cleanupResult,
      error: error instanceof Error ? error.message : String(error),
      browser: 'playwright',
      browserExecutable: browserExecutable || 'bundled/default',
    };
  } finally {
    await browser.close();
  }
}

const summary = await main();
summary.checkedAt = new Date().toISOString();
await fs.writeFile(path.join(outputDir, 'summary.json'), JSON.stringify(summary, null, 2), 'utf8');
console.log(JSON.stringify(summary, null, 2));
process.exitCode = summary.ok ? 0 : 1;
