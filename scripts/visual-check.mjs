import fs from 'fs/promises';
import path from 'path';
import { fileURLToPath } from 'url';
import { findAuditBrowserExecutable, loadAuditPlaywright } from './lib/browser_audit_runtime.mjs';
import { withPageColorTools } from './lib/visual_color.mjs';
import { captureFailureScreenshot, closeVisualAuditResources, formatError, writeVisualAuditSummary } from './lib/visual_audit_reporting.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const outputDir = path.join(projectRoot, 'tmp', 'ui-audit');
import { fixtureUrl } from './lib/fixture_url.mjs';
const baseUrl = fixtureUrl();
const browserExecutable = findAuditBrowserExecutable();

const viewports = [
  { name: 'landscape-1080p', width: 1920, height: 1080 },
  { name: 'portrait-1080p', width: 1080, height: 1920 },
  { name: 'landscape-floor', width: 1280, height: 720 },
  { name: 'portrait-floor', width: 720, height: 1280 },
  { name: 'landscape-scaled', width: 600, height: 400 },
  { name: 'portrait-scaled', width: 400, height: 600 },
  { name: 'portrait-legacy-scaled', width: 390, height: 844 },
];

const navTargets = [
  { name: 'dashboards', label: '仪表盘', topbar: '仪表盘', readySelector: ':is(.canvas-frame, .workspace-empty)' },
  { name: 'sources', label: '数据源', topbar: '数据源', readySelector: '.source-quality-workbench' },
  { name: 'views', label: '视图', topbar: '分析视图', readySelector: '.view-workspace' },
  { name: 'connectors', label: '建模', topbar: '关联建模', readySelector: '.connector-workspace' },
  { name: 'jobs', label: '任务', topbar: '导入任务', readySelector: '.jobs-workspace' },
];

const scenarioMap = {
  dashboards: [
    { name: 'workspace-switcher', label: '用户工作区：', scope: '.left-rail' },
    { name: 'system-status', label: '系统体检', scope: '.topbar-actions', menuLabel: '更多' },
    { name: 'settings', label: '设置', scope: '.topbar-actions', menuLabel: '更多' },
    { name: 'settings-theme-editor', label: '设置', scope: '.topbar-actions', menuLabel: '更多', disclosure: '.settings-theme-disclosure', followUpLabel: '新建自定义主题', followUpScope: '.settings-panel' },
    { name: 'agent-ask', label: 'AI 助手', scope: '.topbar-actions', menuLabel: '更多' },
    { name: 'extension-fields', label: '口径管理', scope: '.topbar-actions', menuLabel: '更多' },
    { name: 'extension-formula-editor', label: '口径管理', scope: '.topbar-actions', menuLabel: '更多', followUpLabel: '新建公式', followUpScope: '.extension-field-panel' },
    { name: 'talent-manager', label: '达人ID管理', scope: '.topbar-actions', menuLabel: '更多' },
    { name: 'config-code', label: '配置代码', scope: '.topbar-actions', menuLabel: '更多' },
    { name: 'dashboard-filter', label: '筛选器', scope: '.dashboard-toolbar', setupLabel: '编辑', setupScope: 'body' },
  ],
  sources: [
    { name: 'source-rename', label: '重命名', scope: '.source-workspace' },
    { name: 'source-fields', label: '字段设置', scope: '.source-workspace' },
    { name: 'source-filter-export', label: '抽查原表', scope: '.source-workspace' },
  ],
  views: [
    { name: 'view-rename', label: '重命名', scope: '.view-workspace' },
  ],
  jobs: [
    { name: 'job-import', label: '导入数据源', scope: '.jobs-workspace' },
  ],
};

function isIgnoredConsole(text) {
  return /favicon|ResizeObserver loop|lottie|chunk|willReadFrequently/i.test(text);
}

function pushUniqueRuntimeIssue(list, seen, issue, limit = 24) {
  const key = `${issue.type}:${issue.text}`;
  if (seen.has(key)) return;
  seen.add(key);
  if (list.length < limit) list.push(issue);
}

function formatConsoleMessage(message) {
  const location = message.location();
  const source = [location.url, location.lineNumber ? `:${location.lineNumber}` : '', location.columnNumber ? `:${location.columnNumber}` : '']
    .join('');
  return source ? `${message.text()} (${source})` : message.text();
}

