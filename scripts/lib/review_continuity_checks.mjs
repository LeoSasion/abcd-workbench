// Called only inside check_daily_workflow's fresh local projects.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';

const scope = { userWorkspaceKey:'user-main', workspaceKey:'main' };
const headers = { 'X-BI-User-Workspace-Key':scope.userWorkspaceKey, 'X-BI-Workspace-Key':scope.workspaceKey };
const file = (name, text) => ({ name:name+'.csv', mimeType:'text/csv', buffer:Buffer.from('\ufeff'+text) });
const workflow = async (page,home) => {
  await page.goto(home);
  await page.locator('.left-rail .rail-button[title="工作流"]').click();
  await page.locator('.daily-workbench').waitFor();
};
const calculation = page => page.waitForResponse(r => r.url().endsWith('/api/apparel-metrics')
  && r.request().postDataJSON().review).then(r => r.json());

// Use the actual downloaded workbook and template. The history row represents
// separate original order evidence, never a re-upload of a missing-order list.
export async function trade({page,base,mode,button,start,date,download,capture}) {
  const day = new Date(+date-86400000).toISOString().slice(0,10);
  const shop = mode === 'classic' ? '002' : '003';
  // Classic loses its only gap month. Studio retains a different order outside the search.
  const extra = mode === 'studio';
  const key = '010,'+shop+',';
  const source = (name,fields,rows) => file(name,'平台编号,店铺编号,'+fields+'\r\n'+rows.map(x=>key+x).join('\r\n'));
  await workflow(page,base+'/?ui='+mode);
  await start([
    source('订单','主订单编号,子订单编号,商品ID,商家编码,达人ID,达人昵称,订单提交时间',[
      '001,01,P,G,5,甲,'+day+' 11:00','002,02,P,G,5,甲,'+day+' 08:00','003,03,P,G,5,甲,'+day+' 08:00']),
    source('售后','售后单号,订单号,商品单号,商品ID,商家编码,售后状态,退商品金额（元）,售后申请时间',[
      'S1,001,01,P,G,退款成功,2,'+day+' 10:00','S2,002,02,P,X,退款成功,4,'+day+' 10:00',
      'S3,003,03,P,G,退款成功,8,'+day+' 10:00','S4,009,09,P,G,退款成功,10.35,'+day+' 10:00',
      ...(extra ? ['S5,008,08,P,G,退款成功,2,'+day+' 10:00'] : [])]),
    source('资金','售后编号,订单号,子订单号,商品ID,动账方向,动账金额,达人ID,达人名称,下单时间',[
      'S4,009,09,P,出账,10.35,5,甲,'+day])]);
  await button('进入日常复盘').click();
  const daily = calculation(page);
  await button('生成复盘').click();
  const refund = (await daily).decision.cards.find(c=>c.key==='refundAmount');
  assert.deepEqual([refund.value,refund.matched,refund.unmatched],extra ? [26.35,1,4] : [24.35,1,3]);
  await button('全量经营核对').click();
  const dialog = page.locator('.trade-review');
  const run = async label => {
    const response = page.waitForResponse(r=>r.url().endsWith('/api/trade-reconciliation'));
    await button(label,dialog).click();
    return (await (await response).json()).report.refunds;
  };
  const before = await run('开始核对');
  assert.deepEqual([before.assigned,before.unassigned],[800,extra ? 1835 : 1635]);
  await button('退款归因',dialog).click();
  assert.equal(await button('退款归因',dialog).getAttribute('aria-pressed'),'true');
  assert.match(await dialog.innerText(),/商家编码冲突/);
  assert.match(await dialog.innerText(),/订单提交晚于申请/);
  await capture('reasons');
  async function filterGap(zone, submit=true) {
    await button('缺单清单',zone).click();
    await zone.locator('.ts-count').waitFor();
    await zone.getByLabel('搜索清单').fill('009');
    await zone.getByLabel('申请月份').selectOption(day.slice(0,7));
    await zone.getByLabel('日期线索').selectOption('unknown');
    assert.ok(await button('导出全部筛选结果',zone).isDisabled());
    if (!submit) return;
    await button('查询',zone).press('Enter');
    await zone.locator('.ts-row button:focus').filter({hasText:'查询'}).waitFor();
    await zone.locator('.ts-panel:enabled .ts-count').filter({hasText:'10.35'}).waitFor();
  }
  async function checkBook(order) {
    const book = await download('导出全部筛选结果');
    assert.match(book.name,/\.xlsx$/);
    execFileSync(process.env.ABCD_PYTHON,['-I','-B','-X','utf8','-c',`
import io, sys, xml.etree.ElementTree as ET, zipfile
with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as f:
    for n in (1,2):
        header, row = ET.fromstring(f.read(f'xl/worksheets/sheet{n}.xml')).findall('.//{*}row')
        assert [t.text for t in header.findall('.//{*}t')][:2] == ['平台编号','店铺编号']
        assert [t.text for t in row.findall('.//{*}t')][:3] == ['010',sys.argv[1],sys.argv[2]]
`,shop,order],{input:book.buffer});
  }
  await filterGap(dialog);
  await checkBook('009');
  async function openGaps(submit) {
    const tab = await page.context().newPage();
    tab.setDefaultTimeout(20000);
    await tab.goto(base+'/?ui='+mode+'&area=sources');
    await button('经营核对',tab).click();
    const zone = tab.locator('.trade-review');
    await button('开始核对',zone).click();
    await filterGap(zone,submit);
    return [tab,zone];
  }
  const [receiver,previous] = await openGaps(true);
  const [searcher,pending] = await openGaps(false);
  await button('历史订单池',dialog).click();
  const template = (await download('下载空白模板')).buffer.toString().trim();
  assert.equal(template,'平台编号,店铺编号,主订单编号,子订单编号,商品ID,商家编码,订单提交时间');
  const actions = [];
  page.on('request',req=>{if(req.url().endsWith('/api/trade-adjustment/apply')) actions.push(req.postDataJSON());});
  const preview = async time => {
    const [choice] = await Promise.all([page.waitForEvent('filechooser'),button('选择文件并预演',dialog).click()]);
    await choice.setFiles(file('历史订单',template+'\r\n'+key+'009,09,P,G,'+day+' '+time));
    await dialog.locator('.ts-confirm').waitFor();
  };
  await preview('10:01');
  assert.equal(await button('确认补入历史池',dialog).count(),0);
  assert.match(await dialog.innerText(),/下单晚于申请/);
  await button('返回',dialog).click();
  await preview('09:59');
  assert.equal(actions.length,0);
  assert.match(await dialog.innerText(),extra ? /缺单金额从 12\.35 元变为 2\.00 元/ : /缺单金额从 10\.35 元变为 0\.00 元/);
  await capture('preview');
  const after = await run('确认补入历史池');
  assert.equal(actions.length,1);
  assert.equal(actions[0].confirm,true);
  assert.deepEqual([after.fen,after.assigned,after.historical,after.unassigned],
    extra ? [2635,1835,1035,800] : [2435,1835,1035,600]);
  await button('已补订单',dialog).click();
  await dialog.getByText(day+' 09:59:00').waitFor();
  assert.ok((await dialog.innerText()).includes('平台编号 010 · 店铺编号 '+shop));
  await capture('verified');
  let downloads = 0;
  receiver.on('download',()=>{downloads++;});
  const reply = receiver.waitForResponse(r=>r.url().endsWith('/api/trade-evidence/export'));
  await button('导出全部筛选结果',previous).click();
  assert.equal((await reply).status(),409);
  await previous.getByRole('alert').filter({hasText:/清单未导出.*请重新核对/}).waitFor();
  assert.equal(await button('导出全部筛选结果',previous).count(),0);
  await receiver.route(base+'/api/trade-evidence',route=>route.abort('failed'),{times:1});
  await button('重新核对',previous).click();
  await previous.locator('.ts-panel').getByRole('alert').filter({hasText:/请求失败|网络连接/}).waitFor();
  assert.ok(await button('导出全部筛选结果',previous).isDisabled());
  await button('重试',previous).press('Enter');
  // The retry button disappears after a successful load.
  await previous.locator('input[aria-label="搜索清单"]:focus').waitFor();
  // A first search can expire before any narrowed result has been returned.
  await button('查询',pending).click();
  await pending.getByRole('alert').filter({hasText:'请重新核对'}).waitFor();
  await button('重新核对',pending).click();
  await button('缺单清单',dialog).click();
  for (const zone of [previous,pending,dialog]) {
    await zone.getByText('当前范围没有待补主单').waitFor();
    assert.equal(await zone.getByLabel('搜索清单').inputValue(),'009');
    assert.equal(await zone.getByLabel('申请月份').inputValue(),day.slice(0,7));
    assert.equal(await zone.getByLabel('日期线索').inputValue(),'unknown');
    assert.ok(await button('导出全部筛选结果',zone).isDisabled());
    assert.match(await zone.innerText(),extra ? /全量待核退款 8\.00 元，其中缺主单 2\.00 元/ : /全量待核退款 6\.00 元，其中缺主单 0\.00 元/);
    assert.match(await zone.innerText(),/其他原因 6\.00 元/);
  }
  await capture('rechecked');
  // A draft on the empty page must not silently replace the last submitted search.
  await dialog.getByLabel('搜索清单').fill('008');
  await button('退款归因',dialog).click();
  await button('缺单清单',dialog).click();
  await dialog.locator('.ts-panel:enabled .ts-count').waitFor();
  assert.equal(await dialog.getByLabel('搜索清单').inputValue(),'009');
  assert.ok(await button('导出全部筛选结果',dialog).isDisabled());
  const orderTable = pending.locator('.tr-inputs select').first();
  const selected = await orderTable.inputValue();
  await orderTable.selectOption('');
  await orderTable.selectOption(selected);
  await button('开始核对',pending).click();
  await button('缺单清单',pending).click();
  await pending.locator('.ts-panel:enabled .ts-count').waitFor();
  assert.equal(await pending.getByLabel('搜索清单').inputValue(),'');
  assert.equal(await pending.getByLabel('日期线索').inputValue(),'');
  await searcher.close();
  await button('重置',dialog).press('Enter');
  await dialog.locator('.ts-row button:focus').filter({hasText:'重置'}).waitFor();
  await dialog.locator('.ts-panel:enabled .ts-count').waitFor();
  assert.equal(await dialog.getByLabel('搜索清单').inputValue(),'');
  if (extra) await checkBook('008');
  else assert.ok(await button('导出全部筛选结果',dialog).isDisabled());
  assert.equal(downloads,0);
  await receiver.close();
  return {refundFen:after.fen,assignedFen:after.assigned,unassignedFen:after.unassigned,confirmations:actions.length,
    staleDelivery:409,downloads,keptFilters:true,otherOrder:extra};
}

