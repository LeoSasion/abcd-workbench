import fs from 'fs';
import path from 'path';
import { createRequire } from 'module';
import { fileURLToPath } from 'url';
import { APP_STYLE_FILES } from './lib/frontend_styles.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const projectRoot = path.resolve(__dirname, '..');
const require = createRequire(path.join(projectRoot, 'frontend', 'package.json'));
const postcss = require('postcss');
const minRules = Number(process.env.BI_CSS_DOMAIN_MIN_RULES || 8);
const verbose = process.argv.includes('--verbose');

const domainMatchers = [
  ['settings', /(?:theme-manager|theme-card|theme-option|settings-|setting-)/],
  ['relationships', /(?:relationship-|relation-|join-|graph-|model-canvas|field-mapping)/],
  ['workspaces', /(?:workspace-|sandbox-|recycle-bin|member-manager)/],
  ['dashboard', /(?:dashboard-|widget-|global-filter|quick-filter|drilldown|version-panel)/],
  ['agent', /(?:agent-|assistant-|ai-action|analysis-plan|match-object)/],
  ['source', /(?:source-|table-|import-|asset-|field-profile|view-)/],
  ['shell', /(?:bi-shell|bi-topbar|nav-rail|rail-|panel-toggle|app-shell)/],
  ['controls', /(?:semi-|button|input|select|checkbox|radio|switch|textarea|form-)/],
];

function toPosix(value) {
  return value.replaceAll('\\', '/');
}

function selectorDomains(selector) {
  const normalized = selector.toLowerCase();
  return domainMatchers
    .filter(([, pattern]) => pattern.test(normalized))
    .map(([domain]) => domain);
}

function nodeDomains(node) {
  const domains = new Set();
  if (node.type === 'rule') selectorDomains(node.selector).forEach((domain) => domains.add(domain));
  if (node.type === 'atrule') {
    node.walkRules((rule) => selectorDomains(rule.selector).forEach((domain) => domains.add(domain)));
  }
  return [...domains].sort();
}

function ruleCount(node) {
  if (node.type === 'rule') return 1;
  let count = 0;
  if (node.type === 'atrule') node.walkRules(() => { count += 1; });
  return count;
}

function collectRuns(stylesheet) {
  const runs = [];
  let current;
  const flush = () => {
    if (current && current.rules >= minRules) runs.push(current);
    current = undefined;
  };
  stylesheet.root.nodes.forEach((node) => {
    const domains = nodeDomains(node);
    const domain = domains.length === 1 ? domains[0] : undefined;
    const rules = ruleCount(node);
    if (!domain || rules === 0) {
      flush();
      return;
    }
    if (!current || current.domain !== domain) {
      flush();
      current = {
        domain,
        startLine: node.source?.start?.line ?? 0,
        endLine: node.source?.end?.line ?? 0,
        rootNodes: 1,
        rules,
      };
      return;
    }
    current.endLine = node.source?.end?.line ?? current.endLine;
    current.rootNodes += 1;
    current.rules += rules;
  });
  flush();
  return runs;
}

const selectorOwners = new Map();
const stylesheets = APP_STYLE_FILES.map((relativeFile, order) => {
  const file = path.join(projectRoot, relativeFile);
  const source = fs.readFileSync(file, 'utf8');
  const root = postcss.parse(source, { from: file });
  const stylesheet = { relativeFile, file, order, source, root };
  root.walkRules((rule) => {
    rule.selectors.forEach((selector) => {
      const normalized = selector.replace(/\s+/g, ' ').trim();
      const owners = selectorOwners.get(normalized) ?? [];
      owners.push({
        file: relativeFile,
        line: rule.source?.start?.line ?? 0,
        context: rule.parent?.type === 'atrule' ? `@${rule.parent.name} ${rule.parent.params}` : 'root',
      });
      selectorOwners.set(normalized, owners);
    });
  });
  return stylesheet;
});

const crossFileSelectors = [...selectorOwners.entries()]
  .map(([selector, owners]) => ({ selector, owners }))
  .filter(({ owners }) => new Set(owners.map((owner) => owner.file)).size > 1)
  .sort((left, right) => right.owners.length - left.owners.length || left.selector.localeCompare(right.selector));

function summarizeSelectorCollision({ selector, owners }) {
  return {
    selector,
    ownerCount: owners.length,
    files: [...new Set(owners.map((owner) => owner.file))],
    firstLocations: owners.slice(0, 3).map((owner) => `${owner.file}:${owner.line}`),
  };
}

const mixedDomainRules = [];
stylesheets.forEach((stylesheet) => {
  stylesheet.root.walkRules((rule) => {
    const domains = selectorDomains(rule.selector);
    if (domains.length < 2) return;
    mixedDomainRules.push({
      file: stylesheet.relativeFile,
      line: rule.source?.start?.line ?? 0,
      domains,
      selector: rule.selector.replace(/\s+/g, ' ').trim(),
    });
  });
});

const payload = {
  ok: true,
  importOrder: APP_STYLE_FILES,
  thresholds: { minRules },
  files: stylesheets.map((stylesheet) => ({
    file: stylesheet.relativeFile,
    bytes: Buffer.byteLength(stylesheet.source),
    lines: stylesheet.source.split(/\r?\n/).length,
    rules: (() => {
      let count = 0;
      stylesheet.root.walkRules(() => { count += 1; });
      return count;
    })(),
    candidateRuns: collectRuns(stylesheet),
  })),
  crossFileSelectors: {
    count: crossFileSelectors.length,
    sample: verbose
      ? crossFileSelectors
      : crossFileSelectors.slice(0, 8).map(summarizeSelectorCollision),
  },
  mixedDomainRules: {
    count: mixedDomainRules.length,
    sample: (verbose ? mixedDomainRules : mixedDomainRules.slice(0, 8)),
  },
};

console.log(JSON.stringify(payload, null, 2));