async function collectUiIssues(page) {
  return withPageColorTools(page, (colors) => page.evaluate((colorTools) => {
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;
    const viewportScale = Number(document.documentElement.dataset.biViewportScale || 1);
    const layoutWidth = Number(document.documentElement.dataset.biVirtualWidth || viewportWidth);
    const issues = [];
    const issueTypeCounts = {};
    const pushIssue = (issue) => {
      const count = issueTypeCounts[issue.type] || 0;
      const limit = issue.type === 'low-contrast-text' ? 24 : 16;
      if (count < limit) issues.push(issue);
      issueTypeCounts[issue.type] = count + 1;
    };
    const bodyOverflow = document.documentElement.scrollWidth - viewportWidth;
    if (bodyOverflow > 2) {
      pushIssue({
        type: 'horizontal-overflow',
        detail: `document width ${document.documentElement.scrollWidth}, viewport ${viewportWidth}`,
      });
    }
    const blockingSurfaceVisible = Array.from(document.querySelectorAll('[role="dialog"]')).some((element) => {
      const rect = element.getBoundingClientRect();
      const style = window.getComputedStyle(element);
      return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
    });
    if (layoutWidth <= 860 && !blockingSurfaceVisible) {
      [
        ['mobile-more-modules', document.querySelector('.rail-mobile-more > summary')],
        ['mobile-workspace-switcher', document.querySelector('.workspace-switcher-trigger')],
      ].forEach(([name, element]) => {
        if (!(element instanceof HTMLElement)) {
          pushIssue({ type: 'mobile-navigation-missing', detail: `${name} is missing` });
          return;
        }
        const rect = element.getBoundingClientRect();
        const style = window.getComputedStyle(element);
        if (style.display === 'none' || rect.left < -2 || rect.right > viewportWidth + 2) {
          pushIssue({ type: 'mobile-navigation-hidden', detail: `${name} left=${Math.round(rect.left)} right=${Math.round(rect.right)} viewport=${viewportWidth}` });
        }
      });
    }

    const visible = (element) => {
      const style = window.getComputedStyle(element);
      const rect = element.getBoundingClientRect();
      return style.display !== 'none'
        && style.visibility !== 'hidden'
        && Number(style.opacity || 1) > 0
        && rect.width > 0
        && rect.height > 0;
    };

    const intentionallyScrollableSelector = [
      '.asset-list',
      '.topbar-actions',
      '.toolbar-actions',
      '.full-table-wrap',
      '.mini-table-wrap',
      '.compact-table-wrap',
      '.drilldown-table-wrap',
      '.relationship-preview-table',
      '.field-picker-options',
      '.unique-field-grid',
      '.table-preview',
      '.table-preview-wrap',
      '.semi-table-container',
      '.semi-table-body',
    ].join(',');

    const hasContainedHorizontalScroll = (element) => {
      for (let current = element.parentElement; current && current !== document.body; current = current.parentElement) {
        const rect = current.getBoundingClientRect();
        const style = window.getComputedStyle(current);
        const overflowX = style.overflowX;
        const canScroll = current.scrollWidth > current.clientWidth + 2
          && /auto|scroll|hidden|clip/.test(overflowX);
        const namedScrollable = current.matches(intentionallyScrollableSelector);
        if ((canScroll || namedScrollable) && rect.left >= -2 && rect.right <= viewportWidth + 2) {
          return true;
        }
      }
      return false;
    };

    const isFittedRelationshipCard = (element) => {
      if (!element.matches('button.relationship-navigator-item[data-relationship-key][aria-pressed]')
        || !element.querySelector(':scope > .relationship-navigator-item-head > strong')) return false;
      const rows = [...element.children];
      if (rows.length < 4 || !rows.every(row => row.matches('span') && row.offsetHeight > 0
        && row.scrollWidth <= row.clientWidth + 1 && row.scrollHeight <= row.clientHeight + 1)) return false;
      const spacing = element.clientHeight - rows.reduce((sum, row) => sum + row.offsetHeight, 0);
      return spacing >= 0 && spacing <= 20 + 4 * (rows.length - 1)
        && element.scrollHeight <= element.clientHeight + 1 && element.scrollWidth <= element.clientWidth + 1;
    };
    const isAllowedLargeButton = (element) => isFittedRelationshipCard(element) || Boolean(element.closest([
      '.asset-item',
      '.canvas-empty-state',
      '.component-palette',
      '.recommendation-card',
      '.analysis-template-card',
      '.theme-card',
      '.theme-card-preview',
      '.import-match-list',
      '.conflict-rule-list',
      '.import-mode-grid',
      '.import-upload-methods',
      '.option-grid',
      '.slicer-mode-grid',
      '.relationship-overview-canvas',
    ].join(',')));

    const isAllowedRoundedButton = (element) => Boolean(element.closest([
      '.semi-tag',
      '.filter-pill',
      '.bi-info-tag',
      '.metric-drilldown-button',
      '.panel-edge-toggle',
      '.formula-chip-list',
    ].join(',')));

    const hasReadableTextNode = (element) => {
      if (element.matches('input,textarea,select,button,.semi-button')) return true;
      return Array.from(element.childNodes).some((node) => node.nodeType === Node.TEXT_NODE && node.textContent.trim().length > 0);
    };

    const buttonHasFilledText = (element, style) => {
      if (!element.matches('button,.semi-button')) return true;
      const text = (element.textContent || '').replace(/\s+/g, '').trim();
      if (!text) return true;
      const rect = element.getBoundingClientRect();
      if (rect.width / viewportScale < 36) return true;
      return Boolean(element.querySelector('.semi-button-content,span'))
        || element.tagName.toLowerCase() === 'button';
    };

    const selector = [
      'button',
      '.semi-button',
      'input',
      'textarea',
      '.semi-input-wrapper',
      '.semi-select',
      '.semi-tag',
      '.widget-card',
      '.app-modal',
      '.semi-sidesheet-content',
      '.semi-button-content',
      'label',
      'span',
      'strong',
      'em',
      'p',
      'th',
      'td',
      'h1',
      'h2',
      'h3',
      'h4',
    ].join(',');

    for (const element of Array.from(document.querySelectorAll(selector))) {
      if (!visible(element)) continue;
      const rect = element.getBoundingClientRect();
      const logicalHeight = rect.height / viewportScale;
      const normalizedLogicalHeight = Math.round(logicalHeight * 10) / 10;
      const style = window.getComputedStyle(element);
      const readableText = (element.matches('input,textarea') ? (element.getAttribute('placeholder') || element.getAttribute('aria-label') || '') : (element.textContent || ''))
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, 80);
      const text = (element.textContent || element.getAttribute('aria-label') || element.getAttribute('title') || element.className || element.tagName)
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, 80);

      const fontFamily = style.fontFamily || '';
      if (
        !element.matches('pre,code,textarea,.config-code-textarea,.monospace')
        && /(^|["',\s])(Times|Georgia|serif|cursive|fantasy)(["',\s]|$)/i.test(fontFamily)
      ) {
        pushIssue({
          type: 'font-family-outlier',
          detail: `${element.tagName.toLowerCase()} "${text}" font="${fontFamily}"`,
        });
      }

      const letterSpacing = Number.parseFloat(style.letterSpacing || '0');
      if (Number.isFinite(letterSpacing) && letterSpacing < 0) {
        pushIssue({
          type: 'negative-letter-spacing',
          detail: `${element.tagName.toLowerCase()} "${text}" letterSpacing=${letterSpacing}`,
        });
      }

      if (
        readableText.length > 0
        && hasReadableTextNode(element)
        && !element.matches('input,textarea')
        && !element.closest('.semi-button-loading,.semi-button-disabled,[disabled],[aria-disabled="true"],.semi-tag,.bi-info-tag')
      ) {
        const tableActionButton = element.closest('.table-action-button.primary');
        if (tableActionButton && element !== tableActionButton) continue;
        const sample = colorTools.sampleStaticContrast(element, visible);
        if (sample && sample.ratio < sample.threshold) {
          const { color, background, ratio } = sample;
          pushIssue({
            type: 'low-contrast-text',
            detail: `${element.tagName.toLowerCase()} "${readableText}" contrast=${ratio.toFixed(2)} color=${color} bg=rgb(${Math.round(background.r)},${Math.round(background.g)},${Math.round(background.b)})`,
          });
        }
      }

      if ((rect.right > viewportWidth + 2 || rect.left < -2) && !hasContainedHorizontalScroll(element)) {
        pushIssue({
          type: 'element-x-overflow',
          detail: `${element.tagName.toLowerCase()} "${text}" left=${Math.round(rect.left)} right=${Math.round(rect.right)} viewport=${viewportWidth}`,
        });
      }
      if (rect.bottom > viewportHeight + 160 && element.matches('.app-modal,.semi-sidesheet-content')) {
        pushIssue({
          type: 'overlay-y-overflow',
          detail: `${element.tagName.toLowerCase()} "${text}" bottom=${Math.round(rect.bottom)} viewport=${viewportHeight}`,
        });
      }
      if (element.matches('button,.semi-button') && normalizedLogicalHeight > 0 && normalizedLogicalHeight < 24) {
        pushIssue({
          type: 'tiny-button',
          detail: `${element.tagName.toLowerCase()} "${text}" logicalHeight=${normalizedLogicalHeight}`,
        });
      }
      if (element.matches('button,.semi-button') && normalizedLogicalHeight > 72 && !isAllowedLargeButton(element)) {
        pushIssue({
          type: 'oversized-button',
          detail: `${element.tagName.toLowerCase()} "${text}" logicalHeight=${normalizedLogicalHeight}`,
        });
      }
      if (element.matches('button,.semi-button') && normalizedLogicalHeight > 0 && normalizedLogicalHeight <= 56) {
        const radius = Number.parseFloat(style.borderTopLeftRadius || '0');
        if (Number.isFinite(radius) && radius > 18 && !isAllowedRoundedButton(element)) {
          pushIssue({
            type: 'over-rounded-button',
            detail: `${element.tagName.toLowerCase()} "${text}" radius=${Math.round(radius)}`,
          });
        }
        const lineHeight = Number.parseFloat(style.lineHeight || '0');
        if (buttonHasFilledText(element, style) && Number.isFinite(lineHeight) && lineHeight > normalizedLogicalHeight + 2) {
          pushIssue({
            type: 'button-line-height',
            detail: `${element.tagName.toLowerCase()} "${text}" logicalHeight=${normalizedLogicalHeight} lineHeight=${Math.round(lineHeight)}`,
          });
        }
        const isStandardButton = Boolean(element.closest([
          '.topbar-actions',
          '.toolbar-actions',
          '.filter-actions',
          '.import-actions',
          '.app-modal-actions',
          '.table-preview-actions',
          '.field-config-toolbar',
          '.job-log-actions',
          '.filter-strip',
        ].join(',')));
        if (isStandardButton && !element.closest('.asset-item,.rail-button')) {
          const allowedHeights = [28, 30, 32, 34, 36, 40];
          const roundedHeight = Math.round(normalizedLogicalHeight);
          if (!allowedHeights.some((height) => Math.abs(roundedHeight - height) <= 1)) {
            pushIssue({
              type: 'nonstandard-button-height',
              detail: `${element.tagName.toLowerCase()} "${text}" logicalHeight=${roundedHeight}`,
            });
          }
        }
      }
      if (element.matches('button,.semi-button') && text.length > 0 && style.backgroundColor === 'rgba(0, 0, 0, 0)' && style.borderStyle === 'none') {
        const className = typeof element.className === 'string' ? element.className : '';
        if (
          !/asset-item-main|rail-button|table-sort-header|drilldown-sort-button|workspace-switcher-row-main|workspace-inline-action/.test(className)
          && !element.matches('[role="menuitem"],[role="radio"],[role="tab"]')
          && !element.closest('.extension-field-tabs,.formula-template-row,.formula-chip-list,.relationship-filter-segments,.source-field-segments,.source-quality-filters')
        ) {
          pushIssue({
            type: 'unstyled-button',
            detail: `${element.tagName.toLowerCase()} "${text}" class="${className}"`,
          });
        }
      }
    }

    for (const container of Array.from(document.querySelectorAll('.chart-canvas'))) {
      if (!visible(container)) continue;
      const canvas = Array.from(container.querySelectorAll('canvas')).find((candidate) => visible(candidate));
      const rect = container.getBoundingClientRect();
      const label = container.closest('.widget-card')?.querySelector('h3,strong')?.textContent?.replace(/\s+/g, ' ').trim().slice(0, 80)
        || container.closest('.widget-card')?.textContent?.replace(/\s+/g, ' ').trim().slice(0, 80)
        || 'chart-canvas';
      if (!canvas) {
        pushIssue({
          type: 'chart-canvas-missing',
          detail: `"${label}" has no visible canvas`,
        });
        continue;
      }
      if (rect.width < 60 || rect.height < 40 || canvas.width < 60 || canvas.height < 40) {
        pushIssue({
          type: 'chart-canvas-too-small',
          detail: `"${label}" css=${Math.round(rect.width)}x${Math.round(rect.height)} canvas=${canvas.width}x${canvas.height}`,
        });
        continue;
      }
      try {
        const context = canvas.getContext('2d', { willReadFrequently: true });
        if (!context) continue;
        const image = context.getImageData(0, 0, canvas.width, canvas.height).data;
        const step = Math.max(4, Math.floor(image.length / 6000 / 4) * 4);
        let paintedPixels = 0;
        let colorVariance = 0;
        let previous = null;
        for (let index = 0; index < image.length; index += step) {
          const alpha = image[index + 3];
          if (alpha > 8) {
            paintedPixels += 1;
            const current = `${image[index]},${image[index + 1]},${image[index + 2]},${alpha}`;
            if (previous && previous !== current) colorVariance += 1;
            previous = current;
          }
        }
        if (paintedPixels < 12 || colorVariance < 2) {
          pushIssue({
            type: 'chart-canvas-blank',
            detail: `"${label}" paintedPixels=${paintedPixels} colorVariance=${colorVariance}`,
          });
        }
      } catch (error) {
        pushIssue({
          type: 'chart-canvas-unreadable',
          detail: `"${label}" ${error instanceof Error ? error.message : String(error)}`,
        });
      }
    }
    return issues;
  }, colors));
}

