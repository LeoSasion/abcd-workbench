import fs from 'fs/promises';
import path from 'path';
import { fileURLToPath } from 'url';
import { findAuditBrowserExecutable, loadAuditPlaywright } from './lib/browser_audit_runtime.mjs';

const { chromium } = loadAuditPlaywright(import.meta.url);

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const flowCase = asString(process.env.UX_AGENT_FLOW_CASE).replace(/[^a-z0-9_-]+/gi, '-').replace(/^-+|-+$/g, '');
const outputDir = path.join(projectRoot, 'tmp', 'ai-assistant-action-ux-check', flowCase || 'default');
const baseUrl = normalizeBaseUrl(process.env.UX_AGENT_FLOW_URL || process.argv[2] || 'http://localhost:8765/');
const targetDashboardOverride = process.env.UX_AI_ASSISTANT_DASHBOARD || '';
const targetTableKey = process.env.UX_AGENT_TABLE || 'table_29';
const targetMetric = process.env.UX_AGENT_METRIC || '动账净额';
const expectedWidgetType = asString(process.env.UX_AGENT_EXPECTED_WIDGET_TYPE);
const browserExecutable = findAuditBrowserExecutable();

function normalizeBaseUrl(value) {
  const url = String(value || 'http://localhost:8765/').trim();
  return url.endsWith('/') ? url : `${url}/`;
}

function asString(value, fallback = '') {
  return typeof value === 'string' ? value : fallback;
}

function asBoolean(value, fallback) {
  return typeof value === 'boolean' ? value : fallback;
}

