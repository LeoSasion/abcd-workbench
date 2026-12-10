import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { lineNumberAt, readSourceFiles } from './lib/source_scan.mjs';
import { APP_STYLE_FILES, FRONTEND_STYLE_FILES } from './lib/frontend_styles.mjs';
import { assertFiniteBudgets } from './lib/regression_assertions.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');

const appStyleFiles = APP_STYLE_FILES;
const files = FRONTEND_STYLE_FILES;

const budgets = {
  importantTotal: Number(process.env.BI_CSS_IMPORTANT_TOTAL || 2075),
  importantStyles: Number(process.env.BI_CSS_IMPORTANT_STYLES || 1795),
  importantStylesBase: Number(process.env.BI_CSS_IMPORTANT_STYLES_BASE || 55),
  importantFoundationResponsive: Number(process.env.BI_CSS_IMPORTANT_FOUNDATION_RESPONSIVE || 7),
  importantControls: Number(process.env.BI_CSS_IMPORTANT_CONTROLS || 285),
  importantShell: Number(process.env.BI_CSS_IMPORTANT_SHELL || 997),
  importantShellLayout: Number(process.env.BI_CSS_IMPORTANT_SHELL_LAYOUT || 80),
  importantSettings: Number(process.env.BI_CSS_IMPORTANT_SETTINGS || 7),
  importantLlmSettings: Number(process.env.BI_CSS_IMPORTANT_LLM_SETTINGS || 0),
  importantDark: Number(process.env.BI_CSS_IMPORTANT_DARK || 335),
  importantRelationships: Number(process.env.BI_CSS_IMPORTANT_RELATIONSHIPS || 5),
  importantWorkspaces: Number(process.env.BI_CSS_IMPORTANT_WORKSPACES || 5),
  importantProduct: Number(process.env.BI_CSS_IMPORTANT_PRODUCT || 12),
  importantResponsive: Number(process.env.BI_CSS_IMPORTANT_RESPONSIVE || 25),
  importantGovernance: Number(process.env.BI_CSS_IMPORTANT_GOVERNANCE || 0),
  importantThemeFinal: Number(process.env.BI_CSS_IMPORTANT_THEME_FINAL || 280),
  zIndexMax: Number(process.env.BI_CSS_Z_INDEX_MAX || 1500),
  maxNonPillRadiusPx: Number(process.env.BI_CSS_MAX_NON_PILL_RADIUS_PX || 24),
  maxShadowPx: Number(process.env.BI_CSS_MAX_SHADOW_PX || 48),
  maxBackdropBlurPx: Number(process.env.BI_CSS_MAX_BACKDROP_BLUR_PX || 4),
};
assertFiniteBudgets(budgets);

function toPosix(relativePath) {
  return relativePath.replace(/\\/g, '/');
}

function lineRecords(file) {
  const fullPath = path.join(projectRoot, file);
  return fs.readFileSync(fullPath, 'utf8').split(/\r?\n/).map((text, index) => ({
    file,
    line: index + 1,
    text,
    trimmed: text.trim(),
  }));
}

function pxNumbers(value) {
  return [...value.matchAll(/(-?\d+(?:\.\d+)?)px\b/g)].map((match) => Number(match[1]));
}

const records = files.flatMap(lineRecords);
const findings = [];
const malformedPropertyCorrections = new Map([
  ['op', 'top'],
  ['ext-align', 'text-align'],
  ['ext-overflow', 'text-overflow'],
  ['ransition', 'transition'],
  ['ransform', 'transform'],
]);

function selectorContext(recordsForFile, index) {
  const parts = [];
  for (let cursor = index - 1; cursor >= 0 && parts.length < 8; cursor -= 1) {
    const text = recordsForFile[cursor].trimmed;
    if (!text) continue;
    parts.push(text);
    if (text.includes('{')) break;
  }
  return parts.reverse().join(' ');
}

const importantCounts = Object.fromEntries(files.map((file) => [file, 0]));
const recordsByFile = Map.groupBy
  ? Map.groupBy(records, (record) => record.file)
  : records.reduce((map, record) => {
    const list = map.get(record.file) ?? [];
    list.push(record);
    map.set(record.file, list);
    return map;
  }, new Map());