async function clickNav(page, target) {
  await closeTransientSurface(page);
  let candidate = page.locator(`.left-rail .rail-button[title="${target.label}"]`).first();
  if (!(await candidate.count())) {
    throw new Error(`visual-check nav target missing: ${target.name}, label="${target.label}"`);
  }
  const currentText = await page.locator('.topbar-kicker').first().textContent().catch(() => '');
  if (currentText.includes(target.topbar) && (!target.readySelector || await page.locator(target.readySelector).first().isVisible().catch(() => false))) {
    return;
  }
  if (!(await candidate.isVisible().catch(() => false))) {
    const mobileMenu = page.locator('details.rail-mobile-more');
    if (!(await mobileMenu.count())) throw new Error(`visual-check mobile nav menu missing for ${target.label}`);
    if (!(await mobileMenu.getAttribute('open'))) await mobileMenu.locator('summary').click();
    candidate = mobileMenu.locator('button').filter({ hasText: target.label }).first();
  }
  await candidate.click({ timeout: 8000 }).catch(async () => {
    await closeTransientSurface(page);
    await candidate.click({ timeout: 8000 });
  });
  try {
    await page.waitForFunction(({ expected, readySelector }) => {
      const text = document.querySelector('.topbar-kicker')?.textContent || '';
      if (!text.includes(expected)) return false;
      if (!readySelector) return true;
      const element = document.querySelector(readySelector);
      if (!element) return false;
      const rect = element.getBoundingClientRect();
      const style = window.getComputedStyle(element);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
    }, { expected: target.topbar, readySelector: target.readySelector }, { timeout: 8000 });
  } catch {
    const text = await page.locator('.topbar-kicker').first().textContent().catch(() => '');
    throw new Error(`visual-check nav failed: ${target.name}, expected="${target.topbar}", topbar="${text}"`);
  }
  await page.waitForTimeout(350);
}

