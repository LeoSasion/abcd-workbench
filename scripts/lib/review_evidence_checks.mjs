import assert from 'node:assert/strict';
import path from 'node:path';

// check_dual_ui.py seeds the two orders today, three on the prior date, and
// the shop/product/host identities used here. All navigation stays read-only.
export async function checkReviewEvidence(page, mode, output, checkWidth) {
  const root = process.cwd();
  assert.equal(root, process.env.ABCD_ISOLATED_REGRESSION_ROOT);
  assert.equal(path.basename(path.dirname(root)), 'tmp');
  const heading = page.getByRole('dialog', { name: '日常复盘' });
  const dialog = page.getByRole('dialog', { name: '复盘依据' });
  const button = (name, region = dialog) => region.getByRole('button', { name, exact: true });
  const table = name => dialog.getByRole('table', { name, exact: true });
  const docs = table('业务记录');
  const capture = name => page.screenshot({ path: path.join(output, mode + '-' + name + '.png') });
  const started = Date.now();
  await button('逐级核对店铺', heading).click();
  const shops = table('店铺交叉核对');
  await shops.waitFor();
  assert.equal(await shops.locator('tbody tr').count(), 1);
  await button('看商品', shops).click();
  const products = table('商品交叉核对');
  await products.waitFor();
  assert.match(await products.innerText(), /P/);
  assert.match(await dialog.innerText(), /单店商品.*全部店铺.*组合跟进/);
  await button('看主播', products).click();
  const hosts = table('主播交叉核对');
  await hosts.waitFor();
  assert.match(await dialog.innerText(), /当前店铺和商品.*主播.*全部商品/);
  assert.match(await hosts.innerText(), /单期记录/);
  await capture('逐级核对');
  if (checkWidth) await checkWidth(page, '.review-evidence');
  await button('核对原单', hosts.getByRole('row').filter({ hasText: '甲' })).click();
  await docs.waitFor();
  assert.match(await docs.innerText(), /子单 11/);
  assert.equal(await docs.locator('tbody tr').count(), 1);
  await button('返回上一级').click();
  await hosts.waitFor();
  await button('返回复盘').click();
  await button('本期原单', heading).click();
  await docs.waitFor();
  assert.equal(await docs.locator('tbody tr').count(), 2);
  await button('前期记录').click();
  await docs.locator('tbody tr').nth(2).waitFor();
  assert.equal(await button('前期记录').getAttribute('aria-pressed'), 'true');
  assert.equal(await docs.locator('tbody tr').count(), 3);
  if (checkWidth) await checkWidth(page, '.review-evidence');
  await button('返回复盘').click();
  await button('查看多周期趋势', heading).click();
  const points = table('逐日趋势核对').locator('tbody tr');
  for (const days of [7, 14, 30]) {
    if (days > 7) await button('近 ' + days + ' 天').click();
    await points.nth(days - 1).waitFor();
    assert.equal(await points.count(), days);
    assert.equal(await button('近 ' + days + ' 天').getAttribute('aria-pressed'), 'true');
    assert.ok(await points.first().locator('th').innerText() > await points.last().locator('th').innerText());
    assert.match(await dialog.innerText(), /日期覆盖不足/);
  }
  await capture('多周期趋势');
  if (checkWidth) await checkWidth(page, '.review-evidence');
  await points.first().getByRole('button').first().click();
  await docs.waitFor();
  assert.equal(await docs.locator('tbody tr').count(), 2);
  await button('返回复盘').click();
  await dialog.waitFor({ state: 'hidden' });
  await heading.getByRole('table', { name: '变化线索' }).waitFor();
  console.log(JSON.stringify({ mode, reviewEvidenceChecksMs: Date.now() - started }));
}
