// Feed the observation sheet's two finance variants through the shipped product in blank sandboxes.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { constants, copyFile, readFile } from 'node:fs/promises';
import path from 'node:path';

export async function checkFinance({ page, base, mode, study, download, capture, identityOnly = false }) {
  const alt = mode === 'studio';
  const variant = alt ? '乙' : '甲';
  const shop = alt ? '丙店' : '甲店', other = alt ? '丁店' : '乙店';
  const before = alt ? 200350 : 100250, after = before + 89;
  const corrected = alt ? 5 : 100, revised = 90 + corrected;
  const home = base+'/?ui='+mode;
  const button = (name,zone = page) => zone.getByRole('button',{ name,exact:true });
  const pivotExport = page.locator('button[title="导出当前透视矩阵"]');
  const exp = page.locator('.view-workspace .table-preview-actions button.table-action-button.primary');
  const matrix = page.locator('.pivot-table');
  const total = matrix.locator('tfoot td.pivot-grand-total-cell');
  const values = page.locator('.pivot-value-config-item');
  const amount = async cell => Number((await cell.innerText()).replaceAll(',',''));
  const sample = (name, lines) => ({ name:name+'.csv', mimeType:'text/csv', buffer:Buffer.from('\ufeff'+lines.join('\r\n')) });
  const files = [];
  if (identityOnly) return checkShopIdentity();
  await page.goto(study);
  await page.locator('#pairs summary').filter({ hasText:'财务手建情境' }).click();
  const small = await download('下载财务手建'+variant+'·四行原表');
  const correction = await download('下载财务手建'+variant+'·同店更正');

  const canonical = ['规范原表','子订单编号','店铺标记'];
  async function openFile(tab, file, merge) {
    await tab.goto(home+'&area=sources&panel=tableImport');
    await tab.getByLabel('选择单个 CSV 或 Excel 工作簿导入文件').setInputFiles(file);
    const action = text => tab.locator('.import-actions button').filter({hasText:text}).last();
    if (merge) {
      await tab.locator('.import-mode-grid button').filter({hasText:'覆盖合并'}).click();
      await tab.locator('.import-section').filter({hasText:'目标数据表'}).locator('.semi-select').click();
      const [target,key,shopKey,proof] = merge;
      await tab.locator('.semi-select-option:visible').filter({hasText:target}).click();
      const toggle = name => tab.locator('.unique-field-grid label').filter({hasText:name}).locator('input');
      if (!(await toggle(key).isChecked())) await toggle(key).check();
      if (proof) {
        const fill = proof==='fill';
        await tab.locator('.conflict-rule-list button').filter({hasText:fill?'仅补齐空值':'覆盖已有行'}).click();
        if (proof !== 'rename') {
          await toggle('店铺标记').check();
          await action('预演检测').click();
          const check = tab.locator('.import-shop-check');
          await check.getByText(/跨店同号，已暂停合并/).waitFor();
          const warning = await check.innerText();
          assert.match(warning,/2 组键冲突.*文件 2 行、目标表 2 行/);
          assert.match(warning,/编号字段 店铺编号/);
          assert.match(warning,/建议用 店铺编号 ＋ 订单号/);
          assert.ok(await action('按预演结果导入').isDisabled());
          await check.scrollIntoViewIfNeeded();
          await capture(proof);
          if (!fill) return;
          await button('采用组合键',check).click();
          assert.equal(await toggle('店铺标记').isChecked(),false);
          assert.equal(await toggle('店铺编号').isChecked(),true);
        }
      }
      if (file === files[2]) {
        await action('直接导入').click();
        await tab.getByText(/跨店同号，已暂停合并。本次写入 0 行/).first().waitFor();
        await tab.getByRole('button',{name:'采用组合键'}).click();
      }
      if (shopKey && !(await toggle(shopKey).isChecked())) await toggle(shopKey).check();
      await action('预演检测').click();
      await action('按预演结果导入').click();
    } else await action('直接导入').click();
    await tab.locator('.import-result-hero').waitFor();
  }

  async function correct(file, keys) {
    const tab = await page.context().newPage();
    tab.setDefaultTimeout(20000);
    const issues = [];
    tab.on('pageerror', e => issues.push(e.message));
    tab.on('response', res => { if (res.status() >= 400) issues.push(res.status()); });
    await openFile(tab,file,keys);
    await tab.close();
    assert.deepEqual(issues, []);
  }
  async function select(control, text) {
    if ((await control.innerText()).trim() === text) return;
    await control.click();
    await page.locator('.semi-select-option:visible').filter({hasText:text}).first().click();
    await page.locator('.semi-select-option:visible').first().waitFor({ state:'hidden' });
    assert.ok((await control.innerText()).includes(text), '未选中 '+text+'，当前 '+await control.innerText());
  }
  async function save(checkMetric = false) {
    const saved = page.waitForResponse(res => res.url().includes('/api/table-views') && res.request().method() !== 'GET');
    await button('保存配置', page.locator('.view-workspace .workspace-toolbar')).click();
    const reply = await saved;
    assert.ok(reply.ok());
    if (checkMetric) {
      const [metric] = reply.request().postDataJSON().config.pivot.values;
      assert.deepEqual([metric.field,metric.aggregation,metric.labelMode,metric.label],['金额','sum','auto','求和 · 金额']);
    }
    await page.locator('.view-workspace .workspace-toolbar button:disabled').filter({hasText:'保存配置'}).waitFor();
  }
  async function view(source, type, name, field) {
    await page.goto(home+'&area=views');
    await button('新建视图').click();
    const dialog = page.getByRole('dialog',{name:'新建分析视图'});
    await select(dialog.getByRole('combobox'),source);
    await dialog.getByRole('radio',{name:type === 'pivot' ? /透视视图/ : /明细视图/}).click();
    await dialog.getByPlaceholder('例如：月度业务复盘').fill(name);
    await button('保存视图',dialog).click();
    await page.locator('.view-workspace h1').filter({hasText:name}).waitFor();
    if (type === 'detail') {
      await page.locator('.view-workspace table.full-table tbody tr').nth(1).waitFor();
      if (field) {
        await page.locator('[title="按 '+field+' 升序排序"]').click();
        await save();
      }
      return page.url();
    }
    if (!(await page.locator('#pivot-config-tab-rows').isVisible())) await button('透视配置').click();
    await page.locator('#pivot-config-tab-rows').click();
    await select(page.locator('#pivot-config-panel-rows .semi-select').first(),field);
    await page.locator('#pivot-config-tab-columns').click();
    await select(page.locator('#pivot-config-panel-columns .semi-select').first(),'品类');
    await page.locator('#pivot-config-tab-values').click();
    const first = values.first();
    await select(first.locator('.semi-select').nth(0),'求和');
    if (source === '仅编号') {
      await page.getByRole('alert').filter({hasText:'选择汇总字段'}).waitFor();
      assert.equal(await matrix.count(),0);
      assert.ok(await button('下载交接包').isDisabled());
      assert.ok(await button('保存配置',page.locator('.view-workspace .workspace-toolbar')).isDisabled());
      await capture('pick-field');
      await select(first.locator('.semi-select').nth(1),'子订单号');
      await matrix.locator('th').filter({hasText:'求和 · 子订单号'}).first().waitFor();
      assert.equal(await amount(total),6);
      await save();
      return page.url();
    }
    if (source === '四行原表') {
      await matrix.locator('th').filter({hasText:'求和 · 金额'}).first().waitFor();
      assert.equal(await amount(total),100);
      await select(first.locator('.semi-select').nth(1),'子订单号');
      await matrix.locator('th').filter({hasText:'求和 · 子订单号'}).first().waitFor();
      assert.equal(await amount(total),6);
      // The control closes with an animation. A quick save must use the selected field immediately.
      await first.locator('.semi-select').nth(1).click();
      await page.locator('.semi-select-option:visible').filter({hasText:'金额'}).first().click();
      await save(true);
    } else {
      await select(first.locator('.semi-select').nth(1),'金额');
      await matrix.locator('th').filter({hasText:'求和 · 金额'}).first().waitFor();
      await save();
    }
    return page.url();
  }
  async function deliver(control, keepSmallPair = false) {
    const [csv] = await Promise.all([page.waitForEvent('download'),control.click()]);
    const filename = csv.suggestedFilename();
    const [note] = await Promise.all([page.waitForEvent('download'),button('下载交接说明').click()]);
    assert.equal(await page.getByText(/结果发生变化，未导出/).count(),0,'导出成功后仍显示旧的未导出警告');
    assert.equal(note.suggestedFilename(),filename.replace(/\.csv$/,'.txt'));
    const content = (await readFile(await csv.path(),'utf8')).trim();
    const text = await readFile(await note.path(),'utf8');
    assert.ok(text.includes(filename));
    assert.match(text,/计算时间  \d{4}-\d\d-\d\d/);
    assert.match(text,/筛选及期间/);
    const versions = [...text.matchAll(/^(来源|范围|查询)版本  ([\da-f]{64})/gm)].map(m => m[2]);
    assert.equal(versions.length,3);
    // Preserve the browser's two small synthetic hand-offs alongside the screenshots.
    if (keepSmallPair) {
      assert.equal(path.resolve(process.cwd()),process.env.ABCD_ISOLATED_REGRESSION_ROOT);
      assert.ok(content.length < 4096 && text.length < 4096);
      for (const file of [csv,note]) {
        const name = file.suggestedFilename();
        assert.equal(path.basename(name),name);
        assert.ok(!name.includes(':'));
        await copyFile(await file.path(),path.join('tmp',name),constants.COPYFILE_EXCL);
      }
    }
    return {filename,content,text,versions};
  }
  function paired(left,right) {
    assert.deepEqual(left.versions.slice(0,2),right.versions.slice(0,2));
    assert.notEqual(left.versions[2],right.versions[2]);
  }
  async function checkNotes(detail, pivot, variant) {
    paired(detail,pivot);
    const launch = button('核对交接说明');
    const controls = page.locator('.view-workspace .view-preview-toolbar .table-preview-actions');
    assert.ok(await controls.evaluate(el => {
      const box = el.getBoundingClientRect();
      return [...el.children].every(child => {
        const bounds = child.getBoundingClientRect();
        return bounds.left >= box.left-1 && bounds.right <= box.right+1;
      });
    }),'视图导出与核对控件应无需左右滚动即可操作');
    await launch.click();
    const dialog = page.getByRole('dialog',{ name:'核对交接说明' });
    const first = dialog.getByLabel('明细说明');
    const others = dialog.getByLabel(/透视说明/);
    const result = dialog.getByRole('status');
    const txt = (name,text) => ({ name:name+'.txt', mimeType:'text/plain', buffer: Buffer.from(text) });
    const transmitted = [];
    const observe = req => {
      if (req.postData()?.includes('ABCD 数据交接说明') || req.url().includes('handoff-check-')) transmitted.push(req.url());
    };
    page.on('request',observe);
    let trial = 0;
    async function compare(notes, expected) {
      const chosen = notes.map((s,i) => txt('handoff-check-'+(++trial)+'-'+i,s));
      await others.setInputFiles(chosen);
      await result.getByText(chosen.at(-1).name,{exact:true}).waitFor();
      assert.deepEqual(await result.locator('b').allTextContents(),expected);
      const count = expected.filter(label => label==='范围一致').length;
      assert.equal(await result.locator('strong').innerText(),count ? '范围一致 '+count+' 份' : '未找到范围一致的透视说明');
    }
    const ok = '范围一致', source = '不匹配 · 来源不同', period = '不匹配 · 统计范围不同，请核对账期和筛选';
    const invalid = '证据不足，请选择原始透视说明';
    const {text,versions:[src,scope]} = pivot;
    await first.setInputFiles(txt('收件明细',detail.text));
    if (variant === 'single') {
      // Deliberately preserve amounts, row counts, filename tags and the first 63 digest characters.
      const flip = s => s.slice(0,-1)+(s.endsWith('0') ? '1' : '0');
      const old = text.replace(src,flip(src)), other = text.replace(scope,flip(scope));
      await compare([text,old],[ok,source]);
      await compare([old,other],[source,period]);
      await compare([old,text],[source,ok]);
      await compare([other,old],[period,source]);
      await capture('no-match');
      // Different periods, identical stores and amounts. Only the range can distinguish these notes.
      await compare([text,other],[ok,period]);
      await first.setInputFiles(txt('另一账期',detail.text.replace(scope,flip(scope))));
      await compare([text,other],[period,ok]);
      await first.setInputFiles(txt('恢复原账期',detail.text));
      await compare([text,text.replace('匹配 4 行','匹配 3 行'),text.replace(scope,''),detail.text,text+'\n'+text],
        [ok,'不匹配 · 匹配行数不同',invalid,invalid,invalid]);
      await first.setInputFiles(txt('错误文件',text));
      await result.getByText(/明细证据不足/).waitFor();
      assert.equal(await result.locator('b').count(),0);
      await first.setInputFiles([]);
      await result.getByText(/请同时选择/).waitFor();
    } else {
      await compare([text],[ok]);
      if (variant === 'limited') await result.getByText(/10000 \/ 10001 行 · 明细截断/).waitFor();
      else assert.doesNotMatch(await result.innerText(),/截断/);
      await capture('pair-'+variant);
    }
    await page.keyboard.press('Escape');
    await dialog.waitFor({state:'hidden'});
    await launch.click();
    await result.getByText(/请同时选择/).waitFor();
    assert.equal(await first.inputValue(),'');
    assert.equal(await others.inputValue(),'');
    await button('完成',dialog).click();
    await dialog.waitFor({state:'hidden'});
    page.off('request',observe);
    assert.deepEqual(transmitted,[]);
  }
  async function packaged() {
    const [file] = await Promise.all([page.waitForEvent('download'),button('下载交接包').click()]);
    const name = file.suggestedFilename();
    assert.match(name,/\.zip$/);
    // Decode independently with the standard library, including ZIP CRCs and CSV quoting.
    const check = [
      'import csv, decimal, io, json, sys, zipfile',
      'z = zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read()))',
      'stem = sys.argv[1]',
      'calc = stem+("_透视复算.csv" if stem.endswith("透视结果") else "_明细复算.csv")',
      'assert sorted(z.namelist()) == sorted([stem+".csv",stem+".txt",calc]) and z.testzip() is None',
      'read = lambda path:z.read(path).decode("utf-8-sig")',
      'assert calc in read(stem+".txt")',
      'exact = list(csv.reader(io.StringIO(read(calc))))',
      'display = list(csv.reader(io.StringIO(read(stem+".csv"))))',
      'assert list(map(len,exact)) == list(map(len,display)) and exact[0] == display[0]',
      'amounts = [decimal.Decimal(line[-1]) for line in exact[1:]] if exact[0][-1]=="金额" else []',
      'print(json.dumps(dict(text=read(stem+".txt"),count=len(exact)-1,rows=exact[:10],display=display[:10],total=str(sum(amounts)))))',
    ].join('\n');
    const data = JSON.parse(execFileSync(process.env.ABCD_PYTHON,
      ['-I','-B','-X','utf8','-c',check,name.slice(0,-4)],{input:await readFile(await file.path())}));
    assert.ok(data.text.includes(name.replace(/\.zip$/,'.csv')));
    assert.ok(data.text.includes('复算.csv'));
    data.versions = [...data.text.matchAll(/^(来源|范围|查询)版本  ([\da-f]{64})/gm)].map(m => m[2]);
    assert.equal(data.versions.length,3);
    return data;
  }
  async function stale(control, type) {
    const downloads = [];
    const watch = value => downloads.push(value);
    page.on('download',watch);
    const refreshed = page.waitForResponse(res => res.url() === base+'/api/table-query' && res.status() === 200
      && (type === 'pivot' ? res.request().postDataJSON().queries : res.request().postDataJSON().mode === 'detail'));
    const refused = page.waitForResponse(res => res.url() === base+'/api/table-query' && res.status() === 409);
    await control.click();
    const rejected = await refused;
    assert.equal((await rejected.json()).code,'QUERY_VERSION_CHANGED');
    assert.ok(rejected.request().postDataJSON().expectedQueryVersion);
    await page.getByText(/结果发生变化，未导出/).waitFor();
    await (await refreshed).finished();
    await page.locator('.csv-handoff').waitFor({state:'hidden'});
    assert.deepEqual(downloads,[]);
    page.off('download',watch);
  }

  async function checkShopIdentity() {
    const header = '店铺标记,店铺编号,订单号,金额,备注';
    const name = '同号原表';
    await openFile(page,sample(name,[header,'直营,A,001,100,',',A,002,100,']));
    const incoming = sample('另一店',[header,'直营,B,001,250,乙店',',B,002,250,乙店']);
    for (const rule of ['overwrite','fill']) {
      await openFile(page,incoming,[name,'订单号','店铺编号',rule]);
    }
    await openFile(page,sample('同店更名',[header,'新名称,A,001,120,同店修正']),[name,'订单号','店铺编号','rename']);
    await view(name,'detail','跨店核对');
    const result = await deliver(exp);
    const [head,...rows] = result.content.split(/\r?\n/);
    assert.equal(head,header);
    assert.deepEqual(rows.sort(),[',A,002,100,',',B,002,250,乙店','新名称,A,001,120,同店修正','直营,B,001,250,乙店'].sort());
    await capture('verified');
    await checkMixedCards();
    return {blocked:['overwrite','fillEmpty'],markers:['直营','空'],sameStoreCorrection:120,retained:rows.length,mixedCards:0};
  }

  async function checkMixedCards() {
    const heading = '门店,子订单号,品类,金额,成本';
    await openFile(page,sample('成本原表',[heading,'甲店,D001,上装,60,40','乙店,D002,下装,40,20']));
    await view('成本原表','pivot','成本核对','门店');
    const headers = {'X-BI-User-Workspace-Key':'user-main','X-BI-Workspace-Key':'main'};
    const {config} = await (await page.request.get(base+'/api/dashboard-data',{headers})).json();
    const {tableKey,viewKey} = config.tableViews.find(item=>item.name==='成本核对');
    const independent = config.tableViews.find(item=>item.name==='跨店核对').tableKey;
    const dashboardKey = 'check_'+mode;
    async function saveFixture(endpoint,data) {
      const response = await page.request.post(base+'/api/'+endpoint,{data,headers:{
        ...headers,'X-BI-Request-Key':dashboardKey+'-'+endpoint,
      }});
      assert.ok(response.ok(),await response.text());
      return response.json();
    }
    const created = await saveFixture('dashboards',{name:'经营核对',dashboardKey});
    const revision = created.config.dashboards.find(item=>item.key===dashboardKey).templateRevision;
    const widgets = [
      {id:'sales',title:'销售额',measure:'金额',tableKey},
      {id:'cost',title:'成本',measure:'成本',tableKey},
      {id:'other',title:'独立来源',measure:'金额',tableKey:independent},
    ].map(item=>({...item,dataMode:'table',type:'metric',aggregation:'sum'}));
    widgets.push({id:'matrix',title:'透视',type:'pivot',tableKey,viewKey});
    const layout = widgets.map(({id},i)=>({i:id,x:i%2*6,y:Math.floor(i/2)*5,w:6,h:5}));
    await saveFixture('dashboard-modules',{dashboardKey,dashboardName:'经营核对',expectedDashboardRevision:revision,widgets,filters:[],layout});
    await page.goto(home+'&area=dashboards&dashboard='+dashboardKey);
    const metric = id => page.locator('[data-widget-id="'+id+'"] .widget-card > strong');
    await button('编辑').click();
    assert.equal(await amount(metric('sales')),100);
    assert.equal(await amount(metric('other')),720);
    await page.locator('[data-widget-id="matrix"] .pivot-table').waitFor();
    await metric('cost').click();
    await page.locator('.semi-select:visible').filter({hasText:'求和'}).last().waitFor();
    await correct(sample('成本更正',[heading,'甲店,D001,上装,150,90']),['成本原表','子订单号','门店']);
    const retry = button('重新核对看板');
    for (const [was,next] of [['求和','平均值'],['平均值','求和']]) {
      await page.locator('.semi-select:visible').filter({hasText:was}).last().click();
      await page.locator('.semi-select-option:visible').filter({hasText:next}).first().click();
      await page.locator('.semi-select-option:visible').first().waitFor({state:'hidden'});
      await retry.nth(2).waitFor();
      assert.equal(await retry.count(),3);
      assert.equal(await metric('sales').count()+await metric('cost').count(),0);
      assert.equal(await amount(metric('other')),720);
      assert.equal(await page.locator('[data-widget-id="matrix"] .pivot-drill-cell').count(),0);
    }
    await page.locator('.dashboard-toolbar-more-menu summary').click();
    assert.ok(await page.getByRole('button',{name:/同源数据版本不一致/}).isDisabled());
    await page.keyboard.press('Escape');
    await capture('mixed');
    await retry.first().click();
    assert.equal(await amount(metric('sales')),190);
    assert.equal(await amount(metric('cost')),110);
    assert.equal(await amount(metric('other')),720);
    await page.locator('[data-widget-id="matrix"] .pivot-drill-cell').first().waitFor();
    await button('保存改动').waitFor();
    assert.equal(await retry.count(),0);
    await capture('verified-dashboard');
  }

  // Only one source, no pre-loaded views or configuration writes through the API.
  const header = '门店,子订单号,下单时间,品类,金额';
  await openFile(page,small);
  const smallDetail = await view('四行原表','detail','小额明细');
  const smallPivot = await view('四行原表','pivot','小额透视','门店');
  await page.reload();
  assert.equal(await amount(total),100);
  function verifySmall(csv, firstAmount) {
    const [columns,...rows] = csv.split(/\r?\n/).map(row => row.split(','));
    for (const [store,top,bottom] of [[shop,firstAmount,20],[other,30,40],['总计',firstAmount+30,60]]) {
      const row = rows.find(([name]) => name===store);
      assert.ok(row,'未找到分店或总计 '+store);
      for (const [kind,value] of [['上装',top],['下装',bottom],['总计',top+bottom]]) {
        const index = columns.findIndex(title => title.startsWith(kind+' · '));
        assert.equal(Number(row[index]),value,store+' · '+kind);
      }
    }
  }
  const initial = await deliver(pivotExport);
  verifySmall(initial.content,10);
  assert.match(initial.content.split('\n')[0],/求和 · 金额/);
  assert.doesNotMatch(initial.content,/子订单号/);
  assert.match(initial.text,/实际计算为求和 · 金额.*完整总计 100/);
  await capture('automatic');
  await page.locator('#pivot-config-tab-values').click();
  const first = values.first();
  await select(first.locator('.semi-select').nth(0),'平均值');
  await matrix.locator('th').filter({hasText:'平均值 · 金额'}).first().waitFor();
  assert.equal(await amount(total),25);
  const manual = '按门店合计（元）';
  await first.locator('input').first().fill(manual);
  await select(first.locator('.semi-select').nth(1),'子订单号');
  await select(first.locator('.semi-select').nth(0),'求和');
  assert.equal(await first.locator('input').first().inputValue(),manual);
  await select(first.locator('.semi-select').nth(1),'金额');
  await button('添加值').click();
  assert.equal((await values.nth(1).locator('.semi-select').nth(1).innerText()).trim(),'金额');
  await select(values.nth(1).locator('.semi-select').nth(0),'计数');
  await matrix.locator('th').filter({hasText:'记录数'}).first().waitFor();
  assert.equal(await amount(total.first()),100);
  assert.equal(await amount(total.nth(1)),4);
  await button('删除值',values.nth(1)).click();
  await save();
  await page.goto(smallPivot);
  await matrix.locator('th').filter({hasText:manual}).first().waitFor();
  assert.match(await page.locator('.pivot-table-shell .pivot-value-basis').innerText(),/自定义名称.*求和 · 金额/);
  await correct(correction,['四行原表','子订单号','门店']);
  await stale(pivotExport,'pivot');
  assert.equal(await amount(total),revised);
  const latest = await deliver(pivotExport,true);
  verifySmall(latest.content,corrected);
  assert.notEqual(latest.filename,initial.filename);
  assert.notEqual(latest.versions[0],initial.versions[0]);
  assert.match(latest.content.split('\n')[0],/按门店合计（元）/);
  assert.match(latest.text,new RegExp('自定义名称.*实际计算为求和 · 金额.*完整总计 '+revised));
  await capture('manual');
  await page.goto(smallDetail);
  const lines = await deliver(exp,true);
  const records = lines.content.split(/\r?\n/);
  assert.equal(records[0],header);
  assert.equal(records.length,5);
  assert.equal(records.slice(1).reduce((n,row) => n+Number(row.split(',').at(-1)),0),revised);
  const keyed = records.slice(1).map(row => row.split(',')).map(([store,id,,,value]) => [store,id,Number(value)]);
  assert.deepEqual(keyed.sort(),[[shop,'001',corrected],[shop,'002',20],[other,'001',30],[other,'002',40]].sort());
  paired(latest,lines);
  await checkNotes(lines,latest,'single');

  // Import consumes a single spreadsheet guard. The second shop retains one literal quote.
  const guarded = '@'+shop;
  await openFile(page,sample('精度原表',['门店,子订单号,下单时间,品类,识别码,金额', ...[
    [guarded,'001','上装','"1,234.125"'],[guarded,'002','退货','-30.25'],["''"+guarded,'003','上装','+10'],
    ['总计','004','总计','20'],['','005','上装','22'],['（空）','006','上装','38'],[other,'007','折扣','-0.004'],
  ].map(([store,id,kind,value])=>[store,id,'2026-12-26',kind,'123456789012345'+id,value].join(','))]));
  await view('精度原表','pivot','精度透视','门店');
  await total.waitFor();
  const rowLabels = await matrix.locator('tbody th').allInnerTexts();
  for (const label of ['原值「（空）」','原值「总计」','（空）']) assert.ok(rowLabels.includes(label));
  assert.equal(await amount(total),1293.87);
  const precise = await packaged();
  await capture('precision');
  const [titles,...body] = precise.rows;
  assert.ok(titles.includes('原值「总计」 · 求和 · 金额'));
  const groupTotals = Object.fromEntries(body.map(row=>[row[0],row.at(-1)]));
  assert.deepEqual([groupTotals['（空）'],groupTotals['原值「（空）」'],groupTotals['原值「总计」']],['22','38','20']);
  assert.deepEqual([groupTotals["'"+guarded],groupTotals["''"+guarded]],['1203.875','10']);
  assert.equal(Number(groupTotals['总计']),1293.871);
  await view('精度原表','detail','精度明细');
  const exact = await packaged();
  paired(precise,exact);
  await checkNotes(exact,precise,'package');
  assert.equal(exact.total,'1293.871');
  assert.equal(exact.count,7);
  assert.deepEqual(exact.rows.slice(1).map(row=>row[1]).sort(),['001','002','003','004','005','006','007']);
  for (const [store,id,,,code] of exact.rows.slice(1)) {
    assert.equal(code,'123456789012345'+id);
    if (['001','003'].includes(id)) assert.equal(store.replace(/^'/,''),(id==='001'?'':"'")+guarded);
  }
  assert.deepEqual(exact.display.map(row=>row[0]),exact.rows.map(row=>row[0]));
  assert.equal(exact.display.find(row=>row[1]==='001').at(-1),'1,234.125');
  assert.equal(exact.display.find(row=>row[1]==='003').at(-1),"'+10");
  assert.deepEqual(exact.rows.filter(row=>row.at(-1).startsWith('-')).map(row=>row.at(-1)).sort(),['-0.004','-30.25']);
  assert.equal(exact.display.filter(row=>row.at(-1).startsWith("'-")).length,2);
  assert.match(exact.text,/2  文本  "子订单号"[\s\S]*5  文本  "识别码".*待核[\s\S]*6  十进制  "金额"/);
  assert.match(exact.text,/首字符为单引号，仅去掉一个/);
  await page.locator('.csv-handoff').getByText(/1 列类型待核，已按文本保留，见说明/).waitFor();
  await capture('handoff');
  await page.reload();
  const reissued = await packaged();
  assert.deepEqual(exact.versions,reissued.versions);
  assert.deepEqual(exact.rows,reissued.rows);

  await openFile(page,sample('仅编号',['门店,子订单号,品类',shop+',001,上装',other+',005,下装']));
  await view('仅编号','pivot','手选编号','门店');
  await page.reload();
  await matrix.locator('th').filter({hasText:'求和 · 子订单号'}).first().waitFor();
  assert.equal(await amount(total),6);

  await page.goto(study);
  await page.locator('#pairs summary').filter({ hasText:'财务情境' }).click();
  for (const name of ['表头待核','规范原表','跨店新增','同店更正']) {
    files.push(await download('下载财务'+variant+'·'+name));
  }
  await openFile(page, files[0]);
  await page.goto(home);
  await page.locator('.left-rail .rail-button[title="工作流"]').click();
  await page.getByRole('button',{name:'订单量怎么变了？'}).click();
  const hint = page.getByRole('region',{name:'分析范围'});
  await hint.getByText(/仅作提示，未自动替换字段/).waitFor();
  assert.match(await hint.innerText(),/门店.*子订单号.*下单时间/);
  assert.ok(await page.getByRole('button',{name:'生成复盘',exact:true}).isDisabled());
  await capture('headers');
  await openFile(page, files[1]);
  await openFile(page, files[2], canonical);

  const pivot = await view('规范原表','pivot','财务交接-透视','店铺标记');
  const detail = await view('规范原表','detail','财务交接-明细','子订单编号');
  async function verifyTotals(amount) {
    await page.goto(pivot);
    const table = page.locator('.pivot-table');
    const grand = table.locator('tfoot td.pivot-grand-total-cell');
    assert.equal(Number((await grand.innerText()).replaceAll(',','')),amount);
    const body = await table.locator('tbody').innerText();
    assert.ok(body.includes(shop) && body.includes(other));
    const receipt = await deliver(pivotExport);
    const content = receipt.content.replaceAll(',','');
    assert.ok(content.includes(String(amount)));
    assert.ok(receipt.text.includes('完整总计 '+amount));
    assert.ok(receipt.text.includes('匹配 10001 行'));
    await capture(amount === before ? 'before' : 'after');
    return receipt;
  }
  const oldTotals = await verifyTotals(before);
  await page.goto(detail);
  await page.locator('.view-workspace table.full-table tbody tr').nth(1).waitFor();
  assert.match(await exp.innerText(),/仅导出前 10,000 行/);
  await correct(files[3],canonical);
  await stale(exp,'detail');
  const csv = await deliver(exp);
  const rows = csv.content.split(/\r?\n/).slice(1);
  assert.equal(rows.length,10000);
  assert.match(csv.filename,/仅前10000行_共10001行_/);
  assert.match(csv.text,/匹配 10001 行[\s\S]*实交 10000 行 · 未交 1 行[\s\S]*未交第 10001 至 10001 行/);
  const limited = await packaged();
  assert.equal(limited.count,10000);
  assert.match(limited.text,/实交 10000 行 · 未交 1 行/);
  assert.deepEqual(limited.versions,csv.versions);
  assert.ok(rows.slice(0,2).every(row => row.includes('00001')));
  assert.ok(rows.slice(0,2).some(row => row.includes(shop)) && rows.slice(0,2).some(row => row.includes(other)));
  assert.ok(rows.some(row => row.includes('00051') && row.includes(shop)
    && row.split(',').at(-1).replaceAll('"','') === (alt ? '109' : '99')));
  await capture('delivery');
  const totals = await verifyTotals(after);
  paired(totals,csv);
  await checkNotes(limited,totals,'limited');
  assert.notEqual(totals.versions[0],oldTotals.versions[0]);

  // Keep three previews open while D001 moves past the end of the first page.
  const paginationHeader = '店铺标记,子订单编号,品类,金额';
  const code = n => String(n).padStart(3,'0');
  const invoice = (id,value=id) => ['甲店','D'+code(id),'上装',code(value)].join(',');
  const invoices = Array.from({length:100},(_,i) => invoice(i+1));
  await openFile(page,sample('分页原表',[paginationHeader,...invoices]));
  const grouped = await view('分页原表','pivot','分页透视','店铺标记');
  await view('分页原表','detail','分页明细','金额');
  const detailRows = page.locator('.view-workspace .full-table tbody tr');
  const visibleIds = async () => (await detailRows.allTextContents()).map(row => row.match(/D\d{3}/)?.[0]);
  await detailRows.nth(49).waitFor();
  const initialIds = await visibleIds();
  assert.equal(initialIds[0],'D001');
  async function flip(tab,control,offset,status=200) {
    const [response] = await Promise.all([tab.waitForResponse(res => res.url() === base+'/api/table-query'
      && res.request().postDataJSON().offset === offset),control.click()]);
    const request = response.request().postDataJSON();
    assert.match(request.expectedQueryVersion,/^[a-f0-9]{64}$/);
    assert.equal(response.status(),status);
    const body = await response.json();
    if (status === 409) {
      assert.equal(body.code,'QUERY_VERSION_CHANGED');
      await tab.getByText(/从第一页重新核对/).first().waitFor();
    } else assert.equal(body.tableQuery.queryVersion,request.expectedQueryVersion);
    return body.tableQuery;
  }
  const next = tab => button('下一页',tab.locator('.table-pagination'));
  await flip(page,next(page),50);
  await detailRows.first().filter({hasText:'D051'}).waitFor();
  assert.equal(new Set(initialIds.concat(await visibleIds())).size,100);
  await flip(page,button('首页',page.locator('.table-pagination')),0);
  await detailRows.first().filter({hasText:'D001'}).waitFor();
  const raw = await page.context().newPage(), drill = await page.context().newPage();
  for (const tab of [raw,drill]) {
    tab.setDefaultTimeout(20000);
    tab.on('pageerror', error => assert.fail(error.message));
  }
  await raw.goto(home+'&area=sources');
  await raw.locator('.source-assets .asset-item-main').filter({hasText:'分页原表'}).click();
  await raw.locator('.source-page-header h1').filter({hasText:'分页原表'}).waitFor();
  await button('抽查原表',raw).click();
  const preview = raw.locator(alt ? '.su-table tbody tr' : '.relationship-preview-table tbody tr');
  await preview.nth(alt?29:49).waitFor();
  await drill.goto(grouped);
  await drill.locator('.pivot-table .pivot-drill-cell button').first().click();
  const sheet = drill.locator('.drilldown-sheet');
  await sheet.locator('tbody tr').nth(49).waitFor();
  await correct(sample('分页更正',[paginationHeader,invoice(1,101)]),['分页原表','子订单编号','店铺标记']);
  await flip(page,next(page),50,409);
  await capture('changed-page');
  await flip(raw,alt ? button('下一页',raw.locator('.su-pages')) : next(raw),alt?30:50,409);
  await flip(drill,next(drill),50,409);
  await button('重试',raw.locator('.operation-feedback')).click();
  await preview.nth(alt?29:49).waitFor();
  await flip(raw,alt ? button('下一页',raw.locator('.su-pages')) : next(raw),alt?30:50);
  await button('重试',sheet).click();
  await sheet.waitFor({state:'hidden'});
  await drill.locator('.pivot-table .pivot-drill-cell button').first().click();
  await sheet.locator('tbody tr').nth(49).waitFor();
  await flip(drill,next(drill),50);
  await raw.close();
  await drill.close();
  await button('重试',page.locator('.operation-feedback')).click();
  await detailRows.first().filter({hasText:'D002'}).waitFor();
  const latestIds = await visibleIds();
  await flip(page,next(page),50);
  await detailRows.first().filter({hasText:'D052'}).waitFor();
  const finalIds = latestIds.concat(await visibleIds());
  assert.equal(finalIds.at(-1),'D001');
  assert.equal(new Set(finalIds).size,100);
  const invoiceCsv = await deliver(exp);
  assert.deepEqual(invoiceCsv.content.match(/D\d{3}/g),finalIds);
  return { variant, before, after, matched:10001, exported:rows.length, staleDownloads:0,
    material:small.name,delivery:{matrix:latest.filename,detail:lines.filename},handBuilt:{before:100,after:revised,automatic:true,manual:true,matched:4}, paging:{unique:100,refused:['detail','source','drilldown']} };
}