async function closeTransientSurface(page) {
  await page.evaluate(() => {
    document.querySelectorAll('details[open]').forEach((element) => element.removeAttribute('open'));
  }).catch(() => {});
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await page.keyboard.press('Escape').catch(() => {});
    await page.waitForTimeout(120);
    await page.evaluate(() => {
      const selectors = [
        'button[title="关闭"]',
        'button[aria-label="关闭"]',
        '.app-modal-head button',
        '.semi-sidesheet-close',
        '.semi-modal-close',
        '[aria-label="关闭"]',
      ];
      const button = selectors
        .flatMap((selector) => Array.from(document.querySelectorAll(selector)))
        .find((element) => {
          const rect = element.getBoundingClientRect();
          const style = window.getComputedStyle(element);
          return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
        });
      if (button) button.click();
      if (!button) {
        const actionButton = Array.from(document.querySelectorAll('.app-modal-actions button,.app-modal-actions .semi-button'))
          .find((element) => {
            const text = element.textContent || '';
            const rect = element.getBoundingClientRect();
            const style = window.getComputedStyle(element);
            return /取消|关闭/.test(text) && rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
          });
        if (actionButton) actionButton.click();
      }
    }).catch(() => {});
    await page.waitForTimeout(180);
    const remaining = await page.locator('.app-modal,.semi-sidesheet-content,.semi-modal').count();
    if (!remaining) return true;
  }
  await page.evaluate(() => {
    document.querySelectorAll('.app-modal-backdrop,.semi-sidesheet,.semi-modal-root,.semi-modal').forEach((element) => element.remove());
  }).catch(() => {});
  await page.waitForTimeout(180);
  if (!(await page.locator('.app-modal,.semi-sidesheet-content,.semi-modal').count())) return true;
  return false;
}

async function runScenario(page, viewportName, targetName, scenario, results) {
  if (scenario.setupLabel) {
    const setupRoot = page.locator(scenario.setupScope || 'body').first();
    const setupTrigger = setupRoot.locator('button').filter({ hasText: scenario.setupLabel }).first();
    if (await setupTrigger.isVisible()) {
      await setupTrigger.click();
      await page.waitForTimeout(250);
    }
  }
  await closeTransientSurface(page);
  if (scenario.menuLabel) {
    const menuTrigger = page.locator('.topbar-more-menu > summary').filter({ hasText: scenario.menuLabel }).first();
    if (await menuTrigger.isVisible()) {
      await menuTrigger.click();
      await page.waitForTimeout(180);
    }
  }
  const roots = [];
  if (scenario.scope) roots.push(page.locator(scenario.scope).first());
  roots.push(page.locator('body'));

  let trigger = null;
  for (const root of roots) {
    if (!(await root.count())) continue;
    const candidates = [
      root.locator('button').filter({ hasText: scenario.label }).first(),
      root.locator('.semi-button').filter({ hasText: scenario.label }).first(),
      root.locator(`button[title*="${scenario.label}"]`).first(),
      root.locator(`.semi-button[title*="${scenario.label}"]`).first(),
      root.getByRole('button', { name: scenario.label }).first(),
    ];
    for (const candidate of candidates) {
      if (await candidate.isVisible()) {
        trigger = candidate;
        break;
      }
    }
    if (trigger) break;
  }

  if (!trigger) {
    results.push({
      viewport: viewportName,
      target: `${targetName}-${scenario.name}`,
      issues: [{ type: 'scenario-missing', detail: `button "${scenario.label}" not found in ${scenario.scope || 'body'}` }],
    });
    return;
  }

  await trigger.click();
  await page.waitForTimeout(500);
  if (scenario.followUpLabel) {
    if (scenario.followUpScope) {
      await page.locator(scenario.followUpScope).first().waitFor({
        state: 'visible',
        timeout: 15000,
      }).catch(() => {});
    }
    if (scenario.disclosure) {
      const disclosure = page.locator(scenario.followUpScope).locator(scenario.disclosure);
      if (await disclosure.getAttribute('open') === null) await disclosure.locator('summary').click();
    }
    const followUpRoots = [];
    if (scenario.followUpScope) followUpRoots.push(page.locator(scenario.followUpScope).first());
    followUpRoots.push(page.locator('body'));
    let followUpTrigger = null;
    for (const root of followUpRoots) {
      if (!(await root.count())) continue;
      const candidates = [
        root.locator('button').filter({ hasText: scenario.followUpLabel }).first(),
        root.locator('.semi-button').filter({ hasText: scenario.followUpLabel }).first(),
        root.locator(`button[title*="${scenario.followUpLabel}"]`).first(),
        root.locator(`.semi-button[title*="${scenario.followUpLabel}"]`).first(),
        root.getByRole('button', { name: scenario.followUpLabel }).first(),
      ];
      for (const candidate of candidates) {
        if (await candidate.count()) {
          followUpTrigger = candidate;
          break;
        }
      }
      if (followUpTrigger) break;
    }
    if (!followUpTrigger) {
      const screenshot = path.join(outputDir, `${viewportName}-${targetName}-${scenario.name}.png`);
      await page.screenshot({ path: screenshot, fullPage: false });
      results.push({
        viewport: viewportName,
        target: `${targetName}-${scenario.name}`,
        issues: [{ type: 'scenario-missing', detail: `follow-up button "${scenario.followUpLabel}" not found in ${scenario.followUpScope || 'body'}` }],
        screenshot: path.relative(projectRoot, screenshot),
      });
      await closeTransientSurface(page);
      return;
    }
    await followUpTrigger.click();
    await page.waitForTimeout(500);
  }
  const issues = await collectUiIssues(page);
  const screenshot = path.join(outputDir, `${viewportName}-${targetName}-${scenario.name}.png`);
  await page.screenshot({ path: screenshot, fullPage: false });
  results.push({
    viewport: viewportName,
    target: `${targetName}-${scenario.name}`,
    issues,
    screenshot: path.relative(projectRoot, screenshot),
  });
  const closed = await closeTransientSurface(page);
  if (!closed) {
    await page.goto(baseUrl, { waitUntil: 'networkidle', timeout: 30000 });
    await page.waitForSelector('.bi-shell, .loading-screen', { timeout: 15000 });
  }
}