export async function first({page,base,mode,samples,button,capture}) {
  const [orders] = await samples();
  const rows = orders.buffer.toString().trim().split(/\r?\n/);
  const home = base+'/?ui='+mode;
  const dialog = page.getByRole('dialog',{name:'日常复盘'});
  const card = dialog.locator('.dc-cards');
  const choose = dialog.getByRole('combobox',{name:/平台订单/});
  const period = dialog.getByLabel('日期规则');
  const tables = dialog.getByLabel('业务来源');
  const save = button('保存方案',dialog);
  const run = button('生成复盘',dialog);
  const upload = async input => {
    await page.getByLabel('选择单个 CSV 或 Excel 工作簿导入文件').setInputFiles(input);
    await page.locator('.import-actions button').filter({hasText:'直接导入'}).last().click();
    await page.locator('.import-result-hero').waitFor();
  };
  await page.goto(home+'&area=sources&panel=tableImport');
  await upload(file('相近表头','门店,子订单号,下单时间,品类,金额\r\n甲店,01,2026-12-18,上衣,10'));
  await workflow(page,home);
  await button('订单量怎么变了？').click();
  await period.selectOption('yesterday');
  assert.equal(await tables.inputValue(),'orders');
  const original = await dialog.innerText();
  for (const word of ['门店','子订单号','下单时间','未自动替换字段']) assert.ok(original.includes(word));
  assert.doesNotMatch(original,/每项需分别|重复使用/);
  assert.ok(await run.isDisabled());
  await button('查看平台订单字段',dialog).click();
  const lookup = page.getByRole('dialog',{name:'核对原表字段'});
  await lookup.waitFor();
  assert.deepEqual(await lookup.locator('li').allInnerTexts(),['门店','子订单号','下单时间','品类','金额']);
  await capture('fields');
  await button('返回原复盘',lookup).click();
  assert.equal(await period.inputValue(),'yesterday');
  assert.ok(await run.isDisabled());
  await tables.selectOption('sales');
  assert.match(await dialog.innerText(),/售后单号/);
  assert.ok(await run.isDisabled());
  await tables.selectOption('orders');
  await button('导入缺少的数据表',dialog).click();
  await upload(file('单日订单',rows[0]+'\r\n'+rows.at(-1)));
  await button('进入日常复盘').click();
  await dialog.getByText(/已返回原复盘/).waitFor();
  assert.equal(await period.inputValue(),'yesterday');
  assert.equal(await tables.inputValue(),'orders');
  await choose.selectOption({label:'单日订单'});
  const old = await choose.inputValue();
  const single = calculation(page);
  await run.click();
  await card.waitFor();
  assert.equal((await single).decision.cards[0].comparable,false);
  assert.equal(await save.count(),0);
  await capture('single');
  await dialog.locator('.daily-sources summary').click();
  await button('更新来源文件',dialog).click();
  await upload(file('两期订单',rows.join('\r\n')));
  await button('进入日常复盘').click();
  await dialog.getByText(/已返回原复盘/).waitFor();
  assert.equal(await period.inputValue(),'yesterday');
  assert.equal(await choose.inputValue(),old,'an added similar table must not silently replace an explicit choice');
  await choose.selectOption({label:'两期订单'});
  const corrected = calculation(page);
  await run.click();
  await card.waitFor();
  const result = (await corrected).decision.cards[0];
  assert.deepEqual([result.comparable,Number(result.previous),Number(result.value)],[true,8,6]);
  assert.equal(await save.count(),0);
  await capture('complete');
  await button('关闭',dialog).last().click();
  await button('订单量怎么变了？').click();
  await dialog.getByText(/有 2 张可用表/).waitFor();
  assert.equal(await choose.inputValue(),'');
  assert.ok(await run.isDisabled());
  return {suggestions:3, autoMapping:false, singlePeriod:false, bothPeriods:[8,6], ambiguousPaused:true};
}

