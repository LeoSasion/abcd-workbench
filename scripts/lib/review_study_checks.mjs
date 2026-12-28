import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import path from 'node:path';

// A rehearsal is always separate from human observations. No product or remote service is involved.
export async function checkReviewStudy(browser) {
  const root = process.cwd();
  assert.equal(root, process.env.ABCD_ISOLATED_REGRESSION_ROOT);
  assert.equal(path.basename(path.dirname(root)), 'tmp');
  const url = pathToFileURL(path.join(root, 'docs/quality/review-study.html')).href;
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
  const errors = [];
  await context.route('**/*', route => route.request().url() === url ? route.continue() : route.abort());
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(6000);
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(url);
    const field = key => page.locator('#' + key);
    const summary = () => field('stats').innerText();
    // Exercise each real file without issuing a burst of dozens of downloads.
    let nextDownload = 0;
    async function download(name) {
      if (nextDownload > performance.now()) await delay(nextDownload - performance.now());
      nextDownload = performance.now() + 180;
      const [file] = await Promise.all([page.waitForEvent('download'),page.getByRole('button',{name}).click()]);
      return readFile(await file.path(), 'utf8');
    }
    const load = async data => {
      await field('file').setInputFiles({name:'test.json', mimeType:'application/json', buffer:Buffer.from(JSON.stringify(data))});
      await page.locator('#message:not(:empty)').waitFor({state:'attached'});
    };
    assert.equal(await page.locator('body').evaluate(el => el.scrollWidth <= innerWidth), true);
    assert.equal((await download('下载订单表')).trim().split('\n').length, 15);
    await field('phase').selectOption('复访');
    assert.equal((await download('下载订单表')).trim().split('\n').length, 15);
    for (const name of ['下载售后表','下载资金表']) assert.equal((await download(name)).trim().split('\n').length, 5);
    await field('seconds').fill('180');
    for (let i=0; i<3; i++) await field('task'+i).selectOption('独立完成');
    await field('save').click();
    assert.match(await summary(), /独立完成 1 \/ 1/);
    assert.ok(await field('d7').isDisabled());
    assert.ok(await field('review').isDisabled());
    const data = JSON.parse(await download('下载进度'));
    assert.equal(data.mode, 'practice');
    assert.equal(data.version, 5);
    const [row] = data.rows;
    await page.getByText('分段计时与重复操作', { exact:false }).click();
    await field('timer').click();
    await field('timer').click();
    await field('save').click();
    assert.match(await field('message').innerText(), /停止计时/);
    await field('cancelTimer').click();
    assert.ok(Number(await field('seconds').inputValue()) >= 1);
    for (let i=0; i<3; i++) assert.equal(await field('stage'+i).inputValue(), '');
    for (let i=0; i<4; i++) await field('timer').click();
    assert.equal(await field('cancelTimer').isDisabled(), true);
    for (let i=0; i<3; i++) await field('stage'+i).fill(String([80,40,60][i]));
    await field('seconds').fill('180');
    await field('repeat').selectOption('独立完成');
    await field('again').fill('95');
    await field('steps0').fill('6');
    await field('steps1').fill('2');
    await field('steps2').fill('3');
    await field('save').click();
    assert.match(await field('message').innerText(), /返工/);
    await field('steps2').fill('1');
    await field('save').click();
    assert.match(await summary(), /首份结果 80 秒/);
    assert.match(await summary(), /中位数 95 秒.*降幅中位数 66.7%.*累计返工 1 次/);
    assert.match(await summary(), /独立完成率 100.0%.*10 分钟内独立完成 1 \/ 1/);
    assert.match(await summary(), /3 分钟内独立完成重复任务 1 \/ 1.*至少减半 1 \/ 1/);
    const timed = JSON.parse(await download('下载进度'));
    const reported = { ...timed.rows[0], seconds:600, stages:null, again:180, steps:[6,3,0] };
    const assisted = { ...reported, id:'a01234567890', repeat:'提示后完成', tasks:['提示后完成',...row.tasks.slice(1)] };
    const slower = { ...reported, id:'a91234567890', seconds:601, again:181, steps:[6,7,2] };
    await page.reload();
    await load({...timed, rows:[reported,assisted,slower]});
    assert.match(await summary(), /独立完成率 66.7%.*10 分钟内独立完成 1 \/ 3/);
    assert.match(await summary(), /3 分钟内独立完成重复任务 1 \/ 3.*至少减半 1 \/ 2/);
    await page.reload();
    await load(timed);
    assert.match(await summary(), /重复更新与复盘独立完成 1 \/ 1/);
    assert.equal(await field('steps0').inputValue(), '6');
    const {pairs,order,limits,...previous} = row;
    const {steps,again,repeat,stages,...legacy} = previous;
    await page.reload();
    await load({version:2,mode:'practice',rows:[previous]});
    assert.match(await summary(), /独立完成 1 \/ 1/);
    await page.reload();
    await load({version:1,mode:'practice',rows:[legacy]});
    assert.match(await summary(), /独立完成 1 \/ 1/);
    assert.doesNotMatch(await summary(), /配置步数降幅/);
    const past = n => new Date(Date.parse(row.start)-n*86400000).toISOString().slice(0,10);
    const old = { ...row, start:past(28), d7:'主动完成', d28:'主动完成' };
    const incomplete = { ...row, id:'a12233445566', start:past(7), d7:'失访', seconds:25 };
    await page.reload();
    await load({...data, rows:[old,incomplete,{...row,id:'b12233445566'}]});
    await field('phase').selectOption('复访');
    assert.equal(await field('basisDate').inputValue(),past(29));
    for (const [name,n] of [['订单',6],['售后',2]]) {
      const lines = (await download('下载'+name+'表')).split('\n');
      assert.equal(lines.filter(line => line.includes(past(29))).length,n);
    }
    assert.equal((await download('下载资金表')).trim().split('\n').length,7);
    assert.match(await summary(), /第 7 天\s+主动完成 1 \/ 2 人.*失访 1/);
    assert.match(await summary(), /两段持续复用 1 \/ 1 人/);
    await field('d28').selectOption('提醒后完成');
    await field('review').selectOption('独立完成');
    await field('save').click();
    assert.match(await summary(), /两段持续复用 0 \/ 1 人/);
    assert.match(await summary(), /同对象复核独立完成 1 \/ 1/);
    await page.getByText('财务情境 · 跨店更新和交接').click();
    assert.match(await field('s1r0title').innerText(), /材料甲 · ABCD/);
    for (const variant of ['甲','乙']) {
      const csv = async name => (await download('下载财务'+variant+'·'+name)).trim().split(/\r?\n/).map(line => line.split(','));
      assert.deepEqual((await csv('表头待核'))[0].slice(0,3),['门店','子订单号','下单时间']);
      const [, ...source] = await csv('规范原表');
      const [,cross] = await csv('跨店新增');
      const [,correct] = await csv('同店更正');
      assert.equal(source.length,10000);
      assert.equal(source[0][1],cross[1]);
      assert.notEqual(source[0][0],cross[0]);
      assert.deepEqual(source[50].slice(0,2),correct.slice(0,2));
      source.push(cross);
      source[50] = correct;
      assert.equal(source.reduce((total,item) => total+Number(item[4]),0),variant === '甲' ? 100339 : 200439);
    }
    await field('person').selectOption('');
    assert.equal(await field('basisDate').inputValue(),'');
    await field('extraOnly').check();
    assert.equal(await field('task0').isDisabled(),true);
    assert.match(await field('s1r0title').innerText(), /材料甲 · 原有表格流程/);
    for (const r of [0,1]) {
      const id = 's1r'+r;
      await field(id+'result').selectOption('独立完成');
      for (const [i,n] of (r ? [110,3,0,0,0,0,2] : [230,8,1,1,0,0,1]).entries()) await field(id+i).fill(String(n));
    }
    await field('save').click();
    assert.match(await summary(), /独立完成 3 \/ 3 人/);
    assert.match(await summary(), /财务 · 两种流程均独立完成 1 \/ 1 人.*120 秒.*62.5%/);
    assert.match(await summary(), /财务 · ABCD独立完成 1 \/ 1 人.*正确暂停 2 次/);
    assert.equal(await page.locator('body').evaluate(el => el.scrollWidth <= innerWidth),true);
    const pairFile = JSON.parse(await download('下载进度'));
    const extra = pairFile.rows.at(-1);
    assert.equal(extra.tasks,null);
    await page.reload();
    await load(pairFile);
    assert.match(await summary(), /首轮三项与复访 · 3 人/);
    assert.match(await summary(), /财务 · 两种流程均独立完成 1 \/ 1/);
    await page.getByText('运营情境 · 先待办后执行').click();
    const firstOrders = await download('下载运营乙·订单');
    assert.match(firstOrders,/Q01/);
    await field('s0r1phase').selectOption('复查');
    assert.notEqual(firstOrders,await download('下载运营乙·订单'));
    await field('s0r0result').selectOption('独立完成');
    await field('s0r0day').fill(row.start);
    for (let i=0; i<7; i++) await field('s0r0'+i).fill(i ? '0' : '155');
    await field('save').click();
    assert.match(await field('message').innerText(),/第 2 天/);
    await field('s0r0result').selectOption('执行已登记，待跨日复查');
    await field('save').click();
    assert.match(await summary(),/运营 · 原有表格流程独立完成 0 \/ 1 人.*待复查 1 人/);
    await field('s0r0day').fill(past(2));
    await field('s0r0result').selectOption('独立完成');
    await field('save').click();
    assert.match(await summary(),/运营 · 原有表格流程独立完成 1 \/ 1 人/);
    // The four new scenes use the same scorecard for both tools. Practice
    // results, blind-reader failures and abandonment all survive a round trip.
    const v3 = {...pairFile,version:3,rows:pairFile.rows.map(({limits,pairs,...core}) => ({...core,pairs:pairs.slice(0,2)}))};
    await page.reload();
    await load(v3);
    assert.match(await summary(), /财务 · 两种流程均独立完成 1 \/ 1/);
    await field('person').selectOption(extra.id);
    assert.deepEqual(JSON.parse(await download('下载进度')),pairFile);
    for (const name of ['多店运营','运营续做','财务手建','接手盲读']) {
      await page.locator('#pairs summary').filter({hasText:name+'情境'}).click();
    }
    for (const [r,v] of ['甲','乙'].entries()) {
      const csv = async name => (await download('下载'+name)).trim().split(/\r?\n/).slice(1).map(line => line.split(','));
      for (const [n,label] of ['文件一','文件二'].entries()) {
        await field('s2r'+r+'phase').selectOption(label);
        const base = '多店运营'+v+'·';
        const headers = await csv(base+'出库单头');
        const lines = await csv(base+'出库明细');
        assert.equal(lines.length,n===r ? 22 : 28);
        assert.deepEqual(lines.map(l => l[1]),headers.map(h => h[0]));
        const sum = rows => rows.reduce((t,row) => t+Number(row[5]),0);
        assert.deepEqual([sum(lines.slice(0,14)),sum(lines.slice(14))],[16800,9600]);
        assert.equal((await csv(base+'库存快照')).length,15);
      }
      for (const phase of ['起始','更新','同名对照']) {
        await field('s3r'+r+'phase').selectOption(phase);
        for (const [label,col] of [['售后',7],['资金',6]]) {
          const amounts = (await csv('运营续做'+v+'·'+label)).map(row => Number(row[col]));
          assert.deepEqual(amounts.slice(0,2),[10,10]);
          assert.equal(amounts[2]+amounts[3],phase==='更新' ? 4 : 80);
        }
      }
      const rows = await csv('财务手建'+v+'·四行原表');
      const [fix] = await csv('财务手建'+v+'·同店更正');
      const total = list => list.reduce((t,row) => t+Number(row[4]),0);
      assert.equal(total(rows),100);
      assert.equal(total(rows.map(row => row[0]===fix[0] && row[1]===fix[1] ? fix : row)),r ? 95 : 190);
      assert.equal(rows.reduce((t,row) => t+Number(row[1]),0),6);
      assert.equal(new Set(rows.map(row => row[1])).size,2);
      const many = [...await csv('财务手建'+v+'·万行原表'), ...await csv('财务手建'+v+'·跨店追加')];
      assert.equal(many.length,10001);
      assert.equal(total(many),r ? 200350 : 100250);
      const matrix = await download('下载接手盲读'+v+'·金额交付');
      assert.match(matrix,r ? /明细版本 05[\s\S]*矩阵 L · 版本 05 · 金额求和 95[\s\S]*丙店明细 001 \/ 002 · 5 \/ 20/
        : /明细版本 02[\s\S]*矩阵 M · 版本 02 · 金额求和 190[\s\S]*甲店明细 001 \/ 002 · 100 \/ 20/);
      assert.match(matrix,/001 \/ 002 · 30 \/ 40[\s\S]*匹配 10,001/);
      for (const [i,label] of ['复核件一','复核件二'].entries()) {
        const text = await download('下载接手盲读'+v+'·'+label);
        assert.match(text,r ? /Q01[\s\S]*5 单.*3 单 · 下降/ : /P01[\s\S]*2 单.*4 单 · 改善/);
        assert.ok(text.includes(r===i ? '测算待确认 · 已记录 0 期' : '已记录复核 · 1 期 · 下次复查日 '+(r?'2027-01-09':'2026-12-27')));
      }
    }
    const result = async (id,status,handoff,verdict='暂停与放行均正确') => {
      await field(id+'result').selectOption(status);
      await field(id+'verdict').selectOption(verdict);
      await field(id+'handoff').selectOption(handoff);
      await field(id+'impact').selectOption('无严重错误');
      for (const [i,n] of [120,3,0,0,0,0,1,0,0,0,0,0].entries()) await field(id+i).fill(String(n));
    };
    assert.match(await field('s2r0title').innerText(), /材料甲 · ABCD/);
    await result('s2r0','独立完成','读者独立复核通过','仅暂停正确');
    await field('save').click();
    assert.match(await field('message').innerText(),/正常放行对照/);
    await field('s2r0verdict').selectOption('暂停与放行均正确');
    await field('s2r06').fill('0');
    await field('save').click();
    assert.match(await field('message').innerText(),/正确暂停次数/);
    await field('s2r06').fill('1');
    await result('s2r1','提示后完成','提示后复核通过');
    await result('s3r1','放弃','未复核','仅暂停正确');
    await result('s4r0','独立完成','复核失败');
    await field('s4r011').fill('1');
    await field('s4r0impact').selectOption('已交出或执行');
    await result('s5r1','独立完成','复核失败');
    await field('save').click();
    assert.match(await field('message').innerText(),/请核对盲读/);
    await field('s5r1result').selectOption('未完成');
    await field('s5r1verdict').selectOption('仅放行正确');
    await field('s5r16').fill('0');
    await field('s5r19').fill('1');
    await field('s5r110').fill('1');
    await field('save').click();
    assert.match(await field('message').innerText(),/严重错误情况和次数/);
    await field('s5r1impact').selectOption('交付前自纠');
    await page.getByText('单表、双表与三表保存观察', {exact:false}).click();
    await field('limit0').selectOption('保存受阻');
    await field('limit2').selectOption('保存成功');
    await field('save').click();
    const outcomes = await summary();
    assert.match(outcomes,/多店运营 · ABCD独立判断、无需回表重做且交接通过 1 \/ 1 次（100.0%）/);
    assert.match(outcomes,/多店运营 · 两种流程均独立完成 0 \/ 1 人/);
    assert.match(outcomes,/运营续做 · ABCD独立完成 0 \/ 1 人.*放弃 1 人/);
    assert.match(outcomes,/财务手建 · ABCD独立判断、无需回表重做且交接通过 0 \/ 1 次.*复核失败 1/);
    assert.match(outcomes,/接手盲读 · ABCD独立完成 0 \/ 1 人.*错版或错标 1 次.*遗漏复核 1 次/);
    assert.match(outcomes,/仅一张表 · 保存受阻 1 \/ 1 人/);
    assert.doesNotMatch(outcomes,/仅两张表 · 保存受阻/);
    assert.match(outcomes,/三张表 · 保存受阻 0 \/ 1 人/);
    assert.match(outcomes,/运营续做 · ABCD首次无严重错误交付 0 \/ 1/);
    assert.equal(await page.locator('body').evaluate(el => el.scrollWidth <= innerWidth),true);
    const progress = JSON.parse(await download('下载进度'));
    await page.reload();
    await load(progress);
    assert.equal(await summary(),outcomes);
    const complete = progress.rows.at(-1);
    const scene = complete.pairs[2][0];
    function amend(change) {
      const changed = structuredClone(complete);
      changed.pairs[2][0] = {...scene,...change};
      return changed;
    }
    const redo = amend({values:scene.values.with(7,1)});
    await page.reload();
    await load({...progress,rows:[complete,{...redo,id:'1234567890ab'}]});
    assert.match(await summary(),/多店运营 · ABCD独立判断、无需回表重做且交接通过 1 \/ 2 次（50.0%）/);
    assert.match(await summary(),/原三项尚无记录/);
    assert.match(await summary(),/多店运营 · ABCD首次无严重错误交付 1 \/ 2/);
    const variants = [amend({}),amend({values:scene.values.with(8,1),impact:'交付前自纠'}),
      amend({values:scene.values.with(11,1),impact:'已交出或执行'}),amend({handoff:'复核失败'})];
    for (const [i,sample] of variants.entries()) {
      sample.id = String(i+1).padStart(12,'0');
      sample.start = past(28);
      sample.d7 = i===0 ? '主动完成' : '失访';
      sample.pairs[2][1] = {...scene,values:scene.values.with(0,150)};
    }
    await page.reload();
    await load({...progress,rows:variants});
    assert.match(await summary(),/多店运营 · ABCD独立判断、无需回表重做且交接通过 3 \/ 4/);
    assert.match(await summary(),/多店运营 · ABCD首次无严重错误交付 1 \/ 4.*交付前自纠 1 次 · 已交出或执行 1 次/);
    assert.match(await summary(),/多店运营 · 双方首次无严重错误交付 1 \/ 4 人.*20.0%/);
    assert.match(await summary(),/仅新增情境 · 第 7 天\s+主动完成 1 \/ 4 人.*失访 3/);
    await field('d28').selectOption('主动完成');
    await field('save').click();
    assert.match(await summary(),/仅新增情境 · 两段持续复用 1 \/ 4 人/);
    const v4 = structuredClone(complete);
    v4.limits.pop();
    for (const part of v4.pairs.flat().filter(Boolean)) delete part.impact;
    await page.reload();
    await load({...progress,version:4,rows:[v4]});
    assert.match(await summary(),/多店运营 · ABCD首次无严重错误交付 0 \/ 1.*未核实 1/);
    assert.match(await summary(),/多店运营 · ABCD独立判断、无需回表重做且交接通过 1 \/ 1/);
    for (const invalid of [
      {...data,rows:[amend({impact:'未选择'})]}, {...data,rows:[amend({values:scene.values.with(8,1)})]},
      {...data,rows:[amend({impact:'交付前自纠'})]},
      {...data,version:3}, {...data,rows:[amend({note:'禁止自由文本'})]},
      {...data,rows:[amend({values:scene.values.with(8,-1)})]},
      {...data,rows:[amend({handoff:'未选择'})]}, {...data,rows:[amend({verdict:'仅暂停正确'})]},
      {...data,rows:[{...complete,limits:['未知','未观察']} ]},
      {...data, mode:'study'}, {...data, rows:[row,row]}, {...data, rows:[{...row,d7:'主动完成'}]},
      {...data, rows:[{...row,account:'forbidden'}]}, {...data, rows:[{...row,start:past(-1)}]},
      {...data, rows:[{...row,stages:[10,20,30]}]}, {...data, rows:[{...row,again:12}]},
      {...timed, rows:[{...timed.rows[0],steps:[0,1,1]}]}, {...data,version:1},
      {...data, rows:[{...extra,order:9}]}, {...data, rows:[{...extra,pairs:[[null,null],[null,null]]}]},
      {...v3, rows:[{...v3.rows.at(-1),pairs:[[null,null],[null,{...extra.pairs[1][0],note:'禁止自由文本'}]]}]},
      {...v3, rows:[{...v3.rows.at(-1),pairs:[[null,null],[null,{...extra.pairs[1][0],values:[1,1,1,1,1,1,-1]}]]}]},
    ]) {
      await page.reload();
      await load(invalid);
      assert.match(await field('message').innerText(), /未载入/);
      assert.ok(await field('download').isDisabled());
    }
    await field('mode').selectOption('study');
    await load(progress);
    assert.match(await field('message').innerText(),/未载入/);
    assert.ok(await field('repeat').isDisabled());
    await field('save').click();
    assert.match(await field('message').innerText(), /先确认已征得同意/);
    assert.deepEqual(errors, []);
    console.log('Offline task rehearsal passed, including anonymous restore and follow-up denominators');
  } finally { await context.close(); }
}
