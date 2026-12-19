import fs from 'fs/promises';
import path from 'path';
import { fileURLToPath } from 'url';
import { findAuditBrowserExecutable, loadAuditPlaywright } from './lib/browser_audit_runtime.mjs';
import { applyVisualTheme } from './lib/visual_theme.mjs';
import { withPageColorTools } from './lib/visual_color.mjs';
import { captureFailureScreenshot, closeVisualAuditResources, formatError, writeVisualAuditSummary } from './lib/visual_audit_reporting.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const outputDir = path.join(projectRoot, 'tmp', 'ui-theme-audit');
import { fixtureUrl } from './lib/fixture_url.mjs';
const baseUrl = fixtureUrl();
const auditScope = { userWorkspaceKey: 'user-main', workspaceKey: 'main' };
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

function isIgnoredConsole(text) {
  return /favicon|ResizeObserver loop|lottie|chunk|willReadFrequently/i.test(text);
}

function pushUnique(list, seen, issue, limit = 24) {
  const key = `${issue.type}:${issue.detail}`;
  if (seen.has(key)) return;
  seen.add(key);
  if (list.length < limit) list.push(issue);
}

async function fetchThemePalettes() {
  const dataUrl = new URL('/api/dashboard-data', baseUrl);
  const response = await fetch(dataUrl, { headers: {
    'X-BI-User-Workspace-Key': auditScope.userWorkspaceKey,
    'X-BI-Workspace-Key': auditScope.workspaceKey,
  } });
  if (!response.ok) throw new Error(`Cannot fetch dashboard data: HTTP ${response.status}`);
  const payload = await response.json();
  const themes = payload?.config?.themePalettes;
  if (!Array.isArray(themes) || themes.length === 0) {
    throw new Error('No themePalettes returned by /api/dashboard-data.');
  }
  return themes.filter((theme) => theme?.enabled !== false && theme?.themeKey && theme?.tokens);
}

async function waitForColors(page) {
  // Wait for the rendered palette, even when the browser misses frames under load.
  await page.evaluate(async () => {
    const deadline = performance.now() + 3000;
    let settled = 0;
    while (performance.now() < deadline) {
      await new Promise(requestAnimationFrame);
      const changing = document.getAnimations().some(animation => animation instanceof CSSTransition
        && /(?:color|opacity)$/.test(animation.transitionProperty) && animation.playState === 'running');
      settled = changing ? 0 : settled + 1;
      if (settled === 2) return;
    }
    throw new Error('Theme colors did not settle.');
  });
}