// Two labels are intentionally identical. The source of truth is the persisted task key.
export async function partial({page,base,mode,study,date,download,start,update,capture,button}) {
  const home = base+'/?ui='+mode;
  await page.clock.setFixedTime(date);
  await page.goto(study);
  const alt = mode==='studio', pack = alt ? '乙' : '甲';
  await page.locator('#pairs summary').filter({hasText:'运营续做情境'}).click();
  const stage = page.locator(alt ? '#s3r1phase' : '#s3r0phase');
  const take = label => download('下载运营续做'+pack+'·'+label);
  const files = [], replacement = [];
  await stage.selectOption('起始');
  for (const label of ['订单','售后','资金']) files.push(await take(label));
  const targets = files.map(f => f.name.slice(0,-4));
  await stage.selectOption('更新');
  const name = '同一文件名.csv';
  for (const label of ['订单','售后','资金']) replacement.push({...await take(label),name});
  await stage.selectOption('同名对照');
  const decoy = {...await take('售后'),name};
  assert.ok(!decoy.buffer.equals(replacement[1].buffer));
  const batches = async key => {
    const response = await page.request.get(base+'/api/import-update-batches'+(key?'?batchKey='+key:''),{headers});
    assert.equal(response.status(),200);
    return (await response.json()).batches;
  };
  const refund = result => result.decision.cards.find(card => card.key === 'refundAmount');
  const orders = result => result.decision.cards.find(card => card.key === 'orderLines');
  await workflow(page,home);
  await start(files);
  await button('进入日常复盘').click();
  await button('保存方案').click();
  const first = calculation(page);
  await button('确认保存并计算').click();
  const before = await first;
  const stale = before.followup.suggestions.find(item => item.kind === 'refundAmount')?.ticket;
  assert.equal(refund(before).delta,60);
  assert.ok(stale);
  const plan = (await (await page.request.get(base+'/api/apparel-review-plan',{headers})).json());
  const compute = async () => {
    const response = await page.request.post(base+'/api/apparel-metrics',{headers,
      data:{bindings:plan.plan.bindings,review:plan.plan.review,reviewRevision:plan.revision}});
    assert.equal(response.status(),200);
    return response.json();
  };
  const dialog = page.getByRole('dialog',{name:'日常复盘'});
  await dialog.locator('.dc-cards').waitFor();
  await button('关闭',dialog).last().click();
  const commits = [];
  page.on('request',r => {
    if (r.method() === 'POST' && r.url().endsWith('/commit')) commits.push(r.url().split('/').at(-2));
  });
  let key;
  await update(replacement,async () => {
    const [preview] = await batches();
    assert.equal(preview.started,false);
    key = preview.batchKey;
    assert.equal(refund(await compute()).delta,60);
  },async i => i === 0,targets);
  // A later single-table preview has exactly the same name and target as a
  // member of the unfinished batch. A lookup by filename or recency is wrong.
  await page.goto(home+'&area=sources&panel=tableImport');
  await page.getByLabel('选择单个 CSV 或 Excel 工作簿导入文件').setInputFiles(decoy);
  await page.locator('.import-mode-grid button').filter({hasText:'替换整表'}).click();
  await page.locator('.import-section').filter({hasText:'目标数据表'}).locator('.semi-select').click();
  await page.locator('.semi-select-option:visible').filter({hasText:targets[1]}).click();
  const preview = page.waitForResponse(r => r.url()===base+'/api/import-jobs' && r.request().method()==='POST');
  await button('预演检测（不写入）').click();
  const reply = await preview;
  assert.equal(reply.request().postDataJSON().tableKey,plan.plan.bindings.sales);
  const newer = (await reply.json()).job;
  assert.ok(newer.jobKey);
  assert.equal(newer.tableKey,plan.plan.bindings.sales);
  await page.locator('.import-actions button').filter({hasText:'按预演结果导入'}).last().waitFor();
  await workflow(page,home);
  const [batch] = await batches(key);
  assert.equal(batch.completed,1);
  const job = role => batch.items.find(i => i.tableKey === plan.plan.bindings[role]).jobKey;
  const current = calculation(page);
  await button('日常复盘').first().click();
  const one = await current;
  const paused = result => {
    assert.deepEqual([refund(result).value,refund(result).delta,refund(result).comparable],[80,null,false]);
    assert.ok(!result.followup.suggestions.some(item => item.kind === 'refundAmount'));
    assert.equal(orders(result).delta,-2);
  };
  paused(one);
  const refused = await page.request.post(base+'/api/apparel-followup',{headers,
    data:{...scope,ticket:stale,confirm:true,requestKey:'partial-old-ticket'}});
  assert.equal(refused.status(),409);
  await dialog.locator('.dc-check').filter({hasText:/更新未齐/}).waitFor();
  await button('全量经营核对',dialog).click();
  const audit = page.locator('.trade-review');
  await button('开始核对',audit).click();
  await button('退款归因',audit).click();
  await audit.getByText(/售后.*更新未齐/).waitFor();
  assert.equal(await audit.locator('.tr-cards').count(),0);
  await button('历史订单池',audit).click();
  assert.equal(await audit.locator('input[type=file]').count(),0);
  await button('关闭',audit).last().click();
  const sources = dialog.locator('.daily-sources');
  assert.match(await sources.locator('summary').innerText(), /待确认 2.*已更新 1/s);
  if (!await sources.evaluate(node => node.open)) await sources.locator('summary').click();
  const readback = page.waitForResponse(r => r.url() === base+'/api/import-jobs/'+job('sales')+'/receipt');
  await sources.getByRole('button',{name:/核对导入任务 · 平台售后/}).click();
  const lookup = page.getByRole('dialog',{name:'核对原导入任务'});
  const matched = await (await readback).json();
  assert.equal(matched.jobKey,job('sales'));
  assert.equal(matched.batchKey,key);
  assert.notEqual(matched.jobKey,newer.jobKey);
  assert.ok(!(await lookup.innerText()).includes(newer.jobKey));
  assert.equal(matched.status,'preview-ready');
  assert.ok((await lookup.innerText()).includes(job('sales')));
  assert.ok(!(await lookup.innerText()).includes(job('funds')));
  await button('按原号刷新',lookup).waitFor();
  await capture('receipt');
  await button('返回原复盘',lookup).click();
  await dialog.locator('.dc-cards').waitFor();
  assert.deepEqual(commits,[job('orders')]);
  await capture('paused');
  const nameCopy = '中断后独立核对';
  const created = await page.request.post(base+'/api/workspaces',{
    headers:{...headers,'X-BI-Request-Key':'partial-copy'},
    data:{name:nameCopy,mode:'clone',sourceWorkspaceKey:scope.workspaceKey},
  });
  assert.equal(created.status(),201);
  const copy = (await created.json()).workspace.key;
  assert.ok(copy && copy !== scope.workspaceKey);
  const returnToDraft = async () => {
    await button('进入日常复盘').click();
    await dialog.getByText(/已返回原复盘/).waitFor();
    const fresh = calculation(page);
    await button('生成复盘',dialog).click();
    return fresh;
  };
  for (const [completed,role] of [[1,'funds'],[2,'sales']]) {
    const beforeResume = [];
    const observe = req => {
      if (req.url().startsWith(base+'/api/import')) beforeResume.push([req.method(),req.url().slice(base.length)]);
    };
    page.on('request',observe);
    await sources.getByRole('button',{name:new RegExp(job(role)+'$')}).click();
    await button('定位原批次',lookup).click();
    const group = page.getByRole('region',{name:'核对多表更新'});
    await group.getByText(new RegExp('更新未齐 · 已写入 '+completed+'/3')).waitFor();
    const row = group.locator('.multi-update-actions').filter({hasText:job(role)});
    await row.waitFor();
    page.off('request',observe);
    assert.deepEqual(beforeResume,[['GET','/api/import-jobs/'+job(role)+'/receipt'],['GET','/api/import-update-batches?batchKey='+key]]);
    assert.ok((await group.innerText()).includes(key));
    assert.ok(!(await group.innerText()).includes(newer.jobKey));
    assert.equal(await group.locator('.multi-update-actions').count(),1);
    assert.equal(await button('结束本批并保留已写入数据',group).count(),0);
    assert.equal(await page.getByLabel('选择单个 CSV 或 Excel 工作簿导入文件').count(),0);
    await button('核对原任务',row).click();
    await button('按原号刷新',lookup).waitFor();
    await button('返回多表更新',lookup).click();
    await button('继续核对预演',row).click();
    await button('按预演结果导入 · 替换整表「'+targets[role === 'funds' ? 2 : 1]+'」').click();
    await page.locator('.import-result-hero').waitFor();
    assert.equal((await batches(key))[0].completed,completed+1);
    if (completed === 1) paused(await returnToDraft());
  }
  const result = await returnToDraft();
  assert.deepEqual([refund(result).previous,refund(result).value,refund(result).delta],[20,4,-16]);
  assert.ok(!result.decision.pendingUpdates?.length);
  assert.equal(result.followup.active.length,0);
  assert.deepEqual(commits,['orders','funds','sales'].map(job));
  await dialog.locator('.dc-cards').waitFor();
  await capture('settled');
  // Finishing the original must not clear the copied gap or grant the copy its old tickets.
  const local = {...headers,'X-BI-Workspace-Key':copy};
  const planUrl = base+'/api/apparel-review-plan';
  const empty = await (await page.request.get(planUrl,{headers:local})).json();
  const saved = empty.plan ? empty : await (await page.request.post(planUrl,{headers:local,
    data:{...scope,workspaceKey:copy,plan:plan.plan,revision:empty.revision}})).json();
  assert.ok(saved.plan);
  const readCopy = async () => {
    const response = await page.request.post(base+'/api/apparel-metrics',{headers:local,
      data:{bindings:saved.plan.bindings,review:saved.plan.review,reviewRevision:saved.revision}});
    assert.equal(response.status(),200);
    return response.json();
  };
  paused(await readCopy());
  await page.goto(home);
  await page.locator('.workspace-switcher-trigger').first().click();
  await page.locator('.workspace-switcher-row-main').filter({hasText:nameCopy}).click();
  await page.locator('.topbar-context').getByText(nameCopy,{exact:true}).waitFor();
  await workflow(page,home);
  await update(replacement,null,null,targets);
  assert.equal(new Set(commits).size,6);
  assert.equal(commits.length,6);
  assert.equal(refund(await readCopy()).comparable,false);
  await page.goto(home+'&area=sources&panel=tableImport');
  const coverage = page.getByRole('region',{name:'核对更新缺口'});
  await button('预览覆盖范围',coverage).click();
  await button('确认已完整覆盖',coverage).waitFor();
  assert.ok(!(await coverage.innerText()).includes(key));
  await capture('coverage');
  const url = base+'/api/import-update-batches/coverage';
  const confirm = page.waitForResponse(r => r.url()===url && r.request().method()==='POST');
  await button('确认已完整覆盖',coverage).click();
  const response = await confirm;
  const submitted = response.request().postDataJSON();
  assert.deepEqual(Object.keys(submitted).sort(),
    ['batchKey','confirm','digest','gapKey','requestKey','userWorkspaceKey','workspaceKey']);
  assert.ok(response.ok(), await response.text());
  assert.equal(submitted.workspaceKey,copy);
  assert.equal(submitted.confirm,true);
  const proof = await page.request.get(url+'?requestKey='+encodeURIComponent(submitted.requestKey),{headers:local});
  assert.equal(proof.status(),200);
  assert.deepEqual((await proof.json()).receipt,(await response.json()).receipt);
  const checked = await readCopy();
  assert.deepEqual([refund(checked).previous,refund(checked).value,refund(checked).delta],[20,4,-16]);
  assert.ok(!checked.decision.pendingUpdates?.length);
  assert.equal(refund(await compute()).delta,-16);
  return {pack,sameTargetDecoy:true,completed:[0,1,2,3],refused:409,commits:3,copyCommits:3,duplicateWrites:0,delta:-16,copyDelta:-16};
}

