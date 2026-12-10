import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const sourceRoot = path.join(projectRoot, 'frontend', 'src');
const frontendIndexPath = path.join(projectRoot, 'frontend', 'index.html');
const extensions = new Set(['.css', '.ts', '.tsx', '.html']);
const cssColorValuePattern = /#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)|\b(?:white|black|transparent)\b/g;
const tsColorPattern = /#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)|color=["'](?:blue|cyan|green|red|orange|purple|grey|gray|light-blue)["']|['"](?:blue|cyan|green|red|orange|purple|grey|gray|light-blue)['"]/g;
const cssColorProperties = /^(?:color|background|background-color|background-image|border|border-color|border-top|border-right|border-bottom|border-left|border-top-color|border-right-color|border-bottom-color|border-left-color|box-shadow|outline|outline-color|fill|stroke|scrollbar-color|-webkit-text-fill-color)\b/;
const tokenDeclaration = /^--(?:bi|semi|theme)-/;

function walk(dir, result = []) {
  for (const name of fs.readdirSync(dir)) {
    const fullPath = path.join(dir, name);
    const stat = fs.statSync(fullPath);
    if (stat.isDirectory()) walk(fullPath, result);
    else if (extensions.has(path.extname(fullPath))) result.push(fullPath);
  }
  return result;
}

