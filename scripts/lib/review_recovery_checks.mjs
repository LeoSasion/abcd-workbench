import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';

export async function checkRecovery(load) {
  const values = new Map();
  const storage = {
    get length() { return values.size; }, key: i => [...values.keys()][i],
    getItem: key => values.get(key), setItem: (k, v) => values.set(k, v), removeItem: k => values.delete(k),
  };
  const scope = { userWorkspaceKey: 'owner', workspaceKey: 'only' };
  const member = (owner='owner', sandbox='only', actor='one', role='editor') => JSON.stringify([owner,sandbox,actor,role]);
  let response;
  const calls = [];
  const { pendingRequests, rememberRequest } = load('reviewRecovery.ts', {}, {localStorage:storage});
  const { lookupReceipt } = load('reviewRecoveryApi.ts', {
    './apiClient': { request: async (...args) => { calls.push(args); return response; }, parseJsonResponse: async x => x },
  }, {localStorage:storage});
  const first = randomUUID(), second = randomUUID();
  rememberRequest(member(),first,'sending','start');
  rememberRequest(member(),first,'unknown','start');
  rememberRequest(member(),second,'sending','execute');
  assert.deepEqual([...values.values()],['start','execute']);
  const list = pendingRequests(member());
  assert.deepEqual(list,[{requestKey:first,action:'start'},{requestKey:second,action:'execute'}]);
  for (const other of [member('next'), member('owner','two'), member('owner','only','two'),
    member('owner','only','one','owner'), '']) assert.deepEqual(pendingRequests(other),[]);
  const signal = new AbortController().signal;
  const check = () => lookupReceipt(list[0],{requestScope:scope,signal});
  response = { ...scope, ...list[0], status:'unknown' };
  assert.equal(await check(),undefined);
  response = { ...response, status:'committed' };
  assert.equal(await check(),undefined);
  const committed = { ...response, eventKey:'verified' };
  for (const bad of [{requestKey:second},{action:'close'},{userWorkspaceKey:'two'},{workspaceKey:'two'}]) {
    response = {...committed,...bad};
    await assert.rejects(check);
  }
  response = committed;
  assert.equal(await check(),'verified');
  for (const [url, init, , options] of calls) {
    assert.match(url,/^\/api\/apparel-followup\?/);
    assert.equal(init.method,'GET');
    assert.equal(init.signal,signal);
    assert.equal(init.cache,'no-store');
    assert.deepEqual(options.scope,scope);
  }
  rememberRequest(member(),first,'committed','start');
  assert.deepEqual(pendingRequests(member()),list.slice(1));
  rememberRequest(member(),second,'rejected','execute');
  assert.equal(values.size,0);
  storage.setItem = () => { throw Error('禁止本地存储'); };
  assert.throws(() => rememberRequest(member(),first,'sending','start'),/未提交/);
}