for (const record of records) {
  for (const [malformed, correction] of malformedPropertyCorrections) {
    const pattern = new RegExp(`(?:^|[;{])\\s*${malformed}\\s*:`);
    if (!pattern.test(record.text)) continue;
    findings.push({
      rule: 'malformed-css-property',
      file: record.file,
      line: record.line,
      detail: `replace ${malformed} with ${correction}`,
      text: record.trimmed,
    });
  }

  const importantMatches = record.text.match(/!important/g);
  if (importantMatches) importantCounts[record.file] += importantMatches.length;

  const zIndexMatch = record.trimmed.match(/^z-index\s*:\s*(-?\d+)\s*;/);
  if (zIndexMatch) {
    const value = Number(zIndexMatch[1]);
    if (value > budgets.zIndexMax) {
      findings.push({
        rule: 'z-index-max',
        file: record.file,
        line: record.line,
        detail: `z-index ${value} exceeds ${budgets.zIndexMax}`,
        text: record.trimmed,
      });
    }
  }

  const radiusMatch = record.trimmed.match(/^border-radius\s*:\s*([^;]+);/);
  if (radiusMatch) {
    const unsafeRadius = pxNumbers(radiusMatch[1]).find((value) => (
      value > budgets.maxNonPillRadiusPx && value < 900
    ));
    if (unsafeRadius !== undefined) {
      findings.push({
        rule: 'border-radius-max',
        file: record.file,
        line: record.line,
        detail: `non-pill radius ${unsafeRadius}px exceeds ${budgets.maxNonPillRadiusPx}px`,
        text: record.trimmed,
      });
    }
  }

  const shadowMatch = record.trimmed.match(/^box-shadow\s*:\s*([^;]+);/);
  if (shadowMatch) {
    const unsafeShadowPx = pxNumbers(shadowMatch[1]).find((value) => Math.abs(value) > budgets.maxShadowPx);
    if (unsafeShadowPx !== undefined) {
      findings.push({
        rule: 'box-shadow-size',
        file: record.file,
        line: record.line,
        detail: `box-shadow length ${unsafeShadowPx}px exceeds ${budgets.maxShadowPx}px`,
        text: record.trimmed,
      });
    }
  }

  const backdropMatch = record.trimmed.match(/^backdrop-filter\s*:\s*([^;]+);/);
  if (backdropMatch && !/\bnone\b/.test(backdropMatch[1])) {
    const blurMatch = backdropMatch[1].match(/blur\((\d+(?:\.\d+)?)px\)/);
    const blur = blurMatch ? Number(blurMatch[1]) : Infinity;
    if (blur > budgets.maxBackdropBlurPx) {
      findings.push({
        rule: 'backdrop-filter-blur',
        file: record.file,
        line: record.line,
        detail: `backdrop blur ${Number.isFinite(blur) ? `${blur}px` : 'unknown'} exceeds ${budgets.maxBackdropBlurPx}px`,
        text: record.trimmed,
      });
    }
  }

  if (/^border-(?:left|right)\s*:\s*(?:[2-9]|\d{2,})px\s+solid\b/.test(record.trimmed)) {
    const context = selectorContext(recordsByFile.get(record.file) ?? [], (recordsByFile.get(record.file) ?? []).indexOf(record));
    const isStructuralGlyph = /(?:panel-toggle-glyph|react-resizable-handle::after)/.test(context);
    if (isStructuralGlyph) continue;
    findings.push({
      rule: 'side-stripe-border',
      file: record.file,
      line: record.line,
      detail: 'avoid side-stripe borders wider than 1px',
      text: record.trimmed,
    });
  }

  if (/repeating-linear-gradient\(/.test(record.trimmed)) {
    findings.push({
      rule: 'repeating-linear-gradient',
      file: record.file,
      line: record.line,
      detail: 'avoid decorative repeating stripe gradients',
      text: record.trimmed,
    });
  }

  if (/background-clip\s*:\s*text/.test(record.trimmed)) {
    findings.push({
      rule: 'gradient-text',
      file: record.file,
      line: record.line,
      detail: 'avoid gradient text effects in product UI',
      text: record.trimmed,
    });
  }
}

const importantTotal = Object.values(importantCounts).reduce((sum, count) => sum + count, 0);
const importantAppStyles = appStyleFiles.reduce((sum, file) => sum + importantCounts[file], 0);
if (importantTotal > budgets.importantTotal) {
  findings.push({
    rule: 'important-total-budget',
    detail: `!important count ${importantTotal} exceeds ${budgets.importantTotal}`,
  });
}
if (importantAppStyles > budgets.importantStyles) {
  findings.push({
    rule: 'important-styles-budget',
    detail: `application style !important count ${importantAppStyles} exceeds ${budgets.importantStyles}`,
  });
}
const importantFileBudgets = [
  ['frontend/src/styles.css', 'importantStylesBase'],
  ['frontend/src/styles-foundation-responsive.css', 'importantFoundationResponsive'],
  ['frontend/src/styles-controls.css', 'importantControls'],
  ['frontend/src/styles-shell.css', 'importantShell'],
  ['frontend/src/styles-shell-layout.css', 'importantShellLayout'],
  ['frontend/src/styles-settings.css', 'importantSettings'],
  ['frontend/src/styles-llm-settings.css', 'importantLlmSettings'],
  ['frontend/src/styles-dark.css', 'importantDark'],
  ['frontend/src/styles-relationships.css', 'importantRelationships'],
  ['frontend/src/styles-workspaces.css', 'importantWorkspaces'],
  ['frontend/src/styles-product.css', 'importantProduct'],
  ['frontend/src/styles-responsive.css', 'importantResponsive'],
  ['frontend/src/styles-governance.css', 'importantGovernance'],
];
importantFileBudgets.forEach(([file, budgetName]) => {
  if (importantCounts[file] <= budgets[budgetName]) return;
  findings.push({
    rule: 'important-file-budget',
    file,
    detail: `${file} !important count ${importantCounts[file]} exceeds ${budgets[budgetName]}`,
  });
});
if (importantCounts['frontend/src/theme-final.css'] > budgets.importantThemeFinal) {
  findings.push({
    rule: 'important-theme-final-budget',
    detail: `theme-final.css !important count ${importantCounts['frontend/src/theme-final.css']} exceeds ${budgets.importantThemeFinal}`,
  });
}

const codeEditorSensitiveProperties = /(?:^|[;{])\s*(?:background(?:-color)?|border-radius|box-shadow|min-height|padding|font)\s*:/m;
for (const file of ['frontend/src/styles-controls.css', 'frontend/src/styles-shell.css']) {
  const text = fs.readFileSync(path.join(projectRoot, file), 'utf8');
  for (const match of text.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const selector = match[1];
    const declarations = match[2];
    if (!codeEditorSensitiveProperties.test(declarations)) continue;
    const genericTextareaSelectors = selector.split(',').map((value) => value.trim()).filter((value) => (
      /(?:\.bi-shell|\.semi-sidesheet|\.semi-modal) textarea/.test(value)
      && !value.includes(':not(.config-code-textarea)')
      && !value.includes('[data-bi-theme-mode="dark"]')
    ));
    if (genericTextareaSelectors.length === 0) continue;
    findings.push({
      rule: 'config-code-textarea-cascade',
      file,
      detail: 'generic textarea presentation rules must exclude .config-code-textarea',
      selectors: genericTextareaSelectors,
    });
  }
}

for (const { relativeFile, source } of readSourceFiles(undefined, new Set(['.ts', '.tsx', '.css']))) {
  for (const className of ['modal-danger-action', 'modal-warning-action']) {
    const index = source.indexOf(className);
    if (index === -1) continue;
    findings.push({
      rule: 'parallel-modal-action-class',
      file: relativeFile,
      line: lineNumberAt(source, index),
      detail: `${className} duplicates the Button type and theme contract`,
    });
  }
}

const controlsStyleText = fs.readFileSync(path.join(projectRoot, 'frontend/src/styles-controls.css'), 'utf8');
const shellStyleText = fs.readFileSync(path.join(projectRoot, 'frontend/src/styles-shell.css'), 'utf8');
if (controlsStyleText.includes('asset-item-actions')) {
  findings.push({
    rule: 'asset-action-style-ownership',
    file: 'frontend/src/styles-controls.css',
    detail: 'asset item action controls belong to styles-shell.css only',
  });
}
if (!shellStyleText.includes('.bi-shell .asset-panel .asset-list .asset-item .asset-item-actions > button')) {
  findings.push({
    rule: 'asset-action-style-ownership',
    file: 'frontend/src/styles-shell.css',
    detail: 'missing the canonical asset item action control block',
  });
}

const payload = {
  ok: findings.length === 0,
  files,
  budgets,
  counts: {
    importantTotal,
    importantAppStyles,
    importantByFile: importantCounts,
    malformedPropertyChecks: malformedPropertyCorrections.size,
  },
  findings,
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