export const shops = context => verifyStores(context, false);
export const complete = context => verifyStores(context, true);

async function verifyStores({page,base,mode,study,date,start,download,button,capture,checkSummary}, complete) {
  await page.clock.setFixedTime(date);
  await page.goto(study);
  await page.locator('#pairs summary').filter({hasText:'多店运营情境'}).click();
  const r = mode === 'classic' ? 0 : 1;
  const [first,second] = r ? ['C','D'] : ['A','B'];
  await page.locator('#s2r'+r+'phase').selectOption(complete===!!r ? '文件一' : '文件二');
  const files = [];
  for (const key of ['SKU','出库单头','出库明细','售后单头','售后明细','库存变动','库存快照']) {
    files.push(await download('下载多店运营'+(r?'乙':'甲')+'·'+key));
  }
  await workflow(page,base+'/?ui='+mode);
  await start(files);
  await button('进入日常复盘').click();
  const dialog = page.getByRole('dialog',{name:'日常复盘'});
  await dialog.getByLabel('业务来源').selectOption('apparel');
  await dialog.getByLabel('日期规则').selectOption('last7');
  for (const [label,n] of [['日净销售额目标',2500],['日净销量目标',15],['净销售额降幅',20],['单店净销量降幅',20]]) {
    await dialog.getByLabel(label).fill(String(n));
  }
  await button('保存方案').click();
  const request = calculation(page);
  await button('确认保存并计算').click();
  const report = await request;
  const {decision,tracking,followup,shopComparisons} = report;
  const {salesAlert,shopAlerts,targets} = tracking;
  const amount = decision.cards.find(c => c.key==='netSalesAmount');
  const a = shopComparisons.find(shop => shop.id===first);
  const b = shopComparisons.find(shop => shop.id===second);
  assert.deepEqual([amount.previous,amount.value,amount.shopScope.gap],[16800,9600,complete?0:-7200]);
  assert.deepEqual([a.currentDays,a.priorDays,a.comparable,b.comparable,b.delta],[complete?7:1,7,complete,true,0]);
  for (const card of decision.cards) {
    const s = card.shopScope;
    assert.equal(s.change+s.gap,s.observed);
    assert.equal(s.observed,card.value-card.previous);
    assert.equal(card.items.find(i => i.dimension==='商品').comparable,complete);
  }
  assert.deepEqual(targets.map(t => [t.goal,t.met]),[[17500,complete?false:null],[105,complete?false:null]]);
  assert.equal(salesAlert.triggered,complete?true:null);
  assert.deepEqual(shopAlerts.items.map(t => t.id),complete?[first]:[]);
  if (complete) {
    assert.equal(salesAlert.dropPct.toFixed(2),'42.86');
    assert.equal(shopAlerts.items[0].dropPct.toFixed(2),'85.71');
    assert.ok(followup.suggestions.some(x => x.kind==='netSalesAmount' && x.ticket));
  } else {
    assert.deepEqual([amount.shopScope.previous,amount.shopScope.current,amount.shopScope.rate],[8400,8400,0]);
    assert.ok(followup.suggestions.every(s => s.shop===second && s.objectType==='shop'));
  }
  const cards = dialog.locator('.dc-cards');
  await cards.waitFor();
  const clean = text => text.replaceAll(',','');
  assert.match(clean(await cards.innerText()),/9600/);
  if (!complete) assert.match(clean(await cards.innerText()),/待核差额 -7200/);
  const readiness = await dialog.locator('.daily-sources summary').innerText();
  assert.match(readiness,/已写入 7/);
  assert.doesNotMatch(readiness,/待确认/);
  if (complete) assert.doesNotMatch(readiness,/业务待核/);
  else assert.match(readiness,/业务待核 4/);
  await capture('basis');
  const {copied,csv} = await checkSummary(dialog.locator('.rf-list'),false);
  await button('复制摘要').click();
  await dialog.getByText('摘要已复制',{exact:true}).waitFor();
  const summary = await page.evaluate(() => window.__testCopied);
  const detail = (await download('导出复盘 CSV')).buffer.toString();
  assert.match(detail,/店铺范围/);
  for (const text of [copied,csv,summary,detail]) {
    if (complete) {
      assert.match(text,/42\.85\d*%|42\.86%/);
      assert.match(text,/85\.71\d*%/);
    } else {
      assert.match(clean(text),/待核差额 -7200/);
      assert.match(text,/净销售额不可比/);
      assert.doesNotMatch(text,/净销售额预警|下降 42\.8/);
    }
  }
  await dialog.locator('.review-tracking').scrollIntoViewIfNeeded();
  await capture('alerts');
  return {days:a.currentDays,previous:amount.previous,amount:amount.value,scope:amount.shopScope,
    total:salesAlert.dropPct,first:shopAlerts.items[0]?.dropPct??null,second:b.delta,deliveries:4};
}