function bucketCssLine(line, file) {
  const trimmed = line.trim();
  const declaration = trimmed.split(':', 1)[0]?.trim() ?? '';
  if (tokenDeclaration.test(trimmed)) return 'theme-token';
  if (!cssColorProperties.test(declaration)) return null;
  if (/var\(--|color-mix\(|readCssToken\(/.test(trimmed)) return 'theme-aware';
  if (/transparent/.test(trimmed) && !/(#[0-9a-fA-F]|rgba?\(|hsla?\(|\bwhite\b|\bblack\b)/.test(trimmed.replace(/\btransparent\b/g, ''))) return 'transparent';
  if (/#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(|\bwhite\b|\bblack\b/.test(trimmed)) {
    return file.endsWith('theme-final.css') ? 'final-theme-hardcode' : 'component-hardcode';
  }
  return null;
}

function bucketTsLine(line) {
  if (/readableSolidColor|hexToRgb\('#FFFFFF'\)|hexToRgb\('#001F24'\)|contrastRatio\(text,/.test(line)) return 'theme-aware';
  if (/readCssToken\(|themeEditor\.tokens|tokens\.|tokens\[|THEME_|HEX|Palette|palette|semantic|color:\s*['"]/.test(line)) return 'theme-token';
  if (/color=["'](?:green|red|orange|grey|gray)["']|['"](?:green|red|orange|grey|gray)['"]/.test(line)) return 'semantic-tag';
  if (/color=["'](?:blue|cyan|purple|light-blue)["']|['"](?:blue|cyan|purple|light-blue)['"]/.test(line)) return 'semi-tag-color-prop';
  return 'component-hardcode';
}

function bucketHtmlLine(line) {
  const trimmed = line.trim();
  if (
    trimmed === '<html lang="zh-CN" style="background:#F5F8FB;color:#172033;color-scheme:light">'
    || trimmed === '<body style="background:var(--bi-bg, #F5F8FB);color:var(--bi-text, #172033)">'
  ) {
    return 'theme-aware';
  }
  if (/^(?:bg|surface|panel|soft|selected|border|text|muted|primary|primaryHover|railActive|railTop|railMid|railBottom): '#[0-9A-Fa-f]{6}',?$/.test(trimmed)) {
    return 'theme-token';
  }
  if (/--(?:bi|semi|theme)-|biThemeBootstrap|dataset\.biTheme|root\.style\.colorScheme|root\.style\.setProperty/.test(trimmed)) {
    return 'theme-aware';
  }
  if (/readableSolidColor|hexToRgb\('#FFFFFF'\)|hexToRgb\('#001F24'\)|\bblack\b/.test(trimmed)) {
    return 'theme-aware';
  }
  if (/transparent/.test(trimmed) && !/(#[0-9a-fA-F]|rgba?\(|hsla?\(|\bwhite\b|\bblack\b)/.test(trimmed.replace(/\btransparent\b/g, ''))) {
    return 'transparent';
  }
  if (/#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(|\bwhite\b|\bblack\b/.test(trimmed)) {
    return 'component-hardcode';
  }
  return null;
}

const filesToScan = [
  ...walk(sourceRoot),
  frontendIndexPath,
].filter((file, index, list) => file && fs.existsSync(file) && list.indexOf(file) === index);
if (!filesToScan.includes(frontendIndexPath)) {
  throw new Error('frontend/index.html must be included in the hardcoded color audit.');
}

const records = [];
for (const file of filesToScan) {
  const rel = path.relative(projectRoot, file).replace(/\\/g, '/');
  const lines = fs.readFileSync(file, 'utf8').split(/\r?\n/);
  const isCss = file.endsWith('.css');
  const isHtml = file.endsWith('.html');
  let activeCssColorDeclaration = false;
  lines.forEach((line, index) => {
    const matches = isCss || isHtml
      ? line.match(cssColorValuePattern)
      : line.match(tsColorPattern);
    if (isCss) {
      const trimmed = line.trim();
      const declaration = trimmed.split(':', 1)[0]?.trim() ?? '';
      if (tokenDeclaration.test(trimmed)) {
        activeCssColorDeclaration = false;
      } else if (cssColorProperties.test(declaration)) {
        activeCssColorDeclaration = !trimmed.endsWith(';');
      }
    }
    const closesActiveCssColorDeclaration = isCss && activeCssColorDeclaration && line.trim().endsWith(';');
    if (!matches) {
      if (closesActiveCssColorDeclaration) activeCssColorDeclaration = false;
      return;
    }
    let bucket = isCss ? bucketCssLine(line, rel) : isHtml ? bucketHtmlLine(line) : bucketTsLine(line);
    if (isCss && !bucket && activeCssColorDeclaration) {
      if (/var\(--|color-mix\(/.test(line)) bucket = 'theme-aware';
      else if (/transparent/.test(line) && !/(#[0-9a-fA-F]|rgba?\(|hsla?\(|\bwhite\b|\bblack\b)/.test(line.replace(/\btransparent\b/g, ''))) bucket = 'transparent';
      else if (/#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(|\bwhite\b|\bblack\b/.test(line)) {
        bucket = rel.endsWith('theme-final.css') ? 'final-theme-hardcode' : 'component-hardcode';
      }
    }
    if (!bucket) return;
    records.push({
      bucket,
      file: rel,
      line: index + 1,
      matches,
      text: line.trim(),
    });
    if (closesActiveCssColorDeclaration) activeCssColorDeclaration = false;
  });
}

const buckets = records.reduce((acc, item) => {
  acc[item.bucket] = (acc[item.bucket] ?? 0) + item.matches.length;
  return acc;
}, {});
const byFile = records.reduce((acc, item) => {
  acc[item.file] = (acc[item.file] ?? 0) + item.matches.length;
  return acc;
}, {});
const highRisk = records.filter((item) => ['component-hardcode', 'semi-tag-color-prop'].includes(item.bucket));
const payload = {
  ok: highRisk.length === 0,
  scannedAt: new Date().toISOString(),
  filesScanned: filesToScan.length,
  scannedPaths: filesToScan.map((file) => path.relative(projectRoot, file).replace(/\\/g, '/')),
  totalMatches: records.reduce((sum, item) => sum + item.matches.length, 0),
  buckets,
  byFile,
  highRiskCount: highRisk.length,
  highRiskSamples: highRisk.slice(0, 120),
};

console.log(JSON.stringify(payload, null, 2));
process.exit(payload.ok ? 0 : 1);