async function runDashboardWidgetSelectionScenario(page, viewportName, results) {
  const issues = [];
  const screenshot = path.join(outputDir, `${viewportName}-dashboards-widget-selection.png`);
  try {
    const editButton = page.getByRole('button', { name: '编辑', exact: true });
    if (await editButton.isVisible().catch(() => false)) {
      await editButton.click();
      await page.waitForTimeout(250);
    }

    if (!(await page.locator('.canvas-frame.edit-mode').first().isVisible().catch(() => false))) {
      issues.push({ type: 'dashboard-edit-mode-missing', detail: 'Dashboard did not enter edit mode.' });
    } else {
      const collapseToggle = page.locator('.inspector-panel-toggle[aria-label="收起右侧属性栏"]').first();
      if (await collapseToggle.isVisible().catch(() => false)) {
        await collapseToggle.click();
        await page.waitForTimeout(180);
      }

      const shells = page.locator('.dashboard-grid > .layout-widget-shell[data-widget-id]');
      const layoutSnapshot = () => shells.evaluateAll(nodes => JSON.stringify(nodes.map(({ dataset: d }) =>
        [d.widgetId, d.layoutX, d.layoutY, d.layoutW, d.layoutH])));
      const target = await page.locator('.layout-widget-shell .widget-card.editable:not(.selected)').evaluateAll(cards => {
        for (const card of cards) {
          const rect = card.getBoundingClientRect();
          const grid = card.closest('.dashboard-grid')?.getBoundingClientRect();
          const id = card.parentElement?.dataset.widgetId;
          if (!id || !grid || !rect.width || !rect.height) continue;
          const left = rect.left - grid.left;
          const right = grid.right - rect.right;
          if (Math.max(left, right) >= 24) {
            return { id: CSS.escape(id), dx: left > right ? -24 : 24, atEdge: Math.min(left, right) < 2 };
          }
        }
      });
      if (!target) {
        issues.push({ type: 'dashboard-widget-target-missing', detail: 'No unselected editable widget has 24px of horizontal space.' });
      } else {
        const targetWidgetId = target.id;
        const targetCard = page.locator(`.layout-widget-shell[data-widget-id="${targetWidgetId}"] > .widget-card`);
        await targetCard.scrollIntoViewIfNeeded();
        const layoutBefore = await layoutSnapshot();
        const targetTitle = (await targetCard.locator('h3').first().textContent().catch(() => ''))?.trim() || '未命名组件';
        const before = await targetCard.boundingBox();
        if (!before) {
          issues.push({ type: 'dashboard-widget-box-missing', detail: `Cannot measure widget "${targetTitle}".` });
        } else {
          const point = {
            x: before.x + before.width / 2,
            y: before.y + Math.min(before.height - 40, Math.max(56, before.height / 2)),
          };
          let mousePressed = false;
          let duringPress = null;
          let belowThreshold = null;
          let duringDrag = null;
          let afterDragReturn = null;
          try {
            await page.mouse.move(point.x, point.y);
            await page.mouse.down();
            mousePressed = true;
            await page.waitForTimeout(80);
            duringPress = await targetCard.boundingBox();
            await page.mouse.move(point.x + Math.sign(target.dx), point.y + 1);
            await page.waitForTimeout(80);
            belowThreshold = await targetCard.boundingBox();
            await page.mouse.move(point.x + target.dx, point.y);
            await page.waitForTimeout(80);
            duringDrag = await targetCard.boundingBox();
            await page.mouse.move(point.x, point.y);
            await page.waitForTimeout(80);
            afterDragReturn = await targetCard.boundingBox();
          } finally {
            if (mousePressed) await page.mouse.up();
          }

          const shifted = [duringPress, belowThreshold].some((box) => !box || (
            Math.abs(box.x - before.x) > 2 || Math.abs(box.y - before.y) > 2
          ));
          if (shifted) {
            issues.push({
              type: 'dashboard-widget-pointer-jump',
              detail: `Widget "${targetTitle}" moved before the 4px drag threshold was crossed.`,
            });
          }

          if (!duringDrag || Math.abs(duringDrag.x - before.x - target.dx) > 3 || Math.abs(duringDrag.y - before.y) > 2) {
            issues.push({
              type: 'dashboard-widget-drag-scale',
              detail: `Widget "${targetTitle}" did not follow a ${target.dx}px drag. Measured ${duringDrag && duringDrag.x - before.x}px.`,
            });
          }
          if (!afterDragReturn || Math.abs(afterDragReturn.x - before.x) > 2 || Math.abs(afterDragReturn.y - before.y) > 2) {
            issues.push({
              type: 'dashboard-widget-drag-return',
              detail: `Widget "${targetTitle}" did not return to its original position before drag end.`,
            });
          }

          await page.waitForTimeout(250);
          if (await layoutSnapshot() !== layoutBefore) {
            issues.push({ type: 'dashboard-widget-layout-changed', detail: 'Returning the pointer changed the dashboard layout.' });
          }
          if (target.atEdge) {
            const center = await targetCard.evaluate(card => {
              const { x, y, width, height } = card.getBoundingClientRect();
              return { x: x + width / 2, y: y + height / 2 };
            });
            await page.mouse.move(center.x, center.y);
            await page.mouse.down();
            try {
              await page.mouse.move(center.x - target.dx, center.y);
              await page.locator('.dashboard-grid .react-grid-placeholder').waitFor({ state: 'attached', timeout: 2000 });
              const atLimit = await targetCard.boundingBox();
              if (!atLimit || Math.abs(atLimit.x + atLimit.width / 2 - center.x) > 2) {
                issues.push({ type: 'dashboard-widget-edge-overflow', detail: 'Dragging outward crossed the grid edge.' });
              }
              await page.mouse.move(center.x, center.y);
            } finally {
              await page.mouse.up();
            }
            await page.waitForTimeout(250);
            if (await layoutSnapshot() !== layoutBefore) {
              issues.push({ type: 'dashboard-widget-edge-return', detail: 'An outward drag and return displaced dashboard widgets.' });
            }
          }
          await targetCard.click({
            position: {
              x: before.width / 2,
              y: Math.min(before.height - 40, Math.max(56, before.height / 2)),
            },
          });
          await page.waitForTimeout(350);
          if (!(await targetCard.evaluate((element) => element.classList.contains('selected')).catch(() => false))) {
            issues.push({ type: 'widget-click-did-not-select', detail: `Click did not select widget "${targetTitle}".` });
          }
          if (!(await page.locator('.inspector-panel').first().isVisible().catch(() => false))) {
            issues.push({ type: 'inspector-did-not-open', detail: `Clicking widget "${targetTitle}" did not open the inspector.` });
          }
          const propertiesTab = page.getByRole('tab', { name: '属性', exact: true });
          if (!(await propertiesTab.evaluate((element) => element.classList.contains('active')).catch(() => false))) {
            issues.push({ type: 'inspector-tab-not-properties', detail: `Widget "${targetTitle}" did not activate the properties tab.` });
          }
        }
      }
    }
  } catch (error) {
    issues.push({ type: 'dashboard-widget-selection-error', detail: formatError(error) });
  }

  await page.screenshot({ path: screenshot, fullPage: false });
  results.push({
    viewport: viewportName,
    target: 'dashboards-widget-selection',
    issues,
    screenshot: path.relative(projectRoot, screenshot),
  });

  const collapseToggle = page.locator('.inspector-panel-toggle[aria-label="收起右侧属性栏"]').first();
  if (await collapseToggle.isVisible().catch(() => false)) {
    await collapseToggle.click();
    await page.waitForTimeout(180);
  }
}

