import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { compileTypeScriptFixture, createHookFixture } from './typescript_fixture.mjs';

const noop = () => {};
const jsx = (type, props, key) => ({ type, props, key });
const text = tree => Array.isArray(tree) ? tree.map(text).join('')
  : tree?.props ? text(tree.props.children) : typeof tree === 'string' || typeof tree === 'number' ? String(tree) : '';
const find = (tree, test) => Array.isArray(tree) ? tree.map(child => find(child, test)).find(Boolean)
  : tree?.props && (test(tree) ? tree : find(tree.props.children, test));
const button = (tree, label) => find(tree, node => node.type === 'Button' && text(node).includes(label))?.props;
const control = (tree, label) => find(tree, node => node.props['aria-label'] === label)?.props;
const change = (tree, label, value) => {
  const input = control(tree, label);
  assert.ok(input && !input.disabled, label);
  (input.onSelect ?? input.onChange)(value);
};
const origin = { userWorkspaceKey: 'fixture', workspaceKey: 'test' };
const file = name => ({ name, size: 25, lastModified: 123 });
const files = [file('周报.csv'), file('周报.csv'), file('付款.xlsx')];
const multiLabel = '选择多个 CSV 或 Excel 文件更新已有表';
const singleLabel = '选择单个 CSV 或 Excel 工作簿导入文件';
const choose = (tree, label, selected) => change(tree, label, { currentTarget: { files: selected } });
const selectRow = (tree, id) => find(tree, node => node.type === 'article' && text(node).startsWith(id + '. '));