export async function closed({page,base,mode,samples,start,button,capture}) {
  const files = await samples();
  const home = base+'/?ui='+mode;
  await workflow(page,home);
  await start(files);
  await button('进入日常复盘').click();
  await button('保存方案').click();
  const report = calculation(page);
  await button('确认保存并计算').click();
  const offers = (await report).followup.suggestions.filter(s => s.ticket);
  assert.ok(offers.length>=7,'not enough unique baselines: '+offers.length);
  const save = async (ticket,index) => {
    const data = {...scope,ticket,confirm:true,requestKey:'synthetic-'+ticket.action+'-'+index};
    const response = await page.request.post(base+'/api/apparel-followup',{headers,data});
    assert.equal(response.status(),200);
    assert.equal((await response.json()).committed,true);
  };
  // Prepare seven distinct decisions through real, scoped service confirmations.
  // No DB injection and no active ticket is passed to the read-only UI.
  for (let i=0;i<7;i++) await save(offers[i].ticket,i);
  const {plan,revision} = await (await page.request.get(base+'/api/apparel-review-plan',{headers})).json();
  const computed = await page.request.post(base+'/api/apparel-metrics',{headers,
    data:{bindings:plan.bindings,review:plan.review,reviewRevision:revision}});
  assert.equal(computed.status(),200);
  const {active} = (await computed.json()).followup;
  assert.equal(active.length,7);
  for (const [i,item] of active.entries()) await save(item.ticket,i);
  const {label,recorded} = active[0];
  await workflow(page,home);
  const updated = calculation(page);
  await button('日常复盘').first().click();
  const recent = (await updated).followup.history;
  assert.equal(recent.length,6);
  assert.ok(recent.every(item => item.key !== active[0].key));
  await button('查找本方案全部结案').click();
  const section = page.getByRole('region',{name:'本方案全部结案'});
  await section.getByText(/全部 7 项 · 匹配 7 项/).waitFor();
  assert.equal(await section.locator('.rf-entry').count(),7);
  const earliest = section.locator('.rf-entry').filter({hasText:'早于最近 6 项'});
  assert.ok((await earliest.innerText()).includes(label));
  const term = section.getByLabel('结案对象或指标');
  await term.fill(label);
  await section.getByLabel('结案日起').fill(recorded);
  await section.getByLabel('结案日止').fill(recorded);
  await button('查询结案',section).click();
  await earliest.waitFor();
  assert.ok((await earliest.innerText()).includes(label));
  assert.equal(await section.locator('.rf-entry button').count(),0);
  assert.doesNotMatch(await section.innerText(),/ticket|token|[a-f0-9]{64}/i);
  await section.scrollIntoViewIfNeeded();
  await capture('earliest');
  await term.fill('没有这种合成指标');
  await button('查询结案',section).click();
  await section.getByText('全部结案中未找到匹配记录。').waitFor();
  assert.equal(await section.locator('.rf-entry').count(),0);
  return {recent:recent.length,closed:active.length,earliest:label,search:'按对象和日期查询，无匹配提示'};
}