async function runDashboardInvalidWidgetScenario(browser, results) {
  const viewportName = 'landscape-1080p';
  const issues = [];
  const screenshot = path.join(outputDir, `${viewportName}-dashboards-invalid-widget-state.png`);
  const fixtureDashboardKey = 'visual-invalid-widget-fixture';
  const invalidWidgetKey = 'visual-invalid-relationship-widget';
  const validWidgetKey = 'visual-valid-theme-widget';
  const relationKey = 'visual-relationship-fixture';
  const fixturePage = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  let relationshipQueryCount = 0;

  try {
    await fixturePage.route('**/api/relationship-query', async (route) => {
      relationshipQueryCount += 1;
      await route.abort();
    });
    const injectInvalidWidgetFixture = (payload) => {
      const tableKeys = Object.keys(payload.tableColumns ?? {}).filter((key) => (payload.tableColumns[key] ?? []).length);
      if (tableKeys.length < 2) {
        return false;
      }
      const [leftTableKey, rightTableKey] = tableKeys;
      const leftField = payload.tableColumns[leftTableKey][0];
      const rightField = payload.tableColumns[rightTableKey][0];
      const relationship = {
        relationKey,
        leftTableKey,
        rightTableKey,
        fieldMappings: [{ leftField, rightField }],
        relationFilters: [],
        preAggregation: null,
        joinType: 'left',
        groupFields: [],
        measure: null,
        aggregation: '',
      };
      payload.config.relationships = [
        ...(payload.config.relationships ?? []).filter((item) => item.relationKey !== relationKey),
        {
          relationKey,
          name: '可用关系 fixture',
          leftTableKey,
          rightTableKey,
          fieldMappings: relationship.fieldMappings,
          relationFilters: [],
          preAggregation: null,
          validation: null,
          talentSync: null,
          joinType: 'left',
          enabled: true,
          sort: 9999,
        },
      ];
      payload.config.dashboards = [
        ...(payload.config.dashboards ?? []).filter((item) => item.key !== fixtureDashboardKey),
        { key: fixtureDashboardKey, name: '失效组件视觉验收', sort: 9999, filters: [], canvasWidthMode: 'stretch' },
      ];
      payload.config.dashboardModules = [
        ...(payload.config.dashboardModules ?? []).filter((item) => item.dashboardKey !== fixtureDashboardKey),
        {
          dashboardKey: fixtureDashboardKey,
          moduleKey: invalidWidgetKey,
          title: '失效关联组件',
          chartType: 'bar',
          sourceKey: leftTableKey,
          enabled: true,
          sort: 10,
          config: {
            schemaVersion: 1,
            dataMode: 'relationship',
            relationship,
            layout: { i: invalidWidgetKey, x: 0, y: 0, w: 6, h: 5 },
          },
        },
        {
          dashboardKey: fixtureDashboardKey,
          moduleKey: validWidgetKey,
          title: '主题跟随图表',
          chartType: 'bar',
          sourceKey: leftTableKey,
          enabled: true,
          sort: 20,
          config: {
            schemaVersion: 1,
            dataMode: 'table',
            dimension: leftField,
            aggregation: 'count',
            colorPalette: 'contrast',
            showLegend: false,
            showAxis: true,
            layout: { i: validWidgetKey, x: 6, y: 0, w: 6, h: 5 },
          },
        },
      ];
      return true;
    };
    await fixturePage.route('**/api/app-bootstrap*', async (route) => {
      const response = await route.fetch();
      const bootstrap = await response.json();
      injectInvalidWidgetFixture(bootstrap.dashboardData);
      await route.fulfill({ response, json: bootstrap });
    });
    await fixturePage.route('**/api/dashboard-data*', async (route) => {
      const response = await route.fetch();
      const payload = await response.json();
      injectInvalidWidgetFixture(payload);
      await route.fulfill({ response, json: payload });
    });

    const fixtureUrl = new URL(baseUrl);
    fixtureUrl.searchParams.set('area', 'dashboards');
    fixtureUrl.searchParams.set('dashboard', fixtureDashboardKey);
    await fixturePage.goto(fixtureUrl.toString(), { waitUntil: 'networkidle', timeout: 30000 });
    await fixturePage.getByRole('heading', { name: '失效组件视觉验收' }).waitFor({ state: 'visible', timeout: 15000 });

    const invalidCard = fixturePage.locator(`.layout-widget-shell[data-widget-id="${invalidWidgetKey}"] .widget-card`);
    const validCard = fixturePage.locator(`.layout-widget-shell[data-widget-id="${validWidgetKey}"] .widget-card`);
    if (await invalidCard.count() !== 1 || await validCard.count() !== 1) {
      issues.push({ type: 'invalid-widget-fixture-missing', detail: 'The injected invalid/valid widget pair did not render.' });
    } else {
      const initialState = await fixturePage.evaluate(({ invalidWidgetKey, validWidgetKey }) => {
        const invalid = document.querySelector(`.layout-widget-shell[data-widget-id="${invalidWidgetKey}"] .widget-card`);
        const valid = document.querySelector(`.layout-widget-shell[data-widget-id="${validWidgetKey}"] .widget-card`);
        return {
          invalidClass: invalid?.className ?? '',
          invalidAria: invalid?.getAttribute('aria-invalid') ?? '',
          invalidBorder: invalid ? getComputedStyle(invalid).borderColor : '',
          invalidCopy: invalid?.querySelector('.widget-configuration-issue')?.textContent ?? '',
          validClass: valid?.className ?? '',
          validAria: valid?.getAttribute('aria-invalid') ?? '',
          validBorder: valid ? getComputedStyle(valid).borderColor : '',
        };
      }, { invalidWidgetKey, validWidgetKey });
      if (!initialState.invalidClass.includes('widget-error') || initialState.invalidAria !== 'true') {
        issues.push({ type: 'invalid-widget-state-missing', detail: `class="${initialState.invalidClass}" aria-invalid="${initialState.invalidAria}"` });
      }
      if (!initialState.invalidCopy.includes('配置失效') || !initialState.invalidCopy.includes('聚合方式') || !initialState.invalidCopy.includes('修复分析口径')) {
        issues.push({ type: 'invalid-widget-copy-missing', detail: initialState.invalidCopy.slice(0, 240) });
      }
      if (initialState.invalidBorder === initialState.validBorder || !/^rgb\((?:1[6-9]\d|2\d\d),\s*(?:[0-9]|[1-8]\d),\s*(?:[0-9]|[1-8]\d)\)$/.test(initialState.invalidBorder)) {
        issues.push({ type: 'invalid-widget-border-not-danger', detail: `invalid=${initialState.invalidBorder}, valid=${initialState.validBorder}` });
      }
      if (initialState.validClass.includes('widget-error') || initialState.validAria) {
        issues.push({ type: 'valid-widget-false-positive', detail: `class="${initialState.validClass}" aria-invalid="${initialState.validAria}"` });
      }

      await invalidCard.hover();
      const hoverBorder = await invalidCard.evaluate((element) => getComputedStyle(element).borderColor);
      if (hoverBorder !== initialState.invalidBorder) issues.push({ type: 'invalid-widget-hover-border-lost', detail: `${initialState.invalidBorder} -> ${hoverBorder}` });

      await fixturePage.getByRole('button', { name: '编辑', exact: true }).click();
      await fixturePage.locator('.canvas-frame.edit-mode').waitFor({ state: 'visible', timeout: 10000 });
      await invalidCard.click();
      await fixturePage.locator('.inspector-panel .widget-configuration-issue').waitFor({ state: 'visible', timeout: 10000 });
      const selectedState = await invalidCard.evaluate((element) => ({
        className: element.className,
        borderColor: getComputedStyle(element).borderColor,
      }));
      const inspectorCopy = await fixturePage.locator('.inspector-panel .widget-configuration-issue').innerText();
      if (!selectedState.className.includes('selected') || selectedState.borderColor !== initialState.invalidBorder) {
        issues.push({ type: 'invalid-widget-selected-border-lost', detail: `class="${selectedState.className}" border=${selectedState.borderColor}` });
      }
      const repair = fixturePage.locator('.inspector-panel').getByRole('button', { name: '修复分析口径', exact: true });
      await repair.waitFor({ state: 'visible', timeout: 10000 });
      if (!inspectorCopy.includes('聚合方式') || !inspectorCopy.includes('修复分析口径') || !(await repair.isEnabled())) {
        issues.push({ type: 'invalid-widget-inspector-copy-missing', detail: inspectorCopy.slice(0, 240) });
      }

      const validCanvas = validCard.locator('canvas').first();
      await validCanvas.waitFor({ state: 'visible', timeout: 10000 });
      await validCard.click();
      await fixturePage.waitForTimeout(250);
      const paletteControlState = await fixturePage.locator('.inspector-panel').evaluate((panel) => ({
        paletteRows: Array.from(panel.querySelectorAll('.config-row')).filter((row) => (
          row.querySelector(':scope > span')?.textContent?.trim() === '配色'
        )).length,
        legacyOptionCount: Array.from(panel.querySelectorAll('*')).filter((element) => element.textContent?.trim() === '清爽青色').length,
      }));
      if (paletteControlState.paletteRows || paletteControlState.legacyOptionCount) {
        issues.push({ type: 'widget-palette-control-still-visible', detail: JSON.stringify(paletteControlState) });
      }
      const themeColorState = await validCanvas.evaluate((canvas) => {
        const context = canvas.getContext('2d');
        if (!context) return { accent: '', strong: '', accentPixels: 0, strongPixels: 0, width: canvas.width, height: canvas.height };
        const resolveColor = (value) => {
          const probe = document.createElement('span');
          probe.style.color = value;
          document.body.appendChild(probe);
          const match = getComputedStyle(probe).color.match(/\d+(?:\.\d+)?/g);
          probe.remove();
          return match ? match.slice(0, 3).map(Number) : [];
        };
        const styles = getComputedStyle(document.documentElement);
        const accent = resolveColor(styles.getPropertyValue('--bi-accent').trim());
        const strong = resolveColor(styles.getPropertyValue('--bi-accent-strong').trim());
        const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
        let accentPixels = 0;
        let strongPixels = 0;
        for (let index = 0; index < pixels.length; index += 4) {
          if (pixels[index + 3] === 0) continue;
          if (accent.length === 3 && accent.every((value, offset) => pixels[index + offset] === value)) accentPixels += 1;
          if (strong.length === 3 && strong.every((value, offset) => pixels[index + offset] === value)) strongPixels += 1;
        }
        return { accent: accent.join(','), strong: strong.join(','), accentPixels, strongPixels, width: canvas.width, height: canvas.height };
      });
      if (!themeColorState.accentPixels || themeColorState.accentPixels <= themeColorState.strongPixels) {
        issues.push({ type: 'legacy-widget-palette-not-ignored', detail: JSON.stringify(themeColorState) });
      }
    }
    if (relationshipQueryCount !== 0) {
      issues.push({ type: 'invalid-widget-query-not-blocked', detail: `${relationshipQueryCount} relationship query request(s) were sent.` });
    }
  } catch (error) {
    issues.push({ type: 'invalid-widget-scenario-error', detail: formatError(error) });
  }

  await fixturePage.screenshot({ path: screenshot, fullPage: false });
  results.push({
    viewport: viewportName,
    target: 'dashboards-invalid-widget-state',
    issues,
    screenshot: path.relative(projectRoot, screenshot),
  });
  await fixturePage.close();
}

