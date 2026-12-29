// Run against a disposable, seeded local workspace only. The optional seeded path writes only in a test copy.
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { checkReviewStudy } from './lib/review_study_checks.mjs';
import { checkHandoffStudy } from './lib/handoff_study_checks.mjs';
import { checkReviewEvidence } from './lib/review_evidence_checks.mjs';

const base = process.env.UI_AUDIT_URL ?? '';
assert.ok(/^http:\/\/127\.0\.0\.1:[1-6]\d{4}$/.test(base) && Number(new URL(base).port) >= 10000
  && process.argv.includes('--synthetic'), 'Supply --synthetic and UI_AUDIT_URL=http://127.0.0.1:<temporary port>');
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const output = await fs.mkdtemp(path.resolve(import.meta.dirname, '../tmp/dual-ui-'));
const executablePath = process.env.UI_AUDIT_BROWSER || ['C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(existsSync);
// Only check_dual_ui.py creates the synthetic fixture for these write paths.
const seeded = process.argv.includes('--seeded-check');
if (seeded) {
  const root = path.resolve(import.meta.dirname, '..');
  assert.equal(root, process.env.ABCD_ISOLATED_REGRESSION_ROOT);
  assert.match(path.basename(root), /^reg-[a-z0-9_-]+$/);
  assert.equal(path.basename(path.dirname(root)), 'tmp');
}
async function checkDialogWidth(page, selector) {
  const original = page.viewportSize();
  try {
    for (const size of [{ width: 390, height: 844 }, { width: 600, height: 400 }]) {
      await page.setViewportSize(size);
      await page.waitForFunction(() => {
        const box = document.getElementById('bi-viewport-canvas').getBoundingClientRect();
        return Math.abs(box.right - innerWidth) <= 1 && Math.abs(box.bottom - innerHeight) <= 1;
      });
      const state = await page.locator(selector).evaluate(dialog => {
        const body = dialog.querySelector('.app-modal-body');
        const box = dialog.getBoundingClientRect();
        const clipped = [...dialog.querySelectorAll('button, select, label')].some(el => {
          const rect = el.getBoundingClientRect();
          return rect.width && (rect.left < box.left - 1 || rect.right > box.right + 1);
        });
        return { overflow: body.scrollWidth - body.clientWidth, clipped };
      });
      assert.ok(state.overflow <= 1 && !state.clipped, selector + ' clipped at ' + size.width + 'px');
    }
  } finally {
    await page.setViewportSize(original);
    await page.waitForFunction(() => document.documentElement.dataset.biViewportMode === 'responsive');
  }
}
async function checkActions(page, title, mode, classic) {
  const button = name => page.getByRole('button', { name, exact: true }).first();
  async function download(name, include) {
    const [file] = await Promise.all([page.waitForEvent('download'), button(name).click()]);
    const body = await fs.readFile(await file.path(), 'utf8');
    assert.ok(body.includes(include), 'CSV should identify the selected template or follow-up status');
    assert.doesNotMatch(body, /token|ticket|\b[a-f0-9]{64}\b/i);
    await file.delete();
  }
  if (title === '仪表盘') {
    const cards = page.locator('.layout-widget-shell .widget-card');
    await cards.first().waitFor();
    if (mode === 'classic') {
      // Only the isolated template fixture starts with a single, unfiltered widget.
      assert.equal(await cards.count(), 1);
      assert.equal(await cards.first().locator('h3').innerText(), '金额');
      await button('编辑').click();
      await cards.first().hover();
      await button('复制：金额').click();
      await cards.nth(1).waitFor();
      await button('保存改动').click();
      await button('当前已保存').waitFor();
    }
    // Studio loads independently and must receive the saved copy from Classic.
    await cards.nth(1).waitFor();
    assert.equal(await cards.count(), 2);
    assert.equal(await cards.nth(1).locator('h3').innerText(), '金额 - 副本');
  }
  if (title === '工作流') {
    await page.getByRole('button', { name: /^日常复盘/ }).first().click();
    if (mode === 'classic') {
      await button('保存方案').click();
      await button('确认保存并计算').click();
    }
    const action = mode === 'classic' ? '登记跟进' : '结束跟进';
    await button(action).waitFor();
    await page.locator('.dc-cards button').first().click();
    await page.getByRole('table', { name: '变化线索' }).waitFor();
    await button('按店铺').click();
    await page.screenshot({ path: path.join(output, mode + '-经营跟进.png') });
    await checkDialogWidth(page, '.apparel-report');
    const bench = classic.locator('.daily-workbench');
    if (mode === 'studio') {
      // A different tab keeps its pending summary. Close the task in Studio
      // before switching plans, with the original bindings and counts intact.
      await classic.locator('.left-rail .rail-button[title="工作流"]').click();
      await classic.getByRole('button', { name: /^日常复盘/ }).first().click();
      const daily = classic.getByRole('dialog', { name: '日常复盘' });
      await daily.getByRole('button', { name: '结束跟进', exact: true }).first().waitFor();
      await daily.getByRole('button', { name: '关闭', exact: true }).first().click();
      await bench.getByText(/待处理 .* 1|待处理 1/).waitFor();
    }
    await button(action).click();
    await button('确认' + action).click();
    if (mode === 'classic') {
      // A pending task reloads from the server so the next action has a fresh ticket.
      const pending = page.locator('.rf-entry').filter({hasText:'仅待办'}).filter({has:page.getByRole('button', {name:'结束跟进'})});
      await pending.waitFor();
      assert.equal(await pending.count(), 1);
      await download('导出跟进清单', '跟进中');
    } else {
      await page.locator('.rf-list p[role="status"]').waitFor();
      await download('导出跟进清单', '已结束');
      await classic.evaluate(() => window.dispatchEvent(new Event('focus')));
      await bench.getByText(/数据、日期或方案需重新核对/).waitFor();
      assert.equal(await bench.getByRole('table').count(), 0);
      assert.equal(await bench.getByText(/待处理 /).count(), 0);
    }
    await button('调整方案').click();
    await page.getByLabel('业务来源').selectOption('platform');
    const started = Date.now();
    await button('生成复盘').click();
    await page.locator('.dc-cards button').filter({ hasText: '提交子订单' }).click();
    await button('按主播').click();
    const evidence = page.getByRole('table', { name: '变化线索' });
    await evidence.waitFor();
    console.log(JSON.stringify({ mode, platformDrillMs: Date.now() - started }));
    assert.match(await evidence.innerText(), /甲|乙/);
    await page.screenshot({ path: path.join(output, mode + '-平台复盘.png') });
    await checkDialogWidth(page, '.apparel-report');
    await checkReviewEvidence(page, mode, output, checkDialogWidth);
    await download('导出复盘 CSV', '成功退款商品额');
    await button('全量经营核对').click();
    await button('开始核对').click();
    await button('退款归因').click();
    await page.locator('.trade-review').getByRole('button', { name:'关闭', exact:true }).first().click();
    await page.locator('.trade-review').waitFor({ state:'hidden' });
    if (mode === 'studio') {
      await button('更新方案').click();
      await button('确认保存并计算').click();
      const picker = page.getByLabel('经营方法文件');
      const preview = obj => picker.setInputFiles({ name: 'method.json', mimeType: 'application/json',
        buffer: Buffer.from(JSON.stringify(obj)) });
      const method = { format: 'abcd-method-v1', source: 'platform', days: 1, metric: 'orderLines', method: 'listing' };
      await preview({ ...method, shop: 'other' });
      await page.getByText(/请选择 4 KB/).waitFor();
      await preview({ ...method, days: 7 });
      await page.getByText(/未匹配到可用建议/).waitFor();
      await preview(method);
      await page.getByText(/已匹配本店/).waitFor();
      assert.equal(await page.getByLabel('今日行动').inputValue(), 'listing');
      await button('确认登记跟进').click();
      await page.locator('.rf-list p[role="status"]').waitFor();
      await button('重新计算').click();
      await button('结束跟进').waitFor();
      assert.match(await page.locator('.rf-entry').first().innerText(), /调整商品上架时段/);
    }
    await page.locator('.apparel-report').getByRole('button', { name: '关闭', exact: true }).first().click();
    await page.locator('.apparel-report').waitFor({ state: 'hidden' });
    // The shortcut uses the available tables without loading the saved three- or seven-table plan.
    const question = mode === 'classic' ? '订单量怎么变了？' : '哪些商品在退款？';
    await button(question).click();
    await page.locator('.apparel-report [aria-label="分析范围"]').waitFor();
    assert.equal(await page.getByLabel('业务来源').inputValue(), mode === 'classic' ? 'orders' : 'pair');
    await button('生成复盘').click();
    await page.getByRole('table', { name: '变化线索' }).waitFor();
    assert.equal(await page.locator('.dc-cards button').count(), mode === 'classic' ? 1 : 2);
    assert.equal(await page.getByRole('button', { name: /^(保存方案|更新方案|登记跟进)$/ }).count(), 0);
    await page.locator('.apparel-report').getByRole('button', { name: '关闭', exact: true }).first().click();
    await page.locator('.apparel-report').waitFor({ state: 'hidden' });
  }
  if (title === '数据源') {
    await button('业务模板').click();
    const pack = mode === 'studio';
    if (pack) await page.locator('.bt-options select').last().selectOption('1');
    await button('预演并核对').click();
    await page.locator('.bt-matrix tbody tr').first().waitFor();
    assert.equal(await page.locator('.bt-matrix tbody tr').count(), pack ? 2 : 4);
    await page.screenshot({ path: path.join(output, mode + '-模板核对.png') });
    await checkDialogWidth(page, '.business-template');
    await page.getByRole('checkbox', { name: '只看待核对项' }).check();
    await download('导出核对清单', pack ? '经验包 v1' : '当前配置');
    await button('重新选择').click();
    await page.locator('.business-template').getByRole('button', { name: '取消' }).click();
    await page.locator('.business-template').waitFor({ state: 'hidden' });
  }
}
const browser = await chromium.launch({ headless: true, executablePath, args: ['--disable-background-networking'] });
const errors = [];
const targets = { 工作流: '.workflow-workspace', 数据源: '.source-page-header', 视图: '.view-workspace', 建模: '.connector-workspace',
  任务: '.jobs-workspace', 仪表盘: '.canvas-frame' };
try {
  const context = await browser.newContext({ viewport: { width: 1980, height: 1080 }, locale: 'zh-CN', serviceWorkers: 'block' });
  await context.route('**/*', route => route.request().url().startsWith(base + '/') ? route.continue() : route.abort());
  const classic = await context.newPage();
  const studio = await context.newPage();
  async function waitMode(page, mode) {
    await page.locator('html[data-bi-ui="' + mode + '"]').waitFor();
  }
  async function switchTo(page, mode) {
    const before = new URL(page.url());
    await page.locator('.bi-topbar .topbar-more-menu summary').click();
    await page.locator('.interface-switch').click();
    await waitMode(page, mode);
    before.searchParams.set('ui', mode);
    assert.equal(page.url(), before.href, 'Changing interface must keep route and selected asset');
  }
  for (const [page, mode] of [[classic, 'classic'], [studio, 'studio']]) {
    const sourceRequests = [];
    page.on('request', request => {
      const route = new URL(request.url()).pathname;
      if (/^\/api\/(?:table-query|field-profiles\/|field-checks)/.test(route)) sourceRequests.push(route);
    });
    page.setDefaultTimeout(15000);
    page.on('pageerror', e => errors.push(e.message));
    page.on('response', r => { if (r.status() >= 400 && r.url().includes('/assets/')) errors.push(r.url()); });
    await page.goto(base + (mode === 'studio' ? '/?ui=studio' : '/'));
    await waitMode(page, mode);
    for (const [title, selector] of Object.entries(targets)) {
      if (title === '数据源') sourceRequests.length = 0;
      await page.locator('.left-rail .rail-button[title="' + title + '"]').click();
      await page.locator(selector).first().waitFor();
      if (title === '数据源') {
        const rows = page.locator('.source-quality-field-row');
        await rows.first().waitFor();
        await rows.last().click();
        await rows.first().click();
        const search = page.getByRole('searchbox', { name: '搜索字段', exact: true });
        await search.fill('不存在的测试列');
        await page.locator('.src-no-fields').first().waitFor();
        await search.fill('');
        await page.getByRole('button', { name: '检查样本', exact: true }).click();
        await page.locator('.src-result').waitFor();
        await page.getByRole('button', { name: '切换到全表范围', exact: true }).click();
        await page.getByRole('button', { name: '核对范围', exact: true }).click();
        await page.getByRole('button', { name: '返回调整', exact: true }).click();
        assert.deepEqual(sourceRequests, [], 'Fields, samples and confirmations must not query the database');
        await page.locator('.src-tabs button').filter({ hasText: '关联影响' }).click();
        await page.locator('.src-ledger').waitFor();
        await page.locator('.src-tabs button').filter({ hasText: '字段与质量' }).click();
        if (mode === 'studio') {
          await page.getByRole('button', { name: '抽查原表', exact: true }).click();
          await page.locator('.su-table tbody td').first().waitFor();
          assert.deepEqual(sourceRequests, ['/api/table-query']);
          await page.getByRole('button', { name: '返回字段', exact: true }).click();
          await rows.first().waitFor();
        }
      }
      if (title === '工作流' && mode === 'studio') await page.locator('.su-flow').waitFor();
      await waitMode(page, mode);
      await page.screenshot({ path: path.join(output, mode + '-' + title + '.png') });
      if (seeded) {
        try { await checkActions(page, title, mode, classic); }
        catch (error) {
          await page.screenshot({ path: path.join(output, 'failure.png') });
          console.error(output, (await page.locator('[role="dialog"]').first().innerText({ timeout: 800 }).catch(() => '')).slice(0, 350));
          throw error;
        }
      }
    }
  }
  await studio.getByRole('button', { name: '编辑', exact: true }).first().click();
  const jump = studio.locator('.su-jump');
  await jump.selectOption({ index: 1 });
  const field = studio.locator('.inspector-section').filter({ hasText: '基础属性' }).locator('input').first();
  const draft = '仅在隔离测试中保留的未保存标题';
  await field.fill(draft);
  await field.blur();
  for (const mode of ['classic', 'studio']) {
    await switchTo(studio, mode);
    assert.equal(await field.inputValue(), draft);
    assert.equal(await jump.count(), Number(mode === 'studio'));
    await waitMode(classic, 'classic');
  }
  assert.deepEqual(errors, []);
  if (seeded) {
    await checkReviewStudy(browser);
    await checkHandoffStudy(browser);
  }
  const screens = (await fs.readdir(output)).filter(name => name.endsWith('.png')).length;
  assert.equal(screens, seeded ? 22 : 12);
  console.log(JSON.stringify({ ok: true, screens, seeded, handoffStudy: seeded, draftPreserved: true, output }));
} finally {
  await browser.close();
}
