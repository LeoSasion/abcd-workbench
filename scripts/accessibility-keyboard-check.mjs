import { homedir } from 'node:os';
import { createRequire } from 'module';
import { existsSync, readdirSync } from 'fs';
import path from 'path';

const require = createRequire(import.meta.url);
const modules = path.join(homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'node', 'node_modules');
const pnpm = path.join(modules, '.pnpm');
const newest = existsSync(pnpm) ? readdirSync(pnpm).filter((name) => /^playwright@\d/i.test(name)).sort((a, b) => b.localeCompare(a, undefined, { numeric: true })).at(0) : '';
const candidates = [process.env.PLAYWRIGHT_PACKAGE, path.join(modules, 'playwright'), newest ? path.join(pnpm, newest, 'node_modules', 'playwright') : '', 'playwright'].filter(Boolean);
let chromium;
for (const candidate of candidates) { try { ({ chromium } = require(candidate)); break; } catch { /* try next runtime */ } }
if (!chromium) throw new Error('Playwright runtime unavailable');

const executablePath = process.env.UI_AUDIT_BROWSER || ['C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', 'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe'].find(existsSync);
import { fixtureUrl } from './lib/fixture_url.mjs';
const url = fixtureUrl();
const browser = await chromium.launch({ headless: true, executablePath });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
await page.route('**/*', route => route.request().url().startsWith(url) ? route.continue() : route.abort());
const consoleIssues = [];
page.on('console', (message) => {
  if (!['warning', 'error'].includes(message.type())) return;
  const location = message.location();
  const source = location.url ? ` @ ${location.url}:${location.lineNumber ?? 0}` : '';
  consoleIssues.push(`${message.type()}: ${message.text()}${source}`);
});
page.on('pageerror', (error) => consoleIssues.push(`pageerror: ${error.message}`));
const checks = [];
const check = (name, passed, detail = '') => checks.push({ name, passed, detail });
const settleLayout = async () => {
  await page.waitForFunction(() => {
    const canvas = document.getElementById('bi-viewport-canvas');
    if (!canvas) return false;
    const rect = canvas.getBoundingClientRect();
    const root = document.documentElement;
    const appliedScale = Number(root.dataset.biViewportScale || 0);
    return Number.isFinite(appliedScale) && appliedScale > 0
      && Math.abs(rect.left) <= 1
      && Math.abs(rect.top) <= 1
      && Math.abs(rect.right - window.innerWidth) <= 1.5
      && Math.abs(rect.bottom - window.innerHeight) <= 1.5;
  }, undefined, { timeout: 3000 });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
};
const readViewportContract = () => page.evaluate(() => {
  const root = document.documentElement;
  const canvas = document.getElementById('bi-viewport-canvas');
  const rect = canvas?.getBoundingClientRect();
  return {
    mode: root.dataset.biViewportMode || '',
    scale: Number(root.dataset.biViewportScale || 0),
    virtualWidth: Number(root.dataset.biVirtualWidth || 0),
    virtualHeight: Number(root.dataset.biVirtualHeight || 0),
    canvas: rect ? { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom } : null,
    documentWidth: root.scrollWidth,
    bodyWidth: document.body.scrollWidth,
    viewportWidth: window.innerWidth,
    viewportHeight: window.innerHeight,
  };
});
const readLayoutSignature = () => page.evaluate(() => {
  const shell = document.querySelector('.bi-shell');
  const rail = document.querySelector('.left-rail');
  const more = document.querySelector('.rail-mobile-more');
  const shellStyle = shell ? getComputedStyle(shell) : null;
  const railStyle = rail ? getComputedStyle(rail) : null;
  const moreStyle = more ? getComputedStyle(more) : null;
  return {
    shellClassName: shell?.className || '',
    shellDisplay: shellStyle?.display || '',
    shellColumns: shellStyle?.gridTemplateColumns || '',
    railPosition: railStyle?.position || '',
    railDirection: railStyle?.flexDirection || '',
    moreDisplay: moreStyle?.display || '',
  };
});
try {
  await page.goto(url, { waitUntil: 'networkidle' });
  await page.locator('.bi-shell').waitFor();
  const viewportCases = [
    { name: 'landscape-1080p', width: 1920, height: 1080 },
    { name: 'portrait-1080p', width: 1080, height: 1920 },
    { name: 'landscape-floor', width: 1280, height: 720 },
    { name: 'portrait-floor', width: 720, height: 1280 },
    { name: 'floor-minus-one', width: 719, height: 1280 },
    { name: 'floor-plus-one', width: 721, height: 1280 },
    { name: 'landscape-scaled', width: 600, height: 400 },
    { name: 'portrait-scaled', width: 400, height: 600 },
    { name: 'portrait-legacy-scaled', width: 390, height: 844 },
  ];
  for (const viewport of viewportCases) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await settleLayout();
    const actual = await readViewportContract();
    const expectedScale = Math.min(1, Math.min(viewport.width, viewport.height) / 720);
    const expectedMode = expectedScale < 1 ? 'scaled' : 'responsive';
    const canvasFits = Boolean(actual.canvas)
      && Math.abs(actual.canvas.left) <= 1
      && Math.abs(actual.canvas.top) <= 1
      && Math.abs(actual.canvas.right - viewport.width) <= 1.5
      && Math.abs(actual.canvas.bottom - viewport.height) <= 1.5;
    check(`viewport-${viewport.name}-model`,
      actual.mode === expectedMode
        && Math.abs(actual.scale - expectedScale) <= 0.001
        && Math.abs(actual.virtualWidth - viewport.width / expectedScale) <= 0.01
        && Math.abs(actual.virtualHeight - viewport.height / expectedScale) <= 0.01,
      JSON.stringify(actual));
    check(`viewport-${viewport.name}-canvas-fit`, canvasFits, JSON.stringify(actual.canvas));
    check(`viewport-${viewport.name}-no-page-overflow`,
      actual.documentWidth <= actual.viewportWidth + 1 && actual.bodyWidth <= actual.viewportWidth + 1,
      JSON.stringify(actual));
  }
  await page.setViewportSize({ width: 360, height: 540 });
  const pageZoomOverride = await page.evaluate(() => {
    const widthDescriptor = Object.getOwnPropertyDescriptor(window, 'outerWidth');
    const heightDescriptor = Object.getOwnPropertyDescriptor(window, 'outerHeight');
    try {
      Object.defineProperty(window, 'outerWidth', { configurable: true, get: () => window.innerWidth * 2 });
      Object.defineProperty(window, 'outerHeight', { configurable: true, get: () => window.innerHeight * 2 });
      window.dispatchEvent(new Event('resize'));
      return { applied: true, hadWidthDescriptor: Boolean(widthDescriptor), hadHeightDescriptor: Boolean(heightDescriptor) };
    } catch (error) {
      return { applied: false, error: error instanceof Error ? error.message : String(error) };
    }
  });
  if (pageZoomOverride.applied) {
    await settleLayout();
    const zoomedViewport = await readViewportContract();
    check(
      'viewport-browser-zoom-preserved',
      zoomedViewport.mode === 'responsive'
        && zoomedViewport.scale === 1
        && zoomedViewport.virtualWidth === 360
        && zoomedViewport.virtualHeight === 540,
      JSON.stringify(zoomedViewport),
    );
    await page.reload({ waitUntil: 'networkidle' });
    await page.locator('.bi-shell').waitFor();
  } else {
    check('viewport-browser-zoom-preserved', false, pageZoomOverride.error || 'outerWidth override failed');
  }
  const boundarySignatures = [];
  for (const width of [719, 720, 721]) {
    await page.setViewportSize({ width, height: 1280 });
    await settleLayout();
    boundarySignatures.push({ width, signature: await readLayoutSignature() });
  }
  check(
    'viewport-floor-layout-continuity',
    boundarySignatures.every(({ signature }) => JSON.stringify(signature) === JSON.stringify(boundarySignatures[0].signature)),
    JSON.stringify(boundarySignatures),
  );
  await page.setViewportSize({ width: 1080, height: 720 });
  await settleLayout();
  const landscapeReference = await readLayoutSignature();
  await page.setViewportSize({ width: 600, height: 400 });
  await settleLayout();
  const landscapeScaled = await readLayoutSignature();
  check('viewport-landscape-layout-frozen', JSON.stringify(landscapeScaled) === JSON.stringify(landscapeReference), JSON.stringify({ reference: landscapeReference, scaled: landscapeScaled }));
  await page.setViewportSize({ width: 720, height: 1080 });
  await settleLayout();
  const portraitReference = await readLayoutSignature();
  await page.setViewportSize({ width: 400, height: 600 });
  await settleLayout();
  const portraitScaled = await readLayoutSignature();
  check('viewport-portrait-layout-frozen', JSON.stringify(portraitScaled) === JSON.stringify(portraitReference), JSON.stringify({ reference: portraitReference, scaled: portraitScaled }));

  // A scaled canvas can look correct at boot, then drift when navigation moves focus.
  await page.locator('.left-rail .rail-button[title="仪表盘"]').click();
  await page.locator('.canvas-frame, .workspace-empty').first().waitFor();
  const focused = await readViewportContract();
  check('viewport-pinned-after-navigation', focused.canvas && Math.abs(focused.canvas.left) <= 1
    && Math.abs(focused.canvas.top) <= 1 && Math.abs(focused.canvas.bottom - focused.viewportHeight) <= 1.5,
    JSON.stringify(focused));
  await page.setViewportSize({ width: 688, height: 1032 });
  await settleLayout();
  await page.locator('.left-rail .rail-button[title="数据源"]').click();
  await page.locator('.source-workspace').waitFor({ state: 'visible', timeout: 5000 });
  await page.locator('.source-workspace .asset-origin-badge').first().waitFor({ state: 'visible', timeout: 5000 });
  const portraitSourceHeader = await page.evaluate(() => {
    const topbar = document.querySelector('.bi-topbar');
    const header = document.querySelector('.source-page-header');
    const badge = document.querySelector('.source-workspace .asset-origin-badge');
    if (!(topbar instanceof HTMLElement) || !(header instanceof HTMLElement) || !(badge instanceof HTMLElement)) return null;
    const topbarRect = topbar.getBoundingClientRect();
    const headerRect = header.getBoundingClientRect();
    const badgeRect = badge.getBoundingClientRect();
    const painted = document.elementFromPoint(badgeRect.left + badgeRect.width / 2, badgeRect.top + badgeRect.height / 2);
    return {
      topbarBottom: topbarRect.bottom,
      headerTop: headerRect.top,
      badge: { left: badgeRect.left, right: badgeRect.right, top: badgeRect.top, bottom: badgeRect.bottom },
      badgeText: badge.textContent?.trim() || '',
      badgePainted: painted === badge || badge.contains(painted),
    };
  });
  check(
    'portrait-source-origin-clear-of-topbar',
    Boolean(portraitSourceHeader)
      && portraitSourceHeader.badgeText.length > 0
      && portraitSourceHeader.badgePainted
      && portraitSourceHeader.headerTop >= portraitSourceHeader.topbarBottom - 0.5
      && portraitSourceHeader.badge.top >= portraitSourceHeader.topbarBottom - 0.5,
    JSON.stringify(portraitSourceHeader),
  );

  await page.setViewportSize({ width: 1440, height: 900 });
  await settleLayout();
  await page.locator('.left-rail .rail-button[title="视图"]').click();
  await page.locator('.view-workspace').waitFor({ state: 'visible', timeout: 5000 });
  await page.setViewportSize({ width: 400, height: 600 });
  await settleLayout();
  const closeViewConfig = page.getByRole('button', { name: '关闭视图配置', exact: true });
  if (await closeViewConfig.isVisible()) await closeViewConfig.click();
  const pageSizeControl = page.locator('.table-page-size-control:visible');
  await pageSizeControl.waitFor({ state: 'visible', timeout: 5000 });
  await pageSizeControl.click();
  const pageSizePopup = page.locator('#bi-overlay-root .semi-select-option-list:visible');
  await pageSizePopup.waitFor({ state: 'visible', timeout: 5000 });
  await page.waitForFunction(() => {
    const trigger = document.querySelector('.table-page-size-control');
    const popup = document.querySelector('#bi-overlay-root .semi-select-option-list');
    if (!(trigger instanceof HTMLElement) || !(popup instanceof HTMLElement)) return false;
    const triggerRect = trigger.getBoundingClientRect();
    const popupRect = popup.getBoundingClientRect();
    return popupRect.left >= -0.5
      && popupRect.right <= window.innerWidth + 0.5
      && popupRect.top >= -0.5
      && popupRect.bottom <= window.innerHeight + 0.5
      && popupRect.right >= triggerRect.left
      && popupRect.left <= triggerRect.right;
  }, undefined, { timeout: 3000 });
  const scaledPopupGeometry = await pageSizePopup.evaluate((popup) => {
    const trigger = document.querySelector('.table-page-size-control');
    if (!(trigger instanceof HTMLElement) || !(popup instanceof HTMLElement)) return null;
    const triggerRect = trigger.getBoundingClientRect();
    const popupRect = popup.getBoundingClientRect();
    const verticalGap = Math.min(
      Math.abs(popupRect.top - triggerRect.bottom),
      Math.abs(triggerRect.top - popupRect.bottom),
    );
    return {
      trigger: { left: triggerRect.left, right: triggerRect.right, top: triggerRect.top, bottom: triggerRect.bottom },
      popup: { left: popupRect.left, right: popupRect.right, top: popupRect.top, bottom: popupRect.bottom },
      withinViewport: popupRect.left >= -0.5
        && popupRect.right <= window.innerWidth + 0.5
        && popupRect.top >= -0.5
        && popupRect.bottom <= window.innerHeight + 0.5,
      horizontallyRelated: popupRect.right >= triggerRect.left && popupRect.left <= triggerRect.right,
      verticalGap,
    };
  });
  check(
    'scaled-semi-popup-aligned',
    Boolean(scaledPopupGeometry?.withinViewport)
      && Boolean(scaledPopupGeometry?.horizontallyRelated)
      && Number(scaledPopupGeometry?.verticalGap ?? Infinity) <= 12,
    JSON.stringify(scaledPopupGeometry),
  );
  await page.keyboard.press('Escape');
  await pageSizePopup.waitFor({ state: 'hidden', timeout: 3000 });
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  check('scaled-semi-popup-focus-return', await pageSizeControl.evaluate((node) => document.activeElement === node));

  const createViewTrigger = page.getByRole('button', { name: '新建视图', exact: true });
  await createViewTrigger.focus();
  await createViewTrigger.press('Enter');
  const createViewDialog = page.getByRole('dialog', { name: '新建分析视图', exact: true });
  await createViewDialog.waitFor({ state: 'visible', timeout: 5000 });
  const sourceCombobox = createViewDialog.getByRole('combobox');
  await sourceCombobox.click();
  const rawDialogOptions = page.locator('#bi-overlay-root [role="option"]');
  await rawDialogOptions.first().waitFor({ state: 'attached', timeout: 5000 });
  const rawOrderOption = rawDialogOptions.filter({ hasText: '订单' }).first();
  const dialogPopupIsolation = await rawOrderOption.evaluate((option) => {
    const boundary = option.closest('[inert], [aria-hidden="true"]');
    return {
      inert: Boolean(boundary instanceof HTMLElement && boundary.inert),
      hidden: boundary?.getAttribute('aria-hidden') === 'true',
      boundary: boundary?.id || boundary?.className || boundary?.tagName || '',
    };
  });
  const orderOption = page.getByRole('option', { name: 'tick 订单', exact: true });
  check(
    'app-dialog-semi-popup-accessible',
    await orderOption.count() === 1 && !dialogPopupIsolation.inert && !dialogPopupIsolation.hidden,
    JSON.stringify({ ...dialogPopupIsolation, options: await rawDialogOptions.allTextContents() }),
  );
  if (await orderOption.count()) {
    await orderOption.click();
    check('app-dialog-semi-option-selectable', (await sourceCombobox.textContent())?.includes('订单') === true, await sourceCombobox.textContent() ?? '');
  } else {
    await sourceCombobox.press('Escape');
    check('app-dialog-semi-option-selectable', false, '订单 option is not accessible');
  }
  if (await createViewDialog.isVisible().catch(() => false)) {
    await createViewDialog.getByRole('button', { name: '取消', exact: true }).click();
    await createViewDialog.waitFor({ state: 'hidden', timeout: 5000 });
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const focusState = await createViewTrigger.evaluate((node) => ({
      returned: document.activeElement === node,
      active: document.activeElement instanceof HTMLElement
        ? document.activeElement.getAttribute('aria-label') || document.activeElement.textContent?.trim() || document.activeElement.tagName
        : '',
    }));
    check('scaled-app-dialog-focus-return', focusState.returned, JSON.stringify(focusState));
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await settleLayout();
  await page.locator('.left-rail .rail-button[title="仪表盘"]').click();
  await page.locator('.workspace-editor').waitFor({ state: 'visible', timeout: 5000 });

  const editDashboard = page.getByRole('button', { name: '编辑', exact: true });
  if (await editDashboard.count()) await editDashboard.click();
  const previewDashboard = page.getByRole('button', { name: '预览', exact: true });
  await previewDashboard.waitFor({ state: 'visible', timeout: 5000 }).catch(() => undefined);
  check('dashboard-edit-mode-available', await previewDashboard.count() === 1);
  if (await previewDashboard.count()) {
    const dashboardWidgets = page.locator('.widget-card');
    const selectionControls = page.locator('[data-widget-selection-control]');
    const selectionControlCount = await selectionControls.count();
    check('dashboard-widget-selection-controls', selectionControlCount > 0 && selectionControlCount === await dashboardWidgets.count(), `${selectionControlCount}/${await dashboardWidgets.count()}`);
    if (selectionControlCount) {
      const primaryControl = selectionControls.first();
      await primaryControl.focus();
      await primaryControl.press('Enter');
      check('dashboard-widget-selection-name-role-value',
        await primaryControl.getAttribute('aria-pressed') === 'true'
          && (await primaryControl.getAttribute('aria-label'))?.includes('组件：') === true
          && await primaryControl.evaluate((node) => document.activeElement === node));
      if (selectionControlCount > 1) {
        const additiveControl = selectionControls.nth(1);
        await additiveControl.focus();
        await additiveControl.press('Control+Space');
        check('dashboard-widget-selection-additive-keyboard',
          await primaryControl.getAttribute('aria-pressed') === 'true'
            && await additiveControl.getAttribute('aria-pressed') === 'true');
        const announcement = page.locator('#dashboard-canvas-heading + [role="status"]');
        const beforeLayoutKey = await announcement.textContent();
        await additiveControl.press('ArrowRight');
        await page.evaluate(() => new Promise(requestAnimationFrame));
        const afterLayoutKey = await announcement.textContent();
        check('dashboard-widget-layout-keyboard-from-selection-control', Boolean(afterLayoutKey) && afterLayoutKey !== beforeLayoutKey, afterLayoutKey ?? '');
      }
    }
    await page.setViewportSize({ width: 1000, height: 720 });
    await settleLayout();
    const expandLeftPanel = page.getByRole('button', { name: '展开左侧栏', exact: true });
    if (await expandLeftPanel.count()) await expandLeftPanel.click();
    await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const compactEditorGeometry = await page.evaluate(() => {
      const editor = document.querySelector('.editor-content');
      const stage = document.querySelector('.dashboard-grid-stage');
      const inspector = document.querySelector('.inspector-panel');
      return {
        editorWidth: editor?.getBoundingClientRect().width ?? 0,
        stageWidth: stage?.getBoundingClientRect().width ?? 0,
        inspectorWidth: inspector?.getBoundingClientRect().width ?? 0,
        documentWidth: document.documentElement.scrollWidth,
        viewportWidth: window.innerWidth,
      };
    });
    check('dashboard-compact-dual-panel-keeps-canvas',
      compactEditorGeometry.stageWidth >= 320
        && compactEditorGeometry.documentWidth <= compactEditorGeometry.viewportWidth + 1,
      JSON.stringify(compactEditorGeometry));
    await page.setViewportSize({ width: 1440, height: 900 });
    await settleLayout();
    const propertyTab = page.getByRole('tab', { name: '属性', exact: true });
    if (await propertyTab.count()) await propertyTab.click();
    let dimensionPicker = null;
    const fieldPickerAttempts = [];
    for (let index = 0; index < await selectionControls.count(); index += 1) {
      const selectionControl = selectionControls.nth(index);
      const label = await selectionControl.getAttribute('aria-label');
      await selectionControl.click();
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const candidate = page.locator('#dashboard-inspector-panel-properties .field-picker').filter({
        has: page.locator('input[placeholder="搜索维度字段"]'),
      }).first();
      const found = await candidate.waitFor({ state: 'attached', timeout: 1000 }).then(() => true).catch(() => false);
      fieldPickerAttempts.push({ label, count: found ? 1 : 0 });
      if (found) {
        dimensionPicker = candidate;
        break;
      }
    }
    check('dashboard-field-picker-available', Boolean(dimensionPicker), JSON.stringify(fieldPickerAttempts));
    if (dimensionPicker) {
      const disclosures = dimensionPicker.locator('.field-picker-group-disclosure');
      const closedDisclosureIndex = await disclosures.evaluateAll((nodes) => nodes.findIndex((node) => !node.classList.contains('open')));
      const closedDisclosure = closedDisclosureIndex >= 0 ? disclosures.nth(closedDisclosureIndex) : null;
      check('dashboard-field-picker-progressive', await disclosures.count() > 1 && Boolean(closedDisclosure));
      if (closedDisclosure) {
        const groupToggle = closedDisclosure.locator('.field-picker-group-toggle');
        await groupToggle.focus();
        await groupToggle.press('Tab');
        await page.keyboard.press('Shift+Tab');
        const focusPaint = await groupToggle.evaluate((node) => ({
          active: document.activeElement === node,
          outlineStyle: getComputedStyle(node).outlineStyle,
          outlineWidth: getComputedStyle(node).outlineWidth,
        }));
        check(
          'dashboard-field-picker-focus-visible',
          focusPaint.active && focusPaint.outlineStyle !== 'none' && Number.parseFloat(focusPaint.outlineWidth) >= 2,
          JSON.stringify(focusPaint),
        );
        await groupToggle.press('Enter');
        await page.evaluate(() => new Promise(requestAnimationFrame));
        check('dashboard-field-picker-open-enter', await groupToggle.getAttribute('aria-expanded') === 'true');
        await groupToggle.press(' ');
        await page.evaluate(() => new Promise(requestAnimationFrame));
        check('dashboard-field-picker-close-space', await groupToggle.getAttribute('aria-expanded') === 'false');
      }
      const openGroupTitles = () => dimensionPicker.locator('.field-picker-group-toggle[aria-expanded="true"] strong').allTextContents();
      const searchField = await dimensionPicker.locator('.field-picker-group-disclosure:not(.open) .field-picker-options button span:first-child').first().textContent();
      const openBeforeSearch = await openGroupTitles();
      const search = dimensionPicker.getByPlaceholder('搜索维度字段');
      await search.fill('ID');
      if (await disclosures.count() === 0) await search.fill(searchField?.trim() || 'ID');
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const searchGroupCount = await disclosures.count();
      check('dashboard-field-picker-search-opens-matches', searchGroupCount > 0 && await dimensionPicker.locator('.field-picker-group-toggle[aria-expanded="false"]').count() === 0, `${searchGroupCount} matching groups`);
      const searchedToggle = disclosures.first().locator('.field-picker-group-toggle');
      await searchedToggle.click();
      await page.evaluate(() => new Promise(requestAnimationFrame));
      check('dashboard-field-picker-search-stays-open-click', await dimensionPicker.locator('.field-picker-group-toggle[aria-expanded="false"]').count() === 0);
      await searchedToggle.focus();
      await searchedToggle.press('Enter');
      await page.evaluate(() => new Promise(requestAnimationFrame));
      check('dashboard-field-picker-search-stays-open-enter', await dimensionPicker.locator('.field-picker-group-toggle[aria-expanded="false"]').count() === 0);
      await searchedToggle.press(' ');
      await page.evaluate(() => new Promise(requestAnimationFrame));
      check('dashboard-field-picker-search-stays-open-space', await dimensionPicker.locator('.field-picker-group-toggle[aria-expanded="false"]').count() === 0);
      await search.fill('');
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const openAfterSearch = await openGroupTitles();
      check('dashboard-field-picker-search-restores-state', JSON.stringify(openAfterSearch) === JSON.stringify(openBeforeSearch), JSON.stringify({ before: openBeforeSearch, after: openAfterSearch }));
    }
    await previewDashboard.click();
    const previewStatusText = await page.locator('.canvas-statusbar').textContent();
    check('dashboard-preview-hides-selection-status', !previewStatusText?.includes('未选择组件'), previewStatusText ?? 'missing');
  }

  await page.setViewportSize({ width: 1440, height: 900 });
  await settleLayout();
  const workspaceTrigger = page.locator('button[aria-label^="用户工作区："]');
  await workspaceTrigger.focus();
  await workspaceTrigger.press('Enter');
  check('workspace-open-enter', await page.locator('.workspace-switcher-popover').isVisible());
  await workspaceTrigger.press('Escape');
  check('workspace-close-escape', !(await page.locator('.workspace-switcher-popover').isVisible()));
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(resolve)));
  check('workspace-focus-return', await workspaceTrigger.evaluate((node) => document.activeElement === node));

  await page.setViewportSize({ width: 2200, height: 900 });
  await settleLayout();
  const wideTopbar = page.locator('.bi-topbar');
  for (const label of ['AI 助手', '口径管理']) {
    check(`wide-topbar-${label}`, await wideTopbar.getByRole('button', { name: label, exact: true }).isVisible());
  }
  const wideMore = wideTopbar.locator('summary[aria-label="打开更多工具"]');
  check('wide-topbar-more-visible', await wideMore.isVisible());
  await wideMore.press('Enter');
  for (const label of ['设置', '系统体检', '达人ID管理', '配置代码']) {
    check(`wide-topbar-${label}`, await wideTopbar.getByRole('button', { name: label, exact: true }).isVisible());
  }
  await wideMore.press('Escape');
  await wideTopbar.locator('details[open]').waitFor({ state: 'hidden' });

  await page.setViewportSize({ width: 520, height: 900 });
  await settleLayout();
  const more = page.locator('summary[aria-label="打开更多工具"]:visible');
  check('narrow-topbar-more-visible', await more.count() === 1);
  await more.focus();
  await more.press('Enter');
  check('disclosure-open-enter', await page.locator('details.topbar-more-menu[open]').isVisible());
  check('disclosure-uses-native-buttons', await page.locator('details.topbar-more-menu[open] [role="menu"], details.topbar-more-menu[open] [role="menuitem"]').count() === 0);
  const firstMoreAction = page.locator('details.topbar-more-menu[open] > div button:visible').first();
  await firstMoreAction.focus();
  await firstMoreAction.press('Escape');
  await page.locator('details.topbar-more-menu[open]').waitFor({ state: 'hidden', timeout: 3000 });
  check('disclosure-close-escape', await page.locator('details.topbar-more-menu[open]').count() === 0);
  check('disclosure-focus-return', await more.evaluate((node) => document.activeElement === node));

  await page.setViewportSize({ width: 390, height: 844 });
  await settleLayout();
  const mobileOverflow = await page.evaluate(() => ({
    documentWidth: document.documentElement.scrollWidth,
    viewportWidth: document.documentElement.clientWidth,
    bodyWidth: document.body.scrollWidth,
    htmlOverflow: getComputedStyle(document.documentElement).overflow,
    bodyOverflow: getComputedStyle(document.body).overflow,
    frameBounds: (() => {
      const rect = document.getElementById('bi-viewport-frame')?.getBoundingClientRect();
      return rect ? {
        left: Math.round(rect.left * 10) / 10,
        right: Math.round(rect.right * 10) / 10,
        width: Math.round(rect.width * 10) / 10,
      } : null;
    })(),
    overflowers: Array.from(document.body.querySelectorAll('*'))
      .map((node) => {
        const rect = node.getBoundingClientRect();
        return {
          node: `${node.tagName.toLowerCase()}${node.id ? `#${node.id}` : ''}${node.classList.length ? `.${Array.from(node.classList).join('.')}` : ''}`,
          left: Math.round(rect.left * 10) / 10,
          right: Math.round(rect.right * 10) / 10,
          width: Math.round(rect.width * 10) / 10,
        };
      })
      .filter((item) => item.left < -0.5 || item.right > window.innerWidth + 0.5 || item.width > window.innerWidth + 0.5)
      .slice(0, 12),
  }));
  check(
    'mobile-no-horizontal-overflow',
    mobileOverflow.bodyWidth <= mobileOverflow.viewportWidth
      && mobileOverflow.htmlOverflow === 'hidden'
      && mobileOverflow.bodyOverflow === 'hidden'
      && mobileOverflow.frameBounds?.left === 0
      && mobileOverflow.frameBounds.right <= mobileOverflow.viewportWidth
      && mobileOverflow.frameBounds.width <= mobileOverflow.viewportWidth,
    JSON.stringify(mobileOverflow),
  );
  const mobileTopbarBounds = await page.locator('.bi-topbar button:visible, .bi-topbar summary:visible').evaluateAll((controls) => controls.map((control) => {
    const rect = control.getBoundingClientRect();
    return {
      label: control.getAttribute('aria-label') || control.textContent?.trim() || control.tagName,
      left: Math.round(rect.left * 10) / 10,
      right: Math.round(rect.right * 10) / 10,
      top: Math.round(rect.top * 10) / 10,
      bottom: Math.round(rect.bottom * 10) / 10,
      withinViewport: rect.left >= -0.5 && rect.right <= window.innerWidth + 0.5 && rect.top >= -0.5 && rect.bottom <= window.innerHeight + 0.5,
    };
  }));
  check('mobile-topbar-controls-within-viewport', mobileTopbarBounds.every((item) => item.withinViewport), JSON.stringify(mobileTopbarBounds));
  const mobileMore = page.locator('summary[aria-label="打开更多工具"]:visible');
  check('mobile-topbar-more-visible', await mobileMore.count() === 1);
  await mobileMore.focus();
  await mobileMore.press(' ');
  await page.locator('details.topbar-more-menu[open]').waitFor({ state: 'visible', timeout: 3000 });
  check('mobile-disclosure-open-space', await page.locator('details.topbar-more-menu[open]').isVisible());
  const mobileToolLabels = await page.locator('.topbar-inline-tool:visible, details.topbar-more-menu[open] > div button:visible').allTextContents();
  const expectedToolLabels = ['设置', 'AI 助手', '口径管理', '系统体检', '达人ID管理', '配置代码'];
  check(
    'mobile-topbar-all-tools-reachable',
    expectedToolLabels.every((label) => mobileToolLabels.map((item) => item.trim()).includes(label)),
    mobileToolLabels.join(' | '),
  );
  await mobileMore.press('Escape');
  await page.locator('details.topbar-more-menu[open]').waitFor({ state: 'hidden', timeout: 3000 });
  check('mobile-disclosure-close-escape', await page.locator('details.topbar-more-menu[open]').count() === 0);
  check('mobile-disclosure-focus-return', await mobileMore.evaluate((node) => document.activeElement === node));

  const importUrl = new URL(page.url());
  importUrl.searchParams.set('area', 'sources');
  importUrl.searchParams.set('panel', 'tableImport');
  await page.goto(importUrl.toString(), { waitUntil: 'networkidle' });
  await settleLayout();
  const importDialog = page.getByRole('dialog', { name: '导入数据源', exact: true });
  await importDialog.waitFor({ state: 'visible', timeout: 5000 });
  const fileInput = importDialog.getByLabel('选择单个 CSV 或 Excel 工作簿导入文件', { exact: true });
  const chooserPromise = page.waitForEvent('filechooser', { timeout: 5000 });
  await fileInput.press('Enter');
  const chooser = await chooserPromise;
  await chooser.setFiles({ name: 'keyboard-only.csv', mimeType: 'text/csv', buffer: Buffer.from('订单号,金额\nKEYBOARD-001,1\n', 'utf8') });
  check('import-file-keyboard-opens-chooser', await importDialog.getByText('文件已在本地待命', { exact: true }).isVisible());
  check('import-file-defaults-create', await importDialog.getByRole('button', { name: /^新建表/ }).getAttribute('class').then((value) => value?.includes('active') === true));
  await page.keyboard.press('Escape');
  await importDialog.waitFor({ state: 'hidden', timeout: 5000 });

  await page.setViewportSize({ width: 2200, height: 900 });
  await settleLayout();
  await wideMore.press('Enter');
  const talent = page.getByRole('button', { name: '达人ID管理', exact: true });
  await talent.focus();
  await talent.press('Enter');
  const talentDialog = page.getByRole('dialog', { name: '达人ID管理', exact: true });
  await talentDialog.waitFor({ state: 'visible', timeout: 5000 });
  const talentImport = talentDialog.getByRole('button', { name: 'Excel/CSV 导入', exact: true });
  await talentImport.focus();
  await talentImport.press('Enter');
  const talentImportDialog = page.getByRole('dialog', { name: '导入达人映射', exact: true });
  await talentImportDialog.waitFor({ state: 'visible', timeout: 5000 });
  check('nested-dialog-only-top-accessible', await page.getByRole('dialog').count() === 1);
  check('nested-dialog-focus-inside', await talentImportDialog.evaluate((dialog) => dialog.contains(document.activeElement)));
  const parentDialogIsolation = await page.locator('.semi-sidesheet-inner[role="dialog"]').evaluate((dialog) => {
    const hiddenBoundary = dialog.closest('[aria-hidden="true"], [inert]');
    return {
      hidden: Boolean(hiddenBoundary?.getAttribute('aria-hidden') === 'true'),
      inert: Boolean(hiddenBoundary && 'inert' in hiddenBoundary && hiddenBoundary.inert),
      boundary: hiddenBoundary?.className || hiddenBoundary?.id || hiddenBoundary?.tagName || '',
    };
  });
  check('nested-dialog-parent-isolated', parentDialogIsolation.hidden && parentDialogIsolation.inert, JSON.stringify(parentDialogIsolation));
  const nestedFocusable = talentImportDialog.locator('button:not([disabled]):visible, input:not([disabled]):not([type="hidden"]):visible, select:not([disabled]):visible, textarea:not([disabled]):visible, a[href]:visible, summary:visible, [contenteditable="true"]:visible, [tabindex]:not([tabindex="-1"]):visible');
  const firstNestedFocusable = nestedFocusable.first();
  const lastNestedFocusable = nestedFocusable.last();
  await lastNestedFocusable.focus();
  await page.keyboard.press('Tab');
  check('nested-dialog-tab-wraps', await firstNestedFocusable.evaluate((node) => document.activeElement === node));
  await firstNestedFocusable.focus();
  await page.keyboard.press('Shift+Tab');
  check('nested-dialog-shift-tab-wraps', await lastNestedFocusable.evaluate((node) => document.activeElement === node));
  await page.keyboard.press('Escape');
  await talentImportDialog.waitFor({ state: 'hidden', timeout: 5000 });
  check('nested-dialog-escape-keeps-parent', await talentDialog.isVisible());
  check('nested-dialog-focus-return', await talentImport.evaluate((node) => document.activeElement === node));
  await page.keyboard.press('Escape');
  await talentDialog.waitFor({ state: 'hidden', timeout: 5000 });
  check('nested-parent-close-escape', !(await talentDialog.isVisible()));
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  check('nested-parent-focus-return', await wideMore.evaluate(node => document.activeElement === node),
    await page.evaluate(() => document.activeElement?.getAttribute('aria-label') || document.activeElement?.tagName || ''));

  await page.setViewportSize({ width: 400, height: 600 });
  await settleLayout();
  const agent = page.getByRole('button', { name: 'AI 助手', exact: true });
  check('sidesheet-trigger-unique', await agent.count() === 1);
  await agent.waitFor({ state: 'visible' });
  await agent.focus();
  await agent.press('Enter');
  await page.locator('.semi-sidesheet').waitFor({ state: 'visible', timeout: 5000 });
  check('sidesheet-open-enter', await page.locator('.semi-sidesheet').isVisible());
  const agentDialog = page.getByRole('dialog', { name: 'AI 分析助手' });
  await agentDialog.waitFor({ state: 'visible', timeout: 2000 });
  check('sidesheet-accessible-name', await agentDialog.count() === 1);
  const agentPrompt = agentDialog.locator('#agent-prompt-input');
  await agentPrompt.fill('');
  await agentPrompt.press('Control+Enter');
  const warningToast = page.locator('.semi-toast:visible').filter({ hasText: '请输入分析需求' });
  await warningToast.waitFor({ state: 'visible', timeout: 3000 });
  check('toast-chinese-accessible-name', (await warningToast.getAttribute('aria-label')) === '警告：请输入分析需求', await warningToast.getAttribute('aria-label') ?? 'missing');
  const toastClose = warningToast.getByRole('button', { name: '关闭通知', exact: true });
  check('toast-close-accessible-name', await toastClose.count() === 1);
  if (await toastClose.count()) await toastClose.click();
  await agentDialog.focus();
  await agentDialog.press('Escape');
  await page.locator('.semi-sidesheet').waitFor({ state: 'hidden', timeout: 5000 });
  check('sidesheet-close-escape', !(await page.locator('.semi-sidesheet').isVisible()));
  check('sidesheet-focus-return', await agent.evaluate((node) => document.activeElement === node));

  const unnamed = await page.locator('button:visible').evaluateAll((buttons) => buttons.filter((button) => !(button.textContent || '').trim() && !button.getAttribute('aria-label') && !button.getAttribute('title')).map((button) => button.outerHTML.slice(0, 300)));
  check('named-visible-buttons', unnamed.length === 0, unnamed.join(' | '));
  check('console-clean', consoleIssues.length === 0, consoleIssues.join(' | '));
} finally {
  await browser.close();
}
const result = { ok: checks.every((item) => item.passed), url, checks };
console.log(JSON.stringify(result, null, 2));
if (!result.ok) process.exitCode = 1;
