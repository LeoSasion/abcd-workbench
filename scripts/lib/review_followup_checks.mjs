import assert from 'node:assert/strict';
import { createHookFixture } from './typescript_fixture.mjs';

const scope = { userWorkspaceKey: 'fixture', workspaceKey: 'trial' };
const revision = 'plan-1';
const base = {
  kind: 'orderLines', source: 'platform', days: 1, start: '2026-04-13', end: '2026-04-13',
  recorded: '2026-04-14', base: '10', unit: '单', label: '提交子订单', task: '核对商品', reason: '下降',
};
const method = { code: 'listing', task: '调整商品上架时段' };
const v1 = { format: 'abcd-method-v1', source: 'platform', days: 1, metric: 'orderLines', method: 'listing' };
const v2 = { ...v1, format: 'abcd-method-v2', objectType: 'product', unit: '单' };
const ticket = (action, item) => ({ action, revision, token: 'test-' + (item.objectKey ?? item.shop ?? 'overall'), item });
const suggestion = fields => {
  const item = { ...base, ...fields };
  return { ...item, ticket: ticket('start', item),
    options: [{ ...method, ticket: ticket('start', { ...item, method: method.code, task: method.task }) }] };
};
const product = name => suggestion({ objectType: 'product', objectName: name, objectKey: 'private-' + name, label: name + ' · 提交子订单' });
const one = product('甲商品'), two = product('乙商品');
const outcome = {
  ...base, method: method.code, task: method.task, startDate: '2026-04-15', endDate: '2026-04-15',
  comparable: true, current: '12', change: '2', outcome: '改善',
};
const host = { ...outcome, objectType: 'host', objectName: '甲主播', objectKey: 'host-1', currentObjectName: '甲新名', label: '甲主播 · 提交子订单' };
const paused = { ...host, objectKey: 'host-2', objectName: '乙主播', label: '乙主播 · 提交子订单',
  currentObjectName: null, outcome: '店铺范围不同', comparable: false, current: '99999', change: '99989' };
const active = [host, paused].map(item => ({ ...item, ticket: ticket('close', item) }));
const history = [{ ...outcome, key: 'closed-id', basisVerified: true, objectType: 'product', objectName: '旧商品', objectKey: 'private-closed', label: '旧商品 · 提交子订单' }];
const recheck = { 'closed-id': '' };
const revisedHistory = { 'closed-id': '复核期数值已变化' };
const tick = () => new Promise(resolve => setImmediate(resolve));
const jsx = (type, props, key) => ({ type, props, key });
const text = node => Array.isArray(node) ? node.map(text).join('') : node?.props
  ? text(node.props.children) : typeof node === 'string' || typeof node === 'number' ? String(node) : '';
const nodes = node => Array.isArray(node) ? node.flatMap(nodes) : node?.props
  ? [node, ...nodes(node.props.children), ...nodes(node.props.actions)] : [];
const find = (tree, type, term = '') => nodes(tree).find(n => n.type === type && text(n).includes(term))?.props;
const button = (tree, label) => nodes(tree).find(n => n.type === 'button' && text(n) === label)?.props;
const change = (input, value) => input.onChange({ target: { value } });

async function checkExperience(load) {
  const hooks = createHookFixture();
  const deps = {
    react: { ...hooks.react, lazy: () => 'evidence', Suspense: 'suspense' },
    'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
    './reviewHandoff': load('reviewHandoff.ts', { './reviewActions': load('reviewActions.ts') }),
    './Button': { __esModule: true, default: 'button' },
  };
  const Held = load('ReviewHeld.tsx', deps);
  const Library = load('ReviewExperience.tsx', { ...deps, './ReviewHeld': { __esModule: true, default: 'held' } }).default;
  const item = { ...v2, kind: base.kind, task: method.task, total: 7, objects: 3, improved: 2, stable: 1, worsened: 3, unavailable: 1 };
  const calls = [];
  function render(suggestions, entry = item, disabled = false) {
    const tree = Library({ items: [entry], suggestions, disabled, onUse: (...args) => calls.push(args) });
    assert.match(text(tree), /持平 1.*恶化 3.*样本 7 次，可比 6 次，无法比较 1.*去重后 3 个对象/);
    if (entry.held) assert.ok(text(tree).includes(entry.held));
    const offer = nodes(tree).find(n => typeof n.type === 'function');
    return hooks.render(() => offer.type(offer.props));
  }
  assert.equal(render([one], { ...item, improved: 0, held: '原基准期数值已变化，暂不计入可比经验。' }), null);
  for (const patch of [{days: 7}, {source: 'apparel'}, {unit: '件'}, {kind: 'refundAmount'},
    {objectType: 'host'}, {method: 'outside'}, {improved: 0}]) {
    assert.equal(render([one], { ...item, ...patch }), null);
  }
  const first = render([one, two]);
  assert.equal(button(first, '核对并复用').disabled, true);
  change(find(first, 'select'), '0');
  assert.equal(button(render([two]), '核对并复用').disabled, true, 'Never retarget after a suggestion disappears.');
  button(render([one, two], item, true), '核对并复用').onClick();
  assert.equal(calls.length, 0);
  button(render([two, one]), '核对并复用').onClick();
  assert.deepEqual(calls, [[one, one.options[0]]]);
  hooks.reset();
  const report = { operation: { operationKey: 'review' }, decision: { cards: [{ key: base.kind }] } };
  const group = { ...item, heldKey: 'group-only', held: '复核期数值已变化', improved: 0 };
  const props = find(Library({ items: [group], suggestions: [], report, readOnly: true }), 'held');
  const held = () => hooks.render(() => Held.default(props));
  button(held(), '查看受影响结案').onClick();
  const pane = find(held(), 'evidence');
  assert.equal(pane.report, report);
  assert.equal(pane.readOnly, true);
  assert.deepEqual(pane.initial, { action: 'held', group: group.heldKey, page: 1 });
  const rows = ['first', 'second'].map(key => ({ ...host, key, checked: '2026-04-16', issue: group.held }));
  const details = text(Held.HeldRecords({ data: { rows, total: 2 } }));
  assert.match(details, /甲主播.*编号 first.*原判断 改善.*复核期数值已变化.*基准期 2026-04-13.*复核期 2026-04-15.*编号 second/);
  const operation = { ...scope, operationKey: 'query', status: 'succeeded' };
  const result = { ...pane.initial, operation, metric: base.kind, pageSize: 20, rows, total: 2 };
  const api = load('reviewEvidenceApi.ts', { './apiClient': { postJson: async (_, payload) => {
    assert.equal(payload.group, group.heldKey);
    assert.ok(!('path' in payload));
    return result;
  } } });
  const run = () => api.fetchReviewEvidence({ ...report, operation: scope }, base.kind, pane.initial, operation);
  assert.equal(await run(), result);
  result.group = 'other';
  await assert.rejects(run, /回执与当前复盘不一致/);
}

