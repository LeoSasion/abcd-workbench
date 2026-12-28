// Invoked by check_daily_workflow.py on a fresh isolated HTTP fixture and synthetic CSVs only.
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = path.resolve(import.meta.dirname, '../..');
assert.equal(root, process.env.ABCD_ISOLATED_REGRESSION_ROOT);
assert.match(path.basename(root), /^reg-[a-z0-9_]{8}$/);
assert.equal(path.basename(path.dirname(root)), 'tmp');
const base = process.env.UI_AUDIT_URL;
assert.match(base, /^http:\/\/127\.0\.0\.1:[1-6]\d{4}$/);
const index = Number(process.argv[2]);
const scenario = process.argv[4] || '';
const continuity = ['first','partial','shops','complete','closed','trade'];
assert.ok(['','transfer','return','identity','finance',...continuity].includes(scenario));
assert.ok([0,1,3,7].includes(index));
const date = new Date(process.argv[3] + 'T12:00:00+08:00');
const mode = index === 0 || index === 3 ? 'classic' : 'studio';
const study = pathToFileURL(path.join(root, 'docs/quality/review-study.html')).href;
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const executablePath = process.env.UI_AUDIT_BROWSER || ['C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(existsSync);
const browser = await chromium.launch({ executablePath, headless:true, args:['--disable-background-networking'] });
const context = await browser.newContext({ viewport:{width:1366,height:850}, serviceWorkers:'block', timezoneId:'Asia/Shanghai' });
await context.route('**/*', route => {
  const url = route.request().url();
  return url === study || url.startsWith(base+'/') ? route.continue() : route.abort();
});
const page = await context.newPage();
const button = (name, zone=page) => zone.getByRole('button', {name, exact:true});
const sourceNames = ['订单','售后','资金'];
const writes = [], errors = [];
const note = '仅在本测试沙盒登记';
let configurations = 0;
page.setDefaultTimeout(20000);
page.on('pageerror', err => errors.push(err.message));
page.on('response', response => {
  if (response.status() >= 400) errors.push(new URL(response.url()).pathname+' '+response.status());
});
page.on('request', request => {
  if (request.url() === base + '/api/apparel-followup') writes.push(request.postDataJSON().ticket.action);
});
const capture = name => page.screenshot({animations:'disabled',path:path.join(root,'tmp','daily-'+index+'-'+(scenario ? scenario+'-' : '')+name+'.png')});

async function download(name) {
  const [file] = await Promise.all([page.waitForEvent('download'),button(name).click()]);
  return {name:file.suggestedFilename(), mimeType:'text/csv', buffer:await readFile(await file.path())};
}

async function samples() {
  await page.clock.setFixedTime(date);
  await page.goto(study);
  if (scenario === 'return' || (!scenario && index)) await page.locator('#phase').selectOption('复访');
  if (scenario === 'return' || (!scenario && index >= 3)) {
    const offset = scenario === 'return' ? 3 : index + 1;
    await page.locator('#basisDate').fill(new Date(+date - offset * 86400000).toISOString().slice(0,10));
  }
  const files = [];
  for (const name of sourceNames) files.push(await download('下载'+name+'表'));
  if (index === 1) {
    // The first update has one unsettled refund. Its replacement must restore comparison.
    files[1].buffer = Buffer.from(files[1].buffer.toString().replace('退款成功','退款处理中'));
  }
  return files;
}

async function start(files) {
  await button('导入首份业务表').click();
  await page.locator('.batch-upload-option').click();
  const [picker] = await Promise.all([page.waitForEvent('filechooser'), button('确认规则并选择文件').click()]);
  await picker.setFiles(files);
  await button('上传并核对分组').click();
  const batch = page.locator('.gi-panel');
  const done = button('完成', batch);
  // The receipt commits the batch before the workspace refresh can expose the review.
  let resume;
  if (scenario === 'complete') {
    const paused = new Promise(resolve => { resume = resolve; });
    await page.route(base+'/api/dashboard-data', async route => {
      await paused;
      await route.continue();
    }, {times:1});
  }
  try {
    await button('确认导入全部文件', batch).click();
    await batch.getByRole('status').filter({hasText:'全部导入完成'}).waitFor();
    if (resume) {
      await batch.getByText('正在刷新数据源').waitFor();
      assert.ok(await done.isDisabled());
      assert.equal(await button('停止整批导入', batch).count(), 0);
      assert.equal(await button('进入日常复盘').count(), 0);
    }
  } finally {
    resume?.();
  }
  await done.click({trial:true});
}

async function update(files, ready, committed, targets = sourceNames.map(name => '演练'+name)) {
  await button('更新业务文件').click();
  await page.getByLabel('选择多个 CSV 或 Excel 文件更新已有表').setInputFiles(files);
  const rows = page.locator('.multi-update-row');
  await rows.nth(2).waitFor();
  if (index === 1 || scenario === 'return' || scenario === 'partial') {
    for (const [i,name] of targets.entries()) {
      const row = rows.nth(i);
      for (const [order, text] of [name, '替换整表'].entries()) {
        await row.locator('.semi-select').nth(order).click();
        const option = page.locator('.semi-select-option:visible').filter({hasText:text});
        await option.click();
        // The closing menu stays visible during its animation and has the same options as the next row.
        await option.waitFor({state:'hidden'});
        configurations++;
      }
    }
  } else {
    await button('套用 3 份历史规则').click();
    configurations++;
  }
  await button('预演已配置的 3 份（不写入）').click();
  await page.getByText(/按表核对 · 就绪 3 份/).waitFor();
  if (ready) await ready();
  for (const [i,name] of targets.entries()) {
    const row = rows.nth(i);
    await button('核对更新', row).click();
    assert.equal(await button('进入日常复盘').count(), 0);
    await button('确认替换整表「'+name+'」',row).click();
    await button('查看回执',row).waitFor();
    if (committed && await committed(i)) break;
  }
}

async function beginAction() {
  if (scenario === 'transfer') await transfer();
  await button('保存方案').click();
  await button('确认保存并计算').click();
  const orders = page.locator('.dc-cards button').filter({hasText:'提交子订单'});
  if (scenario === 'transfer') {
    await orders.waitFor();
    assert.equal(await orders.getAttribute('aria-expanded'),'true');
    const review = page.locator('.apparel-report');
    await button('调整方案',review).click();
    assert.equal(await review.getByRole('region',{name:'试算转入核对'}).count(),0);
    await button('生成复盘',review).click();
    await orders.waitFor();
    assert.equal(await orders.getAttribute('aria-expanded'),'true');
  } else await orders.click();
  const breakdown = page.getByRole('table',{name:'变化线索'});
  const row = breakdown.getByRole('row').filter({hasText:'P01'});
  assert.match(await row.innerText(), /2\s+6\s+同向\s*-4/);
  assert.match(await breakdown.innerText(), /P02.*抵消\s*\+2/);
  await button('核对原单',row).click();
  const evidence = page.getByRole('dialog',{name:'复盘依据'});
  const lines = evidence.getByRole('table',{name:'业务记录'}).locator('tbody tr');
  await lines.nth(1).waitFor();
  assert.equal(await lines.count(),2);
  await button('前期记录',evidence).click();
  await lines.nth(5).waitFor();
  assert.equal(await lines.count(),6);
  await button('返回复盘',evidence).click();
  await button('定位跟进',row).click();
  const offers = page.locator('.rf-list .rf-entry');
  await page.getByText('仅显示所选线索对应的对象和指标。',{exact:true}).waitFor();
  assert.equal(await offers.count(),1);
  assert.match(await offers.innerText(), /P01.*提交子订单/);
  await button('登记跟进', offers).click();
  if (scenario === 'transfer') return pendingExecution();
  await page.getByLabel('今日行动').selectOption('listing');
  await page.getByLabel('行动说明', {exact:true}).fill(note);
  await page.getByLabel('预期目标',{exact:true}).fill('恢复至 4 单');
  await page.getByLabel('计划复查日').fill(new Date(+date+3*86400000).toISOString().slice(0,10));
  await capture('action');
  await button('确认登记跟进').click();
  await page.locator('.rf-list p[role="status"]').waitFor();
}

async function checkSummary(list, expectProduct = true) {
  await list.locator('.rf-summary summary').click();
  // Capture the copy action in this temporary page without touching the OS clipboard.
  await page.evaluate(() => {
    Object.defineProperty(navigator, 'clipboard', { value: {
      async writeText(text) { window.__testCopied = text; },
    } });
  });
  await button('复制行动摘要').click();
  await page.getByText('行动摘要已复制', {exact:true}).waitFor();
  const copied = await page.evaluate(() => window.__testCopied);
  assert.equal(copied, await list.getByLabel('经营行动摘要预览').inputValue());
  assert.doesNotMatch(copied, /仅在本测试沙盒登记|ticket|token|[a-f0-9]{64}/i);
  const csv = (await download('导出行动摘要')).buffer.toString();
  if (expectProduct) assert.match(csv, /P01/);
  assert.doesNotMatch(csv, /仅在本测试沙盒登记|ticket|token|[a-f0-9]{64}/i);
  return { copied, csv };
}

async function checkObjectHandoff(list) {
  const filter = list.getByRole('searchbox', {name:'查找对象或指标'});
  await filter.fill('P01');
  const { copied, csv } = await checkSummary(list);
  const scope = list.getByLabel('摘要范围');
  assert.equal(await scope.inputValue(), 'filtered');
  const businessDay = new Date(+date-86400000).toISOString().slice(0,10);
  const checked = date.toISOString().slice(0,10);
  for (const output of [copied, csv]) {
    assert.match(output, /当前对象 · 进行中 1 项 · 最近结束 0 项 · 只含所选跟进/);
    assert.match(output, /商品按全部店铺汇总.*原待办基准期 .*执行日 .*执行基准期 /);
    assert.ok(output.includes('复查业务期 '+businessDay+' · 核对日 '+checked));
  }
  const records = (await download('导出跟进清单')).buffer.toString();
  assert.match(records, /跟进中,待复查,商品,商品 · P01 · 提交子订单,商品按全部店铺汇总/);
  assert.ok(records.includes([checked,businessDay,businessDay,4,2,'改善'].join(',')));
  assert.doesNotMatch(records, /仅在本测试沙盒登记|恢复至 4 单|ticket|token|[a-f0-9]{64}/i);
  await list.locator('.rf-summary').scrollIntoViewIfNeeded();
  await capture('handoff');
  const include = list.getByLabel(/附上行动说明/);
  await include.check();
  await scope.selectOption('all');
  assert.equal(await include.isChecked(), false);
  assert.doesNotMatch(await list.getByLabel('经营行动摘要预览').inputValue(), /仅在本测试沙盒登记/);
  await filter.fill('');
}

async function revisit() {
  const list = page.locator('.rf-list');
  await list.getByRole('group',{name:'今日待办中心'}).waitFor();
  const active = list.locator('.rf-entry').filter({hasText:note});
  await active.waitFor();
  assert.match(await active.innerText(), /P01/);
  if (index === 1) {
    assert.equal(await button('记录复核').count(),0);
    await page.getByText(/售后未结束/).first().waitFor();
    await capture('pending');
    return;
  }
  assert.match(await active.innerText(), /改善/);
  assert.doesNotMatch(await page.locator('.apparel-report').innerText(),/售后未结束/);
  const summary = await checkSummary(list);
  for (const data of [summary.copied,summary.csv]) {
    assert.match(data, /本次测算待确认/);
    assert.match(data, new RegExp('已记录 ' + (index === 3 ? 0 : 1) + ' 期'));
  }
  await list.getByLabel(/附上行动说明/).check();
  assert.ok((await download('导出行动摘要')).buffer.includes(note));
  if (index === 3) {
    await button('记录复核',active).click();
    await button('确认记录复核').click();
    await active.locator('.rf-timeline summary').waitFor();
    const next = new Date(+date+86400000).toISOString().slice(0,10);
    const observed = await list.getByLabel('经营行动摘要预览').inputValue();
    const exported = (await download('导出行动摘要')).buffer.toString();
    for (const data of [observed,exported]) {
      assert.match(data,/已记录复核/);
      assert.match(data,/已记录 1 期/);
      assert.ok(data.includes('下次复查日 '+next));
      assert.doesNotMatch(data,/本次测算待确认/);
    }
    const records = (await download('导出跟进清单')).buffer.toString();
    assert.match(records,/跟进中,未到期,商品,商品 · P01/);
    assert.match(records,/已记录复核/);
    assert.match(await page.locator('.apparel-report').innerText(),/今日可复查 0 · 未到期 1/);
    await capture('observation');
    return;
  }
  await active.locator('.rf-timeline summary').click();
  await active.locator('.rf-timeline tbody tr').first().waitFor();
  assert.match(await active.locator('.rf-timeline').innerText(), /4\s+\+2\s+改善/);
  await button('结束跟进',active).click();
  await button('确认结束跟进').click();
  await list.locator('p[role="status"]').waitFor();
  await button('重新计算').click();
  await list.locator('summary').filter({hasText:'本方案经验库'}).click();
  await list.getByLabel('本次对象').selectOption({index:1});
  await button('核对并复用').click();
  const dialog = page.locator('.review-confirm');
  await dialog.waitFor();
  assert.doesNotMatch(await dialog.innerText(), /仅在本测试沙盒登记/);
  await capture('reuse');
  await button('取消',dialog).click();
}
async function transfer() {
  const review = page.locator('.apparel-report');
  await button('关闭',review).last().click();
  await button('订单量怎么变了？').click();
  await review.getByLabel('日期规则').selectOption('yesterday');
  const sent = [];
  page.on('request', req => {
    if (req.method() === 'POST' && req.url() === base+'/api/apparel-review-plan') sent.push(req.postDataJSON());
  });
  const query = page.waitForRequest(req => req.url() === base+'/api/apparel-metrics' && req.postDataJSON().review);
  await button('生成复盘',review).click();
  const original = (await query).postDataJSON();
  assert.deepEqual(Object.keys(original.bindings),['orders']);
  await button('带入日常复盘',review).click();
  await review.getByRole('region',{name:'试算转入核对'}).waitFor();
  assert.equal(await review.getByLabel('业务来源').inputValue(),'platform');
  assert.equal(await review.getByLabel('日期规则').inputValue(),'yesterday');
  assert.ok((await review.locator('select').evaluateAll(nodes => nodes.map(el => el.value))).includes(original.bindings.orders));
  assert.equal(sent.length,0);
  await capture('carried');
}

async function pendingExecution() {
  const dialog = page.locator('.review-confirm');
  const requests = [];
  let commits = 0;
  await page.route(base+'/api/apparel-followup',async route => {
    const body = route.request().postDataJSON();
    if (body.ticket.action !== 'start') return route.continue();
    requests.push(body.requestKey);
    // Drop the first attempt before dispatch. On explicit retry the server commits,
    // but the reply is lost. Both checks must be GETs and must never submit again.
    if (requests.length === 2) {
      const response = await route.fetch();
      const result = await response.json();
      assert.equal(result.committed,true);
      assert.equal(result.replayed,false);
      commits++;
    }
    await route.abort('failed');
  });
  await page.getByLabel('行动说明',{exact:true}).fill(note);
  await button('确认登记跟进',dialog).click();
  await button('只读核对回执',dialog).click();
  await dialog.getByText(/结果仍未知/).waitFor();
  assert.equal(requests.length,1);
  await button('按原请求重新提交',dialog).click();
  await dialog.getByText(/原请求号/).first().waitFor();
  await button('稍后核对',dialog).click();
  assert.equal(requests.length,2);
  assert.equal(commits,1);
  assert.equal(requests[0],requests[1]);
  const pending = () => page.evaluate(() => Object.entries(localStorage).filter(([k]) => k.startsWith('abcd:followup:')));
  assert.deepEqual((await pending()).map(([k,v]) => [k.endsWith(requests[0]),v]),[[true,'start']]);
  let scanned = 0;
  page.on('request',req => { if (req.url() === base+'/api/apparel-metrics' && req.postDataJSON().bindings) scanned++; });
  await page.reload();
  await page.locator('.left-rail .rail-button[title="工作流"]').click();
  await button('核对原请求').click();
  await page.getByText(/已提交，重新计算/).waitFor();
  assert.equal(scanned,0);
  assert.deepEqual(await pending(),[]);
  assert.equal(requests.length,2);
  await capture('receipt');
  await button('重新计算并查看待办').click();
  const task = page.locator('.rf-entry').filter({hasText:note});
  await button('记录今天已执行',task).click();
  assert.equal(await task.count(),1);
  assert.match(await dialog.innerText(),/原待办/);
  assert.match(await dialog.innerText(),/执行基准/);
  await dialog.getByLabel('今日行动').selectOption('listing');
  await button('确认记录今天已执行',dialog).click();
  await task.getByText(/执行基准/).waitFor();
  const due = new Date(+date+2*86400000).toISOString().slice(0,10);
  assert.ok((await task.innerText()).includes(due));
  assert.deepEqual(await pending(),[]);
  await capture('executed');
}

async function checkArchive() {
  const review = page.locator('.apparel-report');
  const task = review.locator('.rf-entry').filter({hasText:note});
  await task.getByText(/执行基准/).waitFor();
  assert.match(await task.innerText(),/改善/);
  await checkObjectHandoff(review.locator('.rf-list'));
  await button('结束跟进',task).click();
  await button('确认结束跟进').click();
  await review.locator('.rf-list p[role="status"]').waitFor();
  await button('调整方案',review).click();
  await review.getByLabel('日期规则').selectOption('last7');
  await button('更新方案',review).click();
  const confirm = page.getByRole('dialog',{name:'更新复盘方案'});
  await confirm.getByText(/结案 1 项.*经验样本 1 条/).waitFor();
  await capture('impact');
  await button('确认保存并计算',confirm).click();
  await review.locator('.dc-cards').waitFor();
  await button('查看旧版方案',review).click();
  const history = page.getByRole('dialog',{name:'旧版复盘方案'});
  await button('查看记录',history).click();
  await checkArchivedRecord(history);
  await capture('history');
  await restoreArchive(history);
}

async function checkArchivedRecord(history) {
  await history.getByText(/结案 1 项.*经验样本 1 条/).waitFor();
  assert.match(await history.innerText(),/P01/);
  assert.match(await history.innerText(),/执行 · 调整商品上架时段/);
  assert.doesNotMatch(await history.innerText(),/仅在本测试沙盒登记|记录今天已执行|结束跟进/);
}

async function restoreArchive(history) {
  await button('关闭旧版方案',history).click();
  await history.waitFor({state:'hidden'});
  await page.goto(base+'/?ui='+mode);
  await page.locator('.workspace-switcher-trigger').first().click();
  await button('恢复点').click();
  const panel = page.getByRole('region',{name:'工作区恢复点'});
  const label = '合成复盘恢复点', name = '复盘只读副本';
  await panel.getByLabel('恢复点名称').fill(label);
  await button('创建恢复点',panel).click();
  await button('恢复为新沙盒',panel.locator('article').filter({hasText:label})).click();
  const dialog = page.getByRole('dialog',{name:'恢复工作区快照'});
  await button('核对恢复点内的原表和复盘数量',dialog).click();
  await dialog.getByText(/登记原表 3 张 · 只读版本 2 个 · 未结待办 0 项 · 结案 1 项 · 经验样本 1 条/).waitFor();
  await dialog.getByLabel('恢复后的新沙盒名称').fill(name);
  await capture('inventory');
  await button('创建恢复副本',dialog).click();
  // Wait for the new document. A 201 alone does not prove the tab actually switched.
  await page.locator('.topbar-context').getByText(name,{exact:true}).waitFor();
  assert.equal(await panel.count(),0);
  await page.locator('.left-rail .rail-button[title="工作流"]').click();
  await page.getByRole('button',{name:/^日常复盘/}).first().click();
  await button('查看旧版方案').click();
  await history.getByText(/恢复点原方案/).waitFor();
  assert.equal(await history.getByRole('button',{name:'查看记录'}).count(),2);
  await button('查看记录',history.locator('.apparel-heading').filter({hasText:'已更换'})).click();
  await checkArchivedRecord(history);
  await capture('restored');
}

async function daily() {
  const files = await samples();
  await page.goto(base+'/?ui='+mode);
  await page.locator('.left-rail .rail-button[title="工作流"]').click();
  await page.locator('.daily-workbench').waitFor();
  const tick = Date.now();
  if (scenario === 'return' || (!scenario && index)) await update(files);
  else await start(files);
  await button('进入日常复盘').click();
  if (scenario === 'return') await checkArchive();
  else if (index && !scenario) await revisit();
  else await beginAction();
  assert.deepEqual(writes, scenario === 'transfer' ? ['start','start','execute'] : scenario === 'return' ? ['close']
    : index === 0 ? ['start'] : index === 1 ? [] : index === 3 ? ['observe'] : ['close']);
  assert.deepEqual(errors,[]);
  const syntheticDay = scenario === 'transfer' ? 0 : scenario === 'return' ? 2 : index;
  console.log(JSON.stringify({mode, syntheticDay, scenario, configurations, writes, durationMs:Date.now()-tick}));
}

try {
  if (scenario === 'finance' || scenario === 'identity') {
    const { checkFinance } = await import('./finance_workflow_checks.mjs');
    const identityOnly = scenario === 'identity';
    const result = await checkFinance({page,base,mode,study,download,capture,identityOnly});
    assert.deepEqual(errors,identityOnly ? [] : Array(3).fill('/api/table-query 409'));
    assert.deepEqual(writes,[]);
    console.log(JSON.stringify({ mode, scenario, ...result }));
  } else if (continuity.includes(scenario)) {
    const checks = await import('./review_continuity_checks.mjs');
    const result = await checks[scenario]({page,base,mode,samples,start,update,capture,button,date,study,download,checkSummary});
    assert.deepEqual(errors,[]);
    assert.deepEqual(writes,[]);
    console.log(JSON.stringify({mode,scenario,...result}));
  } else await daily();
} catch (error) {
  console.error({mode,index,errors,screen:(await page.locator('body').innerText()).slice(-1600)});
  await capture('error');
  throw error;
} finally {
  await browser.close();
}