function inspectThemePage({ theme, hoverTarget, colors }) {
  if (hoverTarget) {
    const { selector, name } = hoverTarget;
    const element = document.querySelector(selector);
    if (!element) return [];
    const rect = element.getBoundingClientRect();
    const style = window.getComputedStyle(element);
    if (!rect.width || !rect.height || style.visibility === 'hidden' || style.display === 'none') return [];
    const textElement = element.matches('button,[role="button"]')
      ? element.querySelector('.semi-button-content,.semi-button-content-right,strong,span') || element
      : element.matches('.asset-item,.widget-card')
        ? element
        : element.querySelector('button,[role="button"],strong,span,h2,h3') || element;

    const { color, background, backgroundLuminance, foregroundAlpha, ratio } = colors.sampleHoverContrast(textElement, element);
    const effectiveBackgroundColor = `rgb(${background.r}, ${background.g}, ${background.b})`;
    const issues = [];
    if (theme.mode === 'dark' && backgroundLuminance > 0.72) {
      issues.push({
        type: 'bright-hover-background',
        detail: `${name} ${theme.themeKey} hover background ${effectiveBackgroundColor} is too bright for a dark theme`,
      });
    }
    if (foregroundAlpha >= 0.85 && ratio < 3) {
      const text = (textElement.textContent || textElement.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 80);
      issues.push({
        type: 'low-contrast-hover',
        detail: `${name} "${text || selector}" ${theme.themeKey} hover contrast=${ratio.toFixed(2)} color=${color} background=${effectiveBackgroundColor}`,
      });
    }
    return issues;
  }

  const issues = [];
  const seen = new Set();
  const pushIssue = (issue) => {
    const key = `${issue.type}:${issue.detail}`;
    if (seen.has(key)) return;
    seen.add(key);
    if (issues.length < 32) issues.push(issue);
  };
  const isVisible = (element) => {
    const rect = element.getBoundingClientRect();
    const style = window.getComputedStyle(element);
    return rect.width > 0
      && rect.height > 0
      && style.display !== 'none'
      && style.visibility !== 'hidden'
      && Number(style.opacity || 1) > 0;
  };
  const isInsideHorizontalScroller = (element) => {
    for (let current = element.parentElement; current; current = current.parentElement) {
      const style = window.getComputedStyle(current);
      const allowsHorizontalScroll = ['auto', 'scroll'].includes(style.overflowX);
      if (!allowsHorizontalScroll) continue;
      if (current.scrollWidth > current.clientWidth + 2) return true;
    }
    return false;
  };
  if (document.documentElement.dataset.biThemeKey !== theme.themeKey) {
    pushIssue({ type: 'theme-key-mismatch', detail: `expected ${theme.themeKey}, got ${document.documentElement.dataset.biThemeKey || 'empty'}` });
  }
  if (document.documentElement.scrollWidth > window.innerWidth + 2) {
    pushIssue({ type: 'horizontal-overflow', detail: `document width ${document.documentElement.scrollWidth}, viewport ${window.innerWidth}` });
  }
  const requiredSelectors = ['.bi-shell', '.left-rail', '.asset-panel', '.bi-topbar', '.canvas-frame'];
  requiredSelectors.forEach((selector) => {
    if (!document.querySelector(selector)) pushIssue({ type: 'missing-shell-region', detail: `${selector} missing in ${theme.themeKey}` });
  });
  const targets = Array.from(document.querySelectorAll([
    '.bi-shell button',
    '.asset-item',
    '.widget-card',
    '.topbar-title',
    '.inspector-panel',
    '.dashboard-toolbar',
    '.filter-strip',
    '.metric-value',
    'h1',
    'h2',
    'h3',
    'strong',
    'span',
  ].join(','))).filter(isVisible);
  for (const element of targets) {
    const text = (element.textContent || element.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim().slice(0, 80);
    if (!text || element.closest('.semi-button-disabled,[disabled]')) continue;
    if (element.closest('.widget-actions')) continue;
    const tableActionButton = element.closest('.table-action-button.primary');
    if (tableActionButton && element !== tableActionButton) continue;
    const sample = colors.sampleStaticContrast(element, isVisible);
    if (!sample) continue;
    const { color, ratio, threshold } = sample;
    if (ratio < threshold) {
      const rootText = window.getComputedStyle(document.documentElement).getPropertyValue('--bi-text').trim();
      pushIssue({
        type: 'low-contrast-text',
        detail: `${element.tagName.toLowerCase()} "${text}" ${theme.themeKey} contrast=${ratio.toFixed(2)} color=${color} rootText=${rootText || 'unset'} class=${element.className || '-'} menu=${element.closest('details')?.className || '-'}`,
      });
    }
    const rect = element.getBoundingClientRect();
    if ((rect.left < -2 || rect.right > window.innerWidth + 2) && !isInsideHorizontalScroller(element)) {
      pushIssue({
        type: 'element-x-overflow',
        detail: `${element.tagName.toLowerCase()} "${text}" ${theme.themeKey} left=${Math.round(rect.left)} right=${Math.round(rect.right)}`,
      });
    }
  }
  return issues;
}

async function collectInteractiveThemeIssues(page, theme, colors) {
  const hoverTargets = [
    { name: 'widget-card', selector: '.widget-card' },
    { name: 'active-asset-item', selector: '.asset-item.active' },
    { name: 'component-palette-button', selector: '.component-palette button' },
    { name: 'topbar-primary-button', selector: '.toolbar-action-button.primary, .bi-topbar .semi-button-primary' },
    { name: 'interactive-chart-canvas', selector: '.chart-canvas.interactive' },
  ];
  const issues = [];
  const seen = new Set();
  const pushIssue = (issue) => pushUnique(issues, seen, issue, 16);

  for (const target of hoverTargets) {
    const locator = page.locator(target.selector).first();
    if (!await locator.count()) continue;
    try {
      await locator.hover({ timeout: 5000 });
      await waitForColors(page);
      const findings = await page.evaluate(inspectThemePage, { theme, hoverTarget: target, colors });
      findings.forEach(pushIssue);
    } catch (error) {
      pushIssue({
        type: 'hover-check-failed',
        detail: `${target.name} ${theme.themeKey}: ${formatError(error)}`,
      });
    }
  }

  return issues;
}

await fs.mkdir(outputDir, { recursive: true });
for (const entry of await fs.readdir(outputDir, { withFileTypes: true })) {
  if (!entry.isFile()) continue;
  if (!/\.(png|json)$/i.test(entry.name)) continue;
  await fs.rm(path.join(outputDir, entry.name), { force: true });
}

let themes = [];
let browser;
let page;
const runtimeIssues = [];
const seenRuntimeIssues = new Set();
const results = [];
try {
  const { chromium } = loadAuditPlaywright(import.meta.url);
  themes = await fetchThemePalettes();
  browser = await chromium.launch({ headless: true, executablePath: browserExecutable });
  page = await browser.newPage({ viewport: { width: viewports[0].width, height: viewports[0].height } });
  page.on('console', (message) => {
    const text = message.text();
    if (['error', 'warning'].includes(message.type()) && !isIgnoredConsole(text)) {
      pushUnique(runtimeIssues, seenRuntimeIssues, { type: `console-${message.type()}`, detail: text });
    }
  });
  page.on('pageerror', (error) => {
    pushUnique(runtimeIssues, seenRuntimeIssues, { type: 'page-error', detail: error.message });
  });

  for (const viewport of viewports) {
    try {
      await page.setViewportSize({ width: viewport.width, height: viewport.height });
      const openDashboard = async () => {
        await page.goto(baseUrl, { waitUntil: 'networkidle', timeout: 30000 });
        await page.waitForSelector('.bi-shell, .loading-screen', { timeout: 15000 });
        if (!await page.locator('.canvas-frame').first().isVisible().catch(() => false)) {
          const dashboardNav = page.locator('.left-rail .rail-button[title="仪表盘"]').first();
          if (await dashboardNav.count()) await dashboardNav.click({ timeout: 8000 });
        }
        await page.waitForSelector('.canvas-frame', { timeout: 15000 });
        await page.waitForLoadState('networkidle');
        await page.waitForTimeout(750);
      };
      await openDashboard();
      for (const theme of themes) {
        await applyVisualTheme(page, theme, { baseUrl, scope: auditScope, openDashboard });
        await waitForColors(page);
        const issues = await withPageColorTools(page, async (colors) => [
          ...await page.evaluate(inspectThemePage, { theme, colors }),
          ...await collectInteractiveThemeIssues(page, theme, colors),
        ]);
        const screenshot = path.join(outputDir, `${viewport.name}-${theme.themeKey}-${theme.mode}.png`);
        await page.screenshot({ path: screenshot, fullPage: false });
        results.push({
          viewport: viewport.name,
          width: viewport.width,
          height: viewport.height,
          themeKey: theme.themeKey,
          name: theme.name,
          mode: theme.mode,
          issues,
          screenshot: path.relative(projectRoot, screenshot),
        });
      }
    } catch (error) {
      const screenshot = path.join(outputDir, `${viewport.name}-theme-boot-failure.png`);
      results.push({
        viewport: viewport.name,
        width: viewport.width,
        height: viewport.height,
        themeKey: 'theme-boot-failure',
        name: 'Theme boot failure',
        mode: 'runtime',
        issues: [
          { type: 'theme-boot-failure', detail: formatError(error) },
          ...runtimeIssues,
        ],
        ...await captureFailureScreenshot(page, screenshot, projectRoot),
      });
    }
  }
  if (runtimeIssues.length) {
    results.push({ themeKey: 'runtime', name: 'Runtime', mode: 'runtime', issues: runtimeIssues });
  }
} catch (error) {
  const type = page ? 'theme-audit-failure' : 'theme-boot-failure';
  results.push({
    themeKey: type,
    name: page ? 'Theme audit failure' : 'Theme boot failure',
    mode: 'runtime',
    issues: [{ type, detail: formatError(error) }],
  });
} finally {
  const issues = await closeVisualAuditResources({ browser });
  if (issues.length) results.push({ themeKey: 'theme-audit-failure', name: 'Theme audit failure', mode: 'runtime', issues });
}

await writeVisualAuditSummary(outputDir, baseUrl, {
  themeCount: themes.length,
  viewportCount: viewports.length,
  checkCount: themes.length * viewports.length,
}, results);