function asNumber(value, fallback) {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function urlFor(pathname) {
  return new URL(pathname, baseUrl).toString();
}

async function fetchJson(pathname, options = {}) {
  const response = await fetch(urlFor(pathname), options);
  if (!response.ok) {
    const text = await response.text().catch(() => '');
    throw new Error(`${pathname} returned ${response.status}: ${text || response.statusText}`);
  }
  return response.json();
}

function defaultLayout(type, widgetId, index) {
  const fallbackY = Math.floor(index / 2) * 6;
  if (type === 'metric') return { i: widgetId, x: (index * 3) % 12, y: fallbackY, w: 3, h: 4, minW: 2, minH: 4 };
  if (type === 'slicer') return { i: widgetId, x: (index * 4) % 12, y: fallbackY, w: 4, h: 5, minW: 3, minH: 4 };
  if (type === 'table') return { i: widgetId, x: 0, y: fallbackY + 3, w: 8, h: 8, minW: 5, minH: 6 };
  if (type === 'text') return { i: widgetId, x: (index * 4) % 12, y: fallbackY, w: 4, h: 4, minW: 3, minH: 3 };
  return { i: widgetId, x: (index * 6) % 12, y: fallbackY, w: 6, h: 7, minW: 4, minH: 5 };
}

function normalizeWidgetType(chartType) {
  const type = asString(chartType, 'bar');
  return [
    'metric', 'bar', 'line', 'pie', 'table', 'text', 'slicer',
    'stacked-bar', 'scatter', 'heatmap', 'waterfall', 'treemap', 'histogram',
  ].includes(type) ? type : 'bar';
}

function moduleToWidget(module, index) {
  const config = module.config && typeof module.config === 'object' ? module.config : {};
  const type = normalizeWidgetType(module.chartType);
  const isTextWidget = type === 'text';
  const tableKey = isTextWidget ? undefined : asString(module.sourceKey) || asString(config.tableKey) || undefined;
  return {
    id: asString(module.moduleKey),
    type,
    title: asString(module.title, asString(config.title, `组件 ${index + 1}`)),
    subtitle: asString(config.subtitle),
    textContent: asString(config.textContent),
    tableKey,
    viewKey: isTextWidget ? undefined : asString(config.viewKey) || undefined,
    dataMode: isTextWidget ? undefined : asString(config.dataMode, 'table'),
    relationship: isTextWidget ? undefined : config.relationship ?? undefined,
    dimension: isTextWidget ? undefined : asString(config.dimension) || asString(config.groupBy) || undefined,
    secondaryDimension: isTextWidget ? undefined : asString(config.secondaryDimension) || undefined,
    timeGrain: isTextWidget ? undefined : asString(config.timeGrain) || undefined,
    measure: isTextWidget ? undefined : asString(config.measure) || undefined,
    secondaryMeasure: isTextWidget ? undefined : asString(config.secondaryMeasure) || undefined,
    secondaryAggregation: isTextWidget ? undefined : asString(config.secondaryAggregation) || undefined,
    histogramBins: isTextWidget ? undefined : Math.max(2, Math.min(50, asNumber(config.histogramBins, 12))),
    metricKey: isTextWidget ? undefined : asString(config.metricKey) || undefined,
    metricName: isTextWidget ? undefined : asString(config.metricName) || undefined,
    metricFormulaText: isTextWidget ? undefined : asString(config.metricFormulaText) || undefined,
    metricFormulaName: isTextWidget ? undefined : asString(config.metricFormulaName) || undefined,
    metricFormulaDraftPrompt: isTextWidget ? undefined : asString(config.metricFormulaDraftPrompt) || undefined,
    aggregation: isTextWidget ? 'count' : asString(config.aggregation) || 'sum',
    sortBy: asString(config.sortBy, 'metric'),
    sortDirection: asString(config.sortDirection, 'desc'),
    topN: Math.max(1, Math.min(500, asNumber(config.topN, 12))),
    valueFormat: asString(config.valueFormat, 'auto'),
    decimalPlaces: Math.max(0, Math.min(4, asNumber(config.decimalPlaces, 2))),
    tableColumnLimit: Math.max(1, Math.min(20, asNumber(config.tableColumnLimit, 6))),
    slicerDisplay: asString(config.slicerDisplay, 'list'),
    slicerMultiSelect: asBoolean(config.slicerMultiSelect, false),
    slicerSearchable: asBoolean(config.slicerSearchable, true),
    filters: Array.isArray(config.filters) ? config.filters : [],
    showLegend: asBoolean(config.showLegend, true),
    showAxis: asBoolean(config.showAxis, true),
    showDataLabel: asBoolean(config.showDataLabel, false),
    rankingMode: asString(config.rankingMode, 'standard'),
    xAxisTitle: asString(config.xAxisTitle),
    yAxisTitle: asString(config.yAxisTitle),
    legendTitle: asString(config.legendTitle),
    colorPalette: asString(config.colorPalette, 'default'),
    barOrientation: asString(config.barOrientation, 'vertical'),
    lineSmooth: asBoolean(config.lineSmooth, true),
    areaFill: asBoolean(config.areaFill, false),
    pieShape: asString(config.pieShape, 'donut'),
    crossFilter: isTextWidget ? false : asBoolean(config.crossFilter, true),
    drillDown: isTextWidget ? false : asBoolean(config.drillDown, true),
    globalFilterTarget: isTextWidget ? false : asBoolean(config.globalFilterTarget, false),
  };
}

function dashboardSnapshot(payload, dashboardKey) {
  const dashboard = payload.config.dashboards.find((item) => item.key === dashboardKey);
  if (!dashboard) throw new Error(`Dashboard not found: ${dashboardKey}`);
  const modules = payload.config.dashboardModules
    .filter((module) => (module.dashboardKey || 'default') === dashboardKey)
    .filter((module) => Number(module.config?.schemaVersion) === 1)
    .sort((left, right) => Number(left.sort || 0) - Number(right.sort || 0));
  const widgets = modules.map(moduleToWidget);
  const layout = modules.map((module, index) => {
    const widget = widgets[index];
    const configured = module.config?.layout && typeof module.config.layout === 'object' ? module.config.layout : null;
    return configured ? { ...configured, i: widget.id } : defaultLayout(widget.type, widget.id, index);
  });
  return {
    dashboardKey,
    dashboardName: dashboard.name,
    widgets,
    layout,
    filters: Array.isArray(dashboard.filters) ? dashboard.filters : [],
    canvasWidthMode: dashboard.canvasWidthMode === 'center' ? 'center' : 'stretch',
  };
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

async function restoreSnapshot(snapshot) {
  return fetchJson('/api/dashboard-modules', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      dashboardKey: snapshot.dashboardKey,
      dashboardName: snapshot.dashboardName,
      widgets: snapshot.widgets,
      layout: snapshot.layout,
      filters: snapshot.filters,
      canvasWidthMode: snapshot.canvasWidthMode,
    }),
  });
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

  const browser = await chromium.launch({
    headless: true,
    executablePath: browserExecutable,
  });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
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

    await page.locator('.agent-operation-draft-card.confirming button.agent-run-button').click();
    cleanupNeeded = true;
    await page.locator('.agent-execution-result').filter({ hasText: '已插入组件' }).first().waitFor({ state: 'visible', timeout: 30000 });
    await page.locator('.agent-history-open-button').filter({ hasText: '操作记录' }).first().waitFor({ state: 'visible', timeout: 10000 });
    steps.push({ name: 'execute-insert-widget', ok: true });
    steps.push({ name: 'record-ai-assistant-action-log', ok: true });

    const insertedPayload = await fetchJson('/api/dashboard-data');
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
    const historyRow = page.locator('.agent-history-row').filter({ hasText: '已插入组件' }).first();
    await historyRow.waitFor({ state: 'visible', timeout: 10000 });
    await historyRow.locator('button').filter({ hasText: '撤销' }).first().click();
    await historyRow.filter({ hasText: '已撤销' }).waitFor({ state: 'visible', timeout: 30000 });
    cleanupResult = { ok: true, method: 'ai-assistant-history-undo' };
    screenshots.push(await screenshot(page, '04-history-undo'));
    steps.push({ name: 'undo-from-ai-assistant-history', ok: true, method: 'ai-assistant-history-undo' });
    const undoPayload = await fetchJson('/api/dashboard-data');
    const undoSnapshot = dashboardSnapshot(undoPayload, targetDashboard.key);
    if (undoSnapshot.widgets.length !== initialSnapshot.widgets.length) {
      throw new Error(`History undo did not restore widget count: before=${initialSnapshot.widgets.length}, after=${undoSnapshot.widgets.length}`);
    }
    if (undoSnapshot.widgets.some((widget) => widget.id === insertedWidgetId)) {
      throw new Error(`History undo left inserted widget in dashboard: ${insertedWidgetId}`);
    }
    await clickButtonContaining(page, '.agent-history-page', '清空历史记录', 'Clear agent history button');
    await page.locator('.agent-history-page').filter({ hasText: '暂无 AI 操作记录' }).first().waitFor({ state: 'visible', timeout: 10000 });
    steps.push({ name: 'clear-ai-assistant-action-history', ok: true });
    cleanupNeeded = false;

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
        await restoreSnapshot(initialSnapshot);
        cleanupResult = { ok: true, method: 'api-dashboard-modules' };
      } catch (cleanupError) {
        cleanupResult = {
          ok: false,
          method: 'api-dashboard-modules',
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
