import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';

const root = path.resolve(import.meta.dirname, '..', 'frontend');
const require = createRequire(path.join(root, 'package.json'));
const ts = require('typescript');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const read = relative => readFileSync(path.join(root, relative), 'utf8');
function compile(file, mocks = {}) {
  const mod = { exports: {} };
  const js = ts.transpileModule(read('src/' + file), {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  new Function('require', 'module', 'exports', js)(key => mocks[key] ?? require(key), mod, mod.exports);
  return mod.exports;
}
const mode = compile('InterfaceMode.tsx', {
  '@douyinfe/semi-ui/lib/es/toast': {}, '@douyinfe/semi-icons': { IconApps: () => null },
});
for (const [query, expected] of [['', 'classic'], ['?ui=unknown', 'classic'], ['?ui=classic', 'classic'],
  ['?area=views&view=pivot&ui=studio#test', 'studio']]) {
  assert.equal(mode.readInterfaceMode('http://fixture.test/' + query), expected);
}
assert.match(renderToStaticMarkup(React.createElement(mode.InterfaceSwitch)), /aria-pressed="true">Classic/);
const { SalesBridge } = compile('studio/SalesBridge.tsx');
const render = (values = {}, active = true) => renderToStaticMarkup(React.createElement(SalesBridge, {
  report: { review: { hasActivity: true, previousHasActivity: active },
    metrics: { grossSalesAmount: 0, netSalesAmount: -5, refundAmount: 5, ...values },
    previous: { metrics: { grossSalesAmount: 10, netSalesAmount: 8, refundAmount: 2 } } },
}));
assert.match(render(), /<svg/);
assert.doesNotMatch(render(), /NaN|Infinity/);
assert.doesNotMatch(render({ refundAmount: null }), /<svg/);
assert.doesNotMatch(render({ netSalesAmount: 10 }), /<svg/);
assert.doesNotMatch(render({}, false), /<svg/);
const assets = readdirSync(path.join(root, 'dist/assets'));
const html = read('dist/index.html');
const entry = html.match(/src="\.\/assets\/(index-[^"]+\.js)"/)?.[1];
assert.ok(entry, 'Single entry script missing');
const shell = read('dist/assets/' + entry);
assert.match(shell, /classic/);
assert.match(shell, /studio/);
const bundle = assets.filter(name => name.endsWith('.js')).map(name => read('dist/assets/' + name)).join('\n');
const lazyFeatures = ['vendor-grid', 'vendor-xyflow', 'AiAssistantPlanSections'];
for (const [name, ext] of [
  ['StudioSource', 'js'], ['StudioMatch', 'js'], ['StudioWorkflow', 'js'], ['StudioWorkflow', 'css'], ['skin', 'css'],
  ...lazyFeatures.map(feature => [feature, 'js']),
]) {
  const files = assets.filter(file => file.startsWith(name + '-') && file.endsWith('.' + ext));
  assert.equal(files.length, 1, 'Expected one chunk for ' + name);
  assert.ok(bundle.includes(files[0]), 'Unreferenced chunk ' + name);
  if (ext === 'css') assert.match(read('dist/assets/' + files[0]), /data-bi-ui/);
  if (ext === 'css' || lazyFeatures.includes(name)) {
    assert.ok(!html.includes(files[0]), 'The shared shell should not preload ' + files[0]);
  }
}
console.log(JSON.stringify({ ok: true, entry, modes: ['classic', 'studio'] }));