async function checkActionSummary(load, actions) {
  const hooks = createHookFixture();
  const reports = [], clipboard = [];
  const runtime = { jsx, jsxs: jsx, Fragment: 'fragment' };
  const results = load('apparelResults.ts');
  const summary = load('ReviewActionSummary.tsx', {
    react: hooks.react, 'react/jsx-runtime': runtime, './apparelResults': results,
    './reviewActions': actions, './reviewPriorities': load('reviewPriorities.ts'),
    './reviewHandoff': load('reviewHandoff.ts', { './reviewActions': actions }),
    './reviewTracking': load('reviewTracking.ts', { './apparelResults': results }),
    './Button': { __esModule: true, default: 'button' },
    './fileDownload': { downloadCsv: (...args) => reports.push(args) },
  }, { navigator: { clipboard: { writeText: async value => clipboard.push(value) } } });
  const report = { platform: true, review: { lagDays: 0 }, operation: { operationKey: 'trace' },
    analysisWindow: { start: base.start, end: base.end }, previous: { analysisWindow: { start: '2026-04-12', end: '2026-04-12' } },
    decision: { issues: ['两店需核实', '排除记录示例　私有单号', '＝不可执行'], cards: [
      { key: 'orderLines', label: '子订单', comparable: true, value: 6, previous: 8, delta: -2, unit: '单', adverse: true },
      { key: 'refundAmount', label: '退款', comparable: false, value: 2, previous: 6, delta: -99999, pendingRefunds: 1 },
    ] } };
  const row = { ...active[0], note: '=内部说明', goal: '保留目标', checked: '2026-04-16', nextReview: '2026-04-16' };
  const data = { saved: true, active: [row, active[1]], history, suggestions: [one] };
  const draw = () => hooks.render(() => summary.default({ data, report }));
  const preview = () => find(draw(), 'textarea').value;
  assert.match(preview(), /【异常】子订单（单）本期 6，前期 8，变化 -2/);
  assert.match(preview(), /【待确认】退款.*暂不可比.*售后未结束/);
  assert.match(preview(), /【跟进】待复查.*甲主播.*已执行 调整商品上架时段/);
  assert.match(preview(), /【本次测算待确认】甲主播.*较基准 \+2.*改善/);
  assert.match(preview(), /【跟进】待复查.*已记录 0 期/);
  assert.match(preview(), /【已结案】旧商品/);
  assert.doesNotMatch(preview(), /内部说明|保留目标|99999|99989|test-host|private-|甲商品|私有单号/);
  assert.match(preview(), /'＝不可执行/);
  button(draw(), '复制行动摘要').onClick();
  await tick();
  assert.equal(clipboard[0], preview());
  find(draw(), 'input').onChange({ target: { checked: true } });
  assert.match(preview(), /说明 =内部说明.*目标 保留目标/);
  button(draw(), '导出行动摘要').onClick();
  assert.equal(reports[0][2].map(r => '【' + r.分组 + '】' + r.内容).join('\n'), preview());
  const changed = hooks.render(() => summary.default({ data: { ...data }, report }));
  assert.doesNotMatch(find(changed, 'textarea').value, /内部说明|保留目标/, 'New results require a fresh opt-in.');
  const other = { ...report, platform: false, review: { lagDays: 1, latestSnapshot: null } };
  assert.match(summary.actionSummary(other, data, false).text, /出库与库存.*\n.*比昨天早 1 天.*\n.*库存快照未覆盖/);

  hooks.reset();
  const selected = { active: [row], history: [] };
  const scoped = () => hooks.render(() => summary.default({ data, report, selection: selected }));
  const scopedText = () => find(scoped(), 'textarea').value;
  assert.match(scopedText(), /当前对象.*进行中 1 项.*最近结束 0 项/);
  assert.match(scopedText(), /基准期 2026-04-13.*下次复查日 2026-04-16/);
  assert.match(scopedText(), /复查业务期 2026-04-15.*核对日 2026-04-16/);
  assert.doesNotMatch(scopedText(), /乙主播|旧商品|内部说明|保留目标|两店需核实|子订单（单）本期 6/);
  button(scoped(), '复制行动摘要').onClick();
  await tick();
  button(scoped(), '导出行动摘要').onClick();
  assert.equal(clipboard.at(-1), scopedText());
  assert.equal(reports.at(-1)[2].map(r => '【' + r.分组 + '】' + r.内容).join('\n'), scopedText());
  find(scoped(), 'input').onChange({ target: { checked: true } });
  assert.match(scopedText(), /内部说明/);
  change(find(scoped(), 'select'), 'all');
  assert.match(scopedText(), /全部跟进.*进行中 2 项.*最近结束 1 项/);
  assert.match(scopedText(), /乙主播/);
  assert.doesNotMatch(scopedText(), /内部说明|保留目标/);
  hooks.reset();
  const empty = hooks.render(() => summary.default({ data, report, selection: { active: [], history: [] } }));
  assert.ok(button(empty, '复制行动摘要').disabled && button(empty, '导出行动摘要').disabled);
  assert.doesNotMatch(find(empty, 'textarea').value, /甲主播|乙主播|旧商品|内部说明/);
  const done = { ...row, execution: { ...row, recorded: '2026-04-15', start: '2026-04-14', end: '2026-04-14',
    due: '2026-04-17', base: '8' }, checked: '2026-04-17', nextReview: '2026-04-18',
    startDate: '2026-04-16', endDate: '2026-04-16', change: '4' };
  const handoff = summary.actionSummary(report, { ...data, active: [done] }, false).text;
  assert.match(handoff, /原待办基准期 2026-04-13.*执行日 2026-04-15.*执行基准期 2026-04-14.*8 单.*下次复查日 2026-04-18/);
  assert.match(handoff, /复查业务期 2026-04-16.*核对日 2026-04-17.*较基准 \+4/);
  const confirmed = { ...done, observations: [done], remeasured: { ...done, current: '2', change: '-6', outcome: '恶化' } };
  const recorded = summary.actionSummary(report, { ...data, active: [confirmed] }, false).text;
  assert.match(recorded, /【跟进】未到期.*已记录 1 期/);
  assert.match(recorded, /【已记录复核】甲主播.*12 单.*较基准 \+4.*改善/);
  assert.match(recorded, /【同日重算】甲主播.*2 单.*恶化.*保持原值/);
  assert.doesNotMatch(recorded, /【本次测算待确认】/);
  const { actionList } = load('reviewHandoff.ts', { './reviewActions': actions });
  const list = actionList([row, confirmed, ...history], { ...data, active: [row, confirmed] }, r => r.label, () => '');
  assert.deepEqual(list.map(r => r.复核状态), ['本次测算待确认', '已记录复核', '已结案']);
  assert.deepEqual(list.map(r => r.已记录值), [null, 12, null]);
  assert.equal(list[1].同日重算值, 2);
  assert.equal(list[1].今日待办, '未到期');
  const adjustedHistory = { ...data, recheck: revisedHistory };
  const closedSummary = summary.actionSummary(report, adjustedHistory, false).text;
  assert.match(closedSummary, /【基准核对】旧商品.*复核期数值已变化.*不计入可比经验/);
  assert.match(closedSummary, /【已结案】旧商品.*改善/);
  const [closed] = actionList(history, adjustedHistory, r => r.label, () => '');
  assert.equal(closed.待核原因, '复核期数值已变化');
  assert.equal(closed.判断, '改善');
  assert.doesNotMatch(closedSummary, /closed-id/);
  assert.doesNotMatch(JSON.stringify(list), /内部说明|保留目标|test-host|private-/);
  const revised = { ...done, changedBase: '4' };
  const rechecked = { ...data, active: [revised] };
  assert.match(summary.actionSummary(report, rechecked, false).text, /【基准核对】.*来源已变化，执行基准期现为 4 单.*保持原值/);
  const [adjusted] = actionList([revised], rechecked, r => r.label, () => '');
  assert.equal(adjusted.执行基准值, 8);
  assert.equal(adjusted.基准期重算值, 4);
  const uncertain = { ...revised, basisIssue: '判断不同，待核对', revisedComparison: '按修订基准 4 → 6，改善' };
  const basisConflict = { ...rechecked, active: [uncertain] };
  assert.match(summary.actionSummary(report, basisConflict, false).text, /按修订基准 4 → 6，改善.*不计入可比经验/);
  assert.equal(actionList([uncertain], basisConflict, r => r.label, () => '')[0].待核原因, uncertain.basisIssue);
  const waiting = { ...done, observations: [done], checked: '2026-04-18', startDate: '2026-04-17',
    endDate: '2026-04-17', nextReview: '2026-04-24', awaitingReview: true, outcome: '等待下一完整复查期' };
  const lastPeriod = summary.actionSummary(report, { ...data, active: [waiting] }, false).text;
  assert.match(lastPeriod, /上次已记录.*复查业务期 2026-04-16.*核对日 2026-04-17/);
  assert.doesNotMatch(lastPeriod, /复查业务期 2026-04-17|核对日 2026-04-18/);

  hooks.reset();
  const details = load('ReviewActionDetails.tsx', { react: hooks.react, 'react/jsx-runtime': runtime, './apparelResults': results });
  const show = () => hooks.render(() => details.ActionTimeline({ row: { ...row, reviewDate: '2026-04-16',
    observations: [{ ...host, nextReview: '2026-04-17' }, paused, { ...host, current: '9', change: '-1', outcome: '恶化' }] } }));
  assert.equal(find(show(), 'table'), undefined);
  find(show(), 'details').onToggle({ currentTarget: { open: true } });
  const timeline = show();
  assert.match(text(timeline), /已记录 3 期.*原基准 10 单.*12\s*\+2改善.*店铺范围不同/);
  assert.deepEqual(nodes(timeline).filter(n => n.type === 'line' && n.props.strokeWidth === '5').map(n => n.props.x2),
    [82, 22], 'Identical scale for both directions, no bar for an unverified period.');
  assert.match(text(timeline), /2026-04-16.*2026-04-17/);
  assert.doesNotMatch(text(timeline), /99999|99989/);
  const edited = [];
  const fields = details.EntryFields({ row: { ...base, due: '2026-04-16' }, entry: { note: '初稿' },
    onChange: value => edited.push(value) });
  const controls = nodes(fields).filter(n => n.type === 'input').map(n => n.props);
  assert.equal(controls[0].maxLength, 240);
  assert.equal(controls[2].min, '2026-04-16');
  change(controls[1], '预期');
  assert.deepEqual(edited, [{ note: '初稿', goal: '预期' }]);
}

async function checkClosedPages(load) {
  const hooks = createHookFixture(), requests = [];
  const Closed = load('ReviewClosed.tsx', {
    react: hooks.react, 'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
    './Button': { __esModule: true, default: 'button' }, './apparelResults': { display: String },
    './ReviewActionDetails': { ActionTimeline: 'timeline' },
    './reviewHandoff': { basisChange: row => row.basisIssue || '' },
    './reviewRecoveryApi': { readArchive: (params, opts) => new Promise(resolve => {
      assert.deepEqual(opts.requestScope, scope);
      requests.push({ params: Object.fromEntries(params), signal: opts.signal, resolve });
    }) },
  }).default;
  const draw = () => hooks.render(() => Closed({ scope, revision, initial: '' }));
  const page = { revision, offset: 0, closed: 21, total: 21, more: true,
    records: Array.from({ length: 20 }, (_, i) => ({ ...history[0], recent: i < 6, checked: '2026-04-17' })) };
  assert.match(text(draw()), /只读.*保留结案时判断.*正在查询/);
  assert.deepEqual(requests[0].params, { current: revision, offset: '0' });
  requests[0].resolve(page);
  await tick();
  assert.match(text(draw()), /匹配 21 项.*最近 6 项内.*早于最近 6 项/);
  button(draw(), '下一页').onClick();
  assert.doesNotMatch(text(draw()), /旧商品/);
  assert.deepEqual(requests[1].params, { current: revision, offset: '20', count: '21' });
  requests[1].resolve({ ...page, offset: 20, more: false, records: [{ ...history[0], label: '第 21 项' }] });
  await tick();
  assert.match(text(draw()), /第 21 项/);
  button(draw(), '上一页').onClick();
  const fields = () => nodes(draw()).filter(n => n.type === 'input').map(n => n.props);
  change(fields()[0], ' 旧商品 ');
  change(fields()[1], '2026-04-17');
  change(fields()[2], '2026-04-16');
  assert.ok(button(draw(), '查询结案').disabled);
  change(fields()[2], '2026-04-17');
  button(draw(), '查询结案').onClick();
  draw();
  assert.equal(requests[2].signal.aborted, true);
  assert.deepEqual(requests[3].params, { current: revision, offset: '0', object: '旧商品', from: '2026-04-17', to: '2026-04-17' });
  requests[3].resolve({ ...page, revision: 'different' });
  requests[2].resolve(page);
  await tick();
  assert.match(text(draw()), /方案或页码已变化/);
  assert.doesNotMatch(text(draw()), /旧商品|结束跟进|记录复核|登记跟进/);
}

export async function checkReviewFollowup(load) {
  await checkClosedPages(load);
  await checkExperience(load);
  const actions = load('reviewActions.ts');
  await checkActionSummary(load, actions);
  const hooks = createHookFixture();
  const calls = [], csv = [], exports = [];
  let props, live = scope, uncertain = false;
  const receipts = [];
  const errors = load('apiErrors.ts');
  const api = load('reviewFollowupApi.ts', { './apiClient': {
    postJson: async (url, body, options) => {
      assert.equal(url, '/api/apparel-followup');
      assert.equal(body.confirm, true);
      assert.equal(body.userWorkspaceKey, scope.userWorkspaceKey);
      assert.equal(body.workspaceKey, scope.workspaceKey);
      assert.equal(options.headers['X-BI-User-Workspace-Key'], scope.userWorkspaceKey);
      assert.equal(options.headers['X-BI-Workspace-Key'], scope.workspaceKey);
      assert.deepEqual(options.requestScope, scope);
      calls.push(body);
      if (uncertain === 'interrupted') throw new Error('回执中断');
      if (uncertain === 'foreign') return { committed: true, audit: { eventKey: 'other', requestKey: 'previous' } };
      if (uncertain instanceof Error) throw uncertain;
      return { committed: true, replayed: uncertain === 'replayed', audit: { eventKey: 'saved', requestKey: body.requestKey } };
    },
  } });
  const Followup = load('ReviewFollowup.tsx', {
    react: { ...hooks.react, lazy: () => 'closed', Suspense: 'suspense' }, 'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
    './reviewFollowupApi': api, './apiErrors': errors, './styles-review-followup.css': {},
    './reviewRecoveryApi': { lookupReceipt: async (item, opts) => { assert.deepEqual(opts.requestScope, scope); receipts.push(item); } },
    './reviewActions': actions,
    './reviewHandoff': load('reviewHandoff.ts', { './reviewActions': actions }),
    './ReviewActionDetails': { ActionNotes: 'notes', ActionTimeline: 'timeline', EntryFields: 'fields' },
    './ReviewExecution': { __esModule: true, default: 'execution' },
    './ReviewActionSummary': { __esModule: true, default: 'handoff' },
    './ReviewExperience': { __esModule: true, default: 'experience' },
    './Button': { __esModule: true, default: 'button' }, './AppDialogFrame': { AppDialogFrame: 'dialog' },
    './workspaceClient': { isCurrentWorkspaceRequestScope: s => s.userWorkspaceKey === live.userWorkspaceKey && s.workspaceKey === live.workspaceKey },
    './apparelResults': { display: String }, './fileDownload': {
      downloadCsv: (_, __, rows) => csv.push(rows), downloadJson: (_, value) => exports.push(JSON.parse(value)),
    },
  }).default;
  const draw = () => hooks.render(() => Followup(props));
  const start = (data = {}, overrides = {}) => {
    hooks.reset();
    live = scope;
    props = { data: { saved: true, suggestions: [one, two], active: [], history: [], recheck, experience: [{}], ...data },
      revision, scope, name: '合成沙盒', readOnly: false, ...overrides };
    return draw();
  };
  const read = async value => {
    const picker = nodes(draw()).find(n => n.props.type === 'file').props;
    picker.onChange({ target: { files: [{ size: 123, text: () => Promise.resolve(JSON.stringify(value)) }] } });
    await tick();
    return draw();
  };
  const choose = tree => find(tree, 'select', '选择要核对的对象');
  const dialog = tree => find(tree, 'dialog');

  const tree = start({ active, history });
  button(tree, '查找本方案全部结案').onClick();
  assert.equal(find(draw(), 'closed').revision, revision);
  button(draw(), '收起全部结案').onClick();
  assert.equal(find(draw(), 'closed'), undefined);
  assert.match(text(tree), /甲新名.*基准 2026-04-13 至 2026-04-13 · 10 单.*复查业务期 2026-04-15 至 2026-04-15 · 12 单 · 变化 \+2 单/);
  assert.match(text(tree), /暂停比较.*店铺范围不同/);
  assert.doesNotMatch(text(tree), /99999|99989/);
  button(tree, '导出跟进清单').onClick();
  assert.equal(csv[0][0].复核时名称, '甲新名');
  assert.equal(csv[0][0].核对开始, host.startDate);
  assert.equal(csv[0][1].核对值, null);
  button(tree, '导出方法').onClick();
  assert.deepEqual(exports, [v2], 'No label, identity, observed value or ticket travels in an exported method.');
  change(find(tree, 'select', '全部对象'), 'host');
  assert.doesNotMatch(text(draw()), /甲商品/);
  change(nodes(draw()).find(n => n.props.type === 'search').props, '甲新名');
  assert.doesNotMatch(text(draw()), /乙主播/);
  props.focus = { objectKey: two.objectKey, kind: 'orderLines' };
  draw();
  assert.match(text(draw()), /乙商品/);
  assert.doesNotMatch(text(draw()), /甲商品|甲主播/);
  assert.equal(dialog(draw()), undefined, 'A drill-down only locates an offer.');
  button(draw(), '查看全部').onClick();
  button(draw(), '结束跟进').onClick();
  assert.match(text(dialog(draw()).children), /用户工作区 fixture · 沙盒 trial.*甲主播.*复查业务期 2026-04-15.*保存当前判断「改善」/);
  const abandoned = button(draw(), '确认结束跟进').onClick;
  dialog(draw()).onClose();
  draw();
  abandoned();
  assert.equal(calls.length, 0);
  assert.equal(button(start({ history: [{ ...history[0], unit: '私有备注' }] }), '导出方法'), undefined);
  assert.equal(button(start({ history: [{ ...history[0], basisVerified: undefined }] }), '导出方法'), undefined);
  assert.equal(button(start({ history: [{ ...history[0], basisVerified: false }] }), '导出方法'), undefined);
  const heldHistory = start({ history, recheck: revisedHistory });
  assert.match(text(heldHistory), /复核期数值已变化.*不计入可比经验/);
  assert.match(text(heldHistory), /结案时改善 · 本次待核/);
  assert.equal(button(heldHistory, '导出方法'), undefined);
  assert.equal(button(start({ history, recheck: {} }), '导出方法'), undefined);
  const unverified = start({ history, recheck: undefined });
  assert.equal(button(unverified, '导出方法'), undefined);
  assert.deepEqual(find(unverified, 'experience').suggestions, []);

  start();
  assert.match(text(await read({ ...v2, objectKey: two.objectKey })), /请选择 4 KB/);
  for (const altered of [{ unit: '元' }, { days: 7 }, { source: 'apparel' }, { objectType: 'host' }]) {
    assert.match(text(await read({ ...v2, ...altered })), /未匹配到可用建议/);
  }
  assert.match(text(await read(v1)), /未匹配到可用建议/);
  const candidates = await read(v2);
  assert.equal(dialog(candidates), undefined);
  change(choose(candidates), '1');
  assert.match(text(dialog(draw()).children), /乙商品.*已匹配本店/);
  assert.equal(find(draw(), 'select', '只登记待办').value, 'listing');
  assert.equal(calls.length, 0);
  uncertain = 'interrupted';
  const confirm = button(draw(), '确认登记跟进').onClick;
  confirm(); confirm();
  await tick();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].ticket, two.options[0].ticket);
  assert.ok(find(draw(), 'select', '只登记待办').disabled);
  uncertain = false;
  button(draw(), '按原请求重新提交').onClick();
  await tick();
  assert.deepEqual(calls[1], calls[0]);
  assert.deepEqual(find(draw(), 'experience').suggestions, [one]);
  assert.ok(choose(await read(v2)), 'Even one matching specific object must be chosen explicitly.');

  const overall = suggestion({});
  start({ suggestions: [one, overall] });
  assert.match(text(dialog(await read(v1)).children), /已匹配本店/);
  assert.doesNotMatch(text(dialog(draw()).children), /甲商品/);
  const shops = ['甲店', '乙店'].map(shop => suggestion({ shop, kind: 'shop', label: shop + '净销量' }));
  start({ suggestions: shops });
  const legacy = await read({ ...v1, metric: 'shop' });
  assert.ok(choose(legacy) && !dialog(legacy));
  change(choose(legacy), '1');
  assert.match(text(dialog(draw()).children), /乙店/);

  for (const panel of [start({}, { readOnly: true }), start({ saved: false }), start({}, { revision: 'outdated' })]) {
    assert.equal(button(panel, '登记跟进'), undefined);
    assert.equal(button(panel, '试用其他店的方法'), undefined);
    assert.equal(find(panel, 'experience')?.suggestions.length ?? 0, 0);
  }
  const foreign = { ...one, ticket: two.ticket, options: two.options };
  assert.equal(button(start({ suggestions: [foreign] }), '登记跟进'), undefined);
  const experience = find(start(), 'experience');
  experience.onUse(one, two.options[0]);
  assert.equal(dialog(draw()), undefined);
  experience.onUse(one, one.options[0]);
  assert.ok(dialog(draw()));
  const write = button(draw(), '确认登记跟进').onClick;
  for (const key of Object.keys(scope)) {
    live = { ...scope, [key]: 'moved' };
    write();
  }
  live = scope;
  props.data = { ...props.data, suggestions: [two] };
  assert.equal(dialog(draw()), undefined);
  write();
  assert.equal(calls.length, 2, 'Other workspace, superseded offer or other object must not send an old ticket.');
  button(start({ active }), '结束跟进').onClick();
  uncertain = 'foreign';
  button(draw(), '确认结束跟进').onClick();
  await tick();
  assert.match(text(dialog(draw()).children), /未取得与本次请求一致/);
  assert.equal(calls.at(-1).ticket, active[0].ticket);
  uncertain = false;
  button(draw(), '按原请求重新提交').onClick();
  await tick();
  assert.deepEqual(calls[2], calls[3]);
  assert.equal(dialog(draw()), undefined);
  assert.match(text(draw()), /已结束/);

  const due = '2026-04-16', today = '2026-04-17', next = '2026-04-18';
  const item = { ...host, key: 'open', recordDigest: 'only-this-row', due, nextReview: due,
    checked: today, afterReview: next, note: '仅本地', goal: '目标' };
  const watch = { ...item, ticket: ticket('close', item), observeTicket: ticket('observe', item) };
  const pending = { ...base, due, checked: base.recorded, comparable: false };
  const rows = [watch, pending, { ...pending, method: method.code }, active[1]];
  assert.deepEqual(actions.followupCounts({ active: rows }), { pending: 1, review: 0, waiting: 1, overdue: 1, paused: 1 });
  assert.equal(actions.queueOf({ ...watch, nextReview: today }), 'review');
  assert.equal(actions.queueOf({ ...watch, comparable: false }), 'paused');
  assert.equal(actions.queueOf({ ...watch, comparable: false, awaitingReview: true, nextReview: next }), 'waiting');
  assert.equal(actions.queueOf({ ...watch, updatePause: '更新未齐', nextReview: next }), 'paused');
  const updates = [];
  const onChange = value => updates.push(value);
  const center = start({ active: rows }, { onChange });
  button(center, '已逾期 1').onClick();
  assert.match(text(draw()), /甲主播/);
  assert.doesNotMatch(text(draw()), /乙主播|甲商品|乙商品/);
  button(draw(), '记录复核').onClick();
  assert.match(text(dialog(draw()).children), /保存本期判断「改善」.*2026-04-18/);
  uncertain = 'interrupted';
  button(draw(), '确认记录复核').onClick();
  await tick();
  assert.equal(updates[0], undefined);
  const originalObservation = calls.at(-1);
  assert.equal(originalObservation.ticket.action, 'observe');
  button(draw(), '稍后核对').onClick();
  assert.equal(dialog(draw()), undefined);
  assert.ok(button(draw(), '导出跟进清单').disabled);
  button(draw(), '查看原请求').onClick();
  uncertain = false;
  button(draw(), '按原请求重新提交').onClick();
  await tick();
  assert.deepEqual(calls.at(-1), originalObservation);
  button(draw(), '查看全部跟进').onClick();
  assert.equal(button(draw(), '记录复核'), undefined);
  assert.equal(nodes(draw()).filter(n => n.type === 'button' && text(n) === '结束跟进').length, 1,
    'Only the unrelated paused row has a current close ticket.');
  const saved = updates.at(-1).active[0];
  assert.equal(saved.base, item.base);
  assert.equal(saved.nextReview, next);
  assert.equal(saved.observations[0].change, '2');
  assert.equal(saved.ticket, undefined);
  assert.equal(actions.queueOf(saved), 'waiting');
  assert.equal(actions.reviewState(saved), '已记录复核');
  assert.equal(button(start({ active: [watch] }, { readOnly: true }), '记录复核'), undefined);
  assert.equal(button(start({ active: [{ ...watch, recordDigest: 'stale' }] }), '记录复核'), undefined);
  assert.equal(button(start({ active: [{ ...watch, method: undefined }] }), '记录复核'), undefined);
  const ready = suggestion({ due });
  button(start({ suggestions: [ready] }, { onChange }), '登记跟进').onClick();
  const previousWrite = button(draw(), '确认登记跟进').onClick;
  find(draw(), 'fields').onChange({ reviewDate: base.recorded });
  assert.equal(button(draw(), '确认登记跟进').disabled, true);
  const before = calls.length;
  previousWrite();
  button(draw(), '确认登记跟进').onClick();
  assert.equal(calls.length, before, 'Invalid date and stale dialog cannot dispatch writes.');
  find(draw(), 'fields').onChange({ note: '  新说明  ', goal: '目标甲', reviewDate: today });
  change(find(draw(), 'select', '只登记待办'), method.code);
  uncertain = 'interrupted';
  button(draw(), '确认登记跟进').onClick();
  await tick();
  const original = calls.at(-1);
  assert.deepEqual(original.entry, { note: '新说明', goal: '目标甲', reviewDate: today });
  assert.equal(original.ticket, ready.options[0].ticket);
  assert.equal(find(draw(), 'fields').disabled, true);
  find(draw(), 'fields').onChange({ note: '拒绝修改' });
  uncertain = false;
  button(draw(), '按原请求重新提交').onClick();
  await tick();
  assert.deepEqual(calls.at(-1), original);
  assert.equal(updates.at(-1).active[0].note, '新说明');
  assert.equal(updates.at(-1).active[0].nextReview, today);
  assert.equal(button(draw(), '登记跟进'), undefined);
  button(start({ history: [{ ...history[0], note: '新说明', goal: '目标甲', observations: [item] }] }), '导出方法').onClick();
  assert.deepEqual(exports.at(-1), v2);

  // Definitive refusals require fresh evidence. Validation errors keep the same editable draft.
  let refreshes = 0;
  const held = [];
  const options = { onChange, onHold: state => held.push(state), onRefresh: () => refreshes++ };
  button(start({ suggestions: [ready] }, options), '登记跟进').onClick();
  find(draw(), 'fields').onChange({ note: '仍可修改' });
  uncertain = new errors.ApiResponseError('请更正说明', 'APPAREL_FOLLOWUP_ENTRY_INVALID', null, 400, false);
  button(draw(), '确认登记跟进').onClick();
  await tick();
  assert.equal(find(draw(), 'fields').entry.note, '仍可修改');
  assert.equal(find(draw(), 'fields').disabled, false);
  const invalid = calls.at(-1);
  find(draw(), 'fields').onChange({ note: '已更正' });
  uncertain = new errors.ApiResponseError('原表已变化', 'APPAREL_REVIEW_PLAN_CONFLICT', null, 409, false);
  button(draw(), '确认登记跟进').onClick();
  await tick();
  assert.notEqual(calls.at(-1).requestKey, invalid.requestKey);
  assert.equal(button(draw(), '确认登记跟进'), undefined);
  assert.equal(button(draw(), '按原请求重新提交'), undefined);
  assert.equal(find(draw(), 'fields').entry.note, '已更正');
  button(draw(), '重新读取方案').onClick();
  assert.equal(refreshes, 1);
  assert.equal(dialog(draw()), undefined);
  assert.deepEqual(held, [true, false]);
  button(start({ active: [watch] }, options), '记录复核').onClick();
  uncertain = new errors.ApiResponseError('票据过期', '', null, 400, false);
  const expired = button(draw(), '确认记录复核').onClick;
  expired();
  await tick();
  const count = calls.length;
  assert.equal(button(draw(), '确认记录复核'), undefined);
  expired();
  assert.equal(calls.length, count);
  const refresh = button(draw(), '重新读取方案').onClick;
  live = { ...scope, workspaceKey: 'new' };
  refresh();
  assert.equal(dialog(draw()), undefined);
  assert.equal(refreshes, 1, 'A changed workspace must not refresh a stale action.');
  button(start({ active: [watch] }, options), '记录复核').onClick();
  uncertain = 'interrupted';
  button(draw(), '确认记录复核').onClick();
  await tick();
  uncertain = 'replayed';
  button(draw(), '按原请求重新提交').onClick();
  await tick();
  assert.deepEqual(calls.at(-1), calls.at(-2));
  assert.equal(refreshes, 2, 'Replayed receipt must load the latest state instead of projecting an outdated action.');
  assert.equal(updates.at(-1), undefined);

  const pendingTask = { ...base, ...pending, key: 'task-17', checked: today, startDate: due, endDate: due, current: '8', change: '-2',
    comparable: true, recordDigest: 'one-task', nextReview: due };
  const execution = { start: due, end: due, recorded: today, due: '2026-04-19', base: '8',
    task: method.task, method: method.code, unit: '单' };
  const execute = { ...method, ticket: ticket('execute', { ...pendingTask, execution }) };
  const task = { ...pendingTask, options: [execute], ticket: ticket('close', pendingTask) };
  const pendingData = { active: [task], suggestions: [] };
  assert.equal(button(start(pendingData, { readOnly: true }), '记录今天已执行'), undefined);
  assert.equal(button(start({ ...pendingData, active: [{ ...task, key: 'other' }] }), '记录今天已执行'), undefined);
  const requests = [];
  const callbacks = { onChange, onRefresh: () => refreshes++, onRequest: (...args) => requests.push(args) };
  uncertain = false;
  button(start({ suggestions: [ready] }, callbacks), '登记跟进').onClick();
  button(draw(), '确认登记跟进').onClick();
  await tick();
  assert.equal(refreshes, 3, 'A newly registered task needs a fresh execution offer.');
  assert.deepEqual(requests.at(-1), [calls.at(-1).requestKey, 'committed', 'start']);
  requests.length = 0;
  button(start(pendingData, callbacks), '记录今天已执行').onClick();
  assert.equal(find(draw(), 'execution').event, execution);
  const Confirmation = load('ReviewExecution.tsx', { 'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
    './apparelResults': { display: String } }).default;
  const confirmation = text(Confirmation(find(draw(), 'execution')));
  assert.match(confirmation, /原待办.*2026-04-14.*执行日 2026-04-17.*调整商品上架时段.*执行基准 2026-04-16.*8 单.*最早 2026-04-19/);
  assert.match(confirmation, /不自动修改商品或排期/);
  const priorCount = calls.length;
  const action = button(draw(), '确认记录今天已执行').onClick;
  uncertain = 'interrupted';
  action(); action();
  await tick();
  assert.equal(calls.length, priorCount + 1);
  const submitted = calls.at(-1);
  assert.equal(submitted.ticket, execute.ticket);
  assert.equal(submitted.entry, undefined);
  assert.deepEqual(requests, [[submitted.requestKey, 'sending', 'execute'], [submitted.requestKey, 'unknown', 'execute']]);
  button(draw(), '只读核对回执').onClick();
  await tick();
  assert.deepEqual(receipts, [{ requestKey: submitted.requestKey, action: 'execute' }]);
  assert.equal(calls.length, priorCount + 1);
  assert.match(text(dialog(draw()).children), /结果仍未知/);
  uncertain = new errors.ApiResponseError('重试时票据过期', '', null, 400, false);
  button(draw(), '按原请求重新提交').onClick();
  await tick();
  assert.deepEqual(requests.at(-1), [submitted.requestKey, 'unknown', 'execute']);
  uncertain = 'replayed';
  button(draw(), '按原请求重新提交').onClick();
  await tick();
  assert.deepEqual(calls.at(-1), submitted);
  assert.deepEqual(requests.at(-1), [submitted.requestKey, 'committed', 'execute']);
  const blocked = start(pendingData, { ...callbacks, onRequest() { throw Error('原请求未能保存'); } });
  button(blocked, '记录今天已执行').onClick();
  button(draw(), '确认记录今天已执行').onClick();
  await tick();
  assert.equal(calls.length, priorCount + 3);
  assert.match(text(dialog(draw()).children), /原请求未能保存/);
  const projected = actions.applyReceipt(pendingData, { row: task, method: execute });
  assert.equal(projected.active.length, 1);
  assert.equal(projected.active[0].base, '10');
  assert.equal(projected.active[0].execution.base, '8');
  assert.equal(projected.active[0].nextReview, execution.due);
  assert.equal(projected.active[0].ticket, undefined);
  button(start(projected), '导出跟进清单').onClick();
  assert.equal(csv.at(-1)[0].执行日, today);
  assert.equal(csv.at(-1)[0].执行基准值, 8);
  assert.equal(csv.at(-1)[0].下次复查日, execution.due);
  assert.equal(csv.at(-1)[0].核对值, null);
  const narrow = start({ active, history }, { report: {} });
  change(nodes(narrow).find(n => n.props.type === 'search').props, '甲新名');
  const filtered = draw();
  assert.deepEqual(find(filtered, 'handoff').selection, { active: [active[0]], history: [] });
  button(filtered, '导出跟进清单').onClick();
  assert.equal(csv.at(-1).length, 1);
  assert.equal(csv.at(-1)[0].复核时名称, '甲新名');
  button(filtered, '查看全部').onClick();
  assert.equal(find(draw(), 'handoff').selection, undefined);

  const twin = { ...watch, objectKey: 'same-name', key: 'another', currentObjectName: '别名' };
  const mixed = { active: [watch, twin, { ...watch, objectType: 'product', objectKey: 'product' }, active[1]], history };
  const search = () => nodes(draw()).find(n => n.props.type === 'search').props;
  for (const reverse of [false, true]) {
    start(mixed, { report: {} });
    if (reverse) button(draw(), '已逾期 3').onClick();
    change(find(draw(), 'select', '全部对象'), 'host');
    change(search(), '甲新名');
    if (!reverse) button(draw(), '已逾期 1').onClick();
    assert.deepEqual(find(draw(), 'handoff').selection, { active: [watch], history: [] });
    button(draw(), '导出跟进清单').onClick();
    assert.equal(csv.at(-1).length, 1);
    assert.match(csv.at(-1)[0].对象, /标识 host-1/);
    button(draw(), '暂停比较 0').onClick();
    assert.deepEqual(find(draw(), 'handoff').selection, { active: [], history: [] });
    assert.ok(button(draw(), '导出跟进清单').disabled);
    assert.equal(search().value, '甲新名');
    button(draw(), '暂停比较 0').onClick();
    assert.equal(find(draw(), 'select', '全部对象').value, 'host');
    assert.deepEqual(find(draw(), 'handoff').selection.active, [watch]);
  }
  start(mixed, { report: {}, focus: { kind: twin.kind, objectKey: twin.objectKey } });
  button(draw(), '已逾期 1').onClick();
  assert.deepEqual(find(draw(), 'handoff').selection.active, [twin]);
  props.focus = { kind: active[1].kind, objectKey: active[1].objectKey };
  draw();
  assert.equal(button(draw(), '已逾期 0')['aria-pressed'], true);
  assert.deepEqual(find(draw(), 'handoff').selection.active, []);
}