export async function checkMultiUpdate(ts, projectRoot) {
  const compiled = new Map();
  function session() {
    // Run the actual panels and persistent task hooks. No browser, real files or transport.
    let hooks;
    const react = { lazy: load => ({ load }), Suspense: 'Suspense' };
    for (const name of Object.keys(createHookFixture().react)) react[name] = (...args) => hooks.react[name](...args);
    const state = {
      now: 1000, scope: origin, role: 'owner', uploads: [], starts: [], commits: [], refreshes: [], warnings: [],
      reads: [], closes: [], proofs: [], version: 'v1',
      jobs: new Map(), blocked: false, unload: false, next: '', preset: null,
    };
    const window = {
      addEventListener(name) { if (name === 'beforeunload') state.unload = true; },
      removeEventListener(name) { if (name === 'beforeunload') state.unload = false; },
      setInterval: noop, clearInterval: noop,
    };
    const load = (name, imports = {}) => {
      if (!compiled.has(name)) compiled.set(name, compileTypeScriptFixture(ts,
        fs.readFileSync(path.join(projectRoot, 'frontend/src', name), 'utf8'), name));
      return compiled.get(name)(imports, { window, Date: class extends Date { static now() { return state.now; } } });
    };
    const workspace = {
      ...load('workspaceClient.ts'),
      isCurrentWorkspaceRequestScope: scope => workspace.hasSameScope(scope, state.scope),
    };
    const tables = ['订单', '退款', '付款'].map((name, id) => ({ name, type: 'table', tableKey: 't' + id }));
    const payload = state.payload = {
      workspace: { userWorkspaceKey: origin.userWorkspaceKey, key: origin.workspaceKey },
      tableColumns: { t0: ['单号', '店铺'], t1: ['单号'], t2: ['单号'] },
      config: { navigation: tables, tableImportPolicies: [{ tableKey: 't0', uniqueFields: ['单号'], conflictRule: 'overwrite' }] },
    };
    const shopCheck = { suggestedFields: ['单号', '店铺'] };
    const api = {
      async uploadImportFile(file, request) {
        assert.ok(workspace.hasSameScope(origin, request.requestScope));
        state.uploads.push(file);
        return { upload: { uploadToken: 'u' + state.uploads.length, createdAt: '2025-01-01T01:00:00', expiresAt: '2025-01-01T02:00:00' } };
      },
      async createImportJob(spec, request) {
        assert.ok(workspace.hasSameScope(origin, request.requestScope));
        assert.equal(spec.execution, state.next === 'direct-cross-shop' ? 'direct' : 'preview', 'No implicit direct upload or batch write.');
        state.starts.push(spec);
        const jobKey = spec.requestKey;
        if (state.jobs.has(jobKey)) return state.jobs.get(jobKey);
        const next = state.next;
        state.next = '';
        const bad = next === 'ambiguous';
        const blocked = next.endsWith('cross-shop');
        const counts = { beforeRows: 10, afterRows: 12, insertedRows: 2, overwrittenRows: 1, skippedRows: 1 };
        const { tableKey, action, uniqueFields, conflictRule } = spec;
        const preview = {
          matches: [], fieldCount: 2, headers: ['单号', '店铺'],
          customRulePreview: action === 'merge' ? { tableKey, uniqueFields, conflictRule,
            mergePlan: { ...counts, willAbort: blocked || next === 'abort', canEstimate: true,
              review: { shopCheck: { ...shopCheck, blocked, collisionGroups: 1, affectedFileRows: 1, affectedTargetRows: 1 } } } }
            : { ...counts, tableKey, operation: action },
          schemaChange: action === 'replace' ? { confirmationRequired: true, targetTableKey: tableKey, addedFields: ['金额'], removedFields: ['总额'] } : undefined,
        };
        const job = { ...origin, ...spec, jobKey, status: bad ? 'failed' : 'preview-ready', updatedAt: '1',
          message: blocked ? '跨店同号，已暂停合并。本次写入 0 行，请调整唯一键并重新预演。' : '',
          planDigest: bad || next === 'unsealed' ? '' : 'seal-' + jobKey,
          error: bad ? { message: '重复', details: { code: 'IMPORT_TARGET_KEY_AMBIGUOUS', shopCheck } } : null };
        state.jobs.set(jobKey, { job, preview: bad ? undefined : preview });
        if (next === 'unknown') throw new Error('未收到创建回执');
        if (next === 'failed-poll') {
          state.failPoll = true;
          return { job: { ...job, status: 'staging', planDigest: '' } };
        }
        return state.jobs.get(jobKey);
      },
      async fetchImportJob(jobKey, request) {
        assert.ok(workspace.hasSameScope(origin, request.requestScope));
        if (state.failPoll) {
          state.failPoll = false;
          throw new Error('已取得原任务号，暂未取得进度');
        }
        return state.jobs.get(jobKey);
      },
      async commitImportJob(key, spec, request) {
        const { job } = state.jobs.get(key);
        assert.ok(workspace.hasSameScope(origin, request.requestScope));
        assert.equal(job.status, 'preview-ready');
        assert.equal(spec.planDigest, job.planDigest);
        assert.equal(spec.confirmReplaceSchema, job.action === 'replace' ? true : undefined);
        state.commits.push({ key, spec });
        const next = state.next;
        state.next = '';
        const status = next === 'stale' ? 'preview-stale' : 'succeeded';
        state.jobs.set(key, { job: { ...job, status }, importResult: status === 'succeeded'
          ? { tableKey: job.tableKey, importedRows: 3, afterRows: 12 } : undefined });
        if (next === 'unknown') throw new Error('未收到提交回执');
        return state.jobs.get(key);
      },
    };
    let sequence = 0;
    const options = load('importOptions.ts');
    const common = {
      react, 'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'fragment' },
      './Button': { __esModule: true, default: 'Button' }, './dashboardModel': { formatCompactNumber: String },
      '@douyinfe/semi-ui/lib/es/select': { __esModule: true, default: 'Select' }, '@douyinfe/semi-icons': {},
      './importApi': api, './apiErrors': load('apiErrors.ts'), './operationStatus': load('operationStatus.ts'),
      './workspaceClient': workspace, './operationApi': { createOperationKey: kind => kind + ++sequence },
      './OperationFeedback': {}, './importOptions': options, './ImportTaskReceipt': { ImportSchemaChangeReport: 'schema' },
    };
    common['./importJobModel'] = load('importJobModel.ts', { ...common, './importJobStatus': load('importJobStatus.ts'), './abortableDelay': { abortableDelay: noop } });
    common['./importHistory'] = load('importHistory.ts', common);
    common['./useLatestRequest'] = load('useLatestRequest.ts', common);
    common['./usePersistentImportTask'] = load('usePersistentImportTask.ts', common);
    common['./ImportMergeReview'] = load('ImportMergeReview.tsx', common);
    common['./ImportMergePreview'] = load('ImportMergePreview.tsx', common);
    const namedScope = { ...origin, userWorkspaceName:'合成用户', workspaceName:'合成副本' };
    const updateApi = load('importUpdateApi.ts', { './apiClient': {
      parseJsonResponse: async data => data,
      async request(url, options, _, { scope }) {
        assert.deepEqual(scope, namedScope);
        assert.equal(options.cache, 'no-store');
        state.reads.push(url);
        return { ...(state.responseScope ?? origin), batches: state.batchList ?? [state.batch] };
      },
      async postJson(url, body, options) {
        assert.equal(url, '/api/import-update-batches/close');
        assert.deepEqual(options.requestScope, namedScope);
        assert.deepEqual(Object.keys(body).sort(), ['batchKey','confirm','digest','requestKey','userWorkspaceKey','workspaceKey']);
        assert.deepEqual([body.userWorkspaceKey, body.workspaceKey], [origin.userWorkspaceKey, origin.workspaceKey]);
        assert.equal(body.confirm, true);
        assert.equal(body.batchKey, state.batch.batchKey);
        assert.equal(body.digest, state.batch.digest);
        state.closes.push(body);
        if (state.next === 'lost-before') throw new Error('请求结果未知');
        state.batch = { ...state.batch, closed: true, requestKey: body.requestKey };
        if (state.next === 'lost-after') throw new Error('已结束但回执未收到');
        return { ...origin, committed: true, batch: state.batch };
      },
    } });
    const route = '/api/import-update-batches/coverage';
    const gap = { gapKey: 'gap1', batchKey: 'newest', tableKeys: ['t0', 't1'], pendingTables: ['t1'], copied: true };
    const coverageApi = load('importUpdateApi.ts', { './apiClient': {
      parseJsonResponse: async data => data,
      async request(url, options, _, { scope }) {
        assert.deepEqual(scope, namedScope);
        assert.equal(options.cache, 'no-store');
        state.reads.push(url);
        const response = state.responseScope ?? origin;
        if (url === route) return { ...response, gaps: state.receipt ? [] : [gap] };
        if (url === route + '?gapKey=gap1&batchKey=newest') {
          return { ...response, preview: { ...gap, digest: state.version } };
        }
        if (!state.receipt || url !== route + '?requestKey=' + state.receipt.requestKey) {
          throw new common['./apiErrors'].ApiResponseError('未查到', 'IMPORT_RUNTIME_NOT_FOUND', null, 404);
        }
        return { ...response, receipt: state.receipt };
      },
      async postJson(url, body, options) {
        assert.equal(url, route);
        assert.deepEqual(options.requestScope, namedScope);
        assert.deepEqual(body, { ...origin, requestKey: body.requestKey, batchKey: gap.batchKey,
          gapKey: gap.gapKey, confirm: true, digest: 'v1' });
        state.proofs.push(body);
        if (state.next === 'forbidden') throw new common['./apiErrors'].ApiResponseError('已撤权', 'DENIED', null, 403, false);
        if (state.next === 'lost-before') throw new Error('请求结果未知');
        state.receipt = { ...gap, digest: body.digest, requestKey: body.requestKey };
        if (state.next === 'lost-after') throw new Error('已写入但回执未知');
        return { ...origin, committed: true, receipt: state.receipt };
      },
    } });
    const Coverage = load('ImportUpdateCoverage.tsx', { ...common, './importUpdateApi': coverageApi });
    const Lookup = load('ReviewLookup.tsx', { ...common, './importUpdateApi': {
      readImportReceipt: async () => state.receipt },
      './importJobStatus': load('importJobStatus.ts'), './AppDialogFrame': {}, './styles-daily-workbench.css': {} }).default;
    const Receipt = load('ImportUpdateBatches.tsx', { ...common, './importUpdateApi': updateApi,
      './ImportUpdateCoverage': Coverage,
      './ReviewLookup': { __esModule: true, default: 'Lookup' }, './styles-multi-update.css': {} }).default;
    common['./MultiUpdatePanel'] = load('MultiUpdatePanel.tsx', { ...common, './styles-multi-update.css': {} });
    const { TableImportPanel } = load('TableImportPanel.tsx', {
      ...common, './workspaceNavigation': load('workspaceNavigation.ts'), './metadataImpact': {}, './ImportUpdateChoices': {},
      './ImportReservation': {}, './InterfaceMode': { useStudio: () => false }, './styles-import.css': {}, './tabKeyboardNavigation': {},
      '@douyinfe/semi-ui/lib/es/toast': { __esModule: true, default: { destroyAll: noop, warning: msg => state.warnings.push(msg), error: noop, success: noop, info: noop } },
    });
    const slots = new Map();
    const render = (key, fn) => {
      if (!slots.has(key)) slots.set(key, createHookFixture());
      hooks = slots.get(key);
      return hooks.render(fn);
    };
    const draw = () => {
      const panel = render('single', () => TableImportPanel({
        payload, memberRole: state.role, importPreset: state.preset, onImportComplete: noop,
        contextTableKey: 't0', onExitBlockedChange: value => { state.blocked = value; },
        onRefreshDashboardData: async scope => { state.refreshes.push(scope); if (state.failRefresh) throw new Error('refresh'); },
      }));
      const update = find(panel, node => node.props.files && node.props.scope);
      if (!update) return panel;
      const tree = render('updates', () => common['./MultiUpdatePanel'].default(update.props));
      const rows = tree.props.children.find?.(Array.isArray) || [];
      rows.forEach((node, index) => { rows[index] = render(node.key, () => node.type(node.props)); });
      return tree;
    };
    const settle = async (steps = 4) => {
      for (let n = 0; n < steps; n++) { draw(); await new Promise(setImmediate); }
      return draw();
    };
    const batches = () => {
      const node = find(draw(), item => item.props.onReplace && item.props.onResume);
      return node && render('batches', () => Receipt({ ...node.props, scope: namedScope }));
    };
    const lookup = () => {
      const node = find(Lookup({ payload, lookup: { table: 't1', job: 'job1', locate: noop } }), child => child.props.locate);
      return render('lookup', () => node.type(node.props));
    };
    const coverage = () => {
      const node = find(batches(), item => item.type === Coverage.default);
      return node && render('coverage', () => Coverage.default(node.props));
    };
    const adopt = tree => {
      const props = find(tree, node => node.props.onSelectKeys)?.props;
      assert.ok(props && !props.disabled);
      const preview = common['./ImportMergePreview'].default(props);
      const advice = find(preview, node => node.props.check);
      button(advice.type(advice.props), '采用组合键').onClick();
    };
    draw();
    return Object.assign(state, { draw, settle, adopt, batches, coverage, lookup });
  }

  {
    const f = session();
    const tables = f.payload.config.navigation;
    const jobs = f.payload.config.importJobs = tables.map((table, i) => {
      table.moduleKey = 'module-' + i;
      return { ...table, requestScope: origin, status: 'succeeded', filename: table.name + '_2026-01-10.csv',
        action: ['merge', 'append', 'replace'][i], uniqueFields: ['单号'], conflictRule: 'overwrite', committedAt: '2026-01-11T10:00:00' };
    });
    const updates = tables.map(table => file(table.name + '_2026-01-11.xlsx'));
    choose(f.draw(), multiLabel, updates);
    const row = id => selectRow(f.draw(), id);
    const preset = () => button(f.draw(), '套用 3 份历史规则');
    for (const key of Object.keys(origin)) {
      jobs[0].requestScope = { ...origin, [key]: 'foreign' };
      assert.equal(preset(), undefined);
      jobs[0].requestScope = origin;
    }
    jobs.push({ ...jobs[0], tableKey: 't1' });
    assert.equal(preset(), undefined);
    jobs.pop();
    f.payload.tableColumns.t0 = ['改名'];
    assert.equal(preset(), undefined);
    f.payload.tableColumns.t0 = ['单号', '店铺'];
    change(row(3), '目标表', 't2');
    assert.equal(preset(), undefined);
    button(f.draw(), '套用 2 份历史规则').onClick();
    assert.equal(control(row(1), '目标表').value, 't0');
    assert.deepEqual(control(row(1), '唯一键').value, ['单号']);
    assert.equal(control(row(2), '更新方式').value, 'append');
    assert.equal(control(row(3), '更新方式').value, 'merge', 'Manual choices are preserved');
    assert.equal(f.starts.length + f.uploads.length + f.commits.length, 0);
    assert.equal(button(row(2), '核对更新'), undefined);
    button(row(3), '移除').onClick();
    button(f.draw(), '预演已配置的 2 份').onClick();
    await f.settle(7);
    assert.equal(f.commits.length, 0);
    for (const i of [1, 2]) {
      assert.equal(find(f.draw(), node => !!node.props.navigation || !!node.props.tables), undefined);
      button(row(i), '核对更新').onClick();
      button(row(i), '确认').onClick();
      await f.settle(6);
    }
    assert.equal(f.commits.length, 2);
    assert.deepEqual(find(f.draw(), node => !!node.props.tables)?.props.tables.map(t => t.tableKey), ['t0', 't1']);
  }

  {
    const f = session();
    f.role = 'viewer';
    assert.equal(control(f.draw(), multiLabel), undefined);
    f.role = 'owner';
    const tables = f.payload.config.navigation;
    f.payload.config.navigation = [];
    assert.match(text(f.draw()), /首次批量导入/);
    assert.equal(control(f.draw(), multiLabel), undefined);
    f.payload.config.navigation = tables;
    choose(f.draw(), multiLabel, Array(201).fill(files[0]));
    assert.match(f.warnings[0], /200/);
    choose(f.draw(), multiLabel, files);
    const row = id => selectRow(f.draw(), id);
    change(row(1), '目标表', 't0');
    change(row(2), '目标表', 't0');
    assert.match(text(row(1)), /同一张表/);
    assert.ok(button(row(2), '预演此文件').disabled && button(f.draw(), '预演已配置').disabled);
    change(row(2), '目标表', 't1');
    change(row(2), '更新方式', 'append');
    change(row(3), '目标表', 't2');
    change(row(3), '更新方式', 'replace');
    assert.equal(f.uploads.length, 0);
    button(f.draw(), '预演已配置的 3 份').onClick();
    const running = f.draw();
    assert.ok(f.unload && button(running, '返回文件导入').disabled);
    button(running, '停止后续预演').onClick();
    await f.settle();
    assert.equal(f.starts.length, 1);
    const intent = f.starts[0].updateBatch;
    assert.match(intent.batchKey, /^update_[0-9a-f]{32}$/);
    assert.deepEqual(intent.tableKeys, ['t0', 't1', 't2']);
    button(f.draw(), '预演已配置的 3 份').onClick();
    await f.settle(9);
    assert.deepEqual(f.starts.slice(1).map(s => [s.uploadToken, s.action]), [['u1', 'merge'], ['u2', 'append'], ['u3', 'replace']]);
    assert.deepEqual(f.starts[1].updateBatch, { ...intent, replacesJobKey: f.starts[0].requestKey });
    assert.deepEqual(f.starts[2].updateBatch, intent);
    assert.deepEqual(f.starts[3].updateBatch, intent);
    assert.equal(f.commits.length, 0);
    assert.match(text(f.draw()), /就绪 3 份 · 需处理 0 份/);
    assert.match(text(row(1)), /订单.*10 → 12 行.*新增 2.*覆盖 1.*跳过 1/);
    assert.match(text(row(3)), /字段变化/);
    button(row(1), '核对更新').onClick();
    f.adopt(row(1));
    change(row(1), '唯一键', ['单号']);
    assert.match(text(f.draw()), /就绪 2 份/);
    assert.equal(button(row(1), '核对更新'), undefined);
    f.next = 'ambiguous';
    button(row(1), '重新预演').onClick();
    await f.settle();
    f.adopt(row(1));
    button(row(1), '重新预演').onClick();
    await f.settle();
    assert.deepEqual(f.starts.at(-1).uniqueFields, ['单号', '店铺']);
    assert.equal(f.uploads.length, 3, 'Changing the key must reuse the staged upload.');
    button(row(1), '核对更新').onClick();
    button(row(1), '确认覆盖合并「订单」').onClick();
    await f.settle();
    assert.equal(f.commits.length, 1);
    assert.ok(control(row(2), '目标表').disabled);
    assert.equal(button(row(2), '移除'), undefined);
    assert.ok(button(row(1), '查看回执'));
    assert.deepEqual(f.refreshes, [origin]);
    button(row(2), '核对更新').onClick();
    f.next = 'stale';
    button(row(2), '确认直接追加「退款」').onClick();
    await f.settle();
    assert.equal(button(row(2), '核对更新'), undefined);
    assert.equal(f.refreshes.length, 1);
    f.now += 3600001;
    button(row(2), '重新预演').onClick();
    await f.settle();
    assert.equal(f.uploads.length, 4);
    button(row(3), '核对更新').onClick();
    assert.equal(find(row(3), node => node.type === 'schema').props.targetName, '付款');
    f.next = 'unknown';
    button(row(3), '确认替换整表「付款」').onClick();
    await f.settle();
    assert.ok(f.blocked && f.unload && button(row(2), '核对更新').disabled);
    f.failRefresh = true;
    button(row(3), '核对原任务').onClick();
    await f.settle();
    assert.equal(f.commits.length, 3, 'Reconciling an unknown write only reads its original job.');
    assert.match(text(row(3)), /勿重复导入/);
    assert.ok(!f.blocked && !f.unload);
    const confirm = () => { button(row(2), '核对更新').onClick(); return button(row(2), '确认直接追加'); };
    const action = confirm();
    for (const key of Object.keys(origin)) {
      f.scope = { ...origin, [key]: 'other' };
      action.onClick();
      assert.match(text(f.draw()), /工作区已切换/);
    }
    assert.equal(f.commits.length, 3);
  }

  {
    const f = session();
    choose(f.draw(), multiLabel, files.slice(0, 2));
    const row = () => selectRow(f.draw(), 1);
    change(row(), '目标表', 't0');
    f.next = 'unknown';
    button(row(), '预演此文件').onClick();
    await f.settle();
    assert.ok(f.blocked && control(row(), '目标表').disabled);
    f.now += 3600001;
    button(row(), '按原请求重试预演').onClick();
    await f.settle();
    assert.deepEqual(f.starts[1], f.starts[0]);
    assert.equal(f.starts[1].updateBatch, undefined);
    assert.equal(f.uploads.length, 1);
    f.next = 'abort';
    button(row(), '重新预演').onClick();
    await f.settle();
    button(row(), '核对更新').onClick();
    assert.ok(button(row(), '确认覆盖合并').disabled);
    f.next = 'cross-shop';
    button(row(), '重新预演').onClick();
    await f.settle();
    assert.match(text(row()), /跨店同号，已暂停合并.*写入 0 行/);
    button(row(), '核对更新').onClick();
    assert.ok(button(row(), '确认覆盖合并').disabled);
    button(row(), '确认覆盖合并').onClick();
    assert.equal(f.commits.length, 0);
    f.next = 'unsealed';
    button(row(), '重新预演').onClick();
    await f.settle();
    assert.equal(button(row(), '核对更新'), undefined);
    assert.equal(f.commits.length, 0);
  }

  {
    const f = session();
    choose(f.draw(), multiLabel, files.slice(0, 2));
    const row = id => selectRow(f.draw(), id);
    change(row(1), '目标表', 't0');
    button(row(1), '预演此文件').onClick();
    await f.settle();
    assert.ok(button(row(1), '核对更新'));
    assert.equal(f.starts[0].updateBatch, undefined);
    change(row(2), '目标表', 't1');
    change(row(2), '更新方式', 'append');
    assert.equal(button(row(1), '核对更新'), undefined);
    assert.match(text(row(1)), /请按本批重新预演/);
    button(f.draw(), '预演已配置的 2 份').onClick();
    await f.settle(9);
    assert.deepEqual(f.starts[1].updateBatch.tableKeys, ['t0', 't1']);
    assert.equal(f.starts[1].updateBatch.batchKey, f.starts[2].updateBatch.batchKey);
    assert.ok(button(row(1), '核对更新'));
    assert.equal(f.commits.length,0);
  }

  {
    const f = session();
    const receipt = { ...origin, batchKey: 'original', jobKey: 'job1', tableKey: 't1', status: 'preview-ready', action: 'append' };
    f.receipt = receipt;
    f.lookup();
    await new Promise(setImmediate);
    assert.ok(button(f.lookup(), '定位原批次'));
    f.receipt = { ...receipt, batchKey: undefined };
    button(f.lookup(), '按原号刷新').onClick();
    f.lookup();
    await new Promise(setImmediate);
    assert.equal(button(f.lookup(), '定位原批次'), undefined);
    for (const change of [{ jobKey: 'other' }, { tableKey: 'other' }, { workspaceKey: 'other' },
      { userWorkspaceKey: 'other' }, { status: 'committing' }, { status: 'succeeded' }, { status: 'unknown' }]) {
      f.receipt = { ...receipt, ...change };
      button(f.lookup(), '按原号刷新').onClick();
      f.lookup();
      await new Promise(setImmediate);
      assert.equal(button(f.lookup(), '定位原批次'), undefined);
      assert.match(text(f.lookup()), /未能核对原任务|请返回重算|勿重复提交/);
    }
  }
  async function reopen() {
    const f = session();
    const intent = { batchKey: 'update_' + '1'.repeat(32), tableKeys: ['t0', 't1', 't2'] };
    f.batch = { ...intent, completed: 1, started: true, canClose: true, digest: 'current',
      items: ['succeeded', 'preview-ready', 'failed'].map((status, i) => ({ status, tableKey: 't' + i, jobKey: 'job' + i })) };
    f.jobs.set('job1', { job: { ...origin, jobKey: 'job1', status: 'preview-ready', execution: 'preview', action: 'append',
      tableKey: 't1', planDigest: 'plan1', updatedAt: '1', updateBatch: intent, preview: { filename: 'same.csv', headers: ['单号'], fieldCount: 1 } } });
    f.batches();
    await new Promise(setImmediate);
    assert.match(text(f.batches()), /更新未齐.*已写入 1\/3.*订单.*已写入.*退款.*待确认写入.*付款.*job2/);
    return f;
  }
  {
    const f = await reopen();
    const target = { member: 'review-member', table: 't1', job: 'job1', batchKey: f.batch.batchKey };
    const refresh = async () => {
      f.preset = { ...target };
      f.batches();
      await new Promise(setImmediate);
      return f.batches();
    };
    const decoy = { ...f.batch, batchKey: 'other',
      items: [{ tableKey: 't1', jobKey: 'newer', status: 'preview-ready' }] };
    f.batchList = [f.batch];
    const focused = await refresh();
    assert.equal(f.reads.at(-1), '/api/import-update-batches?batchKey=' + target.batchKey);
    assert.match(text(focused), /刷新原批次.*退款.*job1/);
    assert.doesNotMatch(text(focused), /newer|job0|job2|结束本批|查原批次/);
    assert.equal(control(f.draw(), singleLabel), undefined);
    assert.equal(f.coverage(), undefined);
    for (const key of Object.keys(origin)) {
      f.scope = { ...origin, [key]: 'other' };
      button(focused, '继续核对预演').onClick();
      assert.equal(f.batches(), null);
      f.scope = origin;
    }
    // The batch can change between opening the read-only panel and selecting its sealed preview.
    for (const changed of [{ staleTables: ['t0'] }, { digest: 'changed' }, { covered: true }, { closed: true }]) {
      f.batchList = [{ ...f.batch, ...changed }];
      button(f.batches(), '继续核对预演').onClick();
      await new Promise(setImmediate);
      assert.equal(f.reads.at(-1), '/api/import-update-batches?batchKey=' + f.batch.batchKey);
      assert.match(text(f.batches()), /原预演已变化/);
    }
    f.batchList = [f.batch];
    for (const changed of [{ jobKey: 'other' }, { tableKey: 't0' }, { status: 'succeeded' }, { updateBatch: decoy }]) {
      const original = f.jobs.get('job1');
      f.jobs.set('job1', { job: { ...original.job, ...changed } });
      button(f.batches(), '继续核对预演').onClick();
      await new Promise(setImmediate);
      assert.match(text(f.batches()), /原预演已变化/);
      f.jobs.set('job1', original);
    }
    f.batchList = [decoy];
    assert.match(text(await refresh()), /未能读取原批次/);
    for (const candidate of [{ ...f.batch, closed: true }, { ...f.batch, covered: true },
      { ...f.batch, items: [{ tableKey: 't0', jobKey: 'job1', status: 'preview-ready' }] }]) {
      f.batchList = [candidate];
      assert.match(text(await refresh()), /原批次已变.*返回重算/);
    }
    f.batchList = [f.batch, { ...f.batch, batchKey: 'duplicate' }];
    assert.match(text(await refresh()), /未能读取原批次/);
    f.batchList = [f.batch];
    f.batch.items[1].status = 'preview-stale';
    const expired = text(await refresh());
    assert.match(expired, /换文件预演/);
    assert.doesNotMatch(expired, /继续核对预演/);
    for (const status of ['unknown','succeeded']) {
      f.batch.items[1].status = status;
      const gone = text(await refresh());
      assert.match(gone, status === 'unknown' ? /勿重复提交/ : /已写入.*请返回重算/);
      assert.doesNotMatch(gone, /继续核对预演|换文件预演/);
    }
    f.role = 'viewer';
    assert.match(text(f.draw()), /核对权限/);
    assert.equal(f.starts.length + f.commits.length + f.closes.length + f.uploads.length, 0);
  }
  {
    const f = await reopen();
    button(f.batches(), '核对原任务').onClick();
    assert.deepEqual(find(f.batches(), node => node.type === 'Lookup').props.lookup, { table: 't0', job: 'job0' });
    find(f.batches(), node => node.type === 'Lookup').props.close();
    button(f.batches(), '继续核对预演').onClick();
    await new Promise(setImmediate);
    const resumed = await f.settle();
    assert.match(text(resumed), /继续确认封存.*退款.*same.csv.*属于 3 表更新批次/);
    assert.equal(f.starts.length + f.uploads.length + f.commits.length, 0);
    button(resumed, '返回多表更新').onClick();
    choose(f.batches(), '为付款重新选文件预演', [files[0]]);
    const row = () => selectRow(f.draw(), 1);
    assert.ok(control(row(), '目标表').disabled && control(row(), '目标表').value === 't2');
    change(row(), '更新方式', 'append');
    f.next = 'unknown';
    button(row(), '预演此文件').onClick();
    await f.settle();
    button(row(), '按原请求重试预演').onClick();
    await f.settle();
    assert.deepEqual(f.starts[0].updateBatch, { batchKey: f.batch.batchKey, tableKeys: ['t0', 't1', 't2'], replacesJobKey: 'job2' });
    assert.deepEqual(f.starts[0], f.starts[1]);
  }
  for (const failure of ['lost-before', 'lost-after', 'forbidden', 'changed']) {
    const f = await reopen();
    const step = async label => {
      const action = button(f.coverage(), label);
      assert.ok(action && !action.disabled, label);
      action.onClick();
      await new Promise(setImmediate);
    };
    f.coverage();
    await new Promise(setImmediate);
    assert.match(text(f.coverage()), /副本更新未齐.*退款.*订单.*退款/);
    await step('预览覆盖范围');
    const confirm = button(f.coverage(), '确认已完整覆盖');
    for (const key of Object.keys(origin)) {
      f.scope = { ...origin, [key]: 'another' };
      confirm.onClick();
      assert.equal(f.proofs.length, 0);
    }
    f.scope = origin;
    f.next = failure === 'changed' ? 'lost-before' : failure;
    await step('确认已完整覆盖');
    assert.equal(f.proofs.length, 1);
    if (failure === 'forbidden') {
      assert.match(text(f.coverage()), /核对未生效/);
      f.role = 'editor';
      assert.equal(f.coverage(), undefined);
      continue;
    }
    if (failure === 'changed') f.version = 'v2';
    await step('按原请求号核实覆盖结果');
    assert.equal(f.proofs.length, 1, 'Checking a coverage receipt must not retry a write.');
    assert.ok(f.reads.includes('/api/import-update-batches/coverage?requestKey=' + f.proofs[0].requestKey));
    if (failure === 'changed') {
      assert.match(text(f.coverage()), /原核对尚未查实/);
      assert.equal(button(f.coverage(), '确认已完整覆盖'), undefined);
      continue;
    }
    if (failure === 'lost-before') {
      f.next = '';
      await step('确认已完整覆盖');
      assert.deepEqual(f.proofs[0], f.proofs[1]);
    }
    assert.match(text(f.coverage()), /已核对覆盖/);
    assert.equal(button(f.coverage(), '确认已完整覆盖'), undefined);
    const reloaded = await reopen();
    reloaded.receipt = f.receipt;
    reloaded.coverage();
    await new Promise(setImmediate);
    change(reloaded.coverage(), '原核对请求号', { target: { value: f.proofs[0].requestKey } });
    button(reloaded.coverage(), '查覆盖回执').onClick();
    await new Promise(setImmediate);
    assert.match(text(reloaded.coverage()), /已查到原覆盖回执.*newest/);
    reloaded.responseScope = { ...origin, workspaceKey: 'another' };
    button(reloaded.coverage(), '查覆盖回执').onClick();
    await new Promise(setImmediate);
    assert.match(text(reloaded.coverage()), /未能核实/);
    assert.equal(reloaded.proofs.length, 0);
  }
  for (const failure of ['lost-before', 'lost-after']) {
    const f = await reopen();
    button(f.batches(), '结束本批').onClick();
    assert.match(text(f.batches()), /保留已写入的表（订单 · t0）.*其余表（退款 · t1、付款 · t2）/);
    const confirm = button(f.batches(), '确认结束此批次');
    for (const key of Object.keys(origin)) {
      f.scope = { ...origin, [key]: 'different' };
      confirm.onClick();
      assert.equal(f.closes.length, 0);
    }
    f.scope = origin;
    f.next = failure;
    confirm.onClick();
    await new Promise(setImmediate);
    assert.equal(f.closes.length, 1);
    button(f.batches(), '按原批次号核实结束结果').onClick();
    await new Promise(setImmediate);
    assert.equal(f.reads.at(-1), '/api/import-update-batches?batchKey=' + f.batch.batchKey);
    assert.equal(f.closes.length, 1, 'A receipt lookup never replays the close.');
    if (failure === 'lost-before') {
      f.next = '';
      button(f.batches(), '确认结束此批次').onClick();
      await new Promise(setImmediate);
      assert.deepEqual(f.closes[0], f.closes[1]);
    }
    assert.match(text(f.batches()), /已结束/);
    assert.equal(button(f.batches(), '确认结束此批次'), undefined);
    assert.equal(f.starts.length + f.commits.length, 0);
  }
  {
    const f = await reopen();
    f.batch.staleTables = ['t0'];
    assert.match(text(f.batches()), /暂不能继续写入.*订单 · t0 已变化或缺少版本依据.*勿重复追加.*订单 · t0 · 已写入/);
    assert.equal(button(f.batches(), '继续核对预演'), undefined);
    assert.equal(control(f.batches(), '为退款重新选文件预演'), undefined);
    assert.ok(button(f.batches(), '核对原任务'));
    button(f.batches(), '结束本批').onClick();
    assert.match(text(f.batches()), /保留已写入的表（订单 · t0）的当前数据/);
    assert.ok(button(f.batches(), '确认结束此批次'));
    assert.equal(f.closes.length + f.starts.length + f.commits.length, 0);
  }
  {
    const f = await reopen();
    f.batch.items[0].status = 'unknown';
    assert.equal(button(f.batches(), '继续核对预演'), undefined);
    assert.equal(button(f.batches(), '结束本批'), undefined);
    assert.equal(control(f.batches(), '为退款重新选文件预演'), undefined);
    assert.ok(button(f.batches(), '核对原任务'));
    f.responseScope = { ...origin, userWorkspaceKey: 'wrong' };
    button(f.batches(), '刷新未完成批次').onClick();
    await new Promise(setImmediate);
    assert.equal(button(f.batches(), '核对原任务'), undefined);
    assert.match(text(f.batches()), /未能读取原批次/);
  }
  for (const direct of [true, false]) {
    const f = session();
    choose(f.draw(), singleLabel, [files[0]]);
    find(f.draw(), node => node.props.onChoose).props.onChoose('t0', 'merge');
    f.next = direct ? 'direct-cross-shop' : 'cross-shop';
    await button(f.draw(), direct ? '直接导入' : '预演检测').onClick();
    assert.match(f.warnings.at(-1), /跨店同号，已暂停合并.*写入 0 行/);
    const blocked = button(f.draw(), '按预演结果导入');
    assert.ok(blocked.disabled);
    await blocked.onClick();
    assert.equal(f.commits.length, 0);
    {
      // Reopening from the job center has only the sealed plan, no local File or upload cache.
      const resumed = session();
      const paused = f.jobs.get(f.starts[0].requestKey);
      const intent = { batchKey: 'update_' + '2'.repeat(32), tableKeys: ['t0', 't1'] };
      const job = { ...paused.job, jobKey: 'reopened-merge', ...(!direct && { updateBatch: intent }) };
      resumed.jobs.set(job.jobKey, { ...paused, job });
      resumed.preset = { ...job, mode: 'merge', requestScope: origin, resumeSealedPreview: true };
      const open = await resumed.settle();
      assert.ok(button(open, '按预演结果导入').disabled);
      resumed.adopt(open);
      assert.ok(button(resumed.draw(), '直接导入').disabled);
      if (!direct) resumed.next = 'failed-poll';
      await button(resumed.draw(), '预演检测').onClick();
      if (!direct) {
        await button(resumed.draw(), '按原请求重试预演').onClick();
        assert.equal(resumed.starts.length, 1, 'A known preview job is read by key after a lost poll.');
        assert.deepEqual(resumed.starts[0].updateBatch, { ...intent, replacesJobKey: job.jobKey });
      }
      assert.equal(resumed.uploads.length, 0);
      assert.equal(resumed.starts[0].uploadToken, paused.job.uploadToken);
      assert.deepEqual(resumed.starts[0].uniqueFields, ['单号', '店铺']);
      assert.ok(button(resumed.draw(), '预演检测').disabled);
      await button(resumed.draw(), '按预演结果导入').onClick();
      assert.equal(resumed.commits[0].key, resumed.starts[0].requestKey);
    }
    f.adopt(f.draw());
    assert.ok(button(f.draw(), '直接导入').disabled);
    await button(f.draw(), '预演检测').onClick();
    assert.deepEqual(f.starts.at(-1).uniqueFields, ['单号', '店铺']);
    assert.equal(f.uploads.length, 1);
    await button(f.draw(), '按预演结果导入').onClick();
    assert.equal(f.commits.length, 1);
    assert.equal(f.commits[0].key, f.starts.at(-1).requestKey);
  }

  {
    const f = session();
    choose(f.draw(), singleLabel, [files[0]]);
    assert.ok(!button(f.draw(), '用「周报.csv」新建表').disabled);
    find(f.draw(), node => node.props.onChoose).props.onChoose('t0', 'merge');
    await button(f.draw(), '预演检测').onClick();
    assert.ok(!button(f.draw(), '按预演结果导入 · 覆盖合并「订单」').disabled);
    f.adopt(f.draw());
    const shop = find(f.draw(), node => node.type === 'label' && text(node) === '店铺');
    find(shop, node => node.type === 'input').props.onChange();
    assert.ok(button(f.draw(), '直接导入').disabled);
    await button(f.draw(), '直接导入').onClick();
    assert.equal(f.commits.length, 0);
    f.next = 'ambiguous';
    await button(f.draw(), '预演检测').onClick();
    assert.ok(button(f.draw(), '直接导入').disabled);
    f.adopt(f.draw());
    await button(f.draw(), '预演检测').onClick();
    assert.deepEqual(f.starts.at(-1).uniqueFields, ['单号', '店铺']);
    assert.equal(f.uploads.length, 1);
    find(f.draw(), node => node.type === 'button' && text(node).startsWith('直接追加')).props.onClick();
    assert.ok(button(f.draw(), '直接导入 · 直接追加「订单」').disabled);
    button(f.draw(), '重新选择').onClick();
    choose(f.draw(), singleLabel, [files[2]]);
    assert.ok(!button(f.draw(), '直接导入').disabled);
  }
}