await fs.mkdir(outputDir, { recursive: true });
for (const entry of await fs.readdir(outputDir, { withFileTypes: true })) {
  if (!entry.isFile()) continue;
  if (!/\.(png|json)$/i.test(entry.name)) continue;
  await fs.rm(path.join(outputDir, entry.name), { force: true });
}

const results = [];
const themeSamples = [];
let browser;
let page;

async function readThemeInfo(page, viewportName) {
  try {
    return await page.evaluate(async (viewportName) => {
      let preferences = null;
      let dashboardData = null;
      const selectorPattern = /^[a-z0-9][a-z0-9_-]{0,63}$/;
      const readSelector = (storageKey, fallbackKey) => {
        const rawValue = window.localStorage.getItem(storageKey);
        if (rawValue === null) return fallbackKey;
        const key = rawValue.trim().toLowerCase();
        return selectorPattern.test(key) ? key : '';
      };
      const userWorkspaceKey = readSelector('biActiveUserWorkspaceKey', 'user-main');
      const workspaceKey = readSelector('biActiveWorkspaceKey', 'main');
      const scopeHeaders = {
        'X-BI-User-Workspace-Key': userWorkspaceKey,
        'X-BI-Workspace-Key': workspaceKey,
      };
      const token = window.sessionStorage.getItem(`biUserWorkspaceToken:${userWorkspaceKey}`) || '';
      if (token) scopeHeaders['X-BI-User-Workspace-Token'] = token;
      try {
        const response = await fetch('/api/preferences', { headers: scopeHeaders });
        preferences = response.ok ? await response.json() : null;
      } catch {
        preferences = null;
      }
      try {
        const response = await fetch('/api/dashboard-data', { headers: scopeHeaders });
        dashboardData = response.ok ? await response.json() : null;
      } catch {
        dashboardData = null;
      }
      const rootStyle = window.getComputedStyle(document.documentElement);
      const themeKey = document.documentElement.dataset.biThemeKey || '';
      const themePalettes = preferences?.themePalettes ?? dashboardData?.config?.themePalettes ?? [];
      const preferenceThemeKey = preferences?.preferences?.themeKey ?? '';
      const activeTheme = themePalettes.find?.((item) => item.themeKey === themeKey) ?? null;
      const preferenceTheme = themePalettes.find?.((item) => item.themeKey === preferenceThemeKey) ?? null;
      return {
        viewport: viewportName,
        themeKey,
        themeName: activeTheme?.name ?? '',
        mode: document.documentElement.dataset.biThemeMode || '',
        preferenceThemeKey,
        preferenceThemeName: preferenceTheme?.name ?? '',
        themeMatchesPreference: Boolean(themeKey && preferenceThemeKey && themeKey === preferenceThemeKey),
        accent: rootStyle.getPropertyValue('--bi-accent').trim(),
        accentDeep: rootStyle.getPropertyValue('--bi-accent-deep').trim(),
        accentReadableSolid: rootStyle.getPropertyValue('--bi-accent-readable-solid').trim(),
      };
    }, viewportName);
  } catch (error) {
    return {
      viewport: viewportName,
      error: formatError(error),
    };
  }
}

