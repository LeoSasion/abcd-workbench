import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

// Exercise downloads, resumptions and denominators without collecting a human observation.
export async function checkHandoffStudy(browser) {
  const root = process.cwd();
  assert.equal(root, process.env.ABCD_ISOLATED_REGRESSION_ROOT);
  assert.equal(path.basename(path.dirname(root)), 'tmp');
  assert.match(path.basename(root), /^reg-[a-z0-9_-]+$/);
  const url = pathToFileURL(path.join(root, 'docs/quality/handoff-study.html')).href;
  const context = await browser.newContext({ viewport:{ width:390, height:844 }, serviceWorkers:'block' });
  const errors = [];
  await context.route('**/*', route => {
    if (route.request().url() === url) return route.continue();
    errors.push(route.request().url());
    return route.abort();
  });
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(6000);
    page.on('pageerror', error => errors.push(error.message));
    const field = id => page.locator('#' + id);
    const select = (id, value) => field(id).selectOption(value);
    const score = () => page.locator('#stats .score b').allTextContents();
    const fits = async () => assert.ok(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    async function download(id = 'download') {
      const [file] = await Promise.all([page.waitForEvent('download'), field(id).click()]);
      assert.match(file.suggestedFilename(), /^合成演练-/);
      return readFile(await file.path(), 'utf8');
    }
    async function restore(data, invalid = false) {
      await page.reload();
      await field('file').setInputFiles({name:'progress.json', mimeType:'application/json', buffer:Buffer.from(JSON.stringify(data))});
      if (!invalid) return page.locator('#load:disabled').waitFor();
      await page.locator('#message:not(:empty)').waitFor({state:'attached'});
      assert.match(await field('count').innerText(), /^0 个匿名编号/);
      assert.ok(await field('download').isDisabled());
    }
    async function lock(hint = 'no', marks = ['ok','ok','ok','ok']) {
      for (const [i, mark] of marks.entries()) await page.locator('input[name=mark'+i+'][value='+mark+']').check();
      await select('hint', hint);
      await field('lock').click();
      assert.ok(await field('close').isVisible());
    }
    async function finish(outcome, impact, repair) {
      await select('outcome', outcome);
      await select('impact', impact);
      if (repair) await select('repair', repair);
      await field('finish').click();
    }

    await page.goto(url);
    await fits();
    await select('mode','study');
    for (const button of ['start','load']) {
      await field(button).click();
      assert.match(await field('message').innerText(), /同意/);
      assert.ok(await field('download').isDisabled());
    }
    await select('mode','practice');
    await select('surface','classic');
    await select('exposure','fresh');
    await field('start').click();
    assert.deepEqual(await score(), ['0 / 1','尚无记录','尚无记录']);
    assert.ok(await field('mode').isDisabled());
    await fits();
    const started = JSON.parse(await download());
    const [row] = started.rows;
    assert.equal(row.first, null);
    await restore(started);
    await field('lock').click();
    assert.match(await field('message').innerText(), /逐项/);
    await lock();
    const locked = JSON.parse(await download());
    await restore(locked);
    assert.ok(await field('lock').isHidden());
    await finish('solo','none');
    assert.equal((await score())[0], '1 / 1');
    assert.ok(await field('start').isDisabled());
    await select('person',row.id);
    assert.equal(await field('pack').inputValue(), 'B');
    assert.ok(await field('pack').isDisabled());
    assert.equal(await field('exposure').inputValue(), 'seen');
    await select('surface','classic');
    await field('start').click();
    await lock('no',['ok','wrong','ok','ok']);
    await finish('solo','stopped','fixed');
    assert.match(await field('stats').innerText(), /换组复测 1 次，符合全部条件 0 次/);
    await select('person',row.id);
    assert.ok(await field('start').isDisabled());
    await select('task','review');
    assert.equal(await field('pack').inputValue(), 'A');
    await select('exposure','fresh');
    await field('start').click();
    await lock('yes');
    await finish('solo','none');
    assert.match(await field('message').innerText(), /已提示/);
    await finish('help','made','open');
    assert.match(await field('message').innerText(), /已经纠正/);
    await finish('help','made','fixed');
    assert.match(await field('stats').innerText(), /1 次实际错交/);
    await select('person',row.id);
    await select('task','finance');
    await select('exposure','fresh');
    await field('start').click();
    await lock('no',['missing','missing','missing','missing']);
    await finish('quit','unknown');
    assert.deepEqual(await score(), ['1 / 1','0 / 1','0 / 1']);
    const saved = JSON.parse(await download());
    assert.equal(saved.mode, 'practice');
    assert.equal(saved.rows.length, 4);
    const [first,repeat,review,quit] = saved.rows;
    for (const rows of [
      [first,first], [first,repeat,first], [first,{...repeat,exposure:'fresh'}], [first,{...review,pack:'B'}],
      [row,review], [first,{...quit,day:'2099-01-01'}], [{...first,day:'2025-02-30'}], [{...row,note:'extra'}],
      [{...row,id:'test'}], [{...row,end:first.end}], [{...first,first:{hint:'no',marks:[]}}],
      [{...review,end:first.end}], [{...first,end:{...review.end,repair:'open'}}]
    ]) await restore({...saved,rows},true);
    await restore({...saved,mode:'study'},true);
    await restore({version:5,mode:'practice',rows:[first]},true);
    await restore({...saved,rows:[
      ...saved.rows, {...first,id:'000000000001',surface:'paper'}, {...repeat,id:'000000000001'},
      {...first,id:'000000000002',exposure:'unknown'}, {...row,id:'000000000003',surface:'studio'}
    ]});
    assert.deepEqual(await score(), ['1 / 2','0 / 1','0 / 1']);
    await fits();
    await page.setViewportSize({width:1366,height:880});
    await fits();
    const csv = await download('export');
    assert.ok(!csv.includes(row.id) && !csv.includes(row.day));
    const [header,...lines] = csv.replace(/^\uFEFF/,'').trim().split(/\r?\n/).map(line => line.split(','));
    const count = (task,group,column) => Number(lines.find(r => r[1]===task && r[2]===group)[header.indexOf(column)]);
    assert.equal(count('退款与旧清单','首次接触','未结束'),1);
    assert.equal(count('退款与旧清单','仅离线读题','开始'),1);
    assert.equal(count('退款与旧清单','已接触或不可比','开始'),2);
    assert.equal(count('退款与旧清单','换组复测','首答第2项错误'),1);
    assert.equal(count('退款与旧清单','换组复测','独立自纠'),1);
    for (const col of ['首答前已提示','提示后完成','已误写或错交','已纠正']) assert.equal(count('结案后更正','首次接触',col),1);
    for (const col of ['首答有遗漏','放弃','待恢复或待核']) assert.equal(count('财务包复算','首次接触',col),1);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}