try {
  const { chromium } = loadAuditPlaywright(import.meta.url);
  browser = await chromium.launch({ headless: true, executablePath: browserExecutable });
  page = await browser.newPage({ viewport: viewports[0] });
  for (const viewport of viewports) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    const runtimeIssues = [];
    const seenRuntimeIssues = new Set();
    const handleConsole = (message) => {
      const text = formatConsoleMessage(message);
      if (['error', 'warning'].includes(message.type()) && !isIgnoredConsole(text)) {
        pushUniqueRuntimeIssue(runtimeIssues, seenRuntimeIssues, { type: `console-${message.type()}`, text });
      }
    };
    const handlePageError = (error) => {
      pushUniqueRuntimeIssue(runtimeIssues, seenRuntimeIssues, { type: 'page-error', text: error.message });
    };
    page.on('console', handleConsole);
    page.on('pageerror', handlePageError);

    try {
      await page.goto(baseUrl, { waitUntil: 'networkidle', timeout: 30000 });
      await page.waitForSelector('.bi-shell, .loading-screen', { timeout: 15000 });
      await page.waitForTimeout(800);
      const themeInfo = await readThemeInfo(page, viewport.name);
      themeSamples.push(themeInfo);
      if (!themeInfo.themeMatchesPreference) {
        results.push({
          viewport: viewport.name,
          target: 'theme-config',
          issues: [{
            type: 'theme-mismatch',
            detail: `active="${themeInfo.themeKey || '(empty)'} ${themeInfo.themeName || ''}" preference="${themeInfo.preferenceThemeKey || '(empty)'} ${themeInfo.preferenceThemeName || ''}"`,
          }],
        });
      }

      for (const target of navTargets) {
        await clickNav(page, target);
        const issues = await collectUiIssues(page);
        const screenshot = path.join(outputDir, `${viewport.name}-${target.name}.png`);
        await page.screenshot({ path: screenshot, fullPage: false });
        results.push({
          viewport: viewport.name,
          target: target.name,
          issues,
          screenshot: path.relative(projectRoot, screenshot),
        });

        if (target.name === 'dashboards') {
          await runDashboardWidgetSelectionScenario(page, viewport.name, results);
        }

        for (const scenario of scenarioMap[target.name] || []) {
          await runScenario(page, viewport.name, target.name, scenario, results);
          await clickNav(page, target);
        }
      }
    } catch (error) {
      const screenshot = path.join(outputDir, `${viewport.name}-visual-boot-failure.png`);
      results.push({
        viewport: viewport.name,
        target: 'visual-boot-failure',
        issues: [
          { type: 'visual-boot-failure', detail: formatError(error) },
          ...runtimeIssues.map((item) => ({ type: item.type, detail: item.text })),
        ],
        ...await captureFailureScreenshot(page, screenshot, projectRoot),
      });
    }

    page.off('console', handleConsole);
    page.off('pageerror', handlePageError);
    if (runtimeIssues.length) {
      results.push({
        viewport: viewport.name,
        target: 'runtime',
        issues: runtimeIssues.map((item) => ({ type: item.type, detail: item.text })),
      });
    }
  }
  await runDashboardInvalidWidgetScenario(browser, results);
} catch (error) {
  const type = page ? 'visual-audit-failure' : 'visual-boot-failure';
  results.push({ target: type, issues: [{ type, detail: formatError(error) }] });
} finally {
  const issues = await closeVisualAuditResources({ page, browser });
  if (issues.length) results.push({ target: 'visual-audit-failure', issues });
}

await writeVisualAuditSummary(outputDir, baseUrl, { themeSamples }, results);
