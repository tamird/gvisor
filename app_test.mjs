import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import test from 'node:test';
import vm from 'node:vm';

function client() {
  const source = readFileSync(new URL('./app.js', import.meta.url), 'utf8');
  assert.ok(source.endsWith('start();\n'));
  const context = vm.createContext({ URL, crypto: webcrypto, TextEncoder });
  vm.runInContext(readFileSync(new URL('./draft.js', import.meta.url), 'utf8'), context);
  vm.runInContext(source.slice(0, -'start();\n'.length), context);
  context.registryInput = { meta: { repo: 'google/gvisor', owner: 'tamird', updatedAt: '2026-10-12T18:05:00Z' } };
  context.snapshotInput = { schema: 1, repo: 'google/gvisor', owner: 'tamird', checkedAt: '2026-10-12T11:48:00Z',
    registryDate: context.registryInput.meta.updatedAt, issues: {}, prs: [], workStates: {} };
  vm.runInContext("registry = registryInput", context);
  return context;
}

test('table search finds a pending decision by its own title', () => {
  const c = client();
  c.document = { getElementById: id => ({ value: id === 'search' ? 'worker stream closes' : '' }) };
  c.node = { type: 'branch', id: 'branch:matrix', title: 'Architecture matrix',
    additionalReviews: [{ kind: 'issue', status: 'pending', title: 'Worker stream closes' }] };
  assert.equal(vm.runInContext('matchesBase(node)', c), true);
  c.node.additionalReviews = [];
  assert.equal(vm.runInContext('matchesBase(node)', c), false);
});

test('registry requires an aware update timestamp for collected branches', () => {
  const context = client();
  const node = { id: 'branch:benchmark', type: 'branch', repo: 'tamird/gvisor', head: 'a'.repeat(40) };
  context.registryInput = { ...context.registryInput, nodes: [node], groups: [], edges: [] };
  const validate = () => vm.runInContext('validateRegistry(registryInput)', context);
  for (const updatedAt of [undefined, null, 1, '', 'not-a-date', '2026-10-12T18:05:00', '2026-13-12T18:05:00Z', '2026-02-30T18:05:00Z', '2026-02-29T18:05:00Z', '2026-10-12T24:00:00Z', '0000-10-12T18:05:00Z', 'Oct 12 2026 18:05:00 +00:00']) {
    node.updatedAt = updatedAt;
    assert.throws(validate, /Invalid branch update timestamp/, String(updatedAt));
  }
  for (const updatedAt of ['2026-10-12T18:05:00Z', '2026-10-12T18:05:00+00:00', '2026-10-12T13:05:00-05:00', '2024-02-29T23:05:00-05:00']) {
    node.updatedAt = updatedAt;
    validate();
  }
  delete node.head;
  delete node.updatedAt;
  validate();
});

test('PR and branch actions have one authoritative field', () => {
  const context = client();
  const node = { id: 'branch:benchmark', type: 'branch', followup: { nextAction: 'Follow the current PR.' } };
  context.registryInput = { ...context.registryInput, nodes: [node], groups: [], edges: [] };
  const validate = () => vm.runInContext('validateRegistry(registryInput, { authoring: true })', context);
  validate();
  for (const type of ['pr', 'branch']) {
    Object.assign(node, { type, id: type === 'pr' ? 'pr:1' : 'branch:benchmark', repo: 'google/gvisor',
      number: 1, url: 'https://github.com/google/gvisor/pull/1' });
    node.nextStep = 'Await the already-completed publication decision.';
    vm.runInContext('validateRegistry(registryInput)', context);
    assert.throws(validate, /Use followup.nextAction/);
    delete node.nextStep;
    validate();
  }
});

test('a requested rebase belongs to its author and source head', () => {
  const c = client();
  c.pr = { authorLogin: 'tamird', head: 'a'.repeat(40),
    rebaseRequest: { head: 'a'.repeat(40), id: 'request' },
    feedback: { items: [{ id: 'request', url: 'https://github.com/google/gvisor/pull/16590#issuecomment-6758509238' }] } };
  const request = () => vm.runInContext("requestedRebase(pr, 'tamird')", c);
  assert.equal(request().url, c.pr.feedback.items[0].url);
  c.pr.authorLogin = 'other';
  assert.equal(request(), null);
  c.pr.authorLogin = 'tamird';
  c.pr.head = 'b'.repeat(40);
  assert.equal(request(), null);

  c.pr.head = 'a'.repeat(40);
  c.pr.headIntroducedAt = '2026-11-21T09:28:42Z';
  c.pr.headCommittedAt = '2026-11-21T09:17:15Z';
  const earlier = c.pr.feedback.items[0];
  Object.assign(earlier, { kind: 'review', body: 'Needs rebase', state: 'APPROVED',
    author: { login: 'EtiennePerot', __typename: 'User' }, submittedAt: '2026-11-21T09:04:42Z',
    updatedAt: c.pr.headIntroducedAt, commit: { oid: c.pr.head } });
  const approval = { ...earlier, id: 'approval', body: '', submittedAt: '2026-11-21T09:30:17Z',
    updatedAt: '2026-11-21T09:30:17Z' };
  for (const changed of [{ author: { login: 'another-reviewer', __typename: 'User' } },
    { commit: { oid: 'f'.repeat(40) } }, { submittedAt: '2026-11-21T09:00:00Z' }]) {
    c.pr.feedback.items = [earlier, { ...approval, ...changed }];
    assert.equal(request().id, earlier.id);
  }
  c.pr.feedback.items = [earlier, approval];
  assert.equal(request(), null);
  Object.assign(c.pr, { status: 'open', headOwner: 'tamird', mergeable: 'CONFLICTING',
    branchHead: c.pr.head, imports: [], threads: { complete: true, unresolved: 0 }, feedback: {
      complete: true, items: [earlier, approval] } });
  c.node = { id: 'pr:17492', type: 'pr', repo: 'google/gvisor', number: 17492, github: c.pr };
  const reasons = vm.runInContext("attentionReasons(node, 'tamird').map(row => row.id)", c);
  assert.ok(reasons.includes('author-conflicts'));
  assert.ok(!reasons.includes('author-feedback'));
  earlier.body = 'Please rebase onto master.';
  earlier.updatedAt = '2026-11-21T09:31:00Z';
  assert.equal(request().id, earlier.id);
  const renewed = { ...earlier, id: 'renewed', submittedAt: earlier.updatedAt };
  c.pr.feedback.items = [approval, renewed];
  c.pr.rebaseRequest.id = renewed.id;
  assert.equal(request().id, renewed.id);
});

test('a default-branch result directs the investigation owner using the observed commit', () => {
  const c = client(), id = 'investigation:pgo';
  const item = { id, title: 'PGO refresh', owner: 'agent', status: 'active', group: 'tests', updatedAt: c.registryInput.meta.updatedAt,
    summary: 'Refresh profiles', findings: [{ text: 'Historical investigation evidence.', evidence: [] }],
    evidence: [], nextStep: 'Inspect the failing stage.', followup: { recheckCondition: 'The owning qualification result.' },
    defaultBranchCheck: { context: 'buildkite/pgo-profiles', onSuccess: 'Verify the published profile.' } };
  Object.assign(c.registryInput, { groups: [{ id: 'tests', label: 'Tests' }], nodes: [], edges: [], investigations: [item] });
  const check = { head: 'a'.repeat(40), branch: 'master', context: item.defaultBranchCheck.context };
  c.snapshotInput.defaultBranchChecks = { [id]: check };
  const create = () => ({ children: [], dataset: {}, value: '', append(...items) { this.children.push(...items); },
    replaceChildren() { this.children = []; }, setAttribute() {}, addEventListener() {} });
  const list = create();
  c.document = { createElement: create, getElementById: key => key === 'investigation-list' ? list : create() };
  c.location = new URL('https://tamird.github.io/gvisor/?view=investigations');
  const text = e => typeof e === 'string' ? e : [e.textContent || '', e.href || '', ...(e.children || []).map(text)].join(' ');
  function draw() {
    vm.runInContext("validateRegistry(registry); validateSnapshot(snapshotInput); liveSnapshot=snapshotInput; view='investigations'; model={...registry,nodes:registryNodes(registry)};drawInvestigations()", c);
    return text(list);
  }
  for (const state of ['FAILURE', 'ERROR', 'SUCCESS', 'PENDING', 'EXPECTED', 'MISSING']) {
    Object.assign(check, { state, url: state === 'MISSING' ? null : 'https://buildkite.com/gvisor/pgo-profiles/builds/37' });
    const rendered = draw();
    const alerts = vm.runInContext("attentionReasons(registryNodes(registry)[0]).map(row => [row.id, row.detail])", c);
    assert.deepEqual(JSON.parse(JSON.stringify(alerts)), ['FAILURE', 'ERROR', 'SUCCESS'].includes(state)
      ? [['agent-default-branch-check', state === 'SUCCESS' ? item.defaultBranchCheck.onSuccess : item.nextStep]] : []);
    assert.match(rendered, /master aaaaaaaaa/);
    assert.match(rendered, /https:\/\/github\.com\/google\/gvisor\/commit\/aaaaaaaaa(?:\s|$)/);
    assert.ok(rendered.includes(state === 'SUCCESS' ? item.defaultBranchCheck.onSuccess : ['FAILURE', 'ERROR'].includes(state) ? item.nextStep : 'Wait for a completed status on this commit.'));
    assert.equal(rendered.includes(item.defaultBranchCheck.onSuccess), state === 'SUCCESS');
    if (state !== 'MISSING') assert.ok(rendered.includes(check.url));
    const next = state === 'SUCCESS' ? item.defaultBranchCheck.onSuccess
      : ['FAILURE', 'ERROR'].includes(state) ? item.nextStep : 'Wait for a completed status on this commit.';
    assert.ok(rendered.indexOf(next) < rendered.indexOf('Historical investigation evidence.'));
    assert.ok(rendered.indexOf('Recheck: The owning qualification result.') >= 0);
    assert.ok(rendered.indexOf('Recheck: The owning qualification result.') < rendered.indexOf('Historical investigation evidence.'));
  }
  check.url = 'https://buildkite.com/gvisor/pgo-profiles/builds/37';
  assert.throws(draw, /Invalid default-branch check/);
  Object.assign(check, { state: 'SUCCESS', context: 'some other check' });
  assert.throws(draw, /Invalid default-branch check/);
  delete c.snapshotInput.defaultBranchChecks[id];
  assert.match(draw(), /Wait for a status observation on the current default branch/);
});

test('an investigation issue has one filing decision and keeps its receipt after filing', () => {
  const c = client();
  const url = 'https://github.com/google/gvisor/issues/new';
  const draft = { kind: 'issue', status: 'pending', title: 'Hanging exec', url, summary: 'Timeout', body: 'The fourth exec hung.' };
  const row = { id: 'investigation:sudo', title: 'Sudo', owner: 'CI', status: 'active', group: 'ci-flakes',
    updatedAt: c.registryInput.meta.updatedAt, summary: 'Timed out', evidence: [], findings: [], contributorReview: draft };
  Object.assign(c.registryInput, { groups: [{ id: 'ci-flakes', label: 'CI' }], nodes: [], edges: [], investigations: [row] });
  const read = () => vm.runInContext(`(() => {
    validateRegistry(registry);
    const rowsForIssue = registryNodes(registry);
    const issue = rowsForIssue[0];
    issue.workStates = stateRecords(snapshotInput, issue);
    return JSON.stringify([rowsForIssue.length, attentionReasons(issue, 'tamird').map(r => r.id), pendingDecisions(issue).length]);
  })()`, c);
  assert.deepEqual(JSON.parse(read()), [1, ['post-reply'], 1]);
  const createElement = () => ({ children: [], dataset: {}, value: '', append(...items) { this.children.push(...items); },
    replaceChildren() { this.children = []; }, setAttribute() {}, addEventListener() {} });
  const list = createElement();
  c.location = new URL('https://tamird.github.io/gvisor/?view=investigations');
  c.document = { createElement, getElementById: id => id === 'investigation-list' ? list : createElement() };
  const draw = () => vm.runInContext(`
    view = 'investigations';
    model = { ...registry, nodes: registryNodes(registry).map(node => ({ ...node, workStates: stateRecords(snapshotInput, node) })) };
    drawInvestigations();
  `, c);
  draw();
  assert.equal(list.children.length, 1);
  const preview = list.children[0].children.find(el => el.className === 'detail-section contributor-decision');
  const form = new URL(preview.children.find(el => el.textContent === 'Open prefilled issue ↗').href);
  assert.equal(form.searchParams.get('title'), draft.title);
  assert.equal(form.searchParams.get('body'), draft.body);

  row.settledReviews = [{ ...draft, title: 'A different draft' }];
  assert.deepEqual(JSON.parse(read()), [1, ['post-reply'], 1]);
  row.settledReviews = [{ ...draft, postedURL: 'https://github.com/google/gvisor/issues/42' }];
  c.snapshotInput.workStates[row.id] = { 'contributor-review': { scope: url, since: row.updatedAt } };
  assert.deepEqual(JSON.parse(read()), [1, ['agent-ci-flake'], 0]);
  draw();
  assert.ok(!list.children[0].children.some(el => el.className === 'detail-section contributor-decision'));
  assert.ok(list.children[0].children.some(el => el.href === row.settledReviews[0].postedURL));
  row.status = 'concluded';
  assert.deepEqual(JSON.parse(read()), [1, [], 0]);
  delete row.settledReviews;
  assert.deepEqual(JSON.parse(read()), [1, [], 0]);
  row.status = 'active';
  row.additionalReviews = [{ ...draft, title: 'Another issue', body: 'Another failure.' }];
  assert.deepEqual(JSON.parse(read()), [1, ['post-reply'], 2]);
  row.additionalReviews[0].kind = 'reply';
  assert.throws(read, /Invalid contributor decision/);
  delete row.additionalReviews;
  draft.url = 'https://github.com/other/repo/issues/new';
  assert.deepEqual(JSON.parse(read()), [1, ['post-reply'], 1]);
});

test('an investigation can review its exact fork fix after an issue was approved', () => {
  const c = client();
  const head = 'a'.repeat(40), baseHead = 'b'.repeat(40);
  const fix = { kind: 'proposal', status: 'pending', head, baseHead, url: 'https://github.com/tamird/gvisor/commit/aaaaaaaaa',
    title: 'Report the group stop', summary: 'Open the fix?', body: 'Notify the tracer.' };
  const oldIssue = { kind: 'issue', head: undefined, url: 'https://github.com/google/gvisor/issues/new' };
  const row = { id: 'investigation:sudo', title: 'Sudo', owner: 'CI', status: 'active', group: 'ci-flakes',
    updatedAt: c.registryInput.meta.updatedAt, summary: 'Timed out', evidence: [], findings: [], contributorReview: fix,
    settledReviews: [oldIssue] };
  Object.assign(c.registryInput, { groups: [{ id: 'ci-flakes', label: 'CI' }], nodes: [], edges: [], investigations: [row] });
  const reasons = () => JSON.parse(vm.runInContext(`(() => {
    validateRegistry(registry);
    const [item] = registryNodes(registry);
    item.workStates = stateRecords(snapshotInput, item);
    return JSON.stringify(attentionReasons(item, 'tamird').map(r => r.id));
  })()`, c));
  assert.deepEqual(reasons(), ['review-changes']);
  c.registryInput.meta.repositories = { 'google/gvisor': 'copybara', 'nodejs/node': 'none' };
  row.repo = 'nodejs/node';
  assert.throws(reasons, /Invalid contributor decision/);
  fix.url = 'https://github.com/tamird/node/commit/aaaaaaaaa';
  assert.deepEqual(reasons(), ['review-changes']);
  row.repo = 'other/node';
  assert.throws(reasons, /Invalid investigation repository/);
  row.repo = 'nodejs/node';
  row.settledReviews.push({ ...fix, postedURL: 'https://github.com/nodejs/node/pull/42' });
  assert.deepEqual(reasons(), ['agent-ci-flake']);
  row.status = 'concluded';
  assert.deepEqual(reasons(), []);
  fix.url = 'https://github.com/other/node/commit/aaaaaaaaa';
  assert.throws(reasons, /Invalid contributor decision/);
  delete row.contributorReview;
  row.status = 'active';
  row.head = head;
  row.humanAction = { kind: 'submission', status: 'pending', head, title: 'Sign off and submit',
    summary: 'The contributor signs the commit.', body: 'Submit the signed source to Node.',
    url: 'https://github.com/nodejs/node/compare/main...tamird:node:branch',
    policyURL: 'https://github.com/nodejs/node/blob/main/CONTRIBUTING.md' };
  assert.throws(reasons, /Invalid investigation submission/);
  row.settledReviews[1].outcome = 'approved';
  assert.deepEqual(reasons(), ['human-submission']);
  row.humanAction.head = baseHead;
  assert.throws(reasons, /Invalid human-only action/);

});

test('tracker maintenance never requests a contributor decision on a cached registry', () => {
  const c = client();
  c.row = { id: 'branch:work-map-published-reminder-registry', type: 'branch', repo: 'tamird/gvisor',
    ref: 'review/work-map-bound-reminder-registry', head: 'a'.repeat(40),
    contributorReview: { kind: 'proposal', status: 'pending', head: 'a'.repeat(40) } };
  assert.equal(vm.runInContext('pendingDecisions(row).length', c), 0);
  c.row.id = 'branch:upstream-tool';
  c.row.ref = 'review/upstream-tool';
  assert.equal(vm.runInContext('pendingDecisions(row).length', c), 1);
});

test('rotations keep reviewer selection visible after a previous request', () => {
  const c = client();
  c.pr = { type: 'pr', repo: 'google/gvisor', github: { status: 'open', number: 16051, head: 'a'.repeat(40) } };
  const row = { head: c.pr.github.head, status: 'needs-reviewer' };
  c.snapshotInput.reviewOutreach = { 16051: row };
  c.snapshotInput.outreachPostingMode = 'rotations';
  vm.runInContext('liveSnapshot = snapshotInput', c);
  const status = () => vm.runInContext('currentOutreach(pr).status', c);
  assert.equal(status(), 'paused');
  row.sourceRotation = true;
  assert.equal(status(), 'needs-reviewer');
  c.snapshotInput.outreachPostingMode = 'paused';
  assert.equal(status(), 'paused');
});

test('review outreach follows only the observed open gVisor source', () => {
  const c = client();
  c.pr = { type: 'pr', repo: 'google/gvisor', github: { status: 'open', number: 16516, head: 'a'.repeat(40) } };
  const row = { number: 16516, head: c.pr.github.head, status: 'due', reviewer: 'reviewer', channel: 'comment',
    reason: 'Reviewed the changed file', evidence: 'https://github.com/google/gvisor/pull/12', dueAt: '2026-11-09T18:00:00Z' };
  c.snapshotInput.reviewOutreach = { 16516: row };
  const read = () => vm.runInContext('currentOutreach(pr)', c);
  vm.runInContext('validateSnapshot(snapshotInput, registryInput); liveSnapshot = snapshotInput;', c);
  assert.equal(read().reviewer, 'reviewer');
  c.snapshotInput.outreachPostingMode = 'rotations';
  assert.equal(read().status, 'paused');
  row.sourceRotation = true;
  assert.equal(read().status, 'paused');
  row.channel = 'request';
  assert.equal(read().status, 'due');
  row.status = 'native-request-denied';
  row.http = 422;
  assert.equal(read().status, 'native-request-denied');
  row.status = 'due';
  c.snapshotInput.outreachPostingMode = 'paused';
  assert.equal(read().status, 'paused');
  c.snapshotInput.outreachPostingMode = 'unknown';
  assert.equal(read().status, 'paused');
  c.snapshotInput.outreachPostingMode = 'all';
  // A newer base can conflict without changing the head used by the cached request.
  c.pr.github.mergeable = 'CONFLICTING';
  assert.equal(read(), null);
  c.pr.github.mergeable = 'MERGEABLE';
  assert.equal(read().reviewer, 'reviewer');
  c.pr.reviewOutreachHold = { reason: 'Await the licensing exception' };
  assert.equal(read(), null);
  delete c.pr.reviewOutreachHold;
  assert.equal(read().reviewer, 'reviewer');
  c.pr.github.head = 'b'.repeat(40);
  assert.equal(read(), null);
  c.pr.github.head = row.head;
  c.pr.github.status = 'merged';
  assert.equal(read(), null);
});

test('an active CI flake investigation belongs to the agent before it has a branch', () => {
  const context = client();
  context.nodeInput = { id: 'investigation:ci-flake-example', type: 'investigation', group: 'ci-flakes',
    status: 'active', nextStep: 'Compare the two attempts.' };
  const reasons = () => [...vm.runInContext('attentionReasons(nodeInput, "tamird").map(r => r.owner)', context)];
  assert.deepEqual(reasons(), ['agent']);
  context.nodeInput.status = 'concluded';
  assert.deepEqual(reasons(), []);
});

test('retry evidence must identify distinct attempts in the scanned pipeline', () => {
  const context = client();
  const scan = { checkedAt: context.snapshotInput.checkedAt, pipelines: { pipeline: { status: 'ok' } },
    observations: [{ pipeline: 'pipeline', build: 17, head: 'a'.repeat(40), job: 'Arm64 tests',
      failedJob: 'aaaaaaaa-0000-4000-8000-000000000000', passedJob: 'bbbbbbbb-0000-4000-8000-000000000000',
      finishedAt: context.snapshotInput.checkedAt, exitCode: 2 }] };
  const validate = () => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context);
  validate();  // A snapshot collected before CI intake is still usable.
  context.snapshotInput.ciFlakes = scan;
  Object.assign(scan.pipelines.pipeline, {nextBuild: 20, latest: 35, recentBuilds: [31, 35]});
  validate();
  scan.pipelines.pipeline.recentBuilds.push(19);
  assert.throws(validate, /Invalid CI flake scan/);
  scan.pipelines.pipeline.recentBuilds.pop();
  const attempt = scan.observations[0];
  context.attemptInput = attempt;
  const label = () => vm.runInContext('buildkiteFailureLabel(attemptInput)', context);
  assert.equal(label(), 'Exit 2');
  attempt.exitCode = -1;
  assert.equal(label(), 'Exit -1');  // Older snapshots did not record the job state.
  attempt.failedState = 'timed_out';
  validate();
  assert.equal(label(), 'Timed out');
  attempt.failedState = 'expired';
  assert.equal(label(), 'Expired');
  attempt.failedState = 'canceled';
  assert.throws(validate, /Invalid CI flake scan/);
  attempt.failedState = 'finished';
  assert.equal(label(), 'Exit -1');
  attempt.exitCode = null;
  assert.equal(label(), 'Failed');

  const report = { number: 17, title: 'Flaky neighbor test', kind: 'pr', state: 'merged',
    updatedAt: scan.checkedAt, url: 'https://github.com/google/gvisor/pull/17' };
  scan.actions = { status: 'ok', observations: [], reports: { sample: 'Recent titles', items: [report] } };
  validate();
  report.url = 'https://github.com/another/repo/pull/17';
  assert.throws(validate, /Invalid gVisor CI flake report/);
  report.url = 'https://github.com/google/gvisor/pull/17';
  scan.observations[0].pipeline = 'another-pipeline';
  assert.throws(validate, /Invalid CI flake scan/);
  scan.observations[0].pipeline = 'pipeline';
  scan.observations[0].passedJob = scan.observations[0].failedJob;
  assert.throws(validate, /Invalid CI flake scan/);
});

test('a visible tab refreshes once when due and retains its view if the snapshot is unavailable', async () => {
  const context = client(), run = source => vm.runInContext(source, context);
  let now = Date.now(), timer, pending, requests = 0;
  const elems = new Map();
  context.document = { visibilityState: 'hidden', getElementById(id) {
    if (!elems.has(id)) elems.set(id, { querySelectorAll: () => [], scrollTo() {} });
    return elems.get(id);
  } };
  context.Date = class extends Date { static now() { return now; } };
  context.clearTimeout = () => { timer = null; };
  context.setTimeout = (callback, delay) => { timer = { callback, delay }; return 1; };
  context.AbortSignal = AbortSignal;
  context.fetch = () => { requests++; return pending; };
  run('model = {checkedAt: registry.meta.updatedAt}; lastAttempt = Date.now(); selected = "pr:1"; reasonFilters.add("review-changes"); scheduleRefresh()');
  assert.equal(timer, null);
  now += 10 * 60 * 1000;
  context.document.visibilityState = 'visible';
  run('scheduleRefresh()');
  assert.equal(timer.delay, 0);
  let reject;
  pending = new Promise((_, fail) => { reject = fail; });
  const refresh = timer.callback();
  run('scheduleRefresh(); refresh(true)');
  assert.equal(requests, 2); // registry and snapshot share one in-flight refresh.
  reject(new Error('offline'));
  await refresh;
  assert.equal(run('selected'), 'pr:1');
  assert.deepEqual([...run('reasonFilters')], ['review-changes']);
  assert.equal(run('model.checkedAt'), context.registryInput.meta.updatedAt);
  assert.match(elems.get('freshness-text').textContent, /Keeping snapshot/);
  assert.equal(timer.delay, 5 * 60 * 1000);
  // The next scheduled refresh succeeds. Keep the URL selection, but render
  // the table from the current registry even if the old snapshot had a decision.
  const registry = { ...context.registryInput, nodes: [{ id: 'pr:1', type: 'pr',
    number: 1, repo: 'google/gvisor', title: 'Selected PR', url: 'https://github.com/google/gvisor/pull/1' }],
    edges: [], groups: [] };
  const snapshot = { ...context.snapshotInput, workStates: { 'pr:1': {
    'contributor-review': { scope: null, since: null, basis: 'unknown', qualifier: null } } } };
  context.fetch = async file => ({ ok: true, json: async () => file === 'registry.json' ? registry : snapshot });
  run('view = "table"; updateRegistryControls = () => {}; render = () => { globalThis.rendered = [view, selected, model.nodes[0].workStates["contributor-review"]]; }');
  now += timer.delay;
  await timer.callback();
  assert.deepEqual([...context.rendered], ['table', 'pr:1', undefined]);
  assert.match(elems.get('freshness-text').textContent, /Work map · .+ \| GitHub snapshot · .+/);
  assert.deepEqual([...run('reasonFilters')], ['review-changes']);
  assert.equal(timer.delay, 5 * 60 * 1000);
  context.document.visibilityState = 'hidden';
  run('scheduleRefresh()');
  assert.equal(timer, null);
});

test('the deployed dashboard reads new decisions even if Pages still serves the old registry', async () => {
  const context = client();
  context.location = { hostname: 'tamird.github.io' };
  context.AbortSignal = AbortSignal;
  const older = { ...context.registryInput, nodes: [], edges: [], groups: [] };
  const head = 'a'.repeat(40), url = 'https://github.com/tamird/gvisor/commit/' + head.slice(0, 9);
  const newer = { ...older, meta: { ...older.meta, updatedAt: '2026-10-13T00:00:00Z' },
    nodes: [{ id: 'branch:proposal', type: 'branch', updatedAt: '2026-10-12T18:05:00Z', repo: 'tamird/gvisor', title: 'New proposal', head, url,
      contributorReview: { status: 'pending', head, url } }] };
  let branchSnapshot = { ...context.snapshotInput, registryDate: newer.meta.updatedAt };
  vm.runInContext('model = {}', context);
  context.fetch = async url => {
    const fromBranch = url.startsWith('https://raw.githubusercontent.com/tamird/gvisor/refs/heads/gh-pages/');
    const value = url.endsWith('registry.json') ? (fromBranch ? newer : older) :
      (fromBranch ? branchSnapshot : context.snapshotInput);
    return { ok: true, json: async () => value };
  };
  const read = () => vm.runInContext('publishedSnapshot()', context);
  assert.equal((await read())[0].nodes[0].contributorReview.head, head);
  // A branch update can reach the two URLs at different times. Its new
  // decisions take precedence over the older, matching deployed pair.
  branchSnapshot = context.snapshotInput;
  assert.equal((await read())[0], newer);
  vm.runInContext('model.checkedAt = snapshotInput.checkedAt', context);
  assert.equal((await read())[0], newer);
});

test('a mismatched branch recovers both files from one commit before accepting older Pages data', async () => {
  const context = client();
  context.location = { hostname: 'tamird.github.io' };
  context.AbortSignal = AbortSignal;
  const registry = { ...context.registryInput, nodes: [], groups: [], edges: [] };
  const next = { ...registry, meta: { ...registry.meta, updatedAt: '2026-10-14T00:00:00Z' } };
  const inBetween = { ...registry, meta: { ...registry.meta, updatedAt: '2026-10-13T00:00:00Z' } };
  const current = { ...context.snapshotInput, registryDate: next.meta.updatedAt };
  const sha = 'c'.repeat(40), raw = 'https://raw.githubusercontent.com/tamird/gvisor/';
  const refURL = 'https://api.github.com/repos/tamird/gvisor/git/ref/heads/gh-pages';
  const committed = raw + sha + '/', branch = raw + 'refs/heads/gh-pages/';
  const calls = [];
  let ref = { ref: 'refs/heads/gh-pages', object: { type: 'commit', sha } };
  const files = new Map([
    [committed + 'registry.json', next], [committed + 'github-status.json', current],
    ['registry.json', registry], ['github-status.json', context.snapshotInput],
  ]);
  context.fetch = async url => {
    calls.push(url);
    if (url === refURL) return { ok: true, json: async () => ref };
    return { ok: files.has(url), json: async () => files.get(url) };
  };
  const read = () => vm.runInContext('publishedSnapshot()', context);
  for (const [branchRegistry, branchStatus] of [[next, context.snapshotInput], [inBetween, current]]) {
    files.set(branch + 'registry.json', branchRegistry);
    files.set(branch + 'github-status.json', branchStatus);
    calls.length = 0;
    const [r, s] = await read();
    assert.equal(r, next);
    assert.equal(s, current);
    assert.deepEqual(calls, [branch + 'registry.json', branch + 'github-status.json', refURL, committed + 'registry.json', committed + 'github-status.json']);
  }
  ref = { ref: 'refs/heads/gh-pages', object: { type: 'commit', sha: 'refs/heads/gh-pages' } };
  calls.length = 0;
  const [r, s] = await read();
  assert.equal(r, inBetween);
  assert.equal(s.mergedOnly, true);
  assert.deepEqual(calls, [branch + 'registry.json', branch + 'github-status.json', refURL, 'registry.json', 'github-status.json']);
});

test('a registry update keeps known merges and current decisions across visits', async () => {
  for (const alreadyOpen of [false, true]) {
    const context = client(), run = source => vm.runInContext(source, context);
    const repo = 'google/gvisor', head = 'a'.repeat(40), checkedAt = context.snapshotInput.checkedAt;
    const pr = (number, repoName = repo) => ({ id: repoName === repo ? `pr:${number}` : `pr:${repoName}:${number}`,
      type: 'pr', number, repo: repoName, status: 'open', title: 'Test PR', url: `https://github.com/${repoName}/pull/${number}` });
    const old = { ...context.registryInput, nodes: [pr(1), pr(2), pr(3), pr(1, 'other/repo')], groups: [], edges: [] };
    const next = structuredClone(old);
    old.nodes.push(retiredRBEGrant());
    next.meta.updatedAt = '2026-10-13T01:00:00Z';
    next.nodes[2].contributorReview = { kind: 'reply', status: 'pending', title: 'Post reply', summary: 'Reply about the follow-up.',
      body: 'The follow-up landed.', url: next.nodes[2].url, head };
    const snapshot = { ...context.snapshotInput, prs: old.nodes.slice(0, 3).map(node => ({
      ...node, status: node.number === 2 ? 'closed' : 'merged', mergedAt: node.number === 2 ? null : checkedAt,
      checkedAt, updatedAt: checkedAt, head, imports: [], labels: [], threads: {} })) };
    let served = alreadyOpen ? old : next, published;
    const olderRaw = { ...snapshot, prs: snapshot.prs.slice(0, 2) };
    const olderPages = { ...snapshot, prs: snapshot.prs.slice(1) };
    context.location = { hostname: 'tamird.github.io' };
    context.fetch = async path => ({ ok: true, json: async () => {
      if (path.endsWith('registry.json')) return served;
      if (served === old) return snapshot;
      return path.startsWith('https:') ? olderRaw : (published || olderPages);
    } });
    context.AbortSignal = AbortSignal;
    const storage = new Map(), elements = new Map();
    context.localStorage = { getItem: k => storage.get(k) || null, setItem: (k, v) => storage.set(k, v) };
    context.document = { getElementById(id) {
      if (!elements.has(id)) elements.set(id, { value: '', checked: false, querySelectorAll: () => [], scrollTo() {} });
      return elements.get(id);
    } };
    run('initialize = updateRegistryControls = scheduleRefresh = render = () => {}; restoreView = () => false; view = "table"; selected = "pr:1";');
    await run('start()');
    if (alreadyOpen) {
      assert.equal(run('nodeMap().get("pr:2").status'), 'closed');
      assert.deepEqual(idsFor(run('nodeMap().get("branch:buildkite-source-syscalls")')), ['agent-branch-work']);
      served = next;
      await run('lastAttempt = 0; refresh(true)');
    }
    assert.equal(run('registry.meta.updatedAt'), next.meta.updatedAt);
    assert.equal(run('selected'), 'pr:1');
    assert.equal(run('nodeMap().get("pr:1").status'), 'merged');
    assert.equal(run('historical(nodeMap().get("pr:1")) && visibleHistory(nodeMap().get("pr:1"))'), true);
    assert.equal(run('nodeMap().get("pr:other/repo:1").status'), 'open');
    assert.equal(run('nodeMap().get("pr:2").status'), 'open');
    assert.equal(run('nodeMap().get("pr:3").status'), 'merged');
    assert.equal(run('contributorDecision(nodeMap().get("pr:3")).body'), next.nodes[2].contributorReview.body);
    assert.equal(run('historical(nodeMap().get("pr:3"))'), false);
    assert.equal(run('nodeMap().get("pr:3").github'), undefined);
    assert.match(elements.get('freshness-text').textContent, /snapshot revisions differ/);
    for (const list of ['tableNodes()', 'graphNodes()']) {
      assert.ok(run(`${list}.some(n => n.id === "pr:1")`)); // Explicit selection.
      run('selected = null');
      assert.deepEqual([...run(`${list}.map(n => n.id)`)], ['pr:2', 'pr:3', 'pr:other/repo:1']);
      run('$("show-resolved").checked = true');
      assert.ok(run(`${list}.some(n => n.id === "pr:1")`));
      run('$("show-resolved").checked = false; selected = "pr:1"');
    }
    published = { ...snapshot, registryDate: next.meta.updatedAt };
    await run('lastAttempt = 0; refresh(true)');
    assert.equal(run('nodeMap().get("pr:1").github.head'), head);
    assert.match(elements.get('freshness-text').textContent, /GitHub snapshot ·/);
    // Both hosts lag again, while the tab and its cache already have a full match.
    published = null;
    await run('lastAttempt = 0; refresh(true)');
    assert.equal(run('nodeMap().get("pr:1").github.head'), head);
    assert.equal(JSON.parse(storage.values().next().value).registryDate, next.meta.updatedAt);
  }
});

test('an open current-source export does not request a rebase of an older export', () => {
  const context = client();
  const head = 'a'.repeat(40), exported = 'b'.repeat(40);
  const review = { kind: 'review', id: 'review', state: 'APPROVED', author: { login: 'kerumeto', __typename: 'User' },
    commit: { oid: head }, submittedAt: '2026-11-04T06:30:33Z' };
  const pr = { repo: 'google/gvisor', number: 15562, status: 'open', importPolicy: 'copybara',
    head, branchHead: head, headOwner: 'tamird', headHistoryComplete: true,
    headCommittedAt: '2026-11-04T16:03:43Z', headIntroducedAt: '2026-11-04T16:03:59Z',
    reviewsComplete: true, reviewRequestsComplete: true, reviewRequests: [], feedback: { complete: true, items: [review] },
    githubReviewDecision: 'APPROVED', reviewDecision: 'REVIEW_REQUIRED', approvedAt: null, approvedHead: null,
    reviewDismissals: {complete: true, items: []}, labels: ['ready to pull'], labelsComplete: true,
    mergeable: 'MERGEABLE', importsComplete: true, maintainerReviewers: ['kerumeto'],
    imports: [{ number: 15687, head: 'c'.repeat(40), sourceHead: 'd'.repeat(40), status: 'open', mergeable: 'CONFLICTING' },
      { number: 16971, head: exported, sourceHead: head, matchesSourceHead: true, status: 'open', mergeable: 'MERGEABLE' }] };
  const source = "import json,sys; from work_states import public_import_disposition; print(json.dumps(public_import_disposition(json.load(sys.stdin))))";
  pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-c', source],
    { cwd: new URL('.', import.meta.url), encoding: 'utf8', input: JSON.stringify(pr) }));
  const node = context.nodeInput = { type: 'pr', repo: pr.repo, number: pr.number, id: 'pr:15562', github: pr };
  const run = code => vm.runInContext(code, context);
  assert.equal(run('effectiveReviewDecision(nodeInput.github)'), 'REVIEW_REQUIRED'); // No fresh post-push review.
  assert.equal(run('reviewInfo(nodeInput.github, nodeInput).text'), 'GitHub approved · current source exported');
  assert.equal(run('rebaseNeedsComparison(nodeInput)'), false);
  assert.equal(run('stateRecords({ workStates: {} }, nodeInput)["maintainer-review"]'), undefined);
  pr.mergeable = pr.imports[1].mergeable = 'CONFLICTING';
  pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-c', source],
    { cwd: new URL('.', import.meta.url), encoding: 'utf8', input: JSON.stringify(pr) }));
  assert.equal(run('reviewInfo(nodeInput.github, nodeInput).text'), 'GitHub approved · current source exported');
  assert.equal(run('publicImportDisposition(nodeInput).description'), "Resolve the matching export's conflict.");
  assert.equal(run('stateRecords({ workStates: {} }, nodeInput)["maintainer-review"]'), undefined);
  node.importPatchComparison = { source: {head}, export: {head: exported}, comparison: {normalized_delta_identical: false, modes_identical: true} };
  assert.equal(run('reviewedExport(nodeInput)'), false);
  delete node.importPatchComparison;
  pr.labels = [];
  assert.equal(run('reviewedExport(nodeInput)'), false);
  pr.labels = ['ready to pull'];
  review.state = 'DISMISSED';
  assert.equal(run('reviewedExport(nodeInput)'), false);
  review.state = 'APPROVED';
  pr.reviewRequests = [{ login: 'kerumeto' }];
  assert.equal(run('reviewedExport(nodeInput)'), false);
  pr.reviewRequests = [];
  pr.feedback.items.push({ ...review, id: 'later', state: 'CHANGES_REQUESTED', submittedAt: '2026-11-05T06:30:33Z' });
  assert.equal(run('reviewedExport(nodeInput)'), false);
  pr.feedback.items.pop();
  pr.imports.pop();
  assert.equal(run('rebaseNeedsComparison(nodeInput)'), true);
});

test('an observed zero-check head needs maintainer review without a check refresh or passing result', () => {
  const context = client(), head = 'a'.repeat(40);
  const pr = { repo: 'bazel-contrib/rules_distroless', number: 293, head, branchHead: head, status: 'open',
    mergeable: 'MERGEABLE', headOwner: 'tamird', importPolicy: 'none', imports: [], importsComplete: true,
    reviewDecision: 'REVIEW_REQUIRED', githubReviewDecision: 'REVIEW_REQUIRED', reviewsComplete: true,
    reviewRequests: [], reviewRequestsComplete: true, labels: [], labelsComplete: true,
    threads: {complete: true, unresolved: 0}, feedback: {complete: true, items: []},
    checks: {state: null, complete: true, reportedTotal: 0, total: 0, contexts: [], supersededContexts: []} };
  context.n = { id: 'pr:bazel-contrib/rules_distroless:293', type: 'pr', number: 293, head, repo: pr.repo, github: pr };
  const run = expression => vm.runInContext(expression, context);
  const reasons = () => [...run('attentionReasons(n, "tamird").map(reason=>reason.id)')];
  assert.equal(run('completeChecks(n.github)'), true);
  assert.equal(run('checksPassed(n.github)'), false);
  assert.equal(run('checkInfo(n.github).text'), 'No published checks');
  assert.ok(reasons().includes('maintainer-review'));
  assert.ok(!reasons().includes('agent-refresh'));
  for (const incomplete of [null, {...pr.checks, complete: false}, {...pr.checks, reportedTotal: 1}]) {
    pr.checks = incomplete;
    assert.equal(run('completeChecks(n.github)'), false);
    assert.equal(run('checksPassed(n.github)'), false);
    assert.ok(reasons().includes('agent-refresh'));
  }
});

test('every open snapshot PR shares its import decision with the periodic planner', () => {
  const context = client();
  const registry = JSON.parse(readFileSync(new URL('./registry.json', import.meta.url)));
  const snapshot = JSON.parse(readFileSync(new URL('./github-status.json', import.meta.url)));
  const script = `import json, sys
from work_states import public_import_disposition
from reapproval import reminder_plan
from datetime import datetime
registry, snapshot = json.load(sys.stdin)
nodes = {(n.get('repo'), n.get('number')): n for n in registry['nodes'] if n['type'] == 'pr'}
rows = []
for pr in snapshot['prs']:
    if pr['status'] != 'open': continue
    node = nodes.get((pr.get('repo'), pr['number']), {})
    disposition = public_import_disposition(pr, node.get('approvedPatch'), node.get('landedPatch'), node.get('reapproval'), node.get('importPatchComparison'))
    reviewers = frozenset(pr.get('maintainerReviewers', []))
    plan = reminder_plan(pr, node, datetime.fromisoformat(snapshot['checkedAt'].replace('Z', '+00:00')), snapshot['owner'], reviewers)
    assert plan['publicImportDisposition'] == disposition, pr['url']
    rows.append([pr.get('repo'), pr['number'], disposition])
print(json.dumps(rows))`;
  const rows = JSON.parse(execFileSync('python3', ['-c', script], {
    cwd: new URL('.', import.meta.url), input: JSON.stringify([registry, snapshot]), encoding: 'utf8',
  }));
  assert.ok(rows.length > 0);
  context.registryInput = registry;
  vm.runInContext('registry = registryInput', context);
  const actions = [];
  for (const [repo, number, disposition] of rows) {
    const pr = snapshot.prs.find(item => item.repo === repo && item.number === number);
    const node = registry.nodes.find(item => item.type === 'pr' && item.repo === repo && item.number === number);
    pr.publicImportDisposition = disposition;
    context.nodeInput = { ...node, type: 'pr', github: pr };
    assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(publicImportDisposition(nodeInput))', context)), disposition, pr.url);
    const reasons = JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, registry.meta.owner))', context));
    const recoveryActions = ['maintainer-import-refresh', 'maintainer-reapproval', 'maintainer-reimport', 'maintainer-import-landed'];
    assert.deepEqual(reasons.filter(reason => recoveryActions.includes(reason.id)).map(reason => reason.id),
      recoveryActions.includes(disposition.action) ? [disposition.action] : [], pr.url);
    if (['maintainer-import-refresh', 'maintainer-reapproval', 'maintainer-reimport'].includes(disposition.action)) {
      assert.ok(reasons.some(reason => reason.id === disposition.action), pr.url);
      actions.push({ number: pr.number, action: disposition.action, exports: disposition.binding.imports.map(item => item.number) });
    }
    disposition.binding.sourceHead = '0'.repeat(40);
    assert.equal(vm.runInContext('publicImportDisposition(nodeInput)', context), null);
  }
  console.log(JSON.stringify({ publicImportAudit: { openPRs: rows.length, actions } }));
});

test('missing import labels remain actionable despite equivalent approval, then clear on relabel', () => {
  const context = client();
  const fixture = JSON.parse(readFileSync(new URL('./import-trigger-fixtures.json', import.meta.url)));
  for (const row of fixture.rows.filter(row => row.expectedAction === 'restore-import-label')) {
    context.nodeInput = { ...row.node, github: row.pr };
    // Obtain the same source-owned decision used by the alarm, not a test double.
    const script = `import json, sys
from work_states import public_import_disposition
row = json.load(sys.stdin)
print(json.dumps(public_import_disposition(row['pr'], row['node'].get('approvedPatch'))))`;
    row.pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-c', script], {
      cwd: new URL('.', import.meta.url), input: JSON.stringify(row), encoding: 'utf8',
    }));
    const reasons = JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
    assert.match(reasons.find(item => item.id === 'maintainer-reimport').detail, /restore that label/);
    row.pr.labels = ['ready to pull'];
    assert.equal(vm.runInContext('publicImportDisposition(nodeInput)', context), null);
    row.pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-c', script], {
      cwd: new URL('.', import.meta.url), input: JSON.stringify(row), encoding: 'utf8',
    }));
    const relabeled = JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
    assert.equal(relabeled.some(item => item.id === 'maintainer-reimport'), false);
    assert.match(relabeled.find(item => item.id === 'maintainer-unknown').detail, /Waiting for Copybara/);
  }
});

test('registry rejects workstreams that cannot be selected in the filter', () => {
  const context = client();
  const node = { id: 'branch:task', type: 'branch', group: 'runtime' };
  context.registryInput = { ...context.registryInput, nodes: [node], edges: [],
    groups: [{ id: 'runtime', label: 'Runtime & kernel' }] };
  vm.runInContext('validateRegistry(registryInput)', context);
  for (const group of ['runsc', 'state', 'kernel', 'netstack']) {
    node.group = group;
    assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid node group/);
  }
});

test('old open Copybara PRs call for reapproval of the current source', () => {
  const context = client();
  const fixture = JSON.parse(readFileSync(new URL('./import-trigger-fixtures.json', import.meta.url)));
  for (const row of fixture.openExportRows) {
    context.nodeInput = { ...row.node, github: row.pr };
    const script = `import json, sys
from work_states import public_import_disposition
row = json.load(sys.stdin)
print(json.dumps(public_import_disposition(row['pr'], row['node'].get('approvedPatch'))))`;
    row.pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-c', script], {
      cwd: new URL('.', import.meta.url), input: JSON.stringify(row), encoding: 'utf8',
    }));
    const reasons = JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
    const reapproval = reasons.find(item => item.id === 'maintainer-reapproval');
    assert.equal(!!reapproval, row.expectedAction === 'reapprove-amendment', String(row.pr.number));
    if (reapproval) {
      assert.equal(reapproval.title, 'Reapprove current source PR');
      assert.ok(reapproval.detail.includes(`current source ${row.pr.head.slice(0, 9)} (`));
      assert.ok(reapproval.detail.includes(`still exports ${row.pr.imports[0].sourceHead.slice(0, 9)}:`));
      assert.match(reapproval.detail, new RegExp('#' + row.pr.imports[0].number));
      assert.equal(reasons.some(item => ['maintainer-import-refresh', 'maintainer-import-previous'].includes(item.id)), false);
      if (row.pr.number === 15940) assert.match(reapproval.detail, /success public checks \(15 reported\)/);
      for (const reviewer of ['EtiennePerot', 'lsfriend']) for (const labels of [[], ['ready to pull']]) {
        const current = structuredClone(row);
        current.pr.githubReviewDecision = 'REVIEW_REQUIRED';
        current.pr.labels = labels;
        current.pr.maintainerReviewers = [...new Set([...current.pr.maintainerReviewers, reviewer.toLowerCase()])];
        const oldReview = current.pr.feedback.items.find(item => item.id === current.node.approvedPatch.reviewId);
        current.pr.feedback.items.push({ ...oldReview, id: 'fresh', author: { ...oldReview.author, login: reviewer },
          commit: { oid: current.pr.head }, submittedAt: current.observedAt, updatedAt: current.observedAt, body: '' });
        current.pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-c', script], {
          cwd: new URL('.', import.meta.url), input: JSON.stringify(current), encoding: 'utf8',
        }));
        context.nodeInput = { ...current.node, github: current.pr };
        const freshReasons = JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
        assert.equal(freshReasons.some(item => ['maintainer-reapproval', 'maintainer-import-refresh'].includes(item.id)), false);
        if (row.pr.number === 15940 && !labels.length) {
          assert.equal(freshReasons.find(item => item.id === 'maintainer-import-label').title, 'Restore ready to pull');
          assert.equal(freshReasons.some(item => item.title === 'Reapproved; waiting for Copybara'), false);
          context.nodeInput.releaseWait = { head: current.pr.head, confirmedAt: current.observedAt,
            checkedVersion: 'test-release', nextAction: 'Wait for the release.' };
          current.pr.releaseVersion = 'test-release';
          const held = JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
          assert.ok(held.some(item => item.id === 'upstream-release'));
          assert.equal(held.some(item => item.id === 'maintainer-import-label'), false);
          delete context.nodeInput.releaseWait;
        } else {
          const waiting = freshReasons.find(item => item.title === 'Reapproved; waiting for Copybara');
          assert.ok(waiting.detail.includes(`Current source ${current.pr.head.slice(0, 9)} has a fresh approval`));
        }
        const outsider = current.pr.feedback.items.at(-1);
        outsider.author = { login: 'outsider', __typename: 'User' };
        outsider.authorAssociation = 'NONE';
        current.pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-c', script], {
          cwd: new URL('.', import.meta.url), input: JSON.stringify(current), encoding: 'utf8',
        }));
        assert.equal(current.pr.publicImportDisposition.binding.currentApproval, false);
        assert.ok(JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context))
          .some(item => item.id === 'maintainer-reapproval'));
      }
    }
  }
});

test('the older certified export and current review stay distinct after two rebases', () => {
  const context = client();
  const row = JSON.parse(readFileSync(new URL('./import-trigger-fixtures.json', import.meta.url))).twoRebaseExport;
  const node = { ...row.node, github: row.pr };
  context.nodeInput = node;
  const classify = () => {
    const script = `import json, sys
from work_states import public_import_disposition
row = json.load(sys.stdin)
print(json.dumps(public_import_disposition(row["pr"], row["node"]["approvedPatch"])))`;
    row.pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-c', script], {
      cwd: new URL('.', import.meta.url), input: JSON.stringify(row), encoding: 'utf8',
    }));
    return JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
  };
  const original = classify().find(reason => reason.id === 'maintainer-reapproval');
  for (const value of ['f7b488717', '2595b7928', '#16879']) assert.ok(original.detail.includes(value));
  assert.equal(vm.runInContext('publicImportDisposition(nodeInput).binding.approvedHead', context), row.node.approvedPatch.approvedHead);
  row.pr.imports[0].mergeable = 'MERGEABLE';
  assert.ok(classify().some(reason => reason.id === 'maintainer-reapproval'));
  row.node.approvedPatch.earlierExport.comparedHead = 'a'.repeat(40);
  assert.ok(!classify().some(reason => reason.id === 'maintainer-reapproval'));
});

test('reviewed content amendments retain their older export without certifying equivalence', () => {
  const context = client();
  const fixture = JSON.parse(readFileSync(new URL('./import-trigger-fixtures.json', import.meta.url)));
  const original = fixture.amendedExportRows[0];
  const classify = row => {
    const script = `import json, sys
from work_states import public_import_disposition
row = json.load(sys.stdin)
print(json.dumps(public_import_disposition(row['pr'], amendment=row['node'].get('reapproval'))))`;
    row.pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-c', script], {
      cwd: new URL('.', import.meta.url), input: JSON.stringify(row), encoding: 'utf8',
    }));
    context.nodeInput = { ...row.node, github: row.pr };
    assert.ok(vm.runInContext('publicImportDisposition(nodeInput)', context));
    return JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
  };
  const row = structuredClone(original);
  const previous = row.pr.imports[0];
  previous.checks = { complete: true, total: 1, state: 'FAILURE', contexts: [serviceStatus('buildkite/pipeline', 'FAILURE')] };
  const reasons = classify(row);
  assert.ok(reasons.some(item => item.id === 'maintainer-import-checks'));
  const reason = reasons.find(item => item.id === 'maintainer-reapproval');
  assert.equal(reason.title, 'Reapprove current source PR');
  assert.match(reason.detail, /#16647.*is open and names 6fe570155/);
  assert.match(reason.detail, /approval does not cover this amendment/);
  assert.doesNotMatch(reason.detail, /Equivalent source|equivalent approved patch/);
  assert.equal(row.pr.publicImportDisposition.scope, 'amended');
  assert.equal(row.pr.publicImportDisposition.binding.currentApproval, false);
  assert.ok(!reasons.some(item => ['maintainer-review', 'maintainer-import-previous', 'maintainer-merge'].includes(item.id)));
  assert.equal(vm.runInContext('approvedPatch(nodeInput)', context), null);
  const approval = row.pr.feedback.items.find(item => item.kind === 'review' && item.commit?.oid === row.node.reapproval.approvedHead);
  row.pr.feedback.items.push({ ...approval, id: 'fresh', commit: { oid: row.pr.head },
    submittedAt: row.observedAt, updatedAt: row.observedAt, body: '' });
  const fresh = classify(row);
  assert.ok(!fresh.some(item => item.id === 'maintainer-reapproval'));
  assert.ok(fresh.some(item => item.title === 'Reapproved; waiting for Copybara'));
  assert.ok(!fresh.some(item => item.id === 'maintainer-import-checks'));
  assert.equal(previous.checks.contexts[0].state, 'FAILURE');
  const matching = structuredClone(row);
  matching.pr.imports.push({ ...previous, number: 99999, sourceHead: row.pr.head, matchesSourceHead: true });
  assert.match(classify(matching).find(item => item.id === 'maintainer-import-checks').detail, /Import #99999/);
  const sourceError = structuredClone(row);
  sourceError.pr.checks = { complete: true, total: 1, state: 'FAILURE', contexts: [serviceStatus('import/copybara', 'FAILURE')] };
  assert.ok(classify(sourceError).some(item => item.id === 'maintainer-import-failed'));
  const missingLabel = structuredClone(row);
  missingLabel.pr.labels = [];
  missingLabel.pr.threads.unresolved = 0;
  for (const item of missingLabel.pr.feedback.items) if (item.kind === 'inline') item.isResolved = true;
  missingLabel.pr.labelHistory.items.push({ ...missingLabel.pr.labelHistory.items.at(-1),
    __typename: 'UnlabeledEvent', id: 'removed-before-approval', createdAt: '2026-11-04T17:45:00Z' });
  assert.ok(classify(missingLabel).some(item => item.id === 'maintainer-import-label'));
  for (const change of [current => { current.pr.importsComplete = false; },
    current => { current.node.reapproval.diffSha256 = 'invalid'; },
    current => { current.pr.reviewsComplete = false; },
    current => { current.pr.imports.push({ ...current.pr.imports[0], number: 99999, sourceHead: current.pr.head, matchesSourceHead: true }); }]) {
    const current = structuredClone(original); change(current);
    assert.ok(!classify(current).some(item => item.id === 'maintainer-reapproval'));
  }
  const unrelated = structuredClone(original);
  unrelated.pr.imports[0].sourceHead = 'f'.repeat(40);
  assert.doesNotMatch(classify(unrelated).find(item => item.id === 'maintainer-reapproval').detail, /#16647/);
  const unrelatedApproval = structuredClone(original);
  const other = unrelatedApproval.pr.feedback.items.find(item => item.kind === 'review');
  other.commit.oid = 'f'.repeat(40);
  Object.assign(unrelatedApproval.pr, { githubReviewDecision: 'APPROVED', reviewDecision: 'APPROVED',
    approvedHead: other.commit.oid, approvedAt: other.submittedAt });
  assert.ok(!classify(unrelatedApproval).some(item => item.id === 'maintainer-reapproval'));
  assert.equal(unrelatedApproval.pr.publicImportDisposition.binding.eligible, false);
  const changedProof = structuredClone(original);
  classify(changedProof);
  changedProof.node.reapproval.diffSha256 = 'f'.repeat(64);
  assert.equal(vm.runInContext('publicImportDisposition(nodeInput)', context), null);
});

test('cross-references remain visible evidence without creating graph relationships', () => {
  const context = client(), pr = attentionNode().github;
  context.snapshotInput.checkedAt = pr.checkedAt = '2026-10-21T02:54:53Z';
  const event = { id: 'reference-13826', createdAt: '2026-10-16T15:59:46Z', source: {
    __typename: 'PullRequest', number: 13826, repository: { nameWithOwner: 'buildbuddy-io/buildbuddy', isPrivate: false },
    url: 'https://github.com/buildbuddy-io/buildbuddy/pull/13826', title: 'Enable vhost-net',
    body: 'This supersedes #13803. <script>not markup</script>', author: { login: 'bduffany' },
    headRefOid: 'a'.repeat(40), updatedAt: '2026-10-16T16:00:00Z',
  } };
  pr.crossReferences = { complete: false, items: [event] };
  context.snapshotInput.prs = [pr];
  context.prInput = pr;
  const createElement = tag => ({ tag, children: [], append(...children) { this.children.push(...children); } });
  context.document = { createElement };
  context.parentInput = createElement('section');
  vm.runInContext('validateSnapshot(snapshotInput); appendCrossReferences(parentInput, prInput)', context);
  const [details, incomplete] = context.parentInput.children;
  assert.match(details.children[1].textContent, /do not establish a dependency, replacement or approval/);
  assert.equal(details.children[2].href, event.source.url);
  assert.equal(details.children[4].textContent, event.source.body);
  assert.match(incomplete.textContent, /inventory incomplete/);
  assert.equal(context.snapshotInput.prs.length, 1);
  for (const mutate of [
    reference => { reference.items.push(structuredClone(event)); },
    reference => { reference.items[0].source.url = 'https://github.com/other/repo/pull/13826'; },
    reference => { reference.items[0].source.headRefOid = 'unknown'; },
    reference => { reference.items[0].source.repository.isPrivate = true; },
    reference => { reference.complete = 'true'; },
  ]) {
    pr.crossReferences = structuredClone({ complete: true, items: [event] });
    mutate(pr.crossReferences);
    assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput)', context), /Invalid PR cross-references/);
  }
  delete pr.crossReferences;
  vm.runInContext('validateSnapshot(snapshotInput)', context);
});

test('branch refinements render and copy the reviewed commit ranges without a PR', async () => {
  const context = client();
  const before = '7e371d8acc44a23b419a84618471efe9ffc51c42';
  const after = 'ca492fef95e67b769f0369c68e18a7edb28e1f2d';
  const node = { id: 'branch:compact', type: 'branch', updatedAt: '2026-10-12T18:05:00Z', repo: 'tamird/gvisor', head: after,
    refinement: { before: { head: before }, after: { head: after } } };
  context.registryInput = { ...context.registryInput, nodes: [node], edges: [], groups: [] };
  context.nodeInput = node;
  vm.runInContext('validateRegistry(registryInput)', context);
  const createElement = tag => ({ tag, children: [], attributes: {}, listeners: {},
    append(...children) { this.children.push(...children); },
    setAttribute(name, value) { this.attributes[name] = value; },
    addEventListener(name, callback) { this.listeners[name] = callback; },
    focus() { this.focused = true; }, select() { this.selected = true; } });
  context.document = { createElement };
  context.parentInput = createElement('section');
  let copied;
  context.navigator = { clipboard: { writeText: async value => { copied = value; } } };
  vm.runInContext('appendRangeDiffCommand(parentInput, refinementComparison(nodeInput))', context);
  const [description, input, copy, message] = context.parentInput.children[0].children;
  const fetch = `git fetch --no-tags https://github.com/tamird/gvisor.git ${before} ${after}`;
  const expected = `${fetch} && git range-diff --creation-factor=999 ${before}^! ${after}^!`;
  assert.equal(vm.runInContext('refinementComparison(nodeInput).label', context),
    'Revised proposal 7e371d8ac → ca492fef9');
  assert.match(description.textContent, /Earlier revision 7e371d8ac → current revision ca492fef9/);
  assert.equal(input.value, expected);
  assert.equal(input.readOnly, true);
  await copy.listeners.click();
  assert.equal(copied, expected);
  assert.equal(message.textContent, 'Copied.');
  context.edgeNodes = new Map([
    ['branch', { ...node, refinement: undefined }], ['pr', { repo: 'google/gvisor', github: { head: before } }],
  ]);
  vm.runInContext('appendRangeDiff(parentInput, {role: "proposed_update", from: "branch", to: "pr"}, edgeNodes)', context);
  const edgeCopy = context.parentInput.children[1].children[2];
  await edgeCopy.listeners.click();
  assert.equal(copied, `git range-diff ${before}...${after}`);
  context.navigator.clipboard.writeText = async () => { throw Error('Denied'); };
  await copy.listeners.click();
  assert.equal(input.focused, true);
  assert.equal(input.selected, true);
  assert.match(message.textContent, /Select and copy/);
  node.refinement.before.base = 'a'.repeat(40);
  node.refinement.after.base = 'b'.repeat(40);
  assert.equal(vm.runInContext('refinementComparison(nodeInput).command', context),
    `${fetch} && git range-diff ${'a'.repeat(40)}..${before} ${'b'.repeat(40)}..${after}`);
  node.repo = 'tamird/rules_go';
  assert.equal(vm.runInContext('refinementComparison(nodeInput).command', context),
    `git range-diff ${'a'.repeat(40)}..${before} ${'b'.repeat(40)}..${after}`);
  node.github = { head: 'c'.repeat(40) };
  assert.equal(vm.runInContext('refinementComparison(nodeInput)', context), null);
});

test('branch issue decisions survive source promotion until settled', () => {
  for (const status of ['open', 'merged']) {
    const context = client(), head = 'a'.repeat(40);
    const decision = { kind: 'issue', status: 'pending', url: 'https://github.com/bazelbuild/bazel/issues/new',
      title: 'Expose the owning BUILD file', summary: 'File the existing draft', body: 'Please expose this input.' };
    const branch = { id: 'branch:lint-tools', type: 'branch', repo: 'tamird/gvisor', ref: 'supplier', head,
      contributorReview: decision };
    context.registryInput = { ...context.registryInput, nodes: [branch], edges: [], groups: [] };
    context.snapshotInput.prs = [{ ...attentionNode().github, head, status, ref: 'supplier', headRepo: 'tamird/gvisor' }];
    context.document = { getElementById: () => ({ scrollTop: 0, scrollLeft: 0, querySelectorAll: () => [], scrollTo() {} }) };
    const apply = () => vm.runInContext('updateRegistryControls = render = setFreshness = () => {}; applyLive(snapshotInput, registryInput)', context);
    apply();
    assert.equal(vm.runInContext('model.nodes.length', context), 2);
    assert.equal(vm.runInContext('primaryAttention(attentionReasons(model.nodes.find(n => n.type === "branch"), "tamird")).id', context), 'post-reply');
    branch.settledReviews = [{ ...decision, outcome: 'withdrawn' }];
    apply();
    assert.equal(vm.runInContext('model.nodes.length', context), 1);
    assert.equal(vm.runInContext('model.nodes[0].type', context), 'pr');

    branch.ref = 'original-supplier-ref';
    branch.settledReviews.push({ kind: 'proposal', outcome: 'posted', head,
      postedURL: context.snapshotInput.prs[0].url });
    apply();
    assert.equal(vm.runInContext('model.nodes.length', context), 1);
    branch.head = 'b'.repeat(40);
    apply();
    assert.equal(vm.runInContext('model.nodes.length', context), 2);
  }
});

test('a stale snapshot does not reopen a PR merged at its exact head', () => {
  const context = client(), head = 'a'.repeat(40);
  const provider = { ...attentionNode().github, head, status: 'open' };
  const curated = { id: 'pr:1', type: 'pr', number: 1, repo: 'google/gvisor',
    url: provider.url, head, status: 'merged' };
  context.registryInput = { ...context.registryInput, nodes: [curated], edges: [], groups: [] };
  context.snapshotInput.prs = [provider];
  context.document = { getElementById: () => ({ scrollTop: 0, scrollLeft: 0, querySelectorAll: () => [], scrollTo() {} }) };
  const status = () => vm.runInContext(`
    updateRegistryControls = render = setFreshness = () => {};
    applyLive(snapshotInput, registryInput);
    model.nodes[0].github.status;
  `, context);

  assert.equal(status(), 'merged');
  provider.head = 'b'.repeat(40);
  assert.equal(status(), 'open');
  provider.head = head;
  curated.status = 'closed';
  assert.equal(status(), 'open');
  curated.status = 'merged';
  delete curated.head;
  assert.equal(status(), 'open');

  curated.head = head;
  context.providerInput = provider;
  context.reread = { head, status: 'open', state: 'CONFLICTING', checkedAt: '2026-12-17T00:00:00Z' };
  vm.runInContext('conflictResults.set(prIdentity(providerInput), reread)', context);
  assert.equal(status(), 'merged');
  assert.equal(vm.runInContext('withConflictResult(model.nodes[0].github).status', context), 'merged');
  context.reread.head = 'b'.repeat(40);
  assert.equal(status(), 'open');
  provider.status = 'merged';
  assert.equal(status(), 'merged');
});

test('promotion uses an exact-head branch refinement when the PR comparison is stale', () => {
  const before = 'a'.repeat(40), after = 'b'.repeat(40), old = 'c'.repeat(40), earlier = 'd'.repeat(40);
  const branchRefinement = { before: { head: before }, after: { head: after } };
  const series = { before: { base: old, head: after }, after: { base: before, head: earlier } };
  for (const [prRefinement, branchHead, expectedBefore] of [
    [undefined, after, before],
    [{ before: { head: earlier }, after: { head: old } }, after, before],
    [{ before: { head: earlier }, after: { head: after } }, after, earlier],
    [{ before: { head: earlier }, after: { head: old } }, old, null],
    [series, after, after],
  ]) {
    const context = client();
    const branch = { id: 'branch:proposal', type: 'branch', repo: 'tamird/gvisor', ref: 'proposal', head: branchHead,
      refinement: { ...branchRefinement, after: { head: branchHead } } };
    const pr = { id: 'pr:1', type: 'pr', number: 1, repo: 'google/gvisor', url: 'https://github.com/google/gvisor/pull/1', head: prRefinement?.after.head,
      ...(prRefinement ? { refinement: prRefinement } : {}) };
    if (prRefinement === series) {
      pr.head = after;
      pr.contributorReview = { kind: 'amendment', status: 'pending', baseHead: after, head: earlier };
    }
    context.registryInput = { ...context.registryInput, nodes: [branch, pr], edges: [], groups: [] };
    context.snapshotInput.prs = [{ ...attentionNode().github, head: after, ref: 'proposal', headRepo: 'tamird/gvisor' }];
    context.document = { getElementById: () => ({ scrollTop: 0, scrollLeft: 0, querySelectorAll: () => [], scrollTo() {} }) };
    vm.runInContext('updateRegistryControls = () => {}; render = () => {}; setFreshness = () => {}; applyLive(snapshotInput, registryInput)', context);
    assert.equal(vm.runInContext('model.nodes.length', context), 1);
    const command = vm.runInContext('refinementComparison(model.nodes[0])?.command ?? null', context);
    if (prRefinement === series) {
      assert.equal(command, `git range-diff ${old}..${after} ${before}..${earlier}`);
    } else {
      assert.equal(command, expectedBefore ? `git range-diff --creation-factor=999 ${expectedBefore}^! ${after}^!` : null);
    }
  }
});

test('refinement metadata rejects malformed ranges but tolerates a newer node head', () => {
  const context = client(), before = 'a'.repeat(40), after = 'b'.repeat(40);
  const node = { id: 'branch:proposal', type: 'branch', updatedAt: '2026-10-12T18:05:00Z', repo: 'tamird/gvisor', head: after };
  context.registryInput = { ...context.registryInput, nodes: [node], edges: [], groups: [] };
  for (const refinement of [null, {}, { before: { head: before }, after: { head: before } },
    { before: { head: before, base: before }, after: { head: after } },
    { before: { head: before, base: 'HEAD; echo unsafe' }, after: { head: after } }]) {
    node.refinement = refinement;
    assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid refinement comparison/);
  }
  node.refinement = { before: { head: before }, after: { head: after } };
  node.head = 'c'.repeat(40);
  context.nodeInput = node;
  vm.runInContext('validateRegistry(registryInput)', context);
  assert.equal(vm.runInContext('refinementComparison(nodeInput)', context), null);
});

test('offline amendment cards show their own recorded ranges above the proposed text', () => {
  const context = client(), node = attentionNode(), before = node.github.head;
  const after = 'b'.repeat(40), base = 'c'.repeat(40), alternate = 'd'.repeat(40);
  delete node.github;
  Object.assign(node, { repo: 'google/gvisor', head: before, workStates: { 'contributor-review': {} },
    refinement: { before: { head: before }, after: { base, head: after } },
    contributorReview: { status: 'pending', kind: 'reply', head: before, url: node.url, body: 'Reply text' },
    additionalReviews: [after, alternate].map(head => ({ status: 'pending', kind: 'amendment', head, baseHead: before,
      url: `https://github.com/tamird/gvisor/commit/${head}`, body: 'Proposed text' })) });
  node.additionalReviews[0].replyBody = 'Reply about this amendment';
  const createElement = () => ({ children: [], append(...items) { this.children.push(...items); },
    replaceChildren() { this.children = []; }, setAttribute() {}, addEventListener() {} });
  const details = createElement();
  context.document = { createElement, getElementById: id => id === 'details' ? details : {} };
  context.location = new URL('https://tamird.github.io/gvisor/');
  context.nodeInput = node;
  vm.runInContext('model={nodes:[nodeInput], edges:[]}; selected=nodeInput.id; drawDetails()', context);
  const sections = details.children.filter(child => child.className === 'detail-section contributor-decision');
  assert.equal(sections.length, 3);
  assert.ok(!sections[0].children.some(child => child.className === 'range-diff'));
  assert.ok(sections.every(section => section.children.some(child => child.textContent === 'Read draft')));
  for (const [section, expected] of [[sections[1], `${before}^! ${base}..${after}`],
    [sections[2], `--creation-factor=999 ${before}^! ${alternate}^!`]]) {
    const group = section.children.find(child => child.className === 'range-diff');
    const prose = section.children.find(child => child.textContent === 'Read draft');
    assert.ok(section.children.indexOf(group) < section.children.indexOf(prose));
    assert.match(group.children[0].textContent, /Recorded PR revision/);
    assert.equal(group.children[1].value, `git range-diff ${expected}`);
  }
  assert.ok(!details.children.some(child => child.className === 'range-diff'));
  node.head = alternate;
  assert.equal(vm.runInContext('refinementComparison(nodeInput, nodeInput.additionalReviews[0])', context), null);
});

test('companion reviewer replies require nonempty text on a proposal or amendment', () => {
  const context = client(), head = 'a'.repeat(40);
  const decision = { status: 'pending', kind: 'proposal', head, body: 'Open this change',
    url: `https://github.com/tamird/gvisor/commit/${head}` };
  context.registryInput = { ...context.registryInput, groups: [], edges: [], nodes: [
    { id: 'branch:test', type: 'branch', updatedAt: '2026-10-12T18:05:00Z', repo: 'tamird/gvisor', head, contributorReview: decision },
  ] };
  const validate = () => vm.runInContext('validateRegistry(registryInput)', context);
  validate();
  for (const reply of [null, '  ', 1]) {
    decision.replyBody = reply;
    assert.throws(validate, /Invalid contributor decision/);
  }
  decision.replyBody = 'Thank you for the review.';
  validate();
  decision.kind = 'reply';
  assert.throws(validate, /Invalid contributor decision/);
});

test('new contributor observation survives an older full snapshot and controls age', () => {
  const context = client();
  const record = { scope: 'a'.repeat(40), basis: 'observed', since: '2026-10-12T14:41:00Z', observedAt: '2026-10-12T18:05:00Z' };
  context.snapshotInput.workStates['branch:proposal'] = { 'contributor-review': record };
  context.record = record;
  vm.runInContext('validateSnapshot(snapshotInput, registryInput); model = { checkedAt: snapshotInput.checkedAt };', context);
  assert.equal(vm.runInContext('age(record)', context), 'obs 3h');
  assert.equal(vm.runInContext('stateAge({workStates: {"contributor-review": record}})', context), 204 * 60000);
  record.observedAt = '2026-10-12T19:00:00Z';
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid state observation/);
});

test('new registry decisions appear in table, DAG and counts before a provider refresh', () => {
  const nodes = ['nginx-checkpoint-http-readiness', 'benchmark-alpine'].map((name, index) => {
    const head = String(index + 1).repeat(40);
    return { id: `branch:${name}`, type: 'branch', updatedAt: '2026-10-12T18:05:00Z', title: name, repo: 'tamird/gvisor', head,
      contributorReview: { status: 'pending', head, url: `https://github.com/tamird/gvisor/commit/${head}` } };
  });
  nodes.push({ id: 'branch:approved', type: 'branch', title: 'Approved child', status: 'Awaiting prerequisites' });
  const { context, controls } = historyView(nodes);
  context.document.getElementById = id => {
    if (!controls.has(id)) controls.set(id, { value: '', checked: false, scrollTop: 0, scrollLeft: 0,
      querySelectorAll: () => [], scrollTo() {} });
    return controls.get(id);
  };
  vm.runInContext(`validateRegistry(registryInput); validateSnapshot(snapshotInput, registryInput);
    updateRegistryControls = () => {}; render = () => {}; setFreshness = () => {};
    applyLive(snapshotInput, registryInput); reasonFilters = new Set(['review-changes']);`, context);
  const expected = nodes.slice(0, 2).map(node => node.id);
  for (const expression of ['tableNodes()', 'graphNodes()'])
    assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify(${expression}.map(node => node.id))`, context)), expected);
  assert.equal(vm.runInContext('attentionGroups(tableNodes(), "tamird")[0].entries.length', context), 2);
  for (const node of vm.runInContext('tableNodes()', context)) {
    assert.equal(node.workStates['contributor-review'].scope, node.head);
    assert.equal(node.workStates['contributor-review'].since, context.registryInput.meta.updatedAt);
    assert.equal(node.workStates['contributor-review'].observedAt, context.registryInput.meta.updatedAt);
  }
  assert.deepEqual(context.snapshotInput.workStates, {});
});

test('startup keeps registry decisions visible when no GitHub snapshot is usable', async () => {
  const head = 'c'.repeat(40), branch = { id: 'branch:proposal', type: 'branch', updatedAt: '2026-10-12T18:05:00Z', title: 'Proposal', repo: 'tamird/gvisor', head,
    contributorReview: { status: 'pending', head, url: `https://github.com/tamird/gvisor/commit/${head}` } };
  const pr = { id: 'pr:1', type: 'pr', title: 'Published work', repo: 'google/gvisor', number: 1,
    url: 'https://github.com/google/gvisor/pull/1' };
  const { context } = historyView([branch, pr]);
  context.localStorage = { getItem: () => null };
  context.AbortSignal = { timeout: () => undefined };
  context.fetch = async url => url === 'registry.json'
    ? { ok: true, json: async () => context.registryInput } : { ok: false, status: 503 };
  vm.runInContext('updateRegistryControls = () => {}; initialize = () => {}; restoreView = () => false; render = () => {};', context);
  await vm.runInContext('start()', context);
  vm.runInContext('reasonFilters = new Set(["review-changes"])', context);
  for (const expression of ['tableNodes()', 'graphNodes()'])
    assert.deepEqual(JSON.parse(vm.runInContext(`JSON.stringify(${expression}.map(node => node.id))`, context)), [branch.id]);
  assert.equal(vm.runInContext('model.nodes[0].workStates["contributor-review"].since', context), context.registryInput.meta.updatedAt);
  assert.equal(vm.runInContext('model.checkedAt', context), undefined);
  assert.equal(vm.runInContext('model.nodes[1].github', context), undefined);
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(model.nodes[1].workStates)', context)), {});
});

test('registry decisions retain only same-candidate ages and never revive consumed decisions', () => {
  const context = client(), head = 'a'.repeat(40), next = 'b'.repeat(40);
  const node = { id: 'branch:proposal', type: 'branch', head,
    contributorReview: { status: 'pending', head, url: `https://github.com/tamird/gvisor/commit/${head}` } };
  const previous = { scope: head, since: '2026-10-12T10:00:00Z', observedAt: context.snapshotInput.checkedAt,
    basis: 'observed', qualifier: null };
  context.nodeInput = node;
  context.snapshotInput.workStates[node.id] = { 'contributor-review': previous };
  const record = () => vm.runInContext('stateRecords(snapshotInput, nodeInput)["contributor-review"]', context);
  assert.equal(record().since, previous.since);
  assert.equal(record().observedAt, context.registryInput.meta.updatedAt);
  // Publishing another candidate cannot reuse the earlier candidate's clock.
  node.head = node.contributorReview.head = next;
  node.contributorReview.url = `https://github.com/tamird/gvisor/commit/${next}`;
  assert.equal(record().scope, next);
  assert.equal(record().since, context.registryInput.meta.updatedAt);
  // Moving a branch without updating its decision does not authorize that head.
  node.head = head;
  assert.equal(record(), undefined);
  node.head = next;
  for (const status of ['approved', 'rejected']) {
    node.contributorReview.status = status;
    assert.equal(record(), undefined);
  }
  delete node.contributorReview;
  node.status = 'Withdrawn'; node.inactive = true;
  assert.equal(record(), undefined);
  assert.equal(vm.runInContext('historical(nodeInput)', context), true);
  node.contributorChangesRequested = { head: next };
  assert.equal(record(), undefined);
  assert.deepEqual(idsFor(node), ['author-feedback']);
});

test('contributor decisions bind the registered branch repository and exact proposal head', () => {
  const context = client(), head = 'c'.repeat(40);
  for (const repo of ['tamird/gvisor', 'tamird/go']) {
    const node = { id: 'branch:proposal', type: 'branch', updatedAt: '2026-10-12T18:05:00Z', repo, head,
      contributorReview: { status: 'pending', head, url: `https://github.com/${repo}/commit/${head}` },
      workStates: { 'contributor-review': { scope: head, basis: 'unknown', since: null } } };
    context.registryInput = { ...context.registryInput, nodes: [node], edges: [], groups: [] };
    context.nodeInput = node;
    vm.runInContext('validateRegistry(registryInput)', context);
    assert.deepEqual(idsFor(node), ['review-changes']);
    assert.equal(reasonsFor(node)[0].owner, 'user');
    const correct = node.contributorReview.url;
    for (const url of [`https://github.com/tamird/unrelated/commit/${head}`,
      `https://github.com/${repo}/commit/${'d'.repeat(40)}`, `https://github.com/google/go/commit/${head}`]) {
      node.contributorReview.url = url;
      assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid contributor decision/);
    }
    node.contributorReview.url = correct;
    node.contributorReview.baseHead = 'a'.repeat(40);
    node.contributorReview.url = `https://github.com/${repo}/compare/aaaaaaaaa...${head.slice(0, 9)}`;
    vm.runInContext('validateRegistry(registryInput)', context);
    node.contributorReview.url = `https://github.com/${repo}/compare/aaaaaaaaa...fffffffff`;
    assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid contributor decision/);
    node.contributorReview.url = correct;
    node.contributorChangesRequested = { head, url: correct };
    delete node.contributorReview;
    vm.runInContext('validateRegistry(registryInput)', context);
    node.contributorChangesRequested.url = `https://github.com/tamird/unrelated/commit/${head}`;
    assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid contributor changes request/);
    node.contributorChangesRequested.url = correct;
    node.repo = 'tamird/go/extra';
    assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid contributor changes request/);
  }
});

test('addressed review replies appear as agent work for the exact open reviewed revision', () => {
  const c = client(), run = source => vm.runInContext(source, c);
  const repo = 'google/gvisor', url = 'https://github.com/google/gvisor/pull/7';
  const pr = { repo, url, number: 7, authorLogin: 'contributor', status: 'open', head: 'a'.repeat(40) };
  const row = { repo, number: 7, head: pr.head, author: 'contributor', action: 'Run both checkpoint modes.',
    owner: 'Agent', claimed: true, url: url + '#discussion_r99' };
  c.snapshotInput.reviewPRs = [pr];
  c.snapshotInput.reviewWatchHandoff = [row];
  const reasons = () => run(`(() => {
    const cards = [], ids = new Map();
    attachReviewFollowups(snapshotInput, cards, ids);
    return cards.length ? attentionReasons(cards[0], 'tamird') : [];
  })()`);
  assert.deepEqual([...reasons()].map(x => [x.id, x.owner]), [['agent-review-reply', 'agent']]);
  assert.match(reasons()[0].detail, /Run both checkpoint modes/);
  pr.head = 'b'.repeat(40);
  assert.equal(reasons().length, 0);
  pr.head = row.head; pr.status = 'closed';
  assert.equal(reasons().length, 0);
  pr.status = 'open'; pr.authorLogin = 'tamird';
  assert.equal(reasons().length, 0);
});

test('incoming requests on a PR share one agent card and link to the original messages', () => {
  const context = client();
  const prURL = 'https://github.com/google/gvisor/pull/17082';
  const request = { repo: 'google/gvisor', number: 17082, title: 'Delay ACKs', head: 'a'.repeat(40),
    prURL, author: 'ayushr2', kind: 'comment', id: 'IC_1', url: prURL + '#issuecomment-123',
    updatedAt: '2026-11-06T15:50:13Z' };
  const foreignURL = 'https://github.com/llvm/llvm-project/pull/233715';
  context.snapshotInput.incomingReviewRequests = [request, { ...request, id: 'RR_2', kind: 'formal', author: null, url: prURL },
    { ...request, repo: 'llvm/llvm-project', number: 233715, id: 'RR_3', kind: 'formal', prURL: foreignURL, url: foreignURL }];
  const run = source => vm.runInContext(source, context);
  run('validateSnapshot(snapshotInput); const cards = [], byID = new Map(); attachReviewRequests(snapshotInput.incomingReviewRequests, cards, byID)');
  assert.equal(run('cards.length'), 1);
  assert.equal(run('byID.has("pr:llvm/llvm-project:233715")'), false);
  assert.equal(run('byID.get("pr:17082")'), run('cards[0]'));
  assert.deepEqual([...run('cards[0].incomingReviewRequests.map(r => r.url)')], [request.url, prURL]);
  assert.deepEqual([...run('attentionReasons(cards[0], "tamird").map(r => r.id)')], ['agent-requested-review']);
  assert.equal(run('attentionReasons(cards[0], "tamird")[0].owner'), 'agent');
  assert.equal(run('contributorDecision(cards[0])'), null);
  run('const existing = [{id: "pr:17082", summary: "Earlier review"}]; attachReviewRequests(snapshotInput.incomingReviewRequests, existing, new Map([[existing[0].id, existing[0]]]))');
  assert.equal(run('existing.length'), 1);
  assert.equal(run('existing[0].summary'), 'Earlier review');
  context.snapshotInput.incomingReviewRequests = [{ ...request, url: 'https://github.com/google/gvisor/pull/1#discussion_r1' }];
  assert.throws(() => run('validateSnapshot(snapshotInput)'), /Invalid incoming PR review request/);
  const linked = { ...request, url: prURL, sourceURL: 'https://github.com/google/gvisor/pull/17209#issuecomment-6719850370' };
  context.snapshotInput.incomingReviewRequests = [linked];
  run('validateSnapshot(snapshotInput)');
  linked.sourceURL = foreignURL + '#issuecomment-123';
  assert.throws(() => run('validateSnapshot(snapshotInput)'), /Invalid incoming PR review request/);
});

test('outgoing reviews return to the agent when the public head changes', () => {
  const context = client(), node = attentionNode();
  node.github.headOwner = 'EtiennePerot';
  node.github.checkedAt = context.snapshotInput.checkedAt;
  node.contributorReview = { status: 'pending', kind: 'review', head: node.github.head,
    title: 'Authorize the outgoing review', summary: 'Code findings addressed; measurements requested.',
    body: 'Code LGTM. Please include the measurement command.', url: node.url };
  const record = { scope: node.github.head, basis: 'observed', since: context.registryInput.meta.updatedAt,
    observedAt: context.registryInput.meta.updatedAt };
  context.registryInput = { ...context.registryInput, nodes: [{ ...node, repo: 'google/gvisor' }], edges: [], groups: [] };
  context.snapshotInput.prs = [node.github]; context.snapshotInput.workStates[node.id] = { 'contributor-review': record };
  context.nodeInput = node;
  vm.runInContext('validateRegistry(registryInput); validateSnapshot(snapshotInput, registryInput)', context);
  node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.equal(reasonsFor(node).find(reason => reason.id === 'post-review').owner, 'user');
  node.github.revisionChanged = true; node.github.head = 'd'.repeat(40);
  node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.equal(node.workStates['contributor-review'], undefined);
  assert.ok(idsFor(node).includes('agent-refresh'));
  assert.ok(!idsFor(node).includes('post-review'));
  node.contributorReview.head = node.github.head;
  node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.equal(node.workStates['contributor-review'].scope, node.github.head);
  node.github.status = 'merged';
  node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.equal(node.workStates['contributor-review'], undefined);
  assert.ok(!idsFor(node).includes('agent-refresh'));
  delete node.contributorReview;
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["contributor-review"]', context), undefined);
});

test('settling either of two reviews on one PR leaves the other pending', () => {
  const context = client(), node = attentionNode();
  const first = { kind: 'review', status: 'pending', head: node.github.head, body: 'Restore reads an old limit' };
  const second = { ...first, body: 'Boot ignores a constrained ancestor' };
  node.contributorReview = first; node.additionalReviews = [second]; context.nodeInput = node;
  for (const [settled, pending] of [[first, second], [second, first]]) {
    node.settledReviews = [settled];
    assert.equal(vm.runInContext('contributorDecision(nodeInput).body', context), pending.body);
    assert.equal(vm.runInContext('pendingDecisions(nodeInput).length', context), 1);
  }
  node.settledReviews = [first, second];
  assert.equal(vm.runInContext('contributorDecision(nodeInput)', context), null);
});

test('settled outgoing publications are normal links without drafts or new decisions', () => {
  const context = client(), node = attentionNode(16834);
  const urls = ['https://github.com/bazel-contrib/bazel-gazelle/issues/2499',
    node.url + '#issuecomment-123', node.url + '#pullrequestreview-456'];
  node.evidence = [{ label: 'Gazelle upstream issue #2499', url: urls[0] },
    { label: 'Different publication', url: node.url + '#issuecomment-999' }];
  node.settledReviews = ['issue', 'reply', 'review'].map((kind, index) => ({
    kind, head: node.github.head, body: 'Historical draft must stay hidden', outcome: 'approved', postedURL: urls[index],
  }));
  node.settledReviews.push(
    { kind: 'issue', outcome: 'approved', url: 'https://github.com/owner/repo/issues/new' },
    { kind: 'reply', postedURL: 'javascript:alert(1)' },
    { kind: 'review', postedURL: 'not a URL' },
    { kind: 'amendment', postedURL: node.url },
    { kind: 'constructor', postedURL: node.url },
  );
  const createElement = tag => ({ tag, children: [], append(...children) { this.children.push(...children); } });
  context.document = { createElement };
  context.parentInput = createElement('section'); context.nodeInput = node;
  vm.runInContext('appendSettledPublications(parentInput, nodeInput)', context);
  assert.deepEqual(context.parentInput.children.map(child => [child.tag, child.textContent, child.href]),
    ['Issue filed · Gazelle upstream issue #2499', 'Reply posted', 'Review posted']
      .map((label, index) => ['a', label + ' ↗', urls[index]]));
  for (const child of context.parentInput.children) {
    assert.equal(child.className, 'relation-source');
    assert.equal(child.target, '_blank');
    assert.equal(child.rel, 'noopener noreferrer');
    assert.deepEqual(child.children, []);
  }
  assert.equal(vm.runInContext('pendingDecisions(nodeInput).length', context), 0);
  assert.ok(!idsFor(node).some(id => ['post-review', 'post-reply'].includes(id)));
});

test('mixed cards expose each current decision once and refresh only stale drafts', () => {
  const node = attentionNode(16735);
  node.github.headOwner = 'parth-opensrc';
  const amendment = { status: 'pending', kind: 'amendment', head: 'c'.repeat(40), baseHead: node.github.head };
  const review = { status: 'pending', kind: 'review', head: node.github.head, body: 'First finding' };
  const reply = { status: 'pending', kind: 'reply', head: node.github.head, body: 'Answer the author', url: node.url };
  node.contributorReview = amendment;
  node.additionalReviews = [review, { ...review, body: 'Second finding' }, reply];
  const { context } = historyView([node]);
  context.nodeInput = node;
  const refresh = () => { node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context); };
  refresh();
  assert.deepEqual(idsFor(node), ['review-changes', 'post-review', 'post-reply']);
  for (const reason of ['review-changes', 'post-review', 'post-reply']) {
    context.reasonInput = reason;
    vm.runInContext('reasonFilters = new Set([reasonInput])', context);
    assert.deepEqual([...vm.runInContext('tableNodes().map(n => n.id)', context)], [node.id]);
    const groups = vm.runInContext('attentionGroups(tableNodes(), "tamird")', context);
    assert.equal(groups.length, 1);
    assert.equal(groups[0].id, reason);
    assert.equal(groups[0].entries.length, 1);
    assert.equal(new URL(groups[0].entries[0].copyURL).searchParams.get('reason'), reason);
  }
  vm.runInContext('reasonFilters = new Set(["review-changes", "post-review", "post-reply"])', context);
  assert.equal(vm.runInContext('attentionGroups(tableNodes(), "tamird").flatMap(g => g.entries).length', context), 1);
  amendment.baseHead = 'd'.repeat(40);
  refresh();
  assert.deepEqual(new Set(idsFor(node)), new Set(['agent-refresh', 'post-review', 'post-reply']));
  node.settledReviews = [review];
  refresh();
  assert.ok(idsFor(node).includes('post-review')); // The second review has different text.
  node.additionalReviews[1].head = 'd'.repeat(40);
  refresh();
  assert.deepEqual(new Set(idsFor(node)), new Set(['agent-refresh', 'post-reply']));
  assert.equal(node.workStates['contributor-review'].scope, reply.head);
  node.additionalReviews = node.additionalReviews.filter(d => d !== reply);
  refresh();
  assert.deepEqual(idsFor(node), ['agent-refresh']);
  assert.equal(node.workStates['contributor-review'], undefined);
});

test('ended PRs retain reply decisions without reviving source amendments or reviews', () => {
  const node = attentionNode(16496), { context } = historyView([node]);
  node.contributorReview = { status: 'pending', kind: 'amendment', head: 'c'.repeat(40), baseHead: node.github.head };
  node.additionalReviews = [
    { status: 'pending', kind: 'review', head: node.github.head, body: 'Review the old source' },
    { status: 'pending', kind: 'reply', head: node.github.head, body: 'Correct the imported source', url: node.url },
  ];
  context.nodeInput = node;
  for (const status of ['closed', 'merged']) {
    node.github.status = status;
    node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
    assert.deepEqual(idsFor(node), ['post-reply']);
    assert.deepEqual([...vm.runInContext('tableNodes().map(n => n.id)', context)], [node.id]);
  }
  node.settledReviews = [node.additionalReviews[1]];
  node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.deepEqual(idsFor(node), []);
  assert.equal(vm.runInContext('tableNodes().length', context), 0);
});

test('settled decisions are not requested again, but new code or a distinct comment can be', () => {
  const context = client(), node = attentionNode();
  context.nodeInput = node;
  const current = () => vm.runInContext('contributorDecision(nodeInput)', context);
  const head = 'c'.repeat(40);
  node.contributorReview = { status: 'pending', kind: 'amendment', head };
  node.settledReviews = [{ kind: 'amendment', head, outcome: 'approved' }];
  assert.equal(current(), null);
  node.contributorReview.head = 'd'.repeat(40);
  assert.equal(current().head, 'd'.repeat(40));
  node.contributorReview = { status: 'pending', kind: 'review', head, body: 'First finding' };
  node.settledReviews.push({ kind: 'review', head, body: 'First finding', outcome: 'approved' });
  assert.equal(current(), null);
  node.contributorReview.body = 'Second finding';
  assert.equal(current().body, 'Second finding');
});

test('PR amendments keep the proposed commit and published base distinct', () => {
  const context = client(), node = attentionNode(), head = 'c'.repeat(40);
  node.repo = 'google/gvisor';
  node.github.checkedAt = context.snapshotInput.checkedAt;
  node.contributorReview = { status: 'pending', kind: 'amendment', head, baseHead: node.github.head,
    title: 'Review the amendment', summary: 'Forward source-only dependencies.',
    body: 'Review this exact proposed commit before updating the public PR.',
    url: `https://github.com/tamird/gvisor/commit/${head}` };
  const record = { scope: head, basis: 'observed', since: context.registryInput.meta.updatedAt,
    observedAt: context.registryInput.meta.updatedAt };
  context.registryInput = { ...context.registryInput, nodes: [node], edges: [], groups: [] };
  context.snapshotInput.prs = [node.github];
  context.snapshotInput.workStates[node.id] = { 'contributor-review': record };
  context.nodeInput = node;
  context.location = { href: 'https://tamird.github.io/gvisor/' };
  vm.runInContext('validateRegistry(registryInput); validateSnapshot(snapshotInput, registryInput)', context);
  node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.equal(reasonsFor(node).find(reason => reason.id === 'review-changes').owner, 'user');
  assert.equal(vm.runInContext('contributorDecisionHeadChanged(nodeInput)', context), false);
  assert.equal(vm.runInContext('refinementComparison(nodeInput).command', context),
    `git range-diff --creation-factor=999 ${node.github.head}^! ${head}^!`);
  // An appended follow-up needs comparison against the whole proposed series.
  const seriesBase = '1'.repeat(40);
  node.refinement = { before: { head: node.github.head }, after: { base: seriesBase, head } };
  assert.equal(vm.runInContext('refinementComparison(nodeInput).command', context),
    `git range-diff ${node.github.head}^! ${seriesBase}..${head}`);
  const groups = vm.runInContext('attentionGroups([nodeInput], "tamird", false, new Set(["review-changes"]))', context);
  assert.equal(groups[0].entries[0].copyURL, `https://tamird.github.io/gvisor/?view=table&reason=review-changes#${encodeURIComponent(node.id)}`);
  node.github.head = 'd'.repeat(40);
  assert.equal(vm.runInContext('contributorDecisionHeadChanged(nodeInput)', context), true);
  assert.equal(vm.runInContext('refinementComparison(nodeInput)', context), null);
  node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.equal(node.workStates['contributor-review'], undefined);
  assert.ok(!idsFor(node).includes('review-changes'));
  const refresh = reasonsFor(node).find(reason => reason.id === 'agent-refresh');
  assert.match(refresh.detail, new RegExp(node.contributorReview.baseHead.slice(0, 9)));
  assert.match(refresh.detail, new RegExp(node.github.head.slice(0, 9)));
  for (const change of [{ baseHead: head }, { baseHead: 'unknown' }, { body: '' },
    { url: `https://github.com/tamird/other/commit/${head}` },
    { url: `https://github.com/other/gvisor/commit/${head}` }]) {
    const original = { ...node.contributorReview }; Object.assign(node.contributorReview, change);
    assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid contributor decision/);
    node.contributorReview = original;
  }
  for (const status of ['open', 'closed', 'merged']) {
    node.github.status = status;
    node.github.head = status === 'open' ? head : 'd'.repeat(40);
    node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
    assert.equal(node.workStates['contributor-review'], undefined);
    assert.equal(vm.runInContext('contributorDecision(nodeInput)', context), null);
    assert.equal(vm.runInContext('contributorDecisionNeedsRefresh(nodeInput)', context), false);
    assert.ok(!idsFor(node).includes('review-changes'));
    assert.ok(!idsFor(node).includes('agent-refresh'));
    assert.equal(vm.runInContext('historical(nodeInput)', context), status !== 'open');
  }
  delete node.contributorReview;
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["contributor-review"]', context), undefined);
});

test('outgoing decisions and issue updates stay bound to their destination', async () => {
  const context = client();
  const url = 'https://github.com/google/gvisor/issues/2';
  const node = { id: 'issue:2', type: 'issue', url,
    contributorReview: { status: 'pending', kind: 'reply', title: 'Authorize reply',
      summary: 'Reply about the experiment.', body: 'The measured result is attached.', url } };
  context.registryInput = { ...context.registryInput, nodes: [node], edges: [], groups: [] };
  const validate = () => vm.runInContext('validateRegistry(registryInput)', context);
  validate();
  for (const change of [{ body: '' }, { url: 'https://github.com/google/gvisor/issues/3' }]) {
    const original = { ...node.contributorReview }; Object.assign(node.contributorReview, change);
    assert.throws(validate, /Invalid contributor decision/);
    node.contributorReview = original;
  }

  const cache = { status: 'pending', kind: 'proposal', head: 'a'.repeat(40), baseHead: 'b'.repeat(40),
    url: 'https://github.com/tamird/gvisor/commit/aaaaaaaaa', title: 'Enable the cache', summary: 'Review the source.', body: 'Use the cache.' };
  const update = { status: 'pending', kind: 'proposal', url, title: 'Revise the issue', summary: 'Replace its body.', body: 'The revised proposal.' };
  node.contributorReview = cache;
  node.additionalReviews = [update];
  context.nodeInput = node;
  const pending = () => {
    validate();
    return JSON.parse(vm.runInContext('JSON.stringify(pendingDecisions(nodeInput).map(d => d.title))', context));
  };
  assert.deepEqual(pending(), [cache.title, update.title]);
  for (const change of [{ url: url + '#issuecomment-1' }, { url: 'https://github.com/other/repo/issues/2' }, { url: cache.url },
    { head: 'a'.repeat(40) }, { baseHead: 'b'.repeat(40) }]) {
    Object.assign(update, change);
    assert.throws(validate, /Invalid contributor decision/);
    delete update.head; delete update.baseHead; update.url = url;
  }

  delete node.url; delete update.url;
  assert.throws(validate, /Invalid contributor decision/);
  for (const malformed of ['not-a-url', 'https://github.com/google/gvisor/issues/new',
    'https://github.com/google/gvisor/pull/2', 'https://github.com/google/gvisor/issues/0', [url]]) {
    node.url = update.url = malformed;
    assert.throws(validate, /Invalid contributor decision/);
  }
  node.url = update.url = url;
  assert.deepEqual(pending(), [cache.title, update.title]);

  const create = () => ({ children: [], append(...items) { this.children.push(...items); },
    setAttribute() {}, addEventListener() {}, focus() {} });
  const elements = {};
  context.document = { referrer: '', createElement: create, addEventListener() {},
    getElementById: id => elements[id] ||= create() };
  context.location = new URL('https://tamird.github.io/gvisor/');
  context.parent = create();
  vm.runInContext('nodeInput.workStates = stateRecords(snapshotInput, nodeInput); appendContributorDecisions(parent, nodeInput, pendingDecisions(nodeInput))', context);
  const section = context.parent.children.find(el => el.children.some(child => child.textContent === update.title));
  assert.equal(section.children.find(child => child.textContent === 'Open existing issue ↗').href, url);
  assert.ok(!section.children.some(child => child.textContent === 'Open proposed commit ↗'));

  const key = await vm.runInContext('draftKey(nodeInput.additionalReviews[0])', context);
  context.location = new URL(`https://tamird.github.io/gvisor/draft.html?draft=${key}#issue%3A2`);
  context.history = { length: 1 };
  context.fetch = async () => ({ ok: true, json: async () => context.registryInput });
  context.markdownit = () => ({ render: body => body });
  const reader = readFileSync(new URL('./draft-reader.js', import.meta.url), 'utf8');
  assert.ok(reader.endsWith('readDraft();\n'));
  vm.runInContext(reader.slice(0, -'readDraft();\n'.length), context);
  await vm.runInContext('readDraft()', context);
  assert.match(elements['draft-context'].textContent, /^Issue update/);
  assert.equal(elements['draft-body'].innerHTML, update.body);
  assert.equal(elements['draft-source'].textContent, 'Open existing issue ↗');
  assert.equal(elements['draft-source'].href, url);

  node.settledReviews = [{ ...update }];
  assert.deepEqual(pending(), [cache.title]);
  update.body += ' Revised.';
  assert.deepEqual(pending(), [cache.title, update.title]);
  update.body = node.settledReviews[0].body;
  update.title += ' Revised';
  assert.deepEqual(pending(), [cache.title, update.title]);
  update.title = node.settledReviews[0].title;
  node.settledReviews[0].url = 'https://github.com/google/gvisor/issues/3';
  assert.deepEqual(pending(), [cache.title, update.title]);
});

test('an upstream issue draft opens from its source PR without accepting cross-thread replies', () => {
  const context = client();
  const node = { id: 'pr:1', type: 'pr', repo: 'google/gvisor', number: 1, url: 'https://github.com/google/gvisor/pull/1' };
  const draft = { status: 'pending', kind: 'issue', title: 'Missing executable', summary: 'File the upstream report.',
    body: 'A & B', head: 'a'.repeat(40), url: 'https://github.com/owner/project/issues/new' };
  node.contributorReview = draft;
  context.registryInput = { ...context.registryInput, nodes: [node], edges: [], groups: [] };
  context.nodeInput = node;
  vm.runInContext('validateRegistry(registryInput)', context);
  assert.equal(vm.runInContext('decisionReason(contributorDecision(nodeInput))', context), 'post-reply');
  for (const change of [{ kind: 'reply' }, { url: 'https://github.com/owner/project/issues/1' }]) {
    node.contributorReview = { ...draft, ...change };
    assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid contributor decision for pr:1/);
  }
  node.contributorReview = draft;
  node.settledReviews = [{ ...draft }];
  assert.equal(vm.runInContext('contributorDecision(nodeInput)', context), null);
  node.contributorReview = { ...draft, url: 'https://github.com/other/project/issues/new' };
  assert.equal(vm.runInContext('contributorDecision(nodeInput).kind', context), 'issue');
});

test('existing scoped questions appear separately without granting approval', () => {
  const context = client();
  context.registryInput = JSON.parse(readFileSync(new URL('./attention_dispositions_fixture.json', import.meta.url))).pendingRequests;
  const closure = context.registryInput.nodes.find(node => node.id === 'pr:16591');
  closure.github = { ...attentionNode(16591).github, head: closure.head, reviewDecision: 'REVIEW_REQUIRED',
    approvedHead: null, approvedAt: null };
  const before = JSON.stringify(closure.github);
  const createElement = () => ({ children: [], append(...items) { this.children.push(...items); },
    setAttribute() {}, addEventListener() {} });
  context.document = { createElement };
  context.location = new URL('https://tamird.github.io/gvisor/');
  const sections = createElement(); context.sections = sections;
  const read = () => JSON.parse(vm.runInContext(`(() => {
    registry = registryInput;
    validateRegistry(registry);
    return JSON.stringify(registryNodes(registry).flatMap(node => {
      node.workStates = stateRecords(snapshotInput, node);
      appendContributorDecisions(sections, node, pendingDecisions(node));
      return pendingDecisions(node).map(decision => [node.id, decision.kind, decisionReason(decision)]);
    }));
  })()`, context));
  const expected = [
    ['pr:16591', 'closure', 'close-pr'],
    ['branch:rbe-declared-lint-tools', 'issue', 'post-reply'],
    ['issue:cncf/dco2:126', 'proposal', 'review-changes'],
    ['investigation:runtime-startup', 'exception', 'approve-exception'],
    ['investigation:runtime-startup', 'information', 'provide-information'],
  ];
  assert.deepEqual(read().sort(), expected.sort());
  assert.equal(sections.children.length, 5);
  const text = element => [element.textContent || '', ...(element.children || []).map(text)].join(' ');
  const information = sections.children.find(section => text(section).includes('Is Daybreak enabled?'));
  assert.match(text(information), /Information only, without execution authorization/);
  assert.ok(!information.children.some(child => child.textContent?.startsWith('Open ')));
  assert.equal(JSON.stringify(closure.github), before);

  const runtime = context.registryInput.investigations[0];
  for (const [decision, change] of [
    [runtime.contributorReview, { head: undefined }],
    [runtime.additionalReviews[0], { head: 'a'.repeat(40) }],
    [closure.contributorReview, { url: closure.url + '#issuecomment-1' }],
  ]) {
    const original = { ...decision }; Object.assign(decision, change);
    assert.throws(read, /Invalid contributor decision/);
    for (const key of Object.keys(change)) if (!Object.hasOwn(original, key)) delete decision[key];
    Object.assign(decision, original);
  }
  runtime.settledReviews = [{ ...runtime.contributorReview, outcome: 'rejected' }];
  assert.equal(read().length, 4);
  assert.ok(read().some(([, kind]) => kind === 'information'));
  runtime.settledReviews.push({ ...runtime.additionalReviews[0], outcome: 'answered' });
  assert.equal(read().length, 3);
  runtime.additionalReviews[0].body += ' Different requested scope.';
  assert.equal(read().length, 4); // An old answer cannot settle changed scope.
  delete runtime.additionalReviews;
  delete runtime.contributorReview;
  assert.equal(read().length, 3); // History never creates a pending request.

  closure.github.head = 'f'.repeat(40);
  context.nodeInput = closure;
  assert.equal(vm.runInContext('contributorDecisionNeedsRefresh(nodeInput)', context), true);
  closure.additionalReviews = [{ kind: 'information', status: 'pending', title: 'Current availability',
    summary: 'An independent information request.', body: 'Is the existing service available?' }];
  assert.equal(vm.runInContext('contributorDecision(nodeInput).kind', context), 'information');
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["contributor-review"].scope', context), 'Current availability');
  delete closure.additionalReviews;
  closure.github.status = 'closed';
  assert.equal(read().length, 2);
  const fix = context.registryInput.nodes.find(node => node.type === 'issue').contributorReview;
  fix.url = fix.url.replace('tamird/dco2', 'other/dco2');
  assert.throws(read, /Invalid contributor decision/);
});

test('direct terminal status refresh does not refresh other PR states', () => {
  const context = client();
  context.snapshotInput.prs = [{ number: 1, url: 'https://github.com/google/gvisor/pull/1', imports: [], head: 'a'.repeat(40), labels: [], threads: {}, checkedAt: context.snapshotInput.checkedAt,
    statusObservation: { checkedAt: '2026-10-12T18:05:00Z' } }];
  const record = { scope: 'a'.repeat(40), basis: 'transition', since: '2026-10-12T17:54:16Z', observedAt: '2026-10-12T18:05:00Z' };
  context.snapshotInput.workStates['pr:1'] = { merged: record };
  vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context);
  context.snapshotInput.workStates['pr:1'] = { 'maintainer-review': record };
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid state observation/);
});

test('scoped mergeability observations use each source or import PR clock', () => {
  const context = client();
  const source = { number: 1, url: 'https://github.com/google/gvisor/pull/1', head: 'a'.repeat(40), labels: [], threads: {}, checkedAt: '2026-10-12T18:05:00Z' };
  const imported = { number: 2, url: 'https://github.com/google/gvisor/pull/2', head: 'b'.repeat(40), labels: [], threads: {}, checkedAt: '2026-10-12T17:00:00Z' };
  source.imports = [imported];
  for (const item of [source, imported]) {
    item.mergeabilityCheckedAt = item.checkedAt;
    item.mergeabilityObservation = { state: 'MERGEABLE', head: item.head, checkedAt: item.checkedAt };
  }
  context.snapshotInput.prs = [source];
  vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context);
  assert.equal(context.snapshotInput.checkedAt, '2026-10-12T11:48:00Z');
  for (const item of [source, imported]) {
    const future = new Date(Date.parse(item.checkedAt) + 1000).toISOString();
    item.mergeabilityCheckedAt = future;
    assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid mergeability observation time/);
    item.mergeabilityCheckedAt = item.checkedAt;
    item.mergeabilityObservation.checkedAt = future;
    assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid mergeability observation/);
    item.mergeabilityObservation.checkedAt = item.checkedAt;
  }
});

test('legacy observations retain the full-snapshot bound', () => {
  const context = client();
  const record = { scope: 'a'.repeat(40), basis: 'observed', since: '2026-10-12T10:00:00Z' };
  context.snapshotInput.workStates['branch:proposal'] = { 'contributor-review': record };
  vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context);
  record.since = '2026-10-12T14:41:00Z';
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid state observation/);
});


test('browser conflict refresh retains first observation and uses the service clock', () => {
  const context = client();
  const head = 'a'.repeat(40);
  context.snapshotInput.workStates['pr:1'] = { conflicts: { scope: head, since: '2026-10-12T10:00:00Z', observedAt: '2026-10-12T11:00:00Z', basis: 'observed' } };
  context.node = { id: 'pr:1', type: 'pr', github: { head, status: 'open', imports: [], mergeable: 'CONFLICTING', conflictCheckedAt: '2026-10-12T15:00:00Z' } };
  vm.runInContext('model = { checkedAt: snapshotInput.checkedAt }; result = stateRecords(snapshotInput, node);', context);
  assert.equal(context.result.conflicts.since, '2026-10-12T10:00:00Z');
  assert.equal(context.result.conflicts.observedAt, '2026-10-12T15:00:00Z');
  assert.equal(vm.runInContext('age(result.conflicts)', context), 'obs 5h');
  context.node.github.status = 'merged';
  vm.runInContext('result = stateRecords(snapshotInput, node)', context);
  assert.equal(context.result.merged.observedAt, '2026-10-12T15:00:00Z');
});

function attentionNode(number = 1) {
  const head = 'a'.repeat(40), url = `https://github.com/google/gvisor/pull/${number}`;
  return { id: `pr:${number}`, type: 'pr', number, title: `Change ${number}`, url, status: 'open', workStates: {}, github: {
    number, url, head, headOwner: 'tamird', status: 'open', reviewsComplete: true, reviewDecision: 'APPROVED',
    reviewRequestsComplete: true, maintainerReviewers: ['reviewer'],
    approvedHead: head, approvedAt: '2026-10-13T09:00:00Z', headCommittedAt: '2026-10-13T08:00:00Z',
    headIntroducedAt: '2026-10-13T08:01:00Z', headHistoryComplete: true, mergeable: 'MERGEABLE',
    importsComplete: true, imports: [], labelsComplete: true, labels: [], threads: { complete: true, unresolved: 0, total: 0 },
    feedback: { complete: true, items: [{ kind: 'review', id: 'review', state: 'APPROVED', author: { login: 'reviewer', __typename: 'User' },
      commit: { oid: head }, submittedAt: '2026-10-13T09:00:00Z' }] },
    checks: { complete: true, total: 1, state: 'SUCCESS', contexts: [{ name: 'test', state: 'SUCCESS', purpose: 'validation', kind: 'check-run' }] },
  } };
}
function attentionImport(node, number = 2) {
  return { ...attentionNode(number).github, head: 'b'.repeat(40), headOwner: 'google', sourceHead: node.github.head, matchesSourceHead: true };
}

test('an author’s endorsed alternative routes review attention while both PRs remain open', () => {
  const context = client(), run = code => vm.runInContext(code, context);
  const source = attentionNode(1), alternative = attentionNode(2);
  source.repo = alternative.repo = 'google/gvisor';
  Object.assign(source.github, {authorLogin: 'tamird', approvedHead: null, approvedAt: null, reviewDecision: null,
    reviewRequestsComplete: true, reviewRequests: [{__typename: 'User', login: 'reviewer'}]});
  Object.assign(alternative.github, {head: 'b'.repeat(40), authorLogin: 'other', headOwner: 'other'});
  const endorsement = {kind: 'review', id: 'review', url: alternative.url + '#pullrequestreview-22',
    state: 'COMMENTED', author: {__typename: 'User', login: 'tamird'}, commit: {oid: alternative.github.head},
    body: 'I prefer this implementation to #1.', updatedAt: '2026-11-08T12:54:33Z'};
  source.github.feedback.items = [];
  alternative.github.feedback.items = [endorsement];
  context.rows = [source, alternative]; run('model = {nodes: rows}');
  const group = () => run('attentionGroups([rows[0]], "tamird")[0].id');
  const reasons = () => [...run('attentionReasons(rows[0], "tamird").map(item => item.id)')];
  assert.equal(group(), 'maintainer-review');
  const record = {reason: 'maintainer-review', action: 'prefer-alternative', replacement: alternative.id,
    title: 'Author prefers the alternative', nextAction: 'Follow the response on #2.', evidence: [endorsement.url]};
  source.followup = {attentionDispositions: [record]};
  record.binding = JSON.parse(run('JSON.stringify(attentionDispositionEvidence(rows[0], "maintainer-review", rows[1].id))'));
  assert.equal(group(), 'other', 'the original PR no longer requests a separate maintainer review');
  assert.equal(source.github.status, 'open');
  assert.deepEqual(source.github.reviewRequests.map(item => item.login), ['reviewer']);
  for (const change of [
    ([s]) => { s.github.reviewRequests.push({__typename: 'User', login: 'new-reviewer'}); },
    ([s]) => { s.github.feedback.items.push({kind: 'comment', id: 'new-comment'}); },
    ([, a]) => { a.github.status = 'merged'; },
    ([, a]) => { a.github.status = 'closed'; },
    ([, a]) => { a.github.head = 'c'.repeat(40); },
    ([, a]) => { a.github.repo = 'other/repo'; },
    ([, a]) => { a.github.feedback.items[0].body = 'I no longer prefer this change.'; },
    ([, a]) => { a.github.feedback.items[0].author.login = 'someone-else'; },
    ([, a]) => { a.github.feedback.items = []; },
    ([, a]) => { delete a.github.feedback.items; },
  ]) {
    context.rows = structuredClone([source, alternative]); change(context.rows); run('model = {nodes: rows}');
    assert.equal(group(), 'agent-refresh', change.toString());
  }
  context.rows = [source, alternative]; run('model = {nodes: rows}');
  source.incomingReviewRequests = [{author: 'reviewer'}];
  source.github.checks.state = 'FAILURE';
  Object.assign(source.github.checks.contexts[0], {id: 'lint', state: 'FAILURE'});
  const imported = attentionImport(source, 3);
  imported.checks.state = 'FAILURE';
  Object.assign(imported.checks.contexts[0], {id: 'import-lint', state: 'FAILURE'});
  source.github.imports.push(imported);
  assert.ok(reasons().includes('author-public-checks'));
  assert.ok(reasons().includes('maintainer-import-checks'));
  assert.ok(reasons().includes('agent-requested-review'));
});

function reasonsFor(node) {
  const context = client(); context.nodeInput = node;
  return JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
}
function idsFor(node) { return reasonsFor(node).map(reason => reason.id); }
function serviceStatus(name, state) { return { name, state, kind: 'status', purpose: 'validation', url: null }; }

function sharedFixContext(importOnly = false) {
  const context = client(), node = attentionNode(16051), remedy = attentionNode(16048);
  node.repo = remedy.repo = node.github.repo = remedy.github.repo = 'google/gvisor';
  const checked = importOnly ? attentionImport(node, 16050) : node.github;
  if (importOnly) node.github.imports.push(checked);
  const signal = { number: checked.number, head: checked.head, id: 'gazelle-1', name: 'gazelle',
    workflowRun: 123, job: 456, jobURL: 'https://github.com/google/gvisor/actions/runs/123/job/456' };
  checked.checks = { complete: true, total: 1, state: 'FAILURE', contexts: [
    { id: signal.id, name: signal.name, url: signal.jobURL, state: 'FAILURE', kind: 'check-run', appSlug: 'github-actions' }] };
  const fix = 'c'.repeat(40);
  node.ciRecovery = { kind: 'shared-source-fix', sourceHead: node.github.head, observedAt: '2026-10-12T12:00:00Z',
    remedy: remedy.id, fixCommit: fix, sourceContainsFix: false,
    ancestryURL: `https://github.com/google/gvisor/compare/${fix}...${node.github.head}`, checks: [signal] };
  node.followup = { owner: 'already-assigned', sourceHead: node.github.head };
  remedy.github.status = 'merged'; remedy.github.mergeCommit = fix; remedy.github.mergedAt = '2026-10-12T13:00:00Z';
  context.nodeInput = node; context.remedyInput = remedy; context.checkedInput = checked;
  context.registryInput = { ...context.registryInput, nodes: [node, remedy], groups: [],
    edges: [{ from: remedy.id, to: node.id, type: 'blocked_by' }] };
  vm.runInContext('registry = registryInput; model = { nodes: registryInput.nodes };', context);
  return context;
}

test('merged CI remedy releases an exact source or import failure despite an existing owner', () => {
  for (const importOnly of [false, true]) {
    const context = sharedFixContext(importOnly);
    vm.runInContext('validateRegistry(registryInput)', context);
    const recovery = () => vm.runInContext('sourceFixRecovery(nodeInput)?.state', context);
    const reasons = () => JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
    assert.equal(recovery(), 'ready');
    assert.ok(reasons().some(reason => reason.id === 'author-ci-remedy' && reason.owner === 'agent'));
    assert.ok(reasons().some(reason => reason.id === (importOnly ? 'maintainer-import-checks' : 'author-public-checks')));
    context.remedyInput.github.status = 'open';
    assert.equal(recovery(), 'waiting');
    assert.ok(!reasons().some(reason => reason.id === 'author-ci-remedy'));
  }
});

test('an open remedy releases inspection without predicting its future merge commit', () => {
  const context = sharedFixContext(), recovery = context.nodeInput.ciRecovery;
  context.remedyInput.github.status = 'open';
  delete recovery.fixCommit; delete recovery.sourceContainsFix; delete recovery.ancestryURL;
  vm.runInContext('validateRegistry(registryInput)', context);
  assert.equal(vm.runInContext('sourceFixRecovery(nodeInput).state', context), 'waiting');
  context.remedyInput.github.status = 'merged';
  assert.equal(vm.runInContext('sourceFixRecovery(nodeInput).state', context), 'inspect');
  assert.ok(vm.runInContext('attentionReasons(nodeInput, "tamird").some(reason => reason.id === "author-ci-remedy")', context));
  recovery.fixCommit = 'd'.repeat(40); recovery.sourceContainsFix = false;
  recovery.ancestryURL = `https://github.com/google/gvisor/compare/${recovery.fixCommit}...${recovery.sourceHead}`;
  assert.equal(vm.runInContext('sourceFixRecovery(nodeInput).state', context), 'inspect');
  recovery.fixCommit = context.remedyInput.github.mergeCommit;
  recovery.ancestryURL = `https://github.com/google/gvisor/compare/${recovery.fixCommit}...${recovery.sourceHead}`;
  assert.equal(vm.runInContext('sourceFixRecovery(nodeInput).state', context), 'ready');
  recovery.sourceContainsFix = true;
  assert.equal(vm.runInContext('sourceFixRecovery(nodeInput)', context), null);
});

test('stale or superseding evidence cannot release a rebase and never hides failures', () => {
  for (const mutate of [
    c => { c.nodeInput.github.head = 'd'.repeat(40); },
    c => { c.nodeInput.head = 'd'.repeat(40); },
    c => { c.nodeInput.github.revisionChanged = true; },
    c => { c.nodeInput.ciRecovery.sourceContainsFix = true; },
    c => { c.remedyInput.github.status = 'closed'; },
    c => { c.checkedInput.checks.complete = false; },
    c => { c.checkedInput.checks.contexts[0].id = 'new-failure'; },
    c => { c.checkedInput.checks.contexts[0].state = 'SUCCESS'; },
    c => { c.checkedInput.checks.contexts[0].state = 'PENDING'; },
    c => { c.checkedInput.checks.contexts[0].url += '0'; },
    c => { c.checkedInput.checks.contexts.push({ ...c.checkedInput.checks.contexts[0], id: 'another' }); c.checkedInput.checks.total++; },
    c => { c.checkedInput.matchesSourceHead = false; },
  ]) {
    const context = sharedFixContext(true); mutate(context);
    assert.equal(vm.runInContext('sourceFixRecovery(nodeInput)', context), null, mutate.toString());
    assert.ok(!vm.runInContext('attentionReasons(nodeInput, "tamird").some(reason => reason.id === "author-ci-remedy")', context));
  }
  const context = sharedFixContext();
  context.checkedInput.checks.contexts[0].id = 'new-failure';
  assert.ok(vm.runInContext('attentionReasons(nodeInput, "tamird").some(reason => reason.id === "author-public-checks")', context));
  for (const mutate of [
    c => { c.registryInput.edges = []; },
    c => { c.nodeInput.ciRecovery.sourceContainsFix = 'unknown'; },
    c => { c.nodeInput.ciRecovery.ancestryURL = 'https://github.com/google/gvisor'; },
    c => { c.nodeInput.ciRecovery.checks[0].head = 'unknown'; },
  ]) {
    const changed = sharedFixContext(); mutate(changed);
    assert.throws(() => vm.runInContext('validateRegistry(registryInput)', changed), /Invalid shared source fix/, mutate.toString());
  }
});

function triagedContext() {
  const context = client();
  const fixture = JSON.parse(readFileSync(new URL('./attention_dispositions_fixture.json', import.meta.url)));
  context.nodesInput = fixture.nodes;
  context.registryInput = { meta: { repo: 'google/gvisor', owner: 'tamird', updatedAt: fixture.observedAt,
    repositories: { 'google/gvisor': 'copybara', 'buildbuddy-io/buildbuddy': 'none' } },
    nodes: context.nodesInput, groups: [], edges: [] };
  vm.runInContext('registry = registryInput; model = { nodes: nodesInput }; validateRegistry(registryInput)', context);
  return context;
}
test('retained triaged reasons consistently move to external follow-up without rewriting raw signals', () => {
  const context = triagedContext(), original = JSON.stringify(context.nodesInput.map(node => node.github));
  const sourceNodes = context.nodesInput.filter(node => node.followup?.attentionDispositions);
  context.sourcesInput = sourceNodes;
  for (const node of sourceNodes) {
    context.nodeInput = node;
    const record = node.followup.attentionDispositions[0];
    assert.equal(vm.runInContext('attentionDisposition(nodeInput, nodeInput.followup.attentionDispositions[0].reason)?.title', context), record.title);
    let reasons = JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
    assert.ok(!reasons.some(reason => reason.owner === 'agent'), node.id);
    assert.ok(reasons.some(reason => reason.id === 'maintainer-triaged' && reason.detail.includes(record.nextAction)), node.id);
    delete node.followup.attentionDispositions;
    reasons = JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
    assert.ok(reasons.some(reason => reason.id === record.reason && reason.owner === 'agent'), node.id);
    node.followup.attentionDispositions = [record];
  }
  const authorFeedback = sourceNodes.find(node => node.number === 15670);
  const review = authorFeedback.github.feedback.items.find(item => item.kind === 'review');
  context.nodeInput = authorFeedback;
  const association = review.authorAssociation;
  review.authorAssociation = 'MEMBER';
  const observed = JSON.stringify(authorFeedback.github);
  assert.ok(vm.runInContext('attentionDisposition(nodeInput, "author-feedback")', context));
  assert.equal(JSON.stringify(authorFeedback.github), observed);
  review.authorAssociation = association;
  context.nodeInput = sourceNodes.find(node => node.number === 13803);
  assert.ok(!vm.runInContext('attentionReasons(nodeInput, "tamird").some(reason => reason.id === "maintainer-review")', context));
  const replacement = context.nodesInput.find(node => node.number === 13826);
  replacement.github.status = 'merged';
  assert.ok(vm.runInContext('attentionReasons(nodeInput, "tamird").some(reason => reason.id === "maintainer-review")', context));
  assert.ok(vm.runInContext('attentionReasons(nodeInput, "tamird").some(reason => reason.id === "author-conflicts")', context));
  replacement.github.status = 'open';
  assert.equal(JSON.stringify(context.nodesInput.map(node => node.github)), original);
  const groups = JSON.parse(vm.runInContext('JSON.stringify(attentionGroups(sourcesInput, "tamird"))', context));
  assert.ok(groups.every(group => group.owner === 'maintainer'));
  assert.equal(groups.reduce((count, group) => count + group.entries.length, 0), 3);
  const triaged = JSON.parse(vm.runInContext('JSON.stringify(attentionGroups(sourcesInput, "tamird", true, new Set(["maintainer-triaged"])))', context));
  assert.equal(triaged.length, 1); assert.equal(triaged[0].id, 'maintainer-triaged');
  assert.equal(triaged[0].entries.length, 3);
  const text = vm.runInContext('attentionText(attentionGroups(sourcesInput, "tamird"), registryInput.meta.updatedAt)', context);
  assert.match(text, /Needs maintainer attention: Awaiting maintainer follow-up/);
  assert.ok(!text.includes('Agent work'));
  assert.equal(text.split('https://').length - 1, 3);
  const elements = Object.fromEntries(['show-resolved', 'state-filters', 'all-reasons', 'legacy-state-filter', 'queue-counts-note',
    'attention-agent-summary', 'attention-user-summary', 'attention-maintainer-summary', 'attention-other-summary'].map(id => [id, {
      checked: false, querySelectorAll: () => [], setAttribute() {},
    }]));
  context.document = { getElementById: id => elements[id] };
  vm.runInContext('initializing = false; matchesBase = node => sourcesInput.includes(node); drawStateFilters()', context);
  assert.equal(elements['attention-agent-summary'].textContent, 'Agent work · 0');
  assert.equal(elements['attention-maintainer-summary'].textContent, 'Needs maintainer attention · 3');
  assert.equal(elements['attention-other-summary'].textContent, 'Other tracked work · 0');
  context.nodeInput = sourceNodes[0];
  assert.equal(vm.runInContext('reasonFilters = new Set(["maintainer-triaged"]); matches(nodeInput)', context), true);
  assert.equal(vm.runInContext('reasonFilters = new Set(["maintainer-import-checks"]); matches(nodeInput)', context), false);
});

test('every visible item has one queue and secondary reasons remain individually filterable', () => {
  const context = client(), run = code => vm.runInContext(code, context);
  const reason = (owner, id) => ({owner, id});
  const user = reason('user', 'review-changes'), agent = reason('agent', 'author-conflicts'), maintainer = reason('maintainer', 'maintainer-review');
  context.rows = [[maintainer, agent, user], [maintainer, agent], [maintainer], []].map((reasons, i) => ({
    id: 'branch:example' + i, type: 'branch', reasons,
  }));
  const elements = Object.fromEntries(['all-reasons','legacy-state-filter','queue-counts-note','state-filters','attention-user-summary','attention-agent-summary','attention-maintainer-summary','attention-other-summary'].map(id => [id, {querySelectorAll: () => [], setAttribute() {}}]));
  context.document = {getElementById: id => elements[id]};
  context.location = {href: 'https://example.test/'};
  run('initializing = false; model = {nodes: rows}; matchesBase = visibleHistory = () => true; attentionReasons = node => node.reasons; drawStateFilters()');
  assert.equal(elements['all-reasons'].textContent, 'Action queues · 3');
  assert.equal(elements['queue-counts-note'].hidden, false);
  run('model.statesAvailable = true; drawStateFilters()');
  assert.equal(elements['queue-counts-note'].hidden, true);
  for (const [i, owner] of ['user', 'agent', 'maintainer', 'other'].entries()) {
    assert.match(elements['attention-' + owner + '-summary'].textContent, / · 1$/);
    context.owner = owner;
    assert.deepEqual([...run('reasonFilters = new Set(["queue-" + owner]); rows.filter(matches).map(n => n.id)')], [context.rows[i].id]);
  }
  assert.deepEqual([...run('reasonFilters = new Set(["maintainer-review"]); rows.filter(matches).map(n => n.id)')], context.rows.slice(0,3).map(n => n.id));
  assert.deepEqual([...run('reasonFilters.clear(); attentionGroups(rows, "tamird").map(g => g.owner).sort()')], ['agent','maintainer','other','user']);
});

test('new feedback, changed approval and explicit assignments invalidate the reviewed observation', () => {
  for (const mutate of [
    node => { node.github.head = 'f'.repeat(40); },
    node => { node.github.revisionChanged = true; },
    node => { node.github.feedback.complete = false; },
    node => { node.github.threads.complete = false; },
    node => { node.github.reviewsComplete = false; },
    node => { node.github.approvedAt = '2026-10-21T08:00:00Z'; },
    node => { node.github.feedback.items.find(item => item.kind === 'inline').body = 'Please change this implementation.'; },
    node => { node.github.feedback.items.find(item => item.kind === 'review').updatedAt = '2026-10-21T08:00:00Z'; },
    node => { node.github.feedback.items.find(item => item.kind === 'review').state = 'CHANGES_REQUESTED'; },
    node => { node.github.feedback.items.find(item => item.kind === 'review').author.login = 'another-reviewer'; },
    node => { node.github.feedback.items.find(item => item.kind === 'review').author.__typename = 'Bot'; },
    node => { node.github.feedback.items.push({ kind: 'inline', id: 'new-reply', threadId: 'new-thread',
      author: { login: 'reviewer' }, body: 'Another issue', createdAt: '2026-10-21T08:00:00Z', isResolved: false }); },
    node => { const comment = node.github.feedback.items.find(item => item.kind === 'comment');
      node.followup.owner = 'assigned-owner'; node.followup.actionableComment = { head: node.github.head, commentId: comment.id, url: comment.url }; },
    node => { delete node.followup.attentionDispositions[0].binding; },
  ]) {
    const context = triagedContext(), node = context.nodesInput.find(node => node.number === 15670);
    context.nodeInput = node; mutate(node);
    assert.equal(vm.runInContext('attentionDisposition(nodeInput, "author-feedback")', context), null, mutate.toString());
    assert.ok(vm.runInContext('attentionReasons(nodeInput, "tamird").some(reason => reason.owner === "agent")', context), mutate.toString());
  }
});

test('rerun and import identities or replacement changes reopen triaged work', () => {
  for (const [number, reason, mutations] of [
    [15499, 'maintainer-import-checks', [
      node => { node.github.imports[0].head = 'f'.repeat(40); },
      node => { node.github.imports[0].checks.contexts.find(check => check.state === 'FAILURE').id = 'new-same-status-run'; },
      node => { node.github.imports[0].checks.contexts.find(check => check.state === 'FAILURE').url += '?attempt=2'; },
      node => { node.github.imports[0].checks.complete = false; },
      node => { node.github.importsComplete = false; },
      node => { node.github.imports[0].status = 'closed'; },
    ]],
    [13803, 'author-conflicts', [
      (node, context) => { context.nodesInput.find(item => item.number === 13826).github.status = 'merged'; },
      (node, context) => { context.nodesInput.find(item => item.number === 13826).github.status = 'closed'; },
      (node, context) => { context.nodesInput.find(item => item.number === 13826).github.head = 'f'.repeat(40); },
      (node, context) => { context.nodesInput.find(item => item.number === 13826).github.repo = 'other/repo'; },
      (node, context) => { context.nodesInput.splice(context.nodesInput.findIndex(item => item.number === 13826), 1); },
    ]],
  ]) for (const mutate of mutations) {
    const context = triagedContext(), node = context.nodesInput.find(node => node.number === number);
    context.nodeInput = node; mutate(node, context);
    assert.equal(vm.runInContext(`attentionDisposition(nodeInput, "${reason}")`, context), null, mutate.toString());
  }
  const context = triagedContext(), node = context.nodesInput.find(node => node.number === 15670);
  context.nodeInput = node;
  node.github.checkedAt = '2026-10-22T08:00:00Z'; node.github.mergeabilityCheckedAt = node.github.checkedAt;
  assert.ok(vm.runInContext('attentionDisposition(nodeInput, "author-feedback")', context));
  node.github.checks.contexts.push({ id: 'new-source-failure', name: 'new test', state: 'FAILURE', purpose: 'validation', kind: 'check-run' });
  node.github.checks.total++; node.github.checks.state = 'FAILURE';
  assert.ok(vm.runInContext('attentionReasons(nodeInput, "tamird").some(reason => reason.id === "author-public-checks")', context));
  assert.ok(vm.runInContext('attentionReasons(nodeInput, "tamird").some(reason => reason.id === "maintainer-triaged")', context));
});

function assignedCommentNode() {
  const node = attentionNode(15926); node.repo = 'google/gvisor';
  const comment = { kind: 'comment', id: 'comment-1', url: `${node.url}#issuecomment-6295602307`,
    author: { login: 'reviewer' }, body: 'Please check the partial-segment behavior.' };
  node.github.feedback.items.unshift(comment); node.github.imports = [attentionImport(node)];
  node.followup = { owner: 'hostinet_delivery', sourceHead: node.github.head,
    actionableComment: { head: node.github.head, commentId: comment.id, url: comment.url } };
  return node;
}

test('an optional nit stays on its approved source until it lands', () => {
  const node = attentionNode(16496), pr = node.github, context = client();
  pr.imports = [attentionImport(node, 16542)];
  pr.threads = { complete: true, unresolved: 1, total: 1 };
  const comment = { kind: 'inline', id: 'nit', threadId: 'thread', author: { login: 'reviewer' },
    url: `${node.url}#discussion_r1`, body: 'Mention the reserved thread.', isResolved: false };
  pr.feedback.items.unshift(comment); context.nodeInput = node;
  assert.ok(idsFor(node).includes('author-feedback'));
  const binding = JSON.parse(vm.runInContext('JSON.stringify(attentionDispositionEvidence(nodeInput, "author-feedback"))', context));
  node.followup = { attentionDispositions: [{ reason: 'author-feedback', action: 'batch-cleanup',
    title: 'Queued for cleanup', nextAction: 'Reply on the original thread after the cleanup.', evidence: [comment.url], binding }] };
  assert.deepEqual(idsFor(node), ['author-feedback']);
  context.snapshotInput.workStates[node.id] = { 'waiting-merge': { scope: pr.head, since: null, basis: 'unknown' } };
  const states = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.ok(states['author-feedback']); assert.equal(states['waiting-merge'], undefined);
  pr.status = 'merged';
  assert.ok(!idsFor(node).includes('author-feedback'));
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["author-feedback"]', context), undefined);
});

test('assigned top-level feedback blocks merge attention without rewriting approval', () => {
  const node = assignedCommentNode(), assignment = node.followup.actionableComment;
  delete node.followup.actionableComment;
  assert.deepEqual(idsFor(node), ['maintainer-merge']);
  node.followup.actionableComment = assignment;
  const original = JSON.stringify(node.github);
  assert.deepEqual(idsFor(node), ['author-feedback']);
  const reason = reasonsFor(node)[0];
  assert.equal(reason.owner, 'agent'); assert.match(reason.detail, /hostinet_delivery/);
  assert.ok(reason.detail.includes(assignment.url));
  const context = client(); context.nodeInput = node;
  context.snapshotInput.workStates[node.id] = { 'waiting-merge': { scope: node.github.head, since: null, basis: 'unknown' } };
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["waiting-merge"]', context), undefined);
  assert.ok(context.snapshotInput.workStates[node.id]['waiting-merge']);
  assert.equal(JSON.stringify(node.github), original);
  node.github.head = 'b'.repeat(40); node.followup.sourceHead = node.github.head;
  assert.ok(!idsFor(node).includes('author-feedback'));
  assignment.head = node.github.head;
  assert.ok(idsFor(node).includes('author-feedback'));
  delete node.followup.actionableComment;
  assert.ok(!idsFor(node).includes('author-feedback'));
  for (const mutate of [
    node => { node.github.feedback.items[0].id = 'another-comment'; },
    node => { node.github.feedback.items[0].url += '0'; },
    node => { node.github.feedback.items[0].kind = 'review'; },
    node => { node.github.feedback.items = []; },
    node => { node.github.feedback.complete = false; },
    node => { node.github.revisionChanged = true; },
    node => { node.github.status = 'closed'; },
  ]) {
    const changed = assignedCommentNode(); mutate(changed);
    assert.ok(!idsFor(changed).includes('author-feedback'), mutate.toString());
  }
});

test('assign a standalone review body without a review decision or inline thread', () => {
  const node = assignedCommentNode(), pr = node.github;
  const item = pr.feedback.items[0], assignment = node.followup.actionableComment;
  pr.reviewDecision = pr.githubReviewDecision = null;
  Object.assign(item, { kind: 'review', state: 'COMMENTED', id: 'review-1', url: `${node.url}#pullrequestreview-12` });
  Object.assign(assignment, { kind: item.kind, commentId: item.id, url: item.url });
  assert.ok(idsFor(node).includes('author-feedback'));
  item.state = 'DISMISSED';
  assert.ok(!idsFor(node).includes('author-feedback'));
  item.state = 'COMMENTED'; item.body = '';
  assert.ok(!idsFor(node).includes('author-feedback'));
});

test('actionable comment assignments require an owner and exact PR evidence', () => {
  for (const mutate of [null,
    node => { node.followup.actionableComment = null; },
    node => { node.followup.owner = ''; },
    node => { node.followup.actionableComment.head = 'unknown'; },
    node => { node.followup.actionableComment.commentId = ''; },
    node => { node.followup.actionableComment.url = 'https://github.com/google/gvisor/pull/1#issuecomment-1'; },
    node => { node.type = 'branch'; },
  ]) {
    const context = client(); context.nodeInput = assignedCommentNode();
    context.registryInput = { meta: { repo: 'google/gvisor', owner: 'tamird', updatedAt: '2026-10-13T18:00:00Z' },
      nodes: [context.nodeInput], groups: [], edges: [] };
    if (mutate) {
      mutate(context.nodeInput);
      assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid actionable comment/, mutate.toString());
    } else vm.runInContext('validateRegistry(registryInput)', context);
  }
});

test('verified unchanged approval routes imports without rewriting fresh review provenance', () => {
  const node = attentionNode(); node.repo = 'google/gvisor';
  const pr = node.github;
  pr.githubReviewDecision = 'REVIEW_REQUIRED'; pr.reviewDecision = 'REVIEW_REQUIRED';
  pr.reviewRequestsComplete = true; pr.reviewRequests = [];
  pr.feedback.items = [{ kind: 'review', id: 'review-1', state: 'APPROVED', author: { login: 'reviewer', __typename: 'User' },
    submittedAt: '2026-10-09T12:00:00Z', commit: { oid: 'b'.repeat(40) } }];
  node.approvedPatch = { head: pr.head, approvedHead: 'b'.repeat(40), reviewId: 'review-1', reviewer: 'reviewer',
    submittedAt: '2026-10-09T12:00:00Z', verifiedAt: '2026-10-13T10:00:00Z',
    method: 'stable-patch-id', oldPatchId: 'c'.repeat(40), newPatchId: 'c'.repeat(40) };
  pr.labels = ['ready to pull'];
  assert.deepEqual(idsFor(node), ['maintainer-import']);
  pr.imports = [attentionImport(node)];
  assert.deepEqual(idsFor(node), ['maintainer-merge']);
  const context = client(); context.nodeInput = node;
  const original = JSON.stringify(node.github);
  context.snapshotInput.workStates[node.id] = { 'maintainer-review': { scope: pr.head, since: null, basis: 'unknown' } };
  assert.equal(vm.runInContext('effectiveReviewDecision(nodeInput.github)', context), 'REVIEW_REQUIRED');
  assert.equal(vm.runInContext('reviewInfo(nodeInput.github, nodeInput).text', context), 'Approved patch · rebased');
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["maintainer-review"]', context), undefined);
  assert.equal(JSON.stringify(node.github), original);
  context.snapshotInput.workStates[node.id] = { review: { scope: pr.head, since: null, basis: 'unknown' } };
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["maintainer-review"]', context), undefined);
  pr.statusChanged = true;
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["maintainer-review"]', context), undefined);
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["waiting-merge"]', context), undefined);
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["awaiting-import"]', context), undefined);
  delete pr.statusChanged;
  pr.feedback.items.push({ kind: 'comment', author: { login: 'tamird' }, createdAt: '2026-10-13T11:00:00Z', body: 'Please review the rebase.' });
  assert.deepEqual(idsFor(node), ['maintainer-merge']);
  const checkRejected = changed => {
    const c = client(); c.nodeInput = changed;
    assert.equal(vm.runInContext('approvedPatch(nodeInput)', c), null);
  };
  const gated = structuredClone(node);
  gated.repo = 'buildbuddy-io/buildbuddy'; gated.github.repo = gated.repo;
  gated.github.checks = { complete: true, total: 1, state: 'ERROR', contexts: [
    { kind: 'status', name: 'linux', state: 'ERROR', description: 'Check requires approving review', url: 'https://app.buildbuddy.io' }] };
  const gateContext = client(); gateContext.nodeInput = gated;
  gateContext.snapshotInput.workStates[node.id] = { 'maintainer-review': { scope: pr.head, since: null, basis: 'unknown', qualifier: 'BuildBuddy requires approving review before these checks run' } };
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["maintainer-review"].qualifier', gateContext), 'BuildBuddy requires approving review before these checks run');
  for (const change of [{ head: 'd'.repeat(40) }, { githubReviewDecision: 'CHANGES_REQUESTED' },
    { reviewsComplete: false }, { threads: { complete: true, unresolved: 1 } }, { reviewRequests: [{ login: 'reviewer' }] }])
    checkRejected({ ...node, github: { ...pr, ...change } });
  for (const change of [{ head: 'd'.repeat(40) }, { reviewId: 'different' }, { reviewer: 'other' },
    { submittedAt: '2026-10-10T12:00:00Z' }, { newPatchId: 'd'.repeat(40) }, { verifiedAt: 'not-a-time' }])
    checkRejected({ ...node, approvedPatch: { ...node.approvedPatch, ...change } });
  for (const association of [null, 'd'.repeat(40)]) {
    const changed = structuredClone(node); changed.github.feedback.items[0].commit.oid = association; checkRejected(changed);
  }
  const edited = structuredClone(node); edited.github.feedback.items[0].updatedAt = '2026-10-13T11:00:00Z'; checkRejected(edited);
  for (const state of ['DISMISSED', 'CHANGES_REQUESTED']) {
    const changed = structuredClone(node); changed.github.feedback.items[0].state = state; checkRejected(changed);
  }
  const changed = structuredClone(node);
  changed.github.feedback.items.push({ kind: 'comment', author: { login: 'reviewer' }, createdAt: '2026-10-13T11:00:00Z', body: 'Please hold this.' });
  checkRejected(changed);
  context.registryInput = { meta: { repo: 'google/gvisor', owner: 'tamird', updatedAt: '2026-10-13T12:00:00Z' }, nodes: [node], edges: [], groups: [] };
  vm.runInContext('validateRegistry(registryInput)', context);
  for (const item of [pr, ...pr.imports]) item.checkedAt = '2026-10-13T09:00:00Z';
  context.snapshotInput.registryDate = context.registryInput.meta.updatedAt;
  context.snapshotInput.prs = [pr];
  for (const state of ['awaiting-import', 'waiting-merge']) {
    const record = { scope: pr.head, basis: 'observed', since: node.approvedPatch.verifiedAt, observedAt: node.approvedPatch.verifiedAt };
    context.snapshotInput.workStates[node.id] = { [state]: record };
    vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context);
    record.observedAt = '2026-10-13T10:01:00Z';
    assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid state observation/);
    record.observedAt = node.approvedPatch.verifiedAt;
    context.snapshotInput.workStates[node.id] = { 'checks-pending': record };
    assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid state observation/);
    context.snapshotInput.workStates[node.id] = { [state]: record };
    pr.reviewsComplete = false;
    assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid state observation/);
    pr.reviewsComplete = true;
  }
  node.approvedPatch.newPatchId = 'd'.repeat(40);
  assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid approved patch equivalence/);
});

test('Copybara failures remain import attention without a public validation failure', () => {
  const node = attentionNode();
  node.github.checks.contexts.push(serviceStatus('import/copybara', 'ERROR'));
  node.github.checks.total = 2; node.github.checks.state = 'FAILURE';
  assert.deepEqual(idsFor(node), ['maintainer-import-failed']);
  const context = client(); context.nodeInput = node;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).text', context), 'Passed · import issue');
  assert.equal(vm.runInContext('failureSources(nodeInput).length', context), 0);
  assert.equal(node.github.checks.contexts[1].state, 'ERROR');
  context.snapshotInput.workStates[node.id] = { failing: { scope: `1:${node.github.head}`, basis: 'unknown', since: null } };
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput).failing', context), undefined);
  node.github.checks.complete = false;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).tone', context), 'bad');
  assert.ok(vm.runInContext('stateRecords(snapshotInput, nodeInput).failing', context));
  assert.deepEqual(idsFor(node), ['agent-refresh', 'maintainer-import-failed']);
  node.github.checks.complete = true;
  node.github.checks.contexts[0].state = 'FAILURE';
  assert.ok(idsFor(node).includes('author-public-checks'));
  assert.ok(idsFor(node).includes('maintainer-import-failed'));
  node.github.checks.contexts[0].state = 'SUCCESS';
  const imported = attentionImport(node);
  imported.checks = { complete: true, total: 1, state: 'FAILURE', contexts: [serviceStatus('generate', 'FAILURE')] };
  node.github.imports = [imported];
  assert.ok(idsFor(node).includes('maintainer-import-checks'));
  assert.equal(reasonsFor(node).find(reason => reason.id === 'maintainer-import-checks').owner, 'agent');
  imported.checks.contexts = [serviceStatus('feedback/copybara', 'ERROR'), serviceStatus('generate', 'SUCCESS')];
  imported.checks.total = 2;
  assert.ok(!idsFor(node).includes('maintainer-import-checks'));
  assert.ok(idsFor(node).includes('maintainer-internal-feedback'));
});

test('an approved source routes readable export lint to the agent and private Buildkite logs to maintainers', () => {
  const node = attentionNode(15368), pr = node.github, exported = attentionImport(node, 17430);
  pr.repo = exported.repo = 'google/gvisor';
  exported.checks = { complete: true, total: 1, state: 'FAILURE', contexts: [
    { ...serviceStatus('lint', 'FAILURE'), kind: 'check-run', id: 'CR_kwDOB9IlXs8AAAAeT8W9-A',
      url: 'https://github.com/google/gvisor/actions/runs/42918605079/job/130187378168' },
  ] };
  pr.imports = [exported];
  const context = client(); context.nodeInput = node;
  const primary = () => vm.runInContext('primaryAttention(attentionReasons(nodeInput, "tamird"))', context);
  assert.equal(primary().owner, 'agent');
  assert.match(primary().detail, /Import #17430: lint: FAILURE/);
  const internal = { ...serviceStatus('buildkite/internal', 'FAILURE'), url: 'https://buildkite.com/gvisor/internal/builds/36116' };
  exported.checks.contexts.push(internal);
  exported.checks.total++;
  assert.equal(primary().owner, 'agent');
  assert.doesNotMatch(primary().detail, /buildkite\/internal/);
  assert.equal(reasonsFor(node).find(r => r.id === 'maintainer-internal-feedback').owner, 'maintainer');
  exported.checks.contexts = [internal]; exported.checks.total = 1;
  assert.equal(primary().id, 'maintainer-internal-feedback');
  assert.ok(!idsFor(node).includes('maintainer-import-checks'));
  pr.imports = []; pr.checks = exported.checks;
  assert.equal(primary().id, 'maintainer-internal-feedback');
  assert.ok(!idsFor(node).includes('agent-refresh'));
  assert.ok(!idsFor(node).includes('author-public-checks'));
});

test('internal import success and opaque feedback failure remain distinct from public checks', () => {
  const node = attentionNode(16097), context = client();
  node.github.checks.contexts.push(serviceStatus('import/copybara', 'SUCCESS'), serviceStatus('feedback/copybara', 'SUCCESS'));
  node.github.checks.total = 3;
  context.nodeInput = node;
  assert.equal(vm.runInContext('STATE_LABELS["awaiting-import"]', context), 'Awaiting public export');
  assert.equal(reasonsFor(node)[0].title, 'Waiting for public export');
  assert.match(reasonsFor(node)[0].detail, /successful internal import/);
  node.github.checks.contexts[2].state = 'FAILURE';
  node.github.checks.state = 'FAILURE';
  assert.equal(reasonsFor(node)[0].id, 'maintainer-internal-feedback');
  assert.match(reasonsFor(node)[0].detail, /No public log URL.*internal diagnostics/);
  assert.ok(!idsFor(node).includes('author-public-checks'));
  node.github.checks.contexts[0].state = 'FAILURE';
  assert.equal(reasonsFor(node)[0].id, 'author-public-checks');
});

test('attention assigns simultaneous public and internal failures to their actual owners', () => {
  const node = attentionNode();
  node.github.checks = { complete: true, total: 2, state: 'FAILURE', contexts: [serviceStatus('import/copybara', 'ERROR'), serviceStatus('gazelle', 'FAILURE')] };
  assert.ok(idsFor(node).includes('author-public-checks'));
  assert.ok(idsFor(node).includes('maintainer-import-failed'));
  node.github.checks.contexts = [serviceStatus('import/copybara', 'SUCCESS'), serviceStatus('feedback/copybara', 'FAILURE')];
  assert.ok(!idsFor(node).includes('author-public-checks'));
  assert.ok(idsFor(node).includes('maintainer-internal-feedback'));
  const imported = attentionImport(node); imported.checks = { complete: true, total: 1, state: 'FAILURE', contexts: [{ ...serviceStatus('buildkite/pipeline', 'FAILURE'), url: 'https://buildkite.com/gvisor/pipeline/builds/50515' }] }; node.github.imports = [imported];
  assert.ok(!idsFor(node).includes('maintainer-internal-feedback'));
  assert.ok(idsFor(node).includes('maintainer-import-checks'));
  assert.equal(reasonsFor(node).find(reason => reason.id === 'maintainer-import-checks').owner, 'agent');
  assert.match(reasonsFor(node).find(reason => reason.id === 'maintainer-import-checks').detail, /Source feedback\/copybara: FAILURE/);
  assert.ok(!idsFor(node).some(id => id === 'maintainer-merge'));
  imported.checks.contexts[0].url = null;
  assert.ok(!idsFor(node).includes('maintainer-internal-feedback'));
  assert.ok(idsFor(node).includes('maintainer-import-checks'));
  assert.match(reasonsFor(node).find(reason => reason.id === 'maintainer-import-checks').detail, /direct link not recorded/);
  imported.checks.contexts = []; imported.checks.complete = false;
  assert.ok(!idsFor(node).includes('maintainer-internal-feedback'));
  assert.ok(idsFor(node).includes('maintainer-import-checks'));
  assert.match(reasonsFor(node).find(reason => reason.id === 'maintainer-import-checks').detail, /refresh and investigate/);
});

test('only gVisor First Pass statuses are advisory in source and import filters', () => {
  const node = attentionNode(16522);
  node.repo = node.github.repo = 'google/gvisor';
  const firstPass = { ...serviceStatus('buildkite/first-pass', 'FAILURE'),
    description: 'Build #588 failed', url: 'https://buildkite.com/gvisor/first-pass/builds/588' };
  const lint = { name: 'lint', kind: 'check-run', state: 'SUCCESS' };
  node.github.checks = { complete: true, total: 2, state: 'FAILURE', contexts: [firstPass, lint] };
  const context = client(); context.nodeInput = node;
  const inspect = expression => vm.runInContext(expression, context);
  for (const state of ['FAILURE', 'ERROR', 'PENDING', 'SUCCESS']) {
    firstPass.state = node.github.checks.state = state;
    assert.ok(!idsFor(node).includes('author-public-checks'));
    assert.ok(!idsFor(node).includes('maintainer-ci-canceled'));
    assert.equal(inspect('checkInfo(nodeInput.github).passed'), true);
    assert.equal(inspect('checksPassed(nodeInput.github)'), true);
    assert.equal(inspect('failureSources(nodeInput).length'), 0);
  }
  firstPass.state = node.github.checks.state = 'FAILURE';
  const imported = attentionImport(node); imported.repo = 'google/gvisor';
  imported.checks = structuredClone(node.github.checks); node.github.imports = [imported];
  assert.ok(!idsFor(node).includes('maintainer-import-checks'));
  const variants = [structuredClone(node.github)];
  for (const change of [{ repo: 'other/gvisor' }, { repo: undefined }]) {
    variants.push({ ...structuredClone(node.github), ...change });
  }
  for (const change of [{ name: 'buildkite/pipeline' }, { kind: 'check-run' }, { name: 'buildkite/first-pass-extra' }]) {
    const pr = structuredClone(node.github); Object.assign(pr.checks.contexts[0], change); variants.push(pr);
  }
  for (const pr of variants) {
    context.prInput = pr;
    const python = JSON.parse(execFileSync('python3', ['-B', '-c',
      'import json,sys; from work_states import check_states, checks_passed; p=json.load(sys.stdin); print(json.dumps([sorted(check_states(p)),checks_passed(p)]))'],
      { input: JSON.stringify(pr), encoding: 'utf8' }));
    assert.deepEqual(JSON.parse(inspect('JSON.stringify([[...codeCheckStates(prInput)].sort(),checksPassed(prInput)])')), python);
    assert.equal(python[1], pr === variants[0]);
  }
  lint.state = 'FAILURE';
  assert.ok(idsFor(node).includes('author-public-checks'));
  assert.match(reasonsFor(node).find(reason => reason.id === 'author-public-checks').detail, /lint: FAILURE/);
  assert.doesNotMatch(reasonsFor(node).find(reason => reason.id === 'author-public-checks').detail, /first-pass/);
  imported.checks.contexts[1].state = 'FAILURE';
  assert.ok(idsFor(node).includes('maintainer-import-checks'));
  lint.state = 'PENDING';
  assert.equal(inspect('checkInfo(nodeInput.github).text'), 'Pending');
  lint.state = 'SKIPPED';
  assert.equal(inspect('checkInfo(nodeInput.github).passed'), false);
  assert.equal(inspect('checksPassed(nodeInput.github)'), false);
  node.github.checks = { complete: true, total: 1, state: 'SUCCESS', contexts: [{ ...firstPass, state: 'SUCCESS' }] };
  assert.equal(inspect('checkInfo(nodeInput.github).text'), 'Advisory');
  assert.equal(inspect('checkInfo(nodeInput.github).passed'), false);
  assert.equal(inspect('checksPassed(nodeInput.github)'), false);
});

test('canceled Buildkite runs remain distinct from CI configuration and failed tests; other failures still need diagnosis', () => {
  const node = attentionNode(16374), imported = attentionImport(node, 16470);
  node.github.imports = [imported];
  const canceled = { ...serviceStatus('buildkite/pipeline', 'FAILURE'),
    description: 'Build #50 canceled by Ryan El Kochta', url: 'https://buildkite.com/gvisor/pipeline/builds/50' };
  imported.checks = { complete: true, state: 'FAILURE', total: 1, contexts: [canceled] };
  assert.match(reasonsFor(node).find(reason => reason.id === 'maintainer-ci-canceled').detail, /Import #16470: Build #50 canceled/);
  assert.ok(!idsFor(node).includes('maintainer-import-checks'));
  assert.ok(!idsFor(node).includes('maintainer-merge'));
  node.github.checks.contexts.push(serviceStatus('feedback/copybara', 'FAILURE'));
  node.github.checks.total++;
  node.github.checks.state = 'FAILURE';
  assert.ok(idsFor(node).includes('maintainer-internal-feedback'));
  assert.ok(idsFor(node).includes('maintainer-ci-canceled'));
  imported.checks.contexts.push(serviceStatus('generate', 'FAILURE'));
  imported.checks.total++;
  const failed = reasonsFor(node).find(reason => reason.id === 'maintainer-import-checks').detail;
  assert.match(failed, /generate: FAILURE/);
  assert.doesNotMatch(failed, /buildkite\/pipeline/);

  const context = client(); context.nodeInput = node;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github.imports[0]).text', context), 'Failure');
  imported.checks.contexts.pop(); imported.checks.total--;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github.imports[0]).text', context), 'Canceled');
  assert.equal(vm.runInContext('checkInfo(nodeInput.github.imports[0]).passed', context), false);
  assert.equal(vm.runInContext('failureSources(nodeInput).length', context), 0);
  node.github.mergeable = 'CONFLICTING';
  assert.equal(reasonsFor(node)[0].id, 'author-conflicts');
  assert.equal(imported.mergeable, 'MERGEABLE');
  node.github.mergeable = 'MERGEABLE';

  node.github.imports = [];
  node.github.checks = { complete: true, state: 'FAILURE', total: 1, contexts: [canceled] };
  assert.match(reasonsFor(node).find(reason => reason.id === 'maintainer-ci-canceled').detail, /Source #16374/);
  assert.ok(!idsFor(node).includes('author-public-checks'));
  canceled.url = 'https://buildkite.com/gvisor/pipeline/builds/51';
  assert.ok(idsFor(node).includes('author-public-checks'));
  canceled.url = 'https://buildkite.com/gvisor/pipeline/builds/50';
  canceled.description = 'Build #50 failed (33 minutes, 41 seconds)';
  assert.ok(idsFor(node).includes('author-public-checks'));
  assert.ok(!idsFor(node).includes('maintainer-ci-canceled'));
});

test('a canceled Actions check names the job without reporting a source failure', () => {
  const node = attentionNode(17050);
  const canceled = { kind: 'check-run', name: 'gazelle', state: 'CANCELLED',
    url: 'https://github.com/google/gvisor/actions/runs/42095485329/job/127484266262' };
  node.github.checks = { complete: true, state: 'FAILURE', total: 1, contexts: [canceled] };
  const detail = reasonsFor(node).find(reason => reason.id === 'maintainer-ci-canceled').detail;
  assert.ok(detail.includes('gazelle was canceled') && detail.includes(canceled.url));
  assert.ok(!idsFor(node).includes('author-public-checks'));
  const context = client(); context.nodeInput = node;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).text', context), 'Canceled');
  assert.equal(vm.runInContext('checksPassed(nodeInput.github)', context), false);
  canceled.state = 'TIMED_OUT';
  assert.ok(idsFor(node).includes('author-public-checks'));
  canceled.state = 'CANCELLED';
  node.github.checks.contexts.push({kind: 'check-run', name: 'lint', state: 'FAILURE'});
  node.github.checks.total++;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).text', context), 'Failure');
  assert.equal(vm.runInContext('failedValidationChecks(nodeInput.github).map(check => check.name).join()', context), 'lint');
});

function deniedImportRetry() {
  const node = attentionNode(15333), imported = attentionImport(node, 15339);
  node.repo = 'google/gvisor';
  node.ciRecovery = { kind: 'dependency-download-retry-denied', sourceHead: node.github.head,
    importNumber: imported.number, importHead: imported.head, workflowRun: 38434851950, job: 115426066833,
    jobURL: 'https://github.com/google/gvisor/actions/runs/38434851950/job/115426066833',
    checkId: 'check-1', checkName: 'generate', statuses: [{ id: 'status-1', name: 'go tests' }],
    httpStatus: 403, observedAt: '2026-10-13T17:35:00Z' };
  imported.checks = { complete: true, state: 'FAILURE', total: 2, contexts: [
    { id: 'check-1', name: 'generate', kind: 'check-run', appSlug: 'github-actions', state: 'FAILURE', purpose: 'validation', url: node.ciRecovery.jobURL },
    { ...serviceStatus('go tests', 'FAILURE'), id: 'status-1' },
  ] };
  node.github.imports = [imported];
  return node;
}

test('closed exports retain unresolved public failures without reviving canceled or superseded runs', () => {
  const node = attentionNode(16382), imported = attentionImport(node, 16385);
  imported.status = 'closed'; node.github.imports = [imported];
  node.github.checks.contexts.push(serviceStatus('feedback/copybara', 'FAILURE'));
  node.github.checks.total++; node.github.checks.state = 'FAILURE';
  imported.checks = { complete: true, state: 'FAILURE', total: 1, contexts: [{
    ...serviceStatus('buildkite/pipeline', 'FAILURE'), description: 'Build #56 canceled by Ryan El Kochta',
    url: 'https://buildkite.com/gvisor/pipeline/builds/56',
  }] };
  assert.deepEqual(idsFor(node), ['maintainer-reimport', 'maintainer-internal-feedback']);
  assert.match(reasonsFor(node)[0].detail, /#16385 closed without merging/);
  imported.checks.contexts[0].description = 'Build #56 failed';
  assert.equal(reasonsFor(node)[0].id, 'maintainer-import-checks');
  const context = client(); context.nodeInput = node;
  assert.equal(vm.runInContext('failureSources(nodeInput)[0].number', context), 16385);
  const replacement = attentionImport(node, 16520); node.github.imports.push(replacement);
  assert.ok(!idsFor(node).includes('maintainer-import-checks'));
  assert.equal(vm.runInContext('failureSources(nodeInput).length', context), 0);
  replacement.status = 'merged';
  assert.ok(!idsFor(node).includes('maintainer-import-checks'));
  assert.equal(reasonsFor(node)[0].id, 'maintainer-import-landed');
});

test('a bound infrastructure diagnosis names the retry and expires on new failure evidence', () => {
  const context = triagedContext(), node = context.nodesInput.find(node => node.number === 15499);
  const disposition = node.followup.attentionDispositions[0];
  disposition.action = 'ci-infrastructure-retry'; context.nodeInput = node;
  vm.runInContext('validateRegistry(registryInput)', context);
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird").map(reason => reason.id))', context)), ['maintainer-ci-infrastructure']);
  const text = vm.runInContext('attentionText(attentionGroups([nodeInput], "tamird"), registryInput.meta.updatedAt)', context);
  assert.match(text, /CI infrastructure retry/); assert.doesNotMatch(text, /Awaiting maintainer follow-up/);
  disposition.action = 'guess-from-description';
  assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid attention disposition/);
  disposition.action = 'ci-infrastructure-retry';
  node.github.imports[0].checks.contexts.find(check => check.state === 'FAILURE').id = 'new-failure';
  assert.equal(vm.runInContext('attentionReasons(nodeInput, "tamird")[0].id', context), 'maintainer-import-checks');
});

test('source infrastructure dispositions bind the head and failed checks without rewriting failures', () => {
  const context = client(), node = attentionNode(17838);
  node.repo = 'google/gvisor'; node.head = node.github.head;
  node.github.checks = { complete: true, state: 'FAILURE', total: 2, contexts: [
    { ...serviceStatus('buildkite/first-pass/pr', 'FAILURE'), id: 'admission', url: 'https://buildkite.com/gvisor/first-pass/builds/2166' },
    { id: 'export', name: 'generate', kind: 'check-run', purpose: 'validation', state: 'IN_PROGRESS' },
  ] };
  context.nodeInput = node;
  node.followup = { attentionDispositions: [{ reason: 'author-public-checks', action: 'ci-infrastructure-retry',
    title: 'Provider quota before execution', nextAction: 'Recheck evidenced admission recovery; do not rerun automatically.',
    evidence: ['https://buildkite.com/gvisor/first-pass/builds/2166'],
    binding: vm.runInContext('attentionDispositionEvidence(nodeInput, "author-public-checks")', context) }] };
  context.registryInput = { ...context.registryInput, nodes: [node], groups: [], edges: [] };
  vm.runInContext('validateRegistry(registryInput)', context);
  const raw = JSON.stringify(node.github), reason = reasonsFor(node).find(item => item.id === 'maintainer-ci-infrastructure');
  assert.equal(reason.title, 'CI infrastructure retry');
  assert.match(reason.detail, /do not rerun automatically/);
  assert.ok(!idsFor(node).includes('author-public-checks'));
  assert.equal(JSON.stringify(node.github), raw);
  node.github.checks.contexts[1].state = 'SUCCESS';
  assert.ok(idsFor(node).includes('maintainer-ci-infrastructure'));
  const feedback = { kind: 'comment', id: 'new-comment', url: `${node.url}#issuecomment-1`, body: 'Please fix the new source issue.',
    author: { login: 'reviewer', __typename: 'User' }, updatedAt: '2026-10-13T10:00:00Z' };
  node.github.feedback.items.push(feedback);
  node.followup.owner = 'root';
  node.followup.actionableComment = { head: node.github.head, commentId: feedback.id, url: feedback.url };
  vm.runInContext('validateRegistry(registryInput)', context);
  assert.ok(idsFor(node).includes('author-feedback'));
  assert.ok(idsFor(node).includes('maintainer-ci-infrastructure'));
  for (const mutate of [
    other => { other.head = other.github.head = 'b'.repeat(40); },
    other => { other.github.checks.contexts[0].id = 'new-admission'; },
    other => { other.github.checks.contexts.push({ ...serviceStatus('lint', 'FAILURE'), id: 'new-failure', url: 'https://example.com/lint' }); other.github.checks.total++; },
  ]) {
    const other = structuredClone(node); mutate(other);
    assert.ok(idsFor(other).includes('author-public-checks'), mutate.toString());
    assert.ok(!idsFor(other).includes('maintainer-ci-infrastructure'), mutate.toString());
  }
});

function sourceAuthenticationFailure() {
  const node = attentionNode(13849);
  node.repo = 'buildbuddy-io/buildbuddy'; node.id = 'pr:buildbuddy-io/buildbuddy:13849';
  node.url = 'https://github.com/buildbuddy-io/buildbuddy/pull/13849';
  node.ciRecovery = { kind: 'source-check-authentication', reason: 'missing-api-key', sourceHead: node.github.head,
    observedAt: '2026-10-13T17:35:00Z', checks: [{ id: 'source-check', name: 'build', workflowRun: 39303727616,
      job: 118523915013, jobURL: 'https://github.com/buildbuddy-io/buildbuddy/actions/runs/39303727616/job/118523915013' },
      { id: 'push-source-check', name: 'build', workflowRun: 39303727617,
        job: 118523915014, jobURL: 'https://github.com/buildbuddy-io/buildbuddy/actions/runs/39303727617/job/118523915014' }] };
  node.github.checks = { complete: true, state: 'FAILURE', total: 2, contexts: node.ciRecovery.checks.map(signal => (
    { id: signal.id, name: signal.name, kind: 'check-run', appSlug: 'github-actions', state: 'FAILURE', purpose: 'validation', url: signal.jobURL }
  )) };
  return node;
}

test('proven same-name source authentication failures are maintainer work without hiding unrelated source failures', () => {
  const node = sourceAuthenticationFailure();
  const reason = reasonsFor(node).find(reason => reason.id === 'maintainer-ci-retry');
  assert.equal(reason.owner, 'maintainer'); assert.equal(reason.title, 'Maintainer CI configuration');
  assert.match(reason.detail, /missing API key/);
  assert.ok(!idsFor(node).includes('author-public-checks'));
  assert.ok(reasonsFor(node).every(reason => reason.owner !== 'agent'));
  assert.equal(node.github.checks.state, 'FAILURE');
  node.github.checks.contexts.push({ ...serviceStatus('lint', 'FAILURE'), id: 'uninspected' }); node.github.checks.total++;
  assert.ok(idsFor(node).includes('maintainer-ci-retry'));
  assert.match(reasonsFor(node).find(reason => reason.id === 'author-public-checks').detail, /lint/);
});

test('source authentication recovery expires when its head or check evidence changes', () => {
  const mutations = [
    node => { node.github.head = 'c'.repeat(40); },
    node => { node.github.checks.contexts[0].id = 'new-job'; },
    node => { delete node.github.checks.contexts[0].id; },
    node => { node.github.checks.contexts[0].name = 'renamed'; },
    node => { node.github.checks.contexts.pop(); node.github.checks.total--; },
    node => { node.github.checks.contexts[0].url += '?different'; },
    node => { node.github.checks.contexts[0].appSlug = 'another-app'; },
    node => { node.github.checks.complete = false; },
    node => { node.github.checks.contexts.push({ ...node.github.checks.contexts[0], id: 'new-job', state: 'IN_PROGRESS' }); node.github.checks.total++; },
  ];
  for (const mutate of mutations) {
    const node = sourceAuthenticationFailure(); mutate(node);
    assert.ok(!idsFor(node).includes('maintainer-ci-retry'), mutate.toString());
    assert.ok(idsFor(node).includes('author-public-checks'), mutate.toString());
  }
  const node = sourceAuthenticationFailure(); node.github.checks.contexts[0].state = 'SUCCESS';
  assert.ok(!idsFor(node).includes('maintainer-ci-retry'));
  delete node.ciRecovery; node.github.checks.contexts[0].state = 'FAILURE'; node.summary = 'Missing API key';
  assert.ok(idsFor(node).includes('author-public-checks'));
});

test('source authentication schema requires known repository and unique exact job identities', () => {
  const mutations = [
    node => { node.ciRecovery.kind = 'unknown'; },
    node => { node.ciRecovery.reason = 'source defect'; },
    node => { node.ciRecovery.sourceHead = 'unknown'; },
    node => { node.ciRecovery.observedAt = '2027-01-01T00:00:00Z'; },
    node => { node.ciRecovery.checks = []; },
    node => { node.ciRecovery.checks[0].jobURL = 'https://example.com/log'; },
    node => { node.ciRecovery.checks.push({ ...node.ciRecovery.checks[0] }); },
  ];
  for (const mutate of [null, ...mutations]) {
    const context = client(); context.nodeInput = sourceAuthenticationFailure();
    context.registryInput = { meta: { repo: 'google/gvisor', owner: 'tamird', updatedAt: '2026-10-13T18:00:00Z',
      repositories: { 'google/gvisor': 'copybara', 'buildbuddy-io/buildbuddy': 'none' } }, nodes: [context.nodeInput], groups: [], edges: [] };
    if (mutate) {
      mutate(context.nodeInput);
      assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid CI recovery/, mutate.toString());
    } else vm.runInContext('validateRegistry(registryInput)', context);
  }
});

test('denied exact import retry is maintainer work while unrelated failures stay agent work', () => {
  const node = deniedImportRetry();
  assert.ok(idsFor(node).includes('maintainer-ci-retry'));
  assert.ok(!idsFor(node).includes('maintainer-import-checks'));
  assert.ok(!idsFor(node).includes('maintainer-internal-feedback'));
  assert.equal(reasonsFor(node).find(reason => reason.id === 'maintainer-ci-retry').owner, 'maintainer');
  assert.match(reasonsFor(node).find(reason => reason.id === 'maintainer-ci-retry').detail, /HTTP 403/);
  assert.equal(node.github.imports[0].checks.state, 'FAILURE');
  node.github.checks = { complete: true, total: 1, state: 'FAILURE', contexts: [serviceStatus('feedback/copybara', 'FAILURE')] };
  assert.ok(idsFor(node).includes('maintainer-internal-feedback'));
  assert.ok(!idsFor(node).includes('maintainer-import-checks'));
  node.github.imports[0].checks.contexts.push({ ...serviceStatus('buildkite/pipeline', 'FAILURE'), id: 'another-status' });
  node.github.imports[0].checks.total++;
  assert.ok(idsFor(node).includes('maintainer-import-checks'));
  assert.ok(idsFor(node).includes('maintainer-ci-retry'));
  assert.match(reasonsFor(node).find(reason => reason.id === 'maintainer-import-checks').detail, /buildkite\/pipeline/);
});

test('retry recovery expires on changed heads, missing identities, or superseding checks', () => {
  const mutations = [
    node => { node.github.head = 'c'.repeat(40); node.github.imports[0].sourceHead = node.github.head; },
    node => { node.github.imports[0].head = 'c'.repeat(40); },
    node => { node.github.imports[0].checks.contexts[0].id = 'new-job'; },
    node => { node.github.imports[0].checks.contexts[0].state = 'SUCCESS'; },
    node => { node.github.imports[0].checks.contexts[1].id = 'new-status'; },
    node => { delete node.github.imports[0].checks.contexts[0].id; },
    node => { node.github.imports[0].checks.complete = false; },
    node => { node.github.imports[0].checks.contexts.push({ ...node.github.imports[0].checks.contexts[0], id: 'new-job', state: 'IN_PROGRESS' }); node.github.imports[0].checks.total++; },
  ];
  for (const mutate of mutations) {
    const node = deniedImportRetry(); mutate(node);
    assert.ok(!idsFor(node).includes('maintainer-ci-retry'), mutate.toString());
    assert.ok(idsFor(node).includes('maintainer-import-checks'), mutate.toString());
  }
  const node = deniedImportRetry(); delete node.ciRecovery;
  node.summary = 'Retry failed with HTTP 403';
  assert.ok(idsFor(node).includes('maintainer-import-checks'));
  assert.ok(!idsFor(node).includes('maintainer-ci-retry'));
});

test('CI recovery schema binds public job and exact identities without rejecting older snapshots', () => {
  const context = client(); context.nodeInput = deniedImportRetry();
  context.registryInput = { meta: { repo: 'google/gvisor', owner: 'tamird', updatedAt: '2026-10-13T18:00:00Z' }, nodes: [context.nodeInput], groups: [], edges: [] };
  vm.runInContext('validateRegistry(registryInput)', context);
  context.nodeInput.ciRecovery.jobURL = 'https://example.com/job/115426066833';
  assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid CI recovery/);
  context.nodeInput.ciRecovery.jobURL = 'https://github.com/google/gvisor/actions/runs/38434851950/job/115426066833';
  context.nodeInput.ciRecovery.statuses.push({ id: 'status-1', name: 'another status' });
  assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid CI recovery/);
  const legacy = client(); legacy.nodeInput = attentionNode(); legacy.nodeInput.github.checkedAt = legacy.snapshotInput.checkedAt;
  legacy.snapshotInput.prs = [legacy.nodeInput.github];
  vm.runInContext('validateSnapshot(snapshotInput, registryInput)', legacy);
});

test('agent work, contributor decisions and maintainer blockers have distinct owners', () => {
  const node = attentionNode(); node.github.mergeable = 'CONFLICTING';
  node.github.checks = { complete: true, total: 2, state: 'FAILURE', contexts: [serviceStatus('gazelle', 'FAILURE'), serviceStatus('import/copybara', 'ERROR')] };
  node.github.threads = { complete: true, total: 1, unresolved: 1 };
  node.github.feedback.items = [{ kind: 'inline', threadId: 'thread', isResolved: false, author: { login: 'reviewer' }, createdAt: '2026-10-13T09:10:00Z' }];
  node.contributorReview = { status: 'pending', kind: 'amendment', head: 'c'.repeat(40), baseHead: node.github.head };
  node.workStates['contributor-review'] = { scope: 'c'.repeat(40) };
  const owners = Object.fromEntries(reasonsFor(node).map(reason => [reason.id, reason.owner]));
  assert.equal(owners['author-conflicts'], 'agent'); assert.equal(owners['author-public-checks'], 'agent'); assert.equal(owners['author-feedback'], 'agent');
  assert.equal(owners['review-changes'], 'user'); assert.equal(owners['maintainer-import-failed'], 'maintainer');
  assert.deepEqual(reasonsFor(node).filter(reason => reason.owner === 'user').map(reason => reason.id), ['review-changes']);
  const branch = { type: 'branch', head: 'c'.repeat(40), contributorChangesRequested: { head: 'c'.repeat(40) }, workStates: {} };
  assert.deepEqual(reasonsFor(branch).map(reason => reason.owner), ['agent']);
  const context = client();
  assert.equal(vm.runInContext('ATTENTION_OWNERS.agent', context), 'Agent work');
  assert.equal(vm.runInContext('ATTENTION_OWNERS.user', context), 'Needs your attention');
});

test('owned branch work routes to the agent without inventing a contributor decision', () => {
  const head = 'c'.repeat(40), node = { id: 'branch:cookie', type: 'branch', repo: 'tamird/gvisor',
    status: 'Agent work', head, followup: { owner: 'root', sourceHead: head,
      nextAction: 'Correct timestamp parity and execute the omitted e2e owner.' } };
  const context = client(); context.nodeInput = node;
  context.snapshotInput.workStates[node.id] = { 'contributor-review': { scope: head, basis: 'unknown', since: null } };
  node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.equal(node.workStates['contributor-review'], undefined);
  const reasons = reasonsFor(node);
  assert.deepEqual(reasons.map(reason => [reason.id, reason.owner]), [['agent-branch-work', 'agent']]);
  assert.match(reasons[0].detail, /root: Correct timestamp parity/);
  assert.equal(vm.runInContext('attentionGroups([nodeInput], "tamird")[0].id', context), 'agent-branch-work');
  for (const mutate of [
    item => { item.followup.sourceHead = 'd'.repeat(40); },
    item => { item.head = item.followup.sourceHead = 'unknown'; },
    item => { item.followup.owner = ''; },
    item => { item.followup.nextAction = ''; },
    item => { item.repo = 'someone/gvisor'; },
    item => { item.status = 'Prepared proposal'; },
  ]) {
    const stale = structuredClone(node); mutate(stale);
    assert.ok(!reasonsFor(stale).some(reason => reason.id === 'agent-branch-work'));
  }
});

test('landed prerequisites route an exact approved revision to agent delivery', () => {
  const c = client(), head = 'c'.repeat(40);
  c.node = { type: 'branch', repo: 'tamird/gvisor', status: 'Approved; waiting', head,
    followup: { sourceHead: head, deliveryAfter: { head, pullRequests: ['pr:1', 'pr:2'] } } };
  c.parents = [1, 2].map(number => ({ id: `pr:${number}`, type: 'pr',
    github: { status: 'merged', mergedAt: '2026-12-08T00:00:00Z' } }));
  vm.runInContext('model = { nodes: parents }', c);
  const actions = () => Array.from(vm.runInContext('attentionReasons(node, "tamird")', c), reason => reason.id);
  assert.deepEqual(actions(), ['agent-branch-work']);
  c.parents[1].github.status = 'open';
  assert.deepEqual(actions(), []);
  c.parents[1].github.status = 'merged';
  c.node.head = 'd'.repeat(40);
  assert.deepEqual(actions(), []);
  c.node.head = head;
  c.node.status = 'Published as google/gvisor#3';
  assert.deepEqual(actions(), []);
});

test('the current project roster recognizes maintainers GitHub calls contributors', () => {
  const context = client(), { github: pr } = attentionNode();
  const review = { kind: 'review', state: 'APPROVED', author: { __typename: 'User', login: 'kerumeto' },
    authorAssociation: 'CONTRIBUTOR', commit: { oid: pr.head }, submittedAt: '2026-10-30T23:48:48Z' };
  Object.assign(pr, { reviewsComplete: true, reviewRequestsComplete: true, headHistoryComplete: true,
    headCommittedAt: '2026-10-30T21:04:07Z', headIntroducedAt: '2026-10-30T21:05:11Z',
    feedback: { items: [review] }, maintainerReviewers: ['kerumeto'] });
  context.pr = pr;
  assert.equal(vm.runInContext('currentHeadApproval(pr)', context), true);
  pr.maintainerReviewers = [];
  assert.equal(vm.runInContext('currentHeadApproval(pr)', context), false);
});

test('an answered advisory suggestion leaves the first maintainer review outstanding', () => {
  const node = attentionNode(17048), pr = node.github;
  const reviewer = { __typename: 'User', login: 'adviser' }, owner = { __typename: 'User', login: 'tamird' };
  Object.assign(pr, { repo: 'google/gvisor', githubReviewDecision: 'APPROVED', reviewDecision: 'REVIEW_REQUIRED', maintainerReviewers: [] });
  const suggestion = { kind: 'inline', threadId: 'suggestion', author: reviewer, body: 'Drop this test.', createdAt: '2026-11-09T12:00:00Z' };
  const reply = { ...suggestion, author: owner, body: 'Removed in the new commit.', createdAt: '2026-11-09T13:00:00Z' };
  pr.feedback.items = [{ kind: 'review', state: 'APPROVED', author: reviewer }, suggestion, reply];
  assert.deepEqual(idsFor(node), ['maintainer-review']);
  pr.feedback.items.push({ ...suggestion, body: 'Which test still covers this?', createdAt: '2026-11-09T14:00:00Z' });
  assert.ok(idsFor(node).includes('author-feedback'));
  pr.feedback.items.pop();
  pr.maintainerReviewers.push(reviewer.login);
  assert.ok(idsFor(node).includes('maintainer-response'));
});

test('an advisory review cannot authorize an import or validate a corrupted cached binding', () => {
  const context = client(), node = attentionNode(), pr = node.github;
  node.repo = pr.repo = 'google/gvisor';
  pr.maintainerReviewers = [];
  pr.githubReviewDecision = 'APPROVED';
  pr.feedback.items[0].authorAssociation = 'COLLABORATOR';
  context.row = node;
  const run = code => vm.runInContext(code, context);
  assert.equal(run('effectiveReviewDecision(row.github)'), 'REVIEW_REQUIRED');
  const source = "import json,sys; from work_states import public_import_disposition; print(json.dumps(public_import_disposition(json.load(sys.stdin))))";
  pr.publicImportDisposition = JSON.parse(execFileSync('python3', ['-B', '-c', source],
    { cwd: new URL('.', import.meta.url), input: JSON.stringify(pr), encoding: 'utf8' }));
  assert.ok(run('publicImportDisposition(row)'));
  pr.publicImportDisposition.binding.currentApproval = pr.publicImportDisposition.binding.eligible = true;
  assert.equal(run('publicImportDisposition(row)'), null);
  assert.ok(run('publicImportDisposition(row, true)'));
  pr.publicImportDisposition.binding.sourceHead = 'b'.repeat(40);
  assert.equal(run('publicImportDisposition(row, true)'), null);
  assert.equal(pr.githubReviewDecision, 'APPROVED');
});

test('attention uses current approvals and import associations without inventing import failures', () => {
  const node = attentionNode(), imported = attentionImport(node);
  imported.sourceHead = 'c'.repeat(40); imported.matchesSourceHead = false; imported.status = 'closed'; node.github.imports = [imported];
  node.github.feedback.items.push({ kind: 'comment', body: 'The import failed last week.' });
  assert.deepEqual(idsFor(node), ['maintainer-import-label']);
  node.github.labels = ['ready to pull'];
  assert.deepEqual(idsFor(node), ['maintainer-import']);
  node.github.labelsComplete = false;
  assert.deepEqual(idsFor(node), ['agent-refresh']);
  node.github.labelsComplete = true;
  imported.sourceHead = node.github.head; imported.matchesSourceHead = true; imported.status = 'open'; node.github.labels = [];
  assert.deepEqual(idsFor(node), ['maintainer-merge']);
  node.github.imports = [];
  node.github.approvedHead = 'c'.repeat(40);
  assert.deepEqual(idsFor(node), ['maintainer-review']);
  node.github.revisionChanged = true;
  assert.deepEqual(idsFor(node), ['agent-refresh']);
  assert.equal(reasonsFor(node)[0].owner, 'agent');
});

test('a BCR release opportunity preserves independent upstream review', () => {
  const node = attentionNode(), pr = node.github, c = client();
  pr.reviewDecision = 'REVIEW_REQUIRED';
  pr.approvedHead = pr.approvedAt = null;
  c.nodeInput = node;
  c.snapshotInput.workStates[node.id] = { 'maintainer-review': { scope: pr.head } };
  const read = expression => JSON.parse(vm.runInContext(`JSON.stringify(${expression})`, c));
  const normalReasons = idsFor(node);
  const normalStates = read('stateRecords(snapshotInput, nodeInput)');
  const normalReview = read('reviewInfo(nodeInput.github, nodeInput)');
  const primary = () => read('primaryAttention(attentionReasons(nodeInput, "tamird")).id');
  const normalPrimary = primary();
  assert.ok(normalReasons.includes('maintainer-review'));
  node.releaseWait = { head: pr.head, module: 'llvm', checkedVersion: '0.8.26', blocking: false,
    confirmedAt: '2026-11-01T00:00:00Z', nextAction: 'Inspect the BCR source for both fixes.' };
  for (const version of [null, '0.8.26', '0.8.27']) {
    pr.releaseVersion = version;
    const expected = version === '0.8.27' ? [...normalReasons, 'agent-release-opportunity'] : normalReasons;
    assert.deepEqual(idsFor(node).sort(), [...expected].sort());
    assert.deepEqual(read('stateRecords(snapshotInput, nodeInput)'), normalStates);
    assert.deepEqual(read('reviewInfo(nodeInput.github, nodeInput)'), normalReview);
    assert.equal(primary(), normalPrimary);
  }
  const newer = reasonsFor(node).find(reason => reason.id === 'agent-release-opportunity');
  assert.equal(newer.owner, 'agent');
  assert.match(newer.detail, /llvm 0\.8\.27/);
  const watch = node.releaseWait;
  delete node.releaseWait;
  pr.reviewDecision = 'APPROVED';
  pr.approvedHead = pr.head;
  pr.approvedAt = '2026-10-13T09:00:00Z';
  const approvedReasons = idsFor(node), approvedPrimary = primary();
  assert.ok(approvedReasons.includes('maintainer-import-label'));
  node.releaseWait = watch;
  assert.deepEqual(idsFor(node).sort(), [...approvedReasons, 'agent-release-opportunity'].sort());
  assert.equal(primary(), approvedPrimary);
  pr.branchHead = 'b'.repeat(40);
  assert.ok(!idsFor(node).includes('agent-release-opportunity'));
});

test('agreed release wait leaves the maintainer queue; new feedback and upstream versions surface', () => {
  const node = attentionNode(), pr = node.github;
  node.releaseWait = { head: pr.head, checkedVersion: 'v5.6.1', repository: 'docker/compose',
    confirmedAt: '2026-10-14T00:00:00Z', nextAction: 'Verify the official dind image.' };
  pr.releaseVersion = 'v5.6.1'; pr.reviewDecision = 'CHANGES_REQUESTED';
  pr.feedback.items = [{ kind: 'review', state: 'CHANGES_REQUESTED', commit: { oid: 'b'.repeat(40) },
    id: 'request', author: { login: 'reviewer' }, submittedAt: '2026-10-12T10:00:00Z' }];
  assert.deepEqual(idsFor(node), ['upstream-release']);
  const c = client(); c.nodeInput = node;
  c.snapshotInput.workStates[node.id] = { 'changes-requested': { scope: pr.head } };
  assert.deepEqual(Object.keys(vm.runInContext('stateRecords(snapshotInput, nodeInput)', c)), ['waiting-release']);
  for (const version of ['v5.6.2', null]) {
    pr.releaseVersion = version;
    assert.deepEqual(idsFor(node), ['agent-release-check']);
  }
  pr.releaseVersion = 'v5.6.1';
  const url = pr.url + '#issuecomment-123';
  pr.feedback.items.push({ kind: 'comment', author: { login: 'reviewer' }, url, createdAt: '2026-10-15T09:00:00Z' });
  assert.deepEqual(idsFor(node), ['author-feedback']);
  assert.ok(reasonsFor(node)[0].detail.includes(url));
  pr.feedback.items.pop();
  pr.feedback.items.push({ kind: 'inline', threadId: 'later', author: { login: 'reviewer' },
    createdAt: '2026-10-15T10:00:00Z', isResolved: false });
  pr.threads = { complete: true, total: 1, unresolved: 1 };
  assert.deepEqual(idsFor(node), ['author-feedback']);
});

test('an older merged export is agent work while the source still needs comparison', () => {
  const node = attentionNode(16843), pr = node.github, exp = attentionImport(node);
  Object.assign(exp, { number: 17179, sourceHead: 'b'.repeat(40), matchesSourceHead: false, status: 'merged' });
  pr.imports = [exp];
  pr.terminalImportHandoff = { repo: 'google/gvisor', number: pr.number, url: pr.url, action: 'inspect-terminal-import', sourceHead: pr.head,
    imports: [{ number: exp.number, head: exp.head, sourceHead: exp.sourceHead }], nextAction: 'Compare source with #17179.' };
  const reason = () => reasonsFor(node).find(row => row.id === 'agent-import-comparison');
  for (const state of ['open', 'draft']) {
    pr.status = state;
    assert.equal(reason().owner, 'agent');
    assert.match(reason().detail, /#17179/);
  }
  const replacement = { ...attentionImport(node, 17180), status: 'open' };
  pr.imports.push(replacement);
  assert.equal(reason(), undefined);
  replacement.sourceHead = 'd'.repeat(40);
  replacement.matchesSourceHead = false;
  assert.equal(reason().owner, 'agent');
  node.repo = 'google/gvisor';
  pr.reviewRequests = [];
  node.approvedPatch = { head: pr.head, approvedHead: replacement.sourceHead, reviewId: 'review', reviewer: 'reviewer',
    submittedAt: pr.approvedAt, verifiedAt: pr.approvedAt, method: 'stable-patch-id',
    oldPatchId: 'e'.repeat(40), newPatchId: 'e'.repeat(40) };
  assert.equal(reason(), undefined);
  replacement.status = 'closed';
  assert.equal(reason().owner, 'agent');
  node.landedPatch = { head: pr.head, upstreamHead: replacement.sourceHead, upstreamTree: exp.head, replayedTree: exp.head,
    verifiedAt: pr.approvedAt, method: 'merge-tree-identical', evidence: [pr.url] };
  assert.equal(reason(), undefined);
  delete node.landedPatch;
  pr.head = 'c'.repeat(40);
  assert.equal(reason(), undefined);
});

test('a closed export of a verified unchanged patch calls for re-import, not review', () => {
  const node = attentionNode(), pr = node.github;
  node.repo = pr.repo = 'google/gvisor';
  const old = 'b'.repeat(40);
  pr.githubReviewDecision = 'APPROVED'; pr.reviewDecision = 'REVIEW_REQUIRED';
  pr.headIntroducedAt = '2026-10-10T11:00:00Z'; pr.reviewRequestsComplete = true; pr.reviewRequests = [];
  pr.feedback.items = [{ kind: 'review', id: 'review-1', state: 'APPROVED', author: { login: 'reviewer', __typename: 'User' },
    submittedAt: '2026-10-09T12:00:00Z', commit: { oid: pr.head } }];
  const attempt = attentionImport(node);
  Object.assign(attempt, { sourceHead: old, matchesSourceHead: false, status: 'closed' });
  pr.imports = [attempt];
  assert.deepEqual(idsFor(node), ['agent-rebase-check']);
  node.rebaseComparison = { head: pr.head, fromHead: old, result: 'equivalent' };
  assert.deepEqual(idsFor(node), ['maintainer-review']);
  node.rebaseComparison.head = 'd'.repeat(40);
  assert.deepEqual(idsFor(node), ['agent-rebase-check']);
  delete node.rebaseComparison;
  node.approvedPatch = { head: pr.head, approvedHead: old, reviewId: 'review-1', reviewer: 'reviewer',
    submittedAt: '2026-10-09T12:00:00Z', verifiedAt: '2026-10-13T10:00:00Z',
    method: 'stable-patch-id', oldPatchId: 'c'.repeat(40), newPatchId: 'c'.repeat(40) };
  assert.deepEqual(idsFor(node), ['maintainer-reimport']);
  assert.match(reasonsFor(node)[0].detail, new RegExp('#' + attempt.number));
  pr.feedback.items.push({ kind: 'review', id: 'new-approval', state: 'APPROVED', body: '',
    submittedAt: '2026-10-14T10:00:00Z', author: { login: 'reviewer' }, commit: { oid: pr.head } });
  assert.deepEqual(idsFor(node), ['maintainer-reimport']);
  pr.feedback.items.at(-1).body = 'Approved, but wait for the dependency.';
  assert.ok(!idsFor(node).includes('maintainer-reimport'));
  pr.feedback.items.pop();
  attempt.status = 'open';
  assert.deepEqual(idsFor(node), ['maintainer-import-previous']);
  const context = client(); context.nodeInput = node;
  assert.match(vm.runInContext('attentionText(attentionGroups([nodeInput], "tamird"), "2026-10-13T10:00:00Z")', context), /Waiting for earlier export to merge/);
  attempt.checks = { complete: true, total: 1, state: 'FAILURE', contexts: [serviceStatus('buildkite/pipeline', 'FAILURE')] };
  assert.equal(reasonsFor(node)[0].id, 'maintainer-import-checks');
  attempt.status = 'closed';
  assert.deepEqual(idsFor(node), ['maintainer-import-checks', 'maintainer-reimport']);
  const closedContext = client(); closedContext.nodeInput = node;
  assert.equal(vm.runInContext('attentionGroups([nodeInput], "tamird", true, new Set(["maintainer-reimport"]))[0].id', closedContext), 'maintainer-reimport');
  attempt.status = 'open';
  node.followup = { attentionDispositions: [{ reason: 'maintainer-import-checks', action: 'ci-infrastructure-retry',
    title: 'Dependency download failed', nextAction: 'Retry this job', evidence: [node.url] }] };
  const disposition = node.followup.attentionDispositions[0];
  disposition.binding = JSON.parse(vm.runInContext('JSON.stringify(attentionDispositionEvidence(nodeInput, "maintainer-import-checks"))', context));
  assert.equal(disposition.binding.imports[0].sourceHead, old);
  assert.equal(reasonsFor(node)[0].id, 'maintainer-ci-infrastructure');
  attempt.checks.contexts[0].id = 'new-failed-attempt';
  assert.equal(reasonsFor(node)[0].id, 'maintainer-import-checks');
  delete node.followup;
  attempt.checks = structuredClone(attentionImport(node).checks);
  attempt.mergeable = 'CONFLICTING';
  assert.deepEqual(idsFor(node), ['maintainer-import-refresh']);
  pr.mergeable = 'CONFLICTING';
  assert.equal(reasonsFor(node)[0].id, 'author-conflicts');
  pr.mergeable = attempt.mergeable = 'MERGEABLE';
  attempt.status = 'merged';
  assert.deepEqual(idsFor(node), ['maintainer-import-landed']);
  assert.match(vm.runInContext('attentionText(attentionGroups([nodeInput], "tamird"), "2026-10-13T10:00:00Z")', context), /Reconcile merged export/);
  pr.imports.push(attentionImport(node));
  assert.deepEqual(idsFor(node), ['maintainer-merge']);
  delete node.approvedPatch;
  node.reapproval = { head: pr.head, kind: 'content-amendment' };
  assert.deepEqual(idsFor(node), ['maintainer-review']);
});

test('exact landed-patch proof removes import action without closing GitHub or hiding feedback', () => {
  const node = attentionNode(16053), pr = node.github;
  const imported = attentionImport(node, 16326);
  imported.status = 'merged'; imported.sourceHead = 'c'.repeat(40); imported.matchesSourceHead = false;
  pr.imports = [imported];
  assert.ok(!idsFor(node).includes('landed-source-open')); // An unrelated merged export is insufficient.
  node.landedPatch = { head: pr.head, method: 'merge-tree-identical', upstreamHead: 'd'.repeat(40),
    upstreamTree: 'e'.repeat(40), replayedTree: 'e'.repeat(40), verifiedAt: '2026-10-27T18:00:00Z',
    evidence: ['https://github.com/google/gvisor/commit/' + 'd'.repeat(40)] };
  assert.deepEqual(idsFor(node), ['landed-source-open']);
  const context = client(); context.nodeInput = node;
  const groups = JSON.parse(vm.runInContext('JSON.stringify(attentionGroups([nodeInput], "tamird"))', context));
  assert.equal(groups[0].owner, 'other'); assert.equal(groups[0].title, 'Landed; source PR still open');
  context.snapshotInput.workStates[node.id] = { 'awaiting-import': { scope: pr.head }, 'maintainer-review': { scope: pr.head } };
  assert.deepEqual(Object.keys(vm.runInContext('stateRecords(snapshotInput, nodeInput)', context)), ['imported']);
  assert.equal(pr.status, 'open');
  pr.feedback.items.push({ kind: 'inline', threadId: 'new', isResolved: false, author: { login: 'reviewer' },
    createdAt: '2026-10-27T18:10:00Z' });
  pr.threads.unresolved = pr.threads.total = 1;
  assert.deepEqual(idsFor(node), ['author-feedback', 'landed-source-open']);
  pr.feedback.items = []; pr.threads.unresolved = pr.threads.total = 0;
  for (const key of ['head', 'replayedTree']) {
    const old = node.landedPatch[key]; node.landedPatch[key] = 'f'.repeat(40);
    assert.ok(!idsFor(node).includes('landed-source-open'), key);
    node.landedPatch[key] = old;
  }
});

test('unanswered feedback stays author work after a mechanical new head or outdated location', () => {
  const node = attentionNode(); node.github.reviewDecision = 'CHANGES_REQUESTED'; node.github.threads = { complete: true, total: 1, unresolved: 1 };
  const comment = { kind: 'inline', threadId: 'thread', isResolved: false, isOutdated: false, createdAt: '2026-10-13T09:10:00Z', author: { login: 'reviewer', __typename: 'User' } };
  node.github.feedback.items = [comment];
  assert.ok(idsFor(node).includes('author-feedback')); assert.ok(!idsFor(node).includes('maintainer-response'));
  node.github.feedback.items.push({ ...comment, createdAt: '2026-10-13T09:20:00Z', author: { login: 'tamird', __typename: 'User' } });
  assert.ok(!idsFor(node).includes('author-feedback')); assert.ok(idsFor(node).includes('maintainer-response'));
  node.github.feedback.items.push({ ...comment, createdAt: '2026-10-13T09:21:00Z' });
  assert.ok(idsFor(node).includes('author-feedback'));
  node.github.headIntroducedAt = '2026-10-13T09:30:00Z'; node.github.head = 'd'.repeat(40);
  assert.ok(idsFor(node).includes('author-feedback')); assert.ok(!idsFor(node).includes('maintainer-response'));
  for (const item of node.github.feedback.items) item.isOutdated = true;
  assert.ok(idsFor(node).includes('author-feedback')); assert.ok(!idsFor(node).includes('maintainer-response'));
  node.github.feedback.items.push({ ...comment, createdAt: '2026-10-13T09:40:00Z', author: { login: 'tamird' } });
  assert.ok(!idsFor(node).includes('author-feedback')); assert.ok(idsFor(node).includes('maintainer-response'));
  assert.equal(node.github.reviewDecision, 'CHANGES_REQUESTED'); // Preserve GitHub's fact, not its old action assignment.
});

test('delivered code leaves unanswered threads with the agent until each has a reply', () => {
  const context = client(), inspect = () => JSON.parse(vm.runInContext('JSON.stringify(stateRecords(snapshotInput, nodeInput))', context));
  for (const [number, outdated] of [[16591, true], [16766, false]]) {
    const node = attentionNode(number), pr = node.github;
    context.nodeInput = node;
    pr.reviewDecision = 'REVIEW_REQUIRED';
    node.settledReviews = [{ kind: 'amendment', outcome: 'approved', head: pr.head }];
    const request = { kind: 'inline', threadId: 'one', isOutdated: outdated, isResolved: false,
      author: { login: 'reviewer' }, createdAt: '2026-11-03T19:00:00Z', url: node.url + '#discussion_r1' };
    pr.feedback.items = [request];
    pr.threads.unresolved = pr.threads.total = 1;
    assert.equal(inspect()['author-feedback'].url, request.url);
    assert.ok(inspect()['maintainer-review']); assert.ok(!inspect()['contributor-review']);
    assert.ok(reasonsFor(node).find(reason => reason.id === 'author-feedback').detail.includes(request.url));
    pr.feedback.items.push({ ...request, author: { login: 'tamird' }, createdAt: '2026-11-04T17:00:00Z' });
    assert.ok(!inspect()['author-feedback']); assert.ok(inspect()['maintainer-review']);
    assert.ok(!pr.feedback.items[0].isResolved);
  }
});

test('known bot feedback needs author triage even with incomplete review inventory', () => {
  const node = attentionNode();
  const comment = { kind: 'inline', threadId: 'bot-thread', isResolved: false, isOutdated: false, createdAt: '2026-10-13T09:10:00Z', author: { login: 'review-bot', __typename: 'Bot' } };
  node.github.feedback.items = [comment]; node.github.threads = { complete: true, total: 1, unresolved: 1 };
  assert.ok(idsFor(node).includes('author-feedback')); assert.ok(!idsFor(node).includes('maintainer-unknown'));
  node.github.reviewsComplete = false; node.github.feedback.complete = false; node.github.threads.complete = false;
  assert.ok(idsFor(node).includes('author-feedback')); assert.ok(idsFor(node).includes('agent-refresh'));
  node.github.feedback.items.push({ ...comment, createdAt: '2026-10-13T09:20:00Z', author: { login: 'tamird' } });
  assert.ok(!idsFor(node).includes('author-feedback')); assert.ok(idsFor(node).includes('maintainer-response')); assert.ok(idsFor(node).includes('agent-refresh'));
});

test('accepted older snapshots without feedback render an explicit unknown reason', () => {
  const context = client(), node = attentionNode(); node.github.labels = []; node.github.checkedAt = context.snapshotInput.checkedAt; delete node.github.feedback;
  context.snapshotInput.prs = [node.github]; context.nodeInput = node;
  vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context);
  assert.ok(JSON.parse(vm.runInContext('JSON.stringify(attentionReasons(nodeInput, "tamird"))', context)).some(reason => reason.id === 'agent-refresh'));
  node.github.feedback = { complete: true, items: null };
  assert.ok(idsFor(node).includes('agent-refresh')); assert.ok(!idsFor(node).includes('author-feedback'));
});

test('review-level holds and incomplete discussion remain unknown instead of author code requests', () => {
  const node = attentionNode(); node.github.reviewDecision = 'CHANGES_REQUESTED';
  node.github.feedback.items = [{ kind: 'review', state: 'CHANGES_REQUESTED', commit: { oid: node.github.head }, author: { login: 'reviewer' }, body: 'Hold for internal exceptions.' }];
  assert.deepEqual(idsFor(node), ['maintainer-response']);
  node.github.feedback.complete = false;
  assert.deepEqual(idsFor(node), ['agent-refresh']);
});

test('superseded attempts stay visible without creating a current source failure', () => {
  const context = client(), node = attentionNode();
  const old = { ...node.github.checks.contexts[0], id: 'old', state: 'CANCELLED' };
  node.github.checks.state = 'FAILURE';
  node.github.checks.supersededContexts = [old];
  node.github.checks.reportedTotal = node.github.checks.total + 1;
  context.nodeInput = node;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).text', context), 'Success');
  assert.match(vm.runInContext('checkInfo(nodeInput.github).detail', context), /1 superseded.*aggregate is FAILURE/);
  assert.ok(!idsFor(node).includes('author-public-checks'));
  node.github.checks.complete = false;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).text', context), 'Failure');
  node.github.checks.complete = true;
  node.github.checks.contexts[0].state = 'IN_PROGRESS';
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).text', context), 'Pending');
  node.github.checks.contexts[0].state = 'FAILURE';
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).text', context), 'Failure');
});

test('a confirmed conflict takes priority over opaque import progress', () => {
  const node = attentionNode(15337);
  node.github.checks.contexts = [serviceStatus('import/copybara', 'SUCCESS')];
  const context = client(); context.nodeInput = node;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).text', context), 'Unknown');
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).passed', context), false);
  assert.deepEqual(idsFor(node), ['maintainer-unknown']);
  assert.equal(reasonsFor(node)[0].title, 'Waiting for public export');
  assert.equal(vm.runInContext('attentionGroups([nodeInput], "tamird")[0].title', context), 'Public export pending or draft');
  node.github.checks.complete = false;
  assert.deepEqual(idsFor(node), ['agent-refresh']);
  node.github.checks.complete = true;
  node.github.checks.contexts.push(serviceStatus('public-test', 'UNKNOWN'));
  node.github.checks.total++;
  assert.deepEqual(idsFor(node), ['agent-refresh']);
  node.github.checks.contexts.pop(); node.github.checks.total--;
  node.github.mergeable = 'CONFLICTING';
  assert.deepEqual(idsFor(node), ['author-conflicts']);
  node.github.mergeable = 'UNKNOWN';
  assert.deepEqual(idsFor(node), ['agent-refresh']);
});

test('a fresh mergeable head overrides old conflict metadata', () => {
  const node = attentionNode(); node.workStates.conflicts = { scope: 'c'.repeat(40) };
  assert.ok(!idsFor(node).includes('author-conflicts'));
  node.github.mergeable = 'UNKNOWN'; node.github.mergeabilityObservation = { state: 'CONFLICTING', head: node.github.head, checkedAt: '2026-10-13T09:00:00Z' };
  assert.ok(idsFor(node).includes('author-conflicts'));
  node.github.mergeabilityObservation.head = 'c'.repeat(40);
  assert.ok(!idsFor(node).includes('author-conflicts'));
});

test('an approved source can conflict while its exact Copybara export can merge', () => {
  const node = attentionNode(16621), pr = node.github, exported = attentionImport(node, 17533);
  const base = 'c'.repeat(40);
  Object.assign(pr, {repo: 'google/gvisor', authorLogin: 'tamird', base, branchHead: pr.head,
    labels: ['ready to pull'], mergeable: 'CONFLICTING', imports: [exported]});
  Object.assign(exported, {base, branchHead: exported.head});
  const comment = {id: 'request', kind: 'comment', body: 'Please rebase.', url: pr.url + '#issuecomment-1',
    author: {login: 'reviewer', __typename: 'User'}, createdAt: '2026-10-14T00:00:00Z'};
  const cases = [pr, ...[
    {status: 'closed'}, {status: 'draft'}, {mergeable: 'UNKNOWN'}, {mergeable: 'CONFLICTING'},
    {base: 'd'.repeat(40)}, {branchHead: 'e'.repeat(40)}, {sourceHead: 'f'.repeat(40)}, {revisionChanged: true},
  ].map(changes => ({...pr, imports: [{...exported, ...changes}]})),
  {...pr, reviewDecision: 'CHANGES_REQUESTED'}, {...pr, feedback: {...pr.feedback, complete: false}},
  {...pr, feedback: {...pr.feedback, items: [...pr.feedback.items, comment]},
    rebaseRequest: {id: comment.id, head: pr.head, updatedAt: comment.createdAt}}];
  const records = JSON.parse(execFileSync('python3', ['-B', '-c', `import json, sys
from importlib import import_module
from work_states import public_import_disposition
collector = import_module("update-status")
rows = []
for pr in json.load(sys.stdin):
    pr["publicImportDisposition"] = public_import_disposition(pr)
    handoff = collector.mergeability_handoff(collector.check_report([pr], {}), {})
    rows.append([pr, any(row["scope"] == "source" for row in handoff)])
print(json.dumps(rows))`], {cwd: new URL('.', import.meta.url), input: JSON.stringify(cases), encoding: 'utf8'}));
  for (const [i, [current, assigned]] of records.entries()) {
    assert.equal(assigned, i > 0);
    assert.equal(idsFor({...node, github: current}).includes('author-conflicts'), assigned);
  }
  // A newer patch comparison or a live refresh can invalidate the snapshot.
  const [current] = records[0];
  const comparison = {source: {head: pr.head}, export: {head: exported.head},
    comparison: {normalized_delta_identical: true, modes_identical: false}};
  assert.ok(idsFor({...node, github: current, importPatchComparison: comparison}).includes('author-conflicts'));
  current.base = 'd'.repeat(40);
  assert.ok(idsFor({...node, github: current}).includes('author-conflicts'));
});

test('provider branch mismatch routes refresh without rewriting PR evidence', () => {
  const node = attentionNode(), context = client();
  node.github.mergeable = 'CONFLICTING'; node.github.branchHead = 'd'.repeat(40);
  const raw = structuredClone(node.github);
  context.nodeInput = node;
  assert.deepEqual(idsFor(node), ['agent-refresh']);
  assert.deepEqual(node.github, raw);
  const reread = { head: raw.head, ref: raw.ref, headRepo: raw.headRepo, state: 'MERGEABLE', base: null, status: 'open', checkedAt: '2099-01-01T00:00:00Z' };
  context.resultInput = reread;
  assert.equal(vm.runInContext('conflictResults.set(prIdentity(nodeInput.github), resultInput); withConflictResult(nodeInput.github).branchHead', context), raw.branchHead);
  assert.match(vm.runInContext('mergeDescription(nodeInput.github)', context), /its mergeability is unknown/);
  assert.ok(vm.runInContext('conflictRecord(nodeInput.github)', context));
  const snapshot = { ...context.snapshotInput, workStates: { [node.id]: { 'waiting-merge': { scope: node.github.head } } } };
  context.snapshotInput = snapshot;
  assert.equal(vm.runInContext('stateRecords(snapshotInput, nodeInput)["waiting-merge"]', context), undefined);
  for (const branchHead of [undefined, null, node.github.head]) {
    node.github.branchHead = branchHead;
    assert.ok(idsFor(node).includes('author-conflicts'));
  }
});

test('a directly observed new-head conflict remains actionable while old checks are invalidated', () => {
  const context = client(), node = attentionNode(); node.github.checkedAt = '2026-10-13T09:00:00Z'; context.nodeInput = node;
  context.observationInput = { head: 'd'.repeat(40), base: 'e'.repeat(40), status: 'open', state: 'CONFLICTING', checkedAt: '2026-10-13T10:00:00Z' };
  const result = JSON.parse(vm.runInContext('conflictResults.set(prIdentity(nodeInput.github), observationInput); nodeInput.github = withConflictResult(nodeInput.github); JSON.stringify(attentionReasons(nodeInput, "tamird"))', context));
  assert.deepEqual(result.map(reason => reason.id), ['author-conflicts', 'agent-refresh']);
  assert.equal(node.github.revisionChanged, true); assert.equal(node.github.checks, null);
});

test('direct REST refresh replaces the repository and branch identity even on the same head', async () => {
  const context = client(), original = attentionNode().github;
  original.headRepo = 'tamird/gvisor'; original.ref = 'old-name'; original.checkedAt = '2026-10-13T09:00:00Z';
  original.branchHead = 'd'.repeat(40);
  context.originalInput = original;
  context.document = { querySelector: () => null };
  context.AbortSignal = { timeout: () => undefined };
  vm.runInContext('registry = registryInput; drawDetails = () => {}; applyLive = () => {};', context);
  for (const repo of [{ full_name: 'tamird/renamed-fork' }, null, undefined]) {
    context.fetch = async () => ({ ok: true, json: async () => ({ number: 1, html_url: 'https://github.com/google/gvisor/pull/1',
      head: { sha: original.head, ref: 'new-name', ...(repo === undefined ? {} : { repo }) },
      base: { sha: 'b'.repeat(40) }, mergeable: true, state: 'open', merged: false, draft: false }) });
    await vm.runInContext('lastConflictAttempt = 0; refreshConflict(1)', context);
    const current = JSON.parse(vm.runInContext('JSON.stringify(withConflictResult(originalInput))', context));
    assert.equal(current.headRepo, repo?.full_name ?? null);
    assert.equal(current.ref, 'new-name');
    assert.equal(current.branchHead, null);
    assert.equal(current.base, null);
    assert.equal(current.revisionChanged, false);
    assert.equal(current.head, original.head);
  }
});

test('unpublished proposal decisions do not replace the published head review', () => {
  const node = attentionNode(); node.github.reviewDecision = 'REVIEW_REQUIRED';
  node.contributorReview = { status: 'pending', kind: 'amendment', head: 'c'.repeat(40), baseHead: node.github.head };
  node.workStates['contributor-review'] = { scope: 'c'.repeat(40) };
  assert.ok(idsFor(node).includes('review-changes')); assert.ok(idsFor(node).includes('maintainer-review'));
  const context = client(); context.nodeInput = node;
  context.location = { href: 'https://tamird.github.io/gvisor/' };
  assert.equal(vm.runInContext('attentionGroups([nodeInput], "tamird")[0].id', context), 'review-changes');
  assert.equal(vm.runInContext('attentionGroups([nodeInput], "tamird", true, new Set(["maintainer-review"]))[0].id', context), 'maintainer-review');
});

test('imported-unmerged does not assert readiness and administrative failures are maintainer work', () => {
  const node = attentionNode(), imported = attentionImport(node); node.github.imports = [imported]; imported.mergeable = 'UNKNOWN'; imported.checks.complete = false;
  assert.deepEqual(idsFor(node), ['agent-refresh']);
  imported.mergeable = 'MERGEABLE'; imported.checks.complete = true;
  assert.deepEqual(idsFor(node), ['maintainer-merge']);
  imported.mergeable = 'CONFLICTING';
  assert.deepEqual(idsFor(node), ['agent-import-conflict']);
  node.github.mergeable = 'CONFLICTING';
  assert.deepEqual(idsFor(node), ['author-conflicts', 'agent-import-conflict']);
  node.github.mergeable = 'MERGEABLE';
  imported.status = 'closed'; assert.ok(!idsFor(node).includes('maintainer-import-failed'));
  assert.ok(idsFor(node).includes('maintainer-reimport'));
  node.github.imports = []; node.github.checks.contexts.push({ name: 'assign', state: 'FAILURE', purpose: 'reviewer-assignment' }); node.github.checks.total = 2; node.github.checks.state = 'FAILURE';
  assert.ok(!idsFor(node).includes('author-public-checks')); assert.ok(idsFor(node).includes('maintainer-assignment'));
});

test('table copying is plaintext, one full source URL per line, with disjoint displayed groups', () => {
  const node = attentionNode(10); node.title = 'Title ] with\nnew line'; node.github.mergeable = 'CONFLICTING';
  node.github.checks.contexts.push(serviceStatus('import/copybara', 'ERROR')); node.github.checks.total = 2;
  node.github.imports = [attentionImport(node, 20)];
  const draft = attentionNode(30); draft.status = draft.github.status = 'draft';
  const branch = { id: 'branch:x', type: 'branch', title: 'Branch', url: 'https://github.com/tamird/gvisor/tree/x', workStates: {} };
  const context = client(); context.nodesInput = [node, draft, branch];
  const text = vm.runInContext('attentionText(attentionGroups(nodesInput, "tamird"), "2026-10-13T09:05:00Z")', context);
  assert.match(text, /Public GitHub snapshot: 2026-10-13 09:05 UTC/);
  assert.ok(!/^#{1,6} |^- |\[[^\n]*\]\(|`/m.test(text));
  assert.deepEqual(text.split('\n').filter(line => line.startsWith('https://')), ['https://github.com/google/gvisor/pull/10', 'https://github.com/google/gvisor/pull/30']);
  assert.ok(!text.includes('/pull/20')); assert.ok(!text.includes('Title')); assert.ok(!text.includes('/tree/x'));
  assert.equal(text.split('/pull/10').length - 1, 1);
  const selected = vm.runInContext('attentionText(attentionGroups([nodesInput[0]], "tamird", true, new Set(["maintainer-import-failed"])), "2026-10-13T09:05:00Z")', context);
  assert.match(selected, /^Could you help/); assert.match(selected, /Needs maintainer attention: Import failed/);
  assert.ok(!selected.includes('Agent work'));
});

test('shared table URLs preserve multiple attention reasons and legacy handoff navigation', () => {
  const context = client(); context.location = new URL('https://example.test/?view=handoff&q=15518#handoff-import-failed');
  const alias = JSON.parse(vm.runInContext('JSON.stringify(readViewURL())', context)); assert.equal(alias.view, 'table'); assert.equal(alias.tableGrouping, true); assert.equal(alias.search, '15518');
  context.location = new URL('https://example.test/?view=table&group-by=attention&reason=author-conflicts&reason=maintainer-import-failed&sort=number&order=asc');
  const shared = JSON.parse(vm.runInContext('JSON.stringify(readViewURL())', context)); assert.deepEqual(shared.reasonFilters, ['author-conflicts', 'maintainer-import-failed']); assert.equal(shared.sortKey, 'number'); assert.equal(shared.sortDirection, 1);
});

test('legacy contributor URLs and saved views expand to all decision filters', () => {
  const review = attentionNode(15814), reply = attentionNode(16496), head = 'b'.repeat(40);
  review.github.headOwner = 'EtiennePerot';
  review.contributorReview = { status: 'pending', kind: 'review', head: review.github.head, url: review.url };
  reply.contributorReview = { status: 'pending', kind: 'reply', head: reply.github.head, url: reply.url };
  const branch = { id: 'branch:proposal', type: 'branch', title: 'Proposal', head,
    contributorReview: { status: 'pending', head, url: `https://github.com/tamird/gvisor/commit/${head}` } };
  const nodes = [branch, review, reply], { context } = historyView(nodes);
  context.document.querySelectorAll = () => [];
  for (const node of nodes) {
    context.nodeInput = node;
    node.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  }
  for (const source of ['url', 'saved']) {
    context.location = new URL(source === 'url'
      ? 'https://example.test/?view=table&reason=author-proposal#pr%3A15814'
      : 'https://example.test/');
    context.localStorage = { getItem: () => source === 'saved' ? JSON.stringify({
      view: 'table', reasonFilters: ['author-proposal'], selected: review.id,
    }) : null };
    vm.runInContext('restoreView()', context);
    assert.deepEqual([...vm.runInContext('reasonFilters', context)], ['review-changes', 'post-review', 'post-reply', 'provide-information', 'approve-exception', 'close-pr']);
    assert.deepEqual([...vm.runInContext('tableNodes().map(n => n.id)', context)], nodes.map(n => n.id));
    assert.equal(vm.runInContext('selected', context), review.id);
    const canonical = new URL(vm.runInContext('currentViewURL()', context), context.location);
    assert.deepEqual(canonical.searchParams.getAll('reason'), ['review-changes', 'post-review', 'post-reply', 'provide-information', 'approve-exception', 'close-pr']);
  }
  // An explicit typed link overrides the older broad saved preference.
  context.location = new URL('https://example.test/?view=table&reason=post-review#pr%3A15814');
  vm.runInContext('restoreView()', context);
  assert.deepEqual([...vm.runInContext('reasonFilters', context)], ['post-review']);
  assert.deepEqual([...vm.runInContext('tableNodes().map(n => n.id)', context)], [review.id]);
});

function historyView(nodes, investigations = []) {
  const context = client();
  const controls = new Map();
  context.location = new URL('https://example.test/?view=table');
  context.document = { getElementById: id => {
    if (!controls.has(id)) controls.set(id, { value: '', checked: false, options: [{ value: '' }],
      querySelectorAll: () => [], setAttribute() {}, getBoundingClientRect: () => ({ width: 1000, height: 800 }) });
    return controls.get(id);
  } };
  context.registryInput = { ...context.registryInput, nodes, investigations, edges: [], groups: [] };
  context.nodesInput = nodes;
  vm.runInContext('registry = registryInput; model = { nodes: nodesInput, edges: [], statesAvailable: true }; view = "table";', context);
  return { context, controls };
}

test('typing renders the latest query after the input paints, with one history entry per edit', () => {
  const { context, controls } = historyView([]);
  context.document.getElementById('search');
  const frames = [], navigations = [], redraws = [];
  context.requestAnimationFrame = callback => frames.push(callback);
  context.syncViewURL = mode => navigations.push(mode);
  context.render = reposition => redraws.push([controls.get('search').value, reposition]);
  vm.runInContext("selected = 'pr:42'", context);
  function input(text) {
    controls.get('search').value = text;
    vm.runInContext('searchInput()', context);
  }
  input('g');
  input('go');
  assert.equal(frames.length, 1);
  assert.equal(vm.runInContext('handoffCopyVersion', context), 2);
  frames.shift()();
  input('go 1');
  assert.deepEqual(redraws, []);
  frames.shift()();
  assert.deepEqual(redraws, [['go 1', true]]);
  assert.equal(vm.runInContext('selected', context), 'pr:42');
  assert.deepEqual(navigations, ['push', 'replace', 'replace']);
  vm.runInContext("selected = 'attention-agent'; searchEditing = false", context);
  input('');
  assert.equal(vm.runInContext('selected', context), null);
  assert.equal(navigations.at(-1), 'push');
});

test('downstream reach counts unique active PRs and is rebuilt for a replacement snapshot', () => {
  const nodes = [1, 2, 3, 4].map(number => ({ id: 'pr:' + number, number, type: 'pr', status: 'open' }));
  const { context } = historyView(nodes);
  context.edges = [[1, 2], [1, 3], [2, 4], [3, 4]].map(([a, b]) => ({ from: 'pr:' + a, to: 'pr:' + b, type: 'depends_on' }));
  vm.runInContext('model = {...model, edges}', context);
  const reach = () => JSON.parse(vm.runInContext("JSON.stringify(impact('pr:1'))", context));
  assert.deepEqual(reach(), { direct: 2, prs: 3, branches: 0 });
  vm.runInContext("model = {...model, nodes: model.nodes.map(node => node.number === 2 ? {...node, status: 'merged'} : node)}", context);
  assert.deepEqual(reach(), { direct: 1, prs: 2, branches: 0 });
});

test('graph selection outlines only direct prerequisites and dependents without changing arrows', () => {
  const nodes = ['a', 'b', 'c', 'd', 'e'].map(id => ({ id, type: 'branch', title: id, status: 'Agent work', url: 'https://example.test/' + id }));
  const { context, controls } = historyView(nodes);
  context.edgesInput = [['a', 'b', 'depends_on'], ['b', 'c', 'blocked_by'], ['c', 'd', 'depends_on'], ['b', 'e', 'includes']]
    .map(([from, to, type]) => ({ from, to, type }));
  function svgNode(tag) {
    return { tag, attrs: {}, children: [], setAttribute(k, v) { this.attrs[k] = String(v); },
      append(...children) { this.children.push(...children); }, replaceChildren() { this.children = []; }, addEventListener() {} };
  }
  const content = svgNode('g'); controls.set('graph-content', content);
  context.document.createElementNS = (_, tag) => svgNode(tag);
  vm.runInContext('model.edges = edgesInput; view = "dag"', context);
  function render(id) {
    context.selectedInput = id;
    vm.runInContext('selected = selectedInput; drawGraph(nodesInput)', context);
    const groups = content.children.filter(el => el.attrs.class?.startsWith('node '));
    const related = groups.filter(el => / (?:prerequisite|dependent)$/.test(el.attrs.class));
    const arrows = content.children.find(el => el.attrs['aria-hidden'] === 'true');
    return { related: related.map(el => [el.children[0].attrs['data-node'], el.attrs.class.split(' ').at(-1)]),
      selected: groups.filter(el => el.children[0].attrs['aria-pressed'] === 'true').map(el => el.children[0].attrs['data-node']),
      labels: Object.fromEntries(groups.map(el => [el.children[0].attrs['data-node'], el.children[0].attrs['aria-label']])),
      arrows: arrows.children.map(el => el.attrs) };
  }
  const baseline = render(null), b = render('b'), c = render('c');
  assert.deepEqual(b.selected, ['b']);
  assert.deepEqual(b.related, [['a', 'prerequisite'], ['c', 'dependent']]);
  assert.match(b.labels.a, /Prerequisite of the selected task/); assert.match(b.labels.c, /Depends on the selected task/);
  assert.deepEqual(c.related, [['b', 'prerequisite'], ['d', 'dependent']]);
  assert.deepEqual(b.arrows, baseline.arrows); assert.deepEqual(c.arrows, baseline.arrows);
  assert.deepEqual(baseline.arrows.map(el => el.class), ['edge depends_on', 'edge blocked_by', 'edge depends_on']);
  assert.deepEqual(render(null), baseline);

  const waiting = Array.from({ length: 12 }, (_, i) => attentionNode(100 + i));
  const current = { id: 'investigation:current', type: 'investigation', title: 'Current owned work',
    status: 'active', owner: 'agent', nextStep: 'Finish the current change.', updatedAt: '2026-10-14T12:00:00Z' };
  const base = { id: 'branch:base', type: 'branch', title: 'Required base', status: 'Awaiting prerequisites' };
  const isolate = { id: 'branch:isolated', type: 'branch', title: 'Other owned work', status: 'Agent work',
    updatedAt: '2026-10-13T12:00:00Z', followup: { owner: 'agent', nextAction: 'Finish the isolated change.' } };
  nodes.push(...waiting, base, current, isolate);
  context.edgesInput.push(...waiting.map(node => ({ from: 'd', to: node.id, type: 'depends_on' })),
    { from: base.id, to: current.id, type: 'depends_on' });
  vm.runInContext('model = {...model, nodes: nodesInput, edges: edgesInput}', context);
  const drawn = render(null);
  const positions = () => JSON.parse(vm.runInContext('JSON.stringify(Object.fromEntries(bounds.positions))', context));
  const first = positions();
  assert.ok(first[current.id].x + 216 < 1000 && first[current.id].y + 70 < 756);
  assert.ok(first[current.id].y < first[waiting[0].id].y);
  assert.ok(first[isolate.id].y < first[waiting[0].id].y);
  assert.ok(first[base.id].x < first[current.id].x);
  assert.deepEqual(drawn.arrows.map(edge => [edge['data-from'], edge['data-to'], edge.class]),
    context.edgesInput.filter(edge => ['depends_on', 'blocked_by'].includes(edge.type))
      .map(edge => [edge.from, edge.to, 'edge ' + edge.type]));

  context.snapshotInput.checkedAt = '2026-10-20T12:00:00Z';
  isolate.followup.observedAt = context.snapshotInput.checkedAt;
  for (const node of waiting) node.github.checkedAt = context.snapshotInput.checkedAt;
  vm.runInContext('liveSnapshot = snapshotInput; model = {...model, checkedAt: snapshotInput.checkedAt}', context);
  render(null);
  assert.deepEqual(positions(), first);

  Object.assign(nodes[0], { updatedAt: current.updatedAt,
    followup: { owner: 'agent', nextAction: 'Continue the larger component.' } });
  render(null);
  assert.ok(positions()[waiting[0].id].y < positions()[current.id].y);
});

test('default visibility shows concrete actions and keeps other work available on demand', () => {
  const old = { id: 'branch:delivered', type: 'branch', title: 'Delivered proposal', status: 'Published as #1', inactive: true };
  const open = { ...attentionNode(1), inactive: true };
  const decision = { ...old, id: 'branch:new-decision', head: 'a'.repeat(40), contributorReview: { status: 'pending', head: 'a'.repeat(40) },
    workStates: { 'contributor-review': {} } };
  const changes = { ...old, id: 'branch:changes', head: 'b'.repeat(40), contributorChangesRequested: { head: 'b'.repeat(40) } };
  const work = { ...old, id: 'branch:ongoing', status: 'Agent work', repo: 'tamird/gvisor',
    head: 'c'.repeat(40), followup: { sourceHead: 'c'.repeat(40), owner: 'root', nextAction: 'Check build output' } };
  const research = { id: 'investigation:topic', type: 'investigation', status: 'active', owner: 'root', title: 'Explore alternatives', nextStep: 'Compare two designs' };
  const blocked = { id: 'branch:blocked', type: 'branch', title: 'Approved child', status: 'Awaiting prerequisites' };
  const external = { id: 'external:release', type: 'issue', title: 'Release pending', githubState: 'closed', status: 'Source workaround delivered; release pending' };
  const terminal = ['resolved', 'withdrawn', 'retired', 'superseded', 'closed', 'merged'].map(status =>
    ({ id: `branch:${status}`, type: 'branch', title: status, status }));
  const merged = { ...attentionNode(2), status: 'merged', github: { ...attentionNode(2).github, status: 'merged' } };
  const nodes = [old, ...terminal, merged, open, decision, changes, work, blocked, research, external];
  const { context, controls } = historyView(nodes);
  const ids = expression => JSON.parse(vm.runInContext(`JSON.stringify(${expression}.map(n => n.id))`, context));
  const active = [open, decision, changes, work].map(n => n.id);
  assert.deepEqual(ids('tableNodes()'), active);
  assert.deepEqual(ids('graphNodes()'), active);
  vm.runInContext('initializing = false; drawStateFilters()', context);
  assert.equal(controls.get('all-reasons').textContent, `Action queues · ${active.length}`);
  vm.runInContext('reasonFilters = new Set(["queue-other"])', context);
  assert.deepEqual(ids('tableNodes()'), [blocked.id]);
  vm.runInContext('reasonFilters.clear()', context);
  controls.get('search').value = 'Explore alternatives';
  assert.deepEqual(ids('graphNodes()'), [research.id]);
  controls.get('search').value = '';
  controls.get('show-resolved').checked = true;
  assert.deepEqual(ids('tableNodes()'), nodes.filter(n => ![blocked, research].includes(n)).map(n => n.id));
  const groups = JSON.parse(vm.runInContext('JSON.stringify(attentionGroups(tableNodes(), "tamird"))', context));
  assert.equal(groups.find(group => group.id === 'resolved').entries.length, terminal.length + 3);
});

test('provider issue closure removes active blockers without claiming deployment, and reopening restores them', () => {
  const closed = { id: 'external:capacity', type: 'issue', title: 'Capacity', status: 'deployment unverified',
    githubState: 'closed', githubStateReason: 'NOT_PLANNED' };
  const dependent = { id: 'branch:consumer', type: 'branch', title: 'Consumer', status: 'Agent work' };
  const unrelated = { id: 'branch:other', type: 'branch', title: 'Other work', status: 'Awaiting prerequisites' };
  const { context, controls } = historyView([closed, dependent, unrelated]);
  context.edgesInput = [{ from: closed.id, to: dependent.id, type: 'blocked_by' }];
  vm.runInContext('model.edges = edgesInput', context);
  const ids = expression => JSON.parse(vm.runInContext(`JSON.stringify(${expression}.map(n => n.id))`, context));
  for (const expression of ['tableNodes()', 'graphNodes()']) assert.deepEqual(ids(expression), []);
  assert.equal(vm.runInContext('activeDependencyEdges().length', context), 0);
  assert.equal(vm.runInContext('status(model.nodes[0])', context), 'Issue closed · not planned');
  vm.runInContext('initializing = false; drawStateFilters()', context);
  assert.equal(controls.get('all-reasons').textContent, 'Action queues · 0');
  closed.contributorReview = { kind: 'reply', status: 'pending', url: 'https://github.com/buildbuddy-io/buildbuddy/issues/1' };
  context.nodeInput = closed;
  closed.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.equal(closed.workStates['contributor-review'].scope, closed.contributorReview.url);
  assert.deepEqual(idsFor(closed), ['post-reply']);
  assert.deepEqual(ids('tableNodes()'), [closed.id]);
  assert.equal(vm.runInContext('activeDependencyEdges().length', context), 0);
  delete closed.contributorReview;
  closed.workStates = vm.runInContext('stateRecords(snapshotInput, nodeInput)', context);
  assert.equal(closed.workStates['contributor-review'], undefined);
  context.location = new URL('https://example.test/?view=dag#external%3Acapacity');
  vm.runInContext('applyView(readViewURL())', context);
  assert.deepEqual(ids('graphNodes()'), [closed.id, dependent.id]);
  assert.equal(vm.runInContext('activeDependencyEdges().length', context), 0);
  controls.get('show-resolved').checked = true;
  assert.deepEqual(ids('graphNodes()'), [closed.id]);
  vm.runInContext('resetFilters(false); model.nodes[0].githubState = "open"; model.nodes[0].githubStateReason = "REOPENED"; model.nodes[0].status = "closed"', context);
  assert.deepEqual(ids('tableNodes()'), []);
  assert.equal(vm.runInContext('activeDependencyEdges().length', context), 1);
  assert.equal(vm.runInContext('status(model.nodes[0])', context), 'Issue open · reopened');
});

test('issue snapshot validates the provider identity and keeps a new explicit reply decision visible after closure', () => {
  const context = client();
  const node = { id: 'external:logs', type: 'issue', repo: 'buildbuddy-io/buildbuddy', number: 13542,
    title: 'Worker output', status: 'deployment unverified', githubState: 'closed' };
  context.registryInput.nodes = [node];
  context.snapshotInput.issues[node.id] = { githubState: 'closed', githubStateReason: 'COMPLETED',
    githubURL: 'https://github.com/buildbuddy-io/buildbuddy/issues/13542', closedAt: '2026-09-29T15:20:00Z',
    updatedAt: '2026-09-29T15:50:00Z' };
  vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context);
  context.nodeInput = node;
  assert.equal(vm.runInContext('historical(nodeInput)', context), true);
  node.contributorReview = { kind: 'reply', status: 'pending', url: context.snapshotInput.issues[node.id].githubURL };
  assert.equal(vm.runInContext('historical(nodeInput)', context), false);
  const issue = context.snapshotInput.issues[node.id];
  delete context.snapshotInput.issues[node.id];
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Incomplete issue inventory/);
  context.snapshotInput.issues[node.id] = issue;
  issue.unavailable = 'Issue relocated; last observation retained.';
  issue.unavailableAt = '2026-10-12T11:48:00Z';
  vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context);
  assert.equal(vm.runInContext('historical({...nodeInput, contributorReview: undefined, ...snapshotInput.issues[nodeInput.id]})', context), true);
  context.snapshotInput.issues[node.id].githubURL = 'https://github.com/other/repo/issues/13542';
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid issue provider/);
});

test('a filed issue on a branch exposes each exact outstanding comment in the agent queue', () => {
  const c = client(), repo = 'hermeticbuild/hermetic-launcher', number = 95;
  const url = `https://github.com/${repo}/issues/${number}`, id = `issue:${repo}:${number}`;
  const receipt = { kind: 'issue', outcome: 'approved', postedURL: url, title: 'Select runfiles' };
  c.registryInput.nodes = [{ id: 'branch:launcher', type: 'branch', group: 'tools',
    settledReviews: [receipt, receipt, { kind: 'issue', outcome: 'approved', url: url + '1' }] }];
  const message = { id: 'C1', url: url + '#issuecomment-123', updatedAt: c.snapshotInput.checkedAt,
    author: { login: 'maintainer', __typename: 'User' } };
  const row = { repo, number, issue: id, id: message.id, url: message.url, updatedAt: message.updatedAt,
    kind: 'issue-comment', author: 'maintainer', action: 'Read the issue comment and follow up.' };
  Object.assign(c.snapshotInput, { issueInventoryVersion: 2, issues: { [id]: { githubState: 'closed', githubURL: url, authorLogin: 'tamird',
    updatedAt: message.updatedAt, comments: [message], issueFeedback: [row] } } });
  vm.runInContext('validateSnapshot(snapshotInput, registryInput)', c);
  const nodes = vm.runInContext('registryNodes(registryInput).filter(node => node.type === "issue")', c);
  assert.deepEqual(Array.from(nodes, n => n.id), [id]);
  c.issueNode = { ...nodes[0], ...c.snapshotInput.issues[id] };
  assert.equal(vm.runInContext('historical(issueNode)', c), false);
  assert.deepEqual(Array.from(vm.runInContext('attentionReasons(issueNode)', c), reason => reason.id), ['agent-issue-reply']);
  row.url += '4';
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', c), /Invalid issue provider/);
  delete c.snapshotInput.issues[id];
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', c), /Incomplete issue inventory/);
});

test('history deep links expose the selected record and its live dependency without adding a blocker', () => {
  const old = { id: 'branch:withdrawn', type: 'branch', title: 'Old proposal', status: 'Withdrawn', inactive: true };
  const live = { id: 'branch:replacement', type: 'branch', title: 'Replacement', status: 'Agent work' };
  const { context, controls } = historyView([old, live]);
  context.edgesInput = [{ from: old.id, to: live.id, type: 'depends_on' }];
  vm.runInContext('model.edges = edgesInput', context);
  assert.equal(vm.runInContext('activeDependencyEdges().length', context), 0);
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(tableNodes().map(n => n.id))', context)), []);
  context.location = new URL(`https://example.test/?view=dag&focus=${encodeURIComponent(old.id)}#${encodeURIComponent(old.id)}`);
  vm.runInContext('applyView(readViewURL())', context);
  assert.equal(controls.get('show-resolved').checked, false);
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(graphNodes().map(n => n.id))', context)), [old.id, live.id]);
  assert.equal(vm.runInContext('selected', context), old.id);
  assert.equal(vm.runInContext('focus', context), old.id);
  context.location = new URL(`https://example.test/?view=dag#${encodeURIComponent(old.id)}`);
  vm.runInContext('applyView(readViewURL())', context);
  assert.equal(vm.runInContext('focus', context), null);
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(graphNodes().map(n => n.id))', context)), [old.id, live.id]);
  assert.equal(vm.runInContext('displayDependencyEdges().length', context), 1);
  assert.equal(vm.runInContext('components()[0].ids.size', context), 2);
  assert.equal(vm.runInContext('dagLayout(graphNodes(), {}).positions.get("branch:replacement").x > dagLayout(graphNodes(), {}).positions.get("branch:withdrawn").x', context), true);
  vm.runInContext('resetFilters(false)', context);
  assert.equal(vm.runInContext('selected', context), null);
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(graphNodes().map(n => n.id))', context)), []);
  assert.equal(vm.runInContext('displayDependencyEdges().length', context), 0);
  context.unrelatedInput = { id: 'branch:unrelated', type: 'branch', title: 'Unrelated', status: 'Agent work' };
  vm.runInContext('model.nodes.push(unrelatedInput); selected = "branch:withdrawn"', context);
  controls.get('show-resolved').checked = true;
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(graphNodes().map(n => n.id))', context)), [old.id]);
});

test('investigations share history visibility and keep concluded direct links readable', () => {
  const items = ['active', 'concluded'].map(status => ({ id: `investigation:${status}`, title: status,
    status, summary: status, owner: 'agent', findings: [], evidence: [] }));
  const { context, controls } = historyView([], items);
  context.itemsInput = items;
  const visible = () => JSON.parse(vm.runInContext('JSON.stringify(itemsInput.filter(investigationMatches).map(n => n.id))', context));
  assert.deepEqual(visible(), ['investigation:active']);
  controls.get('show-resolved').checked = true;
  assert.deepEqual(visible(), items.map(n => n.id));
  context.location = new URL('https://example.test/?view=investigations#investigation%3Aconcluded');
  vm.runInContext('applyView(readViewURL())', context);
  assert.equal(controls.get('show-resolved').checked, false);
  assert.equal(vm.runInContext('selected', context), 'investigation:concluded');
  assert.deepEqual(visible(), items.map(n => n.id));
  context.location = new URL('https://example.test/?view=investigations&investigation-status=concluded');
  vm.runInContext('applyView(readViewURL())', context);
  assert.equal(controls.get('show-resolved').checked, true);
  assert.deepEqual(visible(), ['investigation:concluded']);
});

test('history URLs round-trip in every view and old resolved links retain their intent', () => {
  const { context, controls } = historyView([]);
  for (const view of ['dag', 'table', 'investigations']) {
    context.location = new URL(`https://example.test/?view=${view}&history=1`);
    vm.runInContext('applyView(readViewURL())', context);
    assert.equal(controls.get('show-resolved').checked, true);
    assert.equal(vm.runInContext('currentViewURL()', context), `/?view=${view}&history=1`);
    context.location = new URL(`https://example.test/?view=${view}`);
    vm.runInContext('applyView(readViewURL())', context);
    assert.equal(controls.get('show-resolved').checked, false);
  }
  context.location = new URL('https://example.test/?view=reviews&reviewer=zkoopmans&excludeApprovedBy=carzh');
  vm.runInContext('applyView(readViewURL())', context);
  assert.equal(vm.runInContext('currentViewURL()', context), '/?view=reviews&reviewer=zkoopmans&excludeApprovedBy=carzh');
  assert.equal(vm.runInContext('approvalFilter', context), 'carzh');
  vm.runInContext('resetFilters(false)', context);
  assert.equal(vm.runInContext('currentViewURL()', context), '/?view=reviews');
  context.location = new URL('https://example.test/?view=table&resolved=1');
  vm.runInContext('applyView(readViewURL())', context);
  assert.equal(vm.runInContext('currentViewURL()', context), '/?view=table&history=1');
  vm.runInContext('resetFilters(false)', context);
  assert.equal(controls.get('show-resolved').checked, false);
  for (const view of ['dag', 'table']) {
    context.savedInput = { view, history: false, investigationStatus: 'concluded' };
    vm.runInContext('applyView(savedInput)', context);
    assert.equal(controls.get('show-resolved').checked, false);
  }
  context.savedInput = { view: 'investigations', history: false, investigationStatus: 'concluded' };
  vm.runInContext('applyView(savedInput)', context);
  assert.equal(controls.get('show-resolved').checked, false);
});

test('clipboard fallback and pending writes cannot restore a stale handoff after invalidation', async () => {
  const context = client();
  const elements = Object.fromEntries(['handoff-manual', 'handoff-copy-text', 'handoff-copy-status', 'handoff-copy-all']
    .map(id => [id, { hidden: true, value: '', textContent: '', focus() {}, select() {} }]));
  context.document = { getElementById: id => elements[id] };
  context.navigator = { clipboard: { writeText: async () => { throw Error('Denied'); } } };
  await vm.runInContext('copyHandoff("old scope", "Group")', context);
  assert.equal(elements['handoff-copy-text'].value, 'old scope');
  assert.equal(elements['handoff-manual'].hidden, false);
  vm.runInContext('invalidateHandoffCopy()', context);
  assert.equal(elements['handoff-copy-text'].value, '');
  assert.equal(elements['handoff-manual'].hidden, true);
  assert.equal(elements['handoff-copy-status'].textContent, '');
  let reject;
  context.navigator.clipboard.writeText = () => new Promise((_, rejectWrite) => { reject = rejectWrite; });
  const pending = vm.runInContext('copyHandoff("pending old scope", "Group")', context);
  vm.runInContext('invalidateHandoffCopy()', context);
  reject(Error('Denied later')); await pending;
  assert.equal(elements['handoff-copy-text'].value, '');
  assert.equal(elements['handoff-manual'].hidden, true);
  context.navigator.clipboard.writeText = async () => {};
  await vm.runInContext('copyHandoff("current scope", "Current group")', context);
  assert.equal(elements['handoff-copy-status'].textContent, 'Current group copied.');
  vm.runInContext('invalidateHandoffCopy()', context);
  assert.equal(elements['handoff-copy-status'].textContent, '');
});

test('repository identity separates same-number PRs, promotion and conflict observations', async () => {
  const context = client(), repo = 'buildbuddy-io/buildbuddy';
  const primary = attentionNode(7).github, external = { ...attentionNode(7).github,
    repo, url: `https://github.com/${repo}/pull/7`, importPolicy: 'none', ref: 'topic', headRepo: 'tamird/buildbuddy' };
  for (const pr of [primary, external]) pr.checkedAt = context.snapshotInput.checkedAt;
  context.registryInput = { ...context.registryInput, nodes: [
    { id: 'branch:bb', type: 'branch', repo: 'tamird/buildbuddy', ref: 'topic', title: 'BB work' },
    { id: 'branch:gv', type: 'branch', repo: 'tamird/gvisor', ref: 'topic', title: 'Different work' },
  ], edges: [], groups: [] };
  context.registryInput.meta.repositories = { 'google/gvisor': 'copybara', [repo]: 'none' };
  context.snapshotInput.prs = [primary, external];
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /lacks repository inventory/);
  context.snapshotInput.repositories = context.registryInput.meta.repositories;
  context.document = { getElementById: () => ({ scrollTop: 0, scrollLeft: 0, querySelectorAll: () => [], scrollTo() {} }) };
  vm.runInContext('validateSnapshot(snapshotInput, registryInput); updateRegistryControls = () => {}; render = () => {}; setFreshness = () => {}; applyLive(snapshotInput, registryInput)', context);
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(model.nodes.map(n => n.id).sort())', context)),
    ['branch:gv', 'pr:7', `pr:${repo}:7`]);
  context.externalInput = external; context.primaryInput = primary;
  vm.runInContext('conflictResults.set(prIdentity(externalInput), {head: "d".repeat(40), status: "open", state: "CONFLICTING", checkedAt: "2026-10-14T00:00:00Z"})', context);
  assert.equal(vm.runInContext('withConflictResult(primaryInput).head', context), primary.head);
  assert.equal(vm.runInContext('withConflictResult(externalInput).head', context), 'd'.repeat(40));
  context.document = { querySelector: () => null };
  context.AbortSignal = { timeout: () => undefined };
  let requestedURL;
  context.fetch = async url => { requestedURL = url; return { ok: true, json: async () => ({
    number: 7, html_url: external.url, head: { sha: external.head, ref: 'topic', repo: { full_name: 'tamird/buildbuddy' } },
    base: { sha: 'b'.repeat(40) }, mergeable: true, state: 'open', merged: false, draft: false,
  }) }; };
  vm.runInContext('drawDetails = () => {}; applyLive = () => {};', context);
  await vm.runInContext(`refreshConflict(7, 'buildbuddy-io/buildbuddy')`, context);
  assert.equal(requestedURL, `https://api.github.com/repos/${repo}/pulls/7`);
  assert.equal(vm.runInContext('withConflictResult(primaryInput).head', context), primary.head);
  const history = { ...external, number: 8, url: `https://github.com/${repo}/pull/8`,
    sourceHead: external.head, matchesSourceHead: true, status: 'closed' };
  external.imports = [history];
  assert.doesNotThrow(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context));
  assert.equal(external.imports[0], history);
  external.url = primary.url;
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid PR inventory/);
});

test('direct-review approvals do not acquire Copybara actions', () => {
  const node = attentionNode(); node.repo = 'buildbuddy-io/buildbuddy'; node.github.repo = node.repo;
  node.github.importPolicy = 'none';
  const historical = { ...node.github, number: 2, sourceHead: node.github.head, matchesSourceHead: true,
    mergeable: 'CONFLICTING', checks: { complete: true, total: 1, contexts: [serviceStatus('tests', 'FAILURE')] } };
  node.github.imports = [historical];
  assert.deepEqual(idsFor(node), ['maintainer-merge']);
  assert.equal(node.github.imports[0], historical);
  node.github.checks.state = 'PENDING'; node.github.checks.contexts[0].state = 'IN_PROGRESS';
  assert.deepEqual(idsFor(node), []);
  node.github.checks.state = 'FAILURE'; node.github.checks.contexts[0].state = 'FAILURE';
  assert.deepEqual(idsFor(node), ['author-public-checks']);
});

test('branchless graph endpoints reuse investigation records and reject missing groups', () => {
  const context = client();
  const investigation = { id: 'investigation:kernel', title: 'Select guest kernel', status: 'active',
    owner: 'agent', group: 'bb', summary: 'Unpublished work', updatedAt: context.registryInput.meta.updatedAt,
    evidence: [], findings: [] };
  context.registryInput = { ...context.registryInput, nodes: [{ id: 'external:kernel', type: 'issue' }],
    groups: [{ id: 'bb', label: 'BuildBuddy' }], investigations: [investigation],
    edges: [{ from: investigation.id, to: 'external:kernel', type: 'depends_on' }] };
  vm.runInContext('validateRegistry(registryInput)', context);
  const projection = JSON.parse(vm.runInContext('JSON.stringify(registryNodes(registryInput)[1])', context));
  assert.equal(projection.id, investigation.id);
  assert.match(projection.url, /view=investigations#investigation%3Akernel$/);
  assert.equal(projection.summary, investigation.summary);
  context.location = new URL(projection.url);
  const route = JSON.parse(vm.runInContext('JSON.stringify(readViewURL())', context));
  assert.equal(route.view, 'investigations'); assert.equal(route.selected, investigation.id);
  delete investigation.group;
  assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /invalid relationships/);
});


test('the agent queue shows one project feedback review only when its current sweep is due', () => {
  const context = client();
  context.document = { getElementById: () => ({ value: '', checked: false }) };
  const cutoff = '2026-11-02T08:31:43+00:00';
  const investigation = { id: 'investigation:project-feedback', group: 'tests', status: 'active', lastReviewedAt: cutoff };
  context.registryInput.nodes = [];
  context.registryInput.investigations = [investigation];
  function queue(owner, sweep) {
    context.sweepInput = sweep;
    context.queueInput = 'queue-' + owner;
    return JSON.parse(vm.runInContext(`
      liveSnapshot = { projectFeedbackReview: sweepInput };
      model = { nodes: registryNodes(registry) };
      reasonFilters = new Set([queueInput]);
      JSON.stringify(attentionGroups(tableNodes(), registry.meta.owner).flatMap(group =>
        group.entries.map(entry => [group.id, entry.node.id, entry.copyURL])))
    `, context));
  }
  const due = { lastReviewed: cutoff, dailyReviewDue: true, changedWork: {} };
  const expected = [['agent-feedback-sweep', investigation.id, null]];
  assert.deepEqual(queue('agent', due), expected);
  assert.deepEqual(queue('agent', { ...due, changedWork: { first: {}, second: {} } }), expected);
  assert.deepEqual(queue('user', due), []);
  assert.deepEqual(queue('agent', null), []);
  investigation.lastReviewedAt = '2026-11-08T12:00:00+00:00';
  assert.deepEqual(queue('agent', due), []);
  const fresh = { lastReviewed: investigation.lastReviewedAt, dailyReviewDue: false, changedWork: {} };
  assert.deepEqual(queue('agent', fresh), []);
  investigation.status = 'concluded';
  assert.deepEqual(queue('agent', { ...fresh, dailyReviewDue: true }), []);
});

test('BuildBuddy approval gates retain ERROR without claiming executed failure or green checks', () => {
  const node = attentionNode(); node.github.repo = 'buildbuddy-io/buildbuddy'; node.github.importPolicy = 'none';
  const gate = { ...serviceStatus('Test (darwin_arm64)', 'ERROR'),
    description: 'Check requires approving review', url: 'https://app.buildbuddy.io' };
  node.github.checks = { complete: true, total: 1, state: 'FAILURE', contexts: [gate] };
  const context = client(); context.nodeInput = node;
  assert.deepEqual(idsFor(node), ['maintainer-review']);
  assert.match(reasonsFor(node)[0].detail, /have not run/);
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).text', context), 'Approval required');
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).passed', context), false);
  assert.equal(vm.runInContext('failureSources(nodeInput).length', context), 0);
  assert.equal(gate.state, 'ERROR');
  const mixed = structuredClone(node); mixed.github.checks.total = 2;
  mixed.github.checks.contexts.push(serviceStatus('linux', 'SUCCESS')); context.mixedInput = mixed;
  assert.equal(vm.runInContext('checkInfo(mixedInput.github).passed', context), false);
  assert.equal(vm.runInContext('checkInfo(mixedInput.github).text', context), 'Approval required');
  assert.deepEqual(idsFor(mixed), ['maintainer-review']);
  for (const change of [{ description: undefined }, { description: 'Check requires approving review later' },
    { url: 'https://example.com' }, { kind: 'check-run' }, { state: 'FAILURE' }]) {
    const other = structuredClone(node); Object.assign(other.github.checks.contexts[0], change);
    assert.ok(idsFor(other).includes('author-public-checks'), JSON.stringify(change));
  }
  const otherRepo = structuredClone(node); otherRepo.github.repo = 'google/gvisor';
  assert.ok(idsFor(otherRepo).includes('author-public-checks'));
  node.github.checks.complete = false;
  assert.equal(vm.runInContext('checkInfo(nodeInput.github).tone', context), 'bad');
  node.github.checks.complete = true;
  node.github.checks.contexts.push(serviceStatus('linux', 'FAILURE')); node.github.checks.total = 2;
  assert.ok(idsFor(node).includes('author-public-checks'));
  assert.ok(idsFor(node).includes('maintainer-review'));
});

test('gVisor pending approval counts remain review work alongside independent CI', () => {
  const node = attentionNode(); node.github.repo = 'google/gvisor'; node.github.importPolicy = 'none';
  const gate = { name: 'maintainer-approval/master', kind: 'status', state: 'PENDING',
    description: 'Maintainer approvals: 1, needs 2.',
    url: 'https://github.com/gvisor/gvisor/actions/runs/45507638072' };
  node.github.checks = { complete: true, total: 1, state: 'PENDING', contexts: [gate] };
  const context = client(); context.nodeInput = node;
  const run = code => vm.runInContext(code, context);
  context.snapshotInput.workStates[node.id] = { 'checks-pending': { scope: node.github.head } };
  assert.deepEqual(idsFor(node), ['maintainer-review']);
  assert.ok(reasonsFor(node)[0].detail.includes(gate.description));
  assert.equal(run('checkInfo(nodeInput.github).text'), 'Approval required');
  assert.ok(run('checkInfo(nodeInput.github).detail').includes(gate.description));
  assert.equal(run('checksPassed(nodeInput.github)'), false);
  assert.equal(run('stateRecords(snapshotInput, nodeInput)["checks-pending"]'), undefined);
  assert.equal(run('stateRecords(snapshotInput, nodeInput)["maintainer-review"].qualifier'), gate.description);
  node.github.checks.contexts.push(serviceStatus('buildkite/pipeline/pr', 'PENDING'));
  node.github.checks.total = 2;
  assert.equal(run('checkInfo(nodeInput.github).text'), 'Pending');
  assert.ok(run('stateRecords(snapshotInput, nodeInput)["checks-pending"]'));
  assert.ok(idsFor(node).includes('maintainer-review'));
  node.github.checks.contexts.pop(); node.github.checks.total = 1;
  const createElement = tag => ({ tag, dataset: {}, children: [], append(...children) { this.children.push(...children); } });
  context.document = { createElement, createTextNode: text => ({ textContent: text }) };
  for (const description of ['Maintainer approvals: 1, needs 2 (the author did not push the head commit).',
    '#17836: Maintainer approvals: 1, needs 1 (2 if the author did not push the head commit).']) {
    gate.description = description;
    assert.equal(run('stateRecords(snapshotInput, nodeInput)["maintainer-review"].qualifier'), description);
    context.parentInput = createElement('section');
    run('appendChecks(parentInput, nodeInput.github, "Source")');
    const row = context.parentInput.children[0].children.at(-1);
    assert.equal(row.children[1].textContent, 'pending · maintainer review');
    assert.equal(row.title, description);
  }
  gate.state = node.github.checks.state = 'FAILURE';
  assert.ok(idsFor(node).includes('author-public-checks'));
  assert.ok(!idsFor(node).includes('maintainer-review'));
  gate.state = node.github.checks.state = 'PENDING';
  for (const description of ['The pull request is a draft.', 'No open pull request needs this status.']) {
    gate.description = description;
    assert.ok(!idsFor(node).includes('maintainer-review'));
    assert.equal(run('checkInfo(nodeInput.github).text'), 'Pending');
  }
  gate.description = 'Maintainer approvals: 1, needs 2.';
  node.github.checks.complete = false;
  assert.equal(run('checkInfo(nodeInput.github).text'), 'Pending');
});

// Existing repo-qualified IDs join registered-only observations without creating duplicates.
test('registered-only repositories require direct review and retain curated node identity', () => {
  const context = client(), repo = 'nodejs/node';
  const external = { ...attentionNode(66874).github, repo,
    url: `https://github.com/${repo}/pull/66874`, importPolicy: 'none', checkedAt: context.snapshotInput.checkedAt };
  context.registryInput.meta.repositories = { 'google/gvisor': 'copybara', [repo]: 'none' };
  context.registryInput.meta.registeredOnlyRepositories = [repo];
  context.registryInput.nodes = [{ id: `pr:${repo}:66874`, type: 'pr', repo, number: 66874,
    url: external.url, title: 'Curated Node change', summary: 'Preserved delivery evidence' }];
  context.registryInput.edges = []; context.registryInput.groups = [];
  context.snapshotInput.repositories = context.registryInput.meta.repositories;
  context.snapshotInput.prs = [external]; context.snapshotInput.workStates = {};
  context.document = { getElementById: () => ({ scrollTop: 0, scrollLeft: 0, querySelectorAll: () => [], scrollTo() {} }) };
  vm.runInContext('validateRegistry(registryInput); validateSnapshot(snapshotInput, registryInput); updateRegistryControls = () => {}; render = () => {}; setFreshness = () => {}; applyLive(snapshotInput, registryInput)', context);
  assert.equal(vm.runInContext('model.nodes.length', context), 1);
  assert.equal(vm.runInContext('model.nodes[0].summary', context), 'Preserved delivery evidence');
  context.registryInput.meta.registeredOnlyRepositories = ['google/gvisor'];
  assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /registered-only/);
  context.registryInput.meta.registeredOnlyRepositories = null;
  assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /registered-only/);
});

test('a supplier PR outside the discovery roster joins its exact direct-review observation', () => {
  const context = client(), repo = 'bazel-contrib/bazel-gazelle', number = 2510;
  const url = `https://github.com/${repo}/pull/${number}`, id = `pr:${repo}:${number}`;
  context.registryInput.nodes = [{ id, repo, number, url, type: 'pr', title: 'Gazelle runner environment' }];
  context.registryInput.edges = []; context.registryInput.groups = [];
  context.snapshotInput.repositories = { 'google/gvisor': 'copybara', [repo]: 'none' };
  context.snapshotInput.prs = [{ ...attentionNode(number).github, repo, number, url, importPolicy: 'none',
    checkedAt: context.snapshotInput.checkedAt }];
  context.document = { getElementById: () => ({ querySelectorAll: () => [], scrollTo() {} }) };
  vm.runInContext('validateRegistry(registryInput); validateSnapshot(snapshotInput, registryInput); updateRegistryControls = render = setFreshness = () => {}; applyLive(snapshotInput, registryInput)', context);
  assert.deepEqual([...vm.runInContext('model.nodes.map(node => node.id)', context)], [id]);
  assert.equal(vm.runInContext('visibleDecisions(model.nodes[0]).length', context), 0);
  context.snapshotInput.prs = [{ ...context.snapshotInput.prs[0], number: number + 1,
    url: `https://github.com/${repo}/pull/${number + 1}` }];
  assert.throws(() => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', context), /Invalid PR inventory/);
});

test('copying contributor decisions uses the matching change, review and reply links', () => {
  const context = client(), pr = attentionNode(15814);
  pr.github.headOwner = 'EtiennePerot';
  pr.contributorReview = { status: 'pending', kind: 'review', head: pr.github.head, url: pr.url };
  pr.workStates['contributor-review'] = { scope: pr.github.head };
  const branch = { id: 'branch:review/fix', type: 'branch', head: 'b'.repeat(40), contributorReview: { status: 'pending', head: 'b'.repeat(40) },
    workStates: { 'contributor-review': { scope: 'b'.repeat(40) } } };
  const reply = { id: 'issue:2', type: 'issue', contributorReview: { status: 'pending', kind: 'reply', url: 'https://github.com/google/gvisor/issues/2' },
    workStates: { 'contributor-review': { scope: 'https://github.com/google/gvisor/issues/2' } } };
  context.location = { href: 'https://tamird.github.io/gvisor/?q=old#stale' };
  context.nodesInput = [pr, branch, reply];
  const links = [
    'https://tamird.github.io/gvisor/?view=table&reason=post-review#pr%3A15814',
    'https://tamird.github.io/gvisor/?view=table&reason=review-changes#branch%3Areview%2Ffix',
    'https://tamird.github.io/gvisor/?view=table&reason=post-reply#issue%3A2',
  ];
  for (const grouped of [true, false]) {
    context.groupedInput = grouped;
    const text = vm.runInContext('attentionText(attentionGroups(nodesInput, "tamird", groupedInput, new Set(["review-changes", "post-review", "post-reply"])), "2026-10-24T11:02:00Z")', context);
    assert.deepEqual(text.split('\n').filter(line => line.startsWith('https://')), grouped ? [links[1], links[0], links[2]] : links);
  }
});


function retiredRBEGrant() {
  const head = '4eb27c4081e535d69c1257998a6c94256d9812e2', sourceHead = 'efaf79761adcb3e5ac2b6e5fc96249ac85d435b1';
  return { id: 'branch:buildkite-source-syscalls', type: 'branch', updatedAt: '2026-10-12T18:05:00Z', repo: 'tamird/gvisor', head, status: 'Agent work',
    followup: { owner: 'Agent', sourceHead: head, nextAction: 'Verify the remote build outputs.' },
    humanAction: { kind: 'execution', status: 'pending', head, sourceHead,
      title: 'Authorize the full ARM64 source-presubmit build', summary: 'Build the default outputs on RBE.',
      body: 'Verify the archive and four executables.', url: 'https://github.com/tamird/gvisor/commit/efaf79761' } };
}

test('RBE qualification belongs to the agent', () => {
  const context = client(), node = retiredRBEGrant();
  const run = source => vm.runInContext(source, context);
  assert.deepEqual(idsFor(node), ['agent-branch-work']);
  context.registryInput = { ...context.registryInput, nodes: [node], edges: [], groups: [] };
  assert.throws(() => run('validateRegistry(registryInput)'), /Invalid human-only action/);
  run('validateRegistry(registryInput, { allowRetiredExecution: true })');
  node.humanAction.url = 'https://github.com/tamird/gvisor/commit/' + node.head.slice(0, 9);
  assert.throws(() => run('validateRegistry(registryInput, { allowRetiredExecution: true })'), /Invalid human-only action/);
});

test('human-only submissions stay separate from review decisions and clear when settled', () => {
  const context = client();
  const node = { id: 'issue:google/benchmark:1634', type: 'issue', head: 'a'.repeat(40),
    humanAction: { status: 'pending', kind: 'submission', head: 'a'.repeat(40), title: 'Submit manually',
      summary: 'Human contribution required', body: 'Review the local commit and submit it yourself.',
      url: 'https://github.com/google/benchmark/issues/1634', policyURL: 'https://github.com/google/benchmark/blob/main/AGENTS.md' } };
  context.nodeInput = node;
  context.location = { href: 'https://tamird.github.io/gvisor/' };
  context.registryInput = { ...context.registryInput, nodes: [node], edges: [], groups: [] };
  vm.runInContext('validateRegistry(registryInput)', context);
  assert.deepEqual(idsFor(node), ['human-submission']);
  assert.equal(vm.runInContext('contributorDecision(nodeInput)', context), null);
  const text = vm.runInContext('attentionText(attentionGroups([nodeInput], "tamird", false, new Set(["human-submission"])), "2026-10-24T11:02:00Z")', context);
  assert.ok(text.includes('https://tamird.github.io/gvisor/?view=table&reason=human-submission#issue%3Agoogle%2Fbenchmark%3A1634'));
  node.head = 'b'.repeat(40);
  assert.deepEqual(idsFor(node), []);
  assert.throws(() => vm.runInContext('validateRegistry(registryInput)', context), /Invalid human-only action/);
  delete node.humanAction;
  vm.runInContext('validateRegistry(registryInput)', context);
  assert.deepEqual(idsFor(node), []);
});


test('ungrouped combined human attention copies both reviews and manual actions', () => {
  const context = client(), pr = attentionNode(15814);
  pr.github.headOwner = 'EtiennePerot';
  pr.contributorReview = { status: 'pending', kind: 'review', head: pr.github.head, url: pr.url };
  pr.workStates['contributor-review'] = { scope: pr.github.head };
  const branch = { id: 'branch:fix', type: 'branch', head: 'b'.repeat(40), contributorReview: { status: 'pending', head: 'b'.repeat(40) },
    workStates: { 'contributor-review': { scope: 'b'.repeat(40) } } };
  const manual = { id: 'issue:google/benchmark:1634', type: 'issue', head: 'c'.repeat(40),
    humanAction: { status: 'pending', kind: 'submission', head: 'c'.repeat(40), summary: 'Submit manually' } };
  context.nodesInput = [pr, branch, manual];
  context.location = { href: 'https://tamird.github.io/gvisor/' };
  const text = vm.runInContext('attentionText(attentionGroups(nodesInput, "tamird", false, new Set(["review-changes", "post-review", "post-reply", "human-submission"])), "2026-10-24T11:02:00Z")', context);
  assert.deepEqual(text.split('\n').filter(line => line.startsWith('https://')), [
    'https://tamird.github.io/gvisor/?view=table&reason=post-review#pr%3A15814',
    'https://tamird.github.io/gvisor/?view=table&reason=review-changes#branch%3Afix',
    'https://tamird.github.io/gvisor/?view=table&reason=human-submission#issue%3Agoogle%2Fbenchmark%3A1634',
  ]);
});

test('draft links preserve the original decision, including a second reply on the same head', async () => {
  const c = client();
  c.node = { id: 'pr:example/repo:42' };
  c.first = { kind: 'reply', head: 'a'.repeat(40), url: 'https://github.com/example/repo/pull/42', title: 'Reply', body: 'First answer.' };
  c.second = { ...c.first, body: 'Second answer with `code`.' };
  c.current = 'https://tamird.github.io/gvisor/?view=table&reason=post-reply';
  c.node.contributorReview = c.first;
  c.node.additionalReviews = [c.second];
  const url = await vm.runInContext('draftURL(node.id, second, current)', c);
  assert.equal(url.pathname, '/gvisor/draft.html');
  assert.equal(decodeURIComponent(url.hash.slice(1)), c.node.id);
  c.key = url.searchParams.get('draft');
  assert.equal(await vm.runInContext('findDraft(node, key)', c), c.second);
  c.node.additionalReviews = [];
  assert.equal(await vm.runInContext('findDraft(node, key)', c), null);
  c.node.settledReviews = [{ ...c.second, outcome: 'posted' }];
  assert.equal((await vm.runInContext('findDraft(node, key)', c)).body, c.second.body);
  c.draftURLInput = url;
  assert.equal(vm.runInContext('draftReturnURL(draftURLInput).href', c), c.current + '#pr%3Aexample%2Frepo%3A42');
});


test('exact upstream source publication retires only its delivery proposal and remains settled after a new head', () => {
  const c = client(), head = 'a'.repeat(40), pr = attentionNode(7).github;
  Object.assign(pr, { repo: 'google/gvisor', headRepo: 'tamird/gvisor' });
  const draft = { kind: 'proposal', status: 'pending', head, title: 'Header', body: 'Include a header.',
    url: `https://github.com/tamird/gvisor/commit/${head}` };
  const row = { id: 'investigation:analysis', type: 'investigation', status: 'active', group: 'tools',
    title: 'Audit and enable analysis', owner: 'root', summary: 'Current checker gates passed; performance remains open.',
    nextStep: 'Finish performance qualification.', head: 'b'.repeat(40),
    followup: { sourceHead: 'b'.repeat(40), evidence: [`https://github.com/tamird/gvisor/commit/${'b'.repeat(40)}`],
      recheckCondition: 'Owning qualification result.' }, contributorReview: draft };
  c.nodeInput = row; c.pr = pr; c.decision = draft;
  c.snapshotInput.prs = [pr];
  const pending = () => JSON.parse(vm.runInContext('JSON.stringify(pendingDecisions(nodeInput))', c));
  vm.runInContext('liveSnapshot = snapshotInput', c);
  assert.deepEqual(pending(), []);
  for (const changed of [{ head: 'c'.repeat(40) }, { headRepo: 'other/gvisor' },
    { repo: 'tamird/gvisor', url: 'https://github.com/tamird/gvisor/pull/7' }]) {
    c.snapshotInput.prs = [{ ...pr, ...changed }];
    assert.equal(pending().length, 1);
  }
  c.snapshotInput.prs = [pr];
  draft.kind = 'reply';
  assert.equal(vm.runInContext('sourcePublication(nodeInput, decision, [pr], "google/gvisor")', c), null);
  draft.kind = 'proposal';
  const receipt = { ...draft, status: 'settled', outcome: 'posted', postedURL: pr.url };
  c.snapshotInput.publishedDecisions = { [row.id]: [receipt] };
  c.registryInput.nodes = [];
  c.registryInput.investigations = [row];
  c.snapshotInput.prs = [];
  const validate = () => vm.runInContext('validateSnapshot(snapshotInput, registryInput)', c);
  validate();
  for (const field of ['url', 'title', 'body']) {
    const value = receipt[field];
    receipt[field] = ' ';
    assert.throws(validate, /Invalid source-publication receipts/);
    receipt[field] = value;
  }
  c.snapshotInput.prs = [{ ...pr, head: 'c'.repeat(40), status: 'closed' }];
  assert.deepEqual(pending(), []);
  assert.ok(vm.runInContext('attentionReasons(nodeInput).some(reason => reason.id === "agent-investigation")', c));
  const create = () => ({ children: [], append(...items) { this.children.push(...items); },
    setAttribute(name, value) { this[name] = value; }, addEventListener() {} });
  c.document = { createElement: create }; c.parent = create();
  vm.runInContext('appendInvestigationWork(parent, nodeInput)', c);
  const text = el => [el.textContent || '', el.href || '', ...(el.children || []).map(text)].join(' ');
  const rendered = text(c.parent);
  for (const expected of ['Current work', 'Owner: root', 'Current source bbbbbbbbb', row.summary, row.nextStep,
    row.followup.evidence[0].slice(0, -31), row.followup.recheckCondition]) assert.ok(rendered.includes(expected), expected);
  assert.ok(!rendered.includes('Include a header.'));
});

test('publishing an amendment preserves an unposted companion reply and distinct later prose', () => {
  const c = client(), node = attentionNode(); c.nodeInput = node;
  const decision = { kind: 'amendment', status: 'pending', head: node.github.head, baseHead: 'b'.repeat(40),
    title: 'Restore rules', body: 'Restored', replyBody: 'Restored the rules.',
    url: `https://github.com/tamird/gvisor/commit/${node.github.head}` };
  node.contributorReview = decision;
  const pending = () => vm.runInContext('pendingDecisions(nodeInput).length', c);
  assert.equal(pending(), 1);
  assert.equal(vm.runInContext('contributorDecisionNeedsRefresh(nodeInput)', c), false);
  const reply = { kind: 'inline', body: decision.replyBody, author: { login: 'other' } };
  node.github.feedback.items.push(reply);
  assert.equal(pending(), 1);
  reply.author.login = 'tamird';
  assert.equal(pending(), 1); // An old identical message does not prove this reply was posted.
  node.settledReviews = [{ ...decision, outcome: 'posted' }];
  assert.equal(pending(), 0);
  decision.replyBody = 'A different follow-up.';
  assert.equal(pending(), 1);
});

test('a settled source draft is explicitly historical instead of an outstanding request', async () => {
  const c = client(), head = 'c'.repeat(40);
  const receipt = { kind: 'amendment', status: 'settled', outcome: 'posted', head,
    url: `https://github.com/tamird/gvisor/commit/${head}`, title: 'Restore the rules', body: 'Restored rules.',
    postedURL: 'https://github.com/google/gvisor/pull/16522' };
  const node = { id: 'pr:16522', type: 'pr', repo: 'google/gvisor', settledReviews: [receipt] };
  c.registryInput.nodes = [node]; c.registryInput.investigations = [];
  c.receipt = receipt;
  const key = await vm.runInContext('draftKey(receipt)', c);
  const create = () => ({ children: [], append(...items) { this.children.push(...items); },
    prepend(...items) { this.children.unshift(...items); }, setAttribute() {}, addEventListener() {}, focus() {} });
  const elements = {};
  c.document = { referrer: '', createElement: create, addEventListener() {}, getElementById: id => elements[id] ||= create() };
  c.history = { length: 1 }; c.location = new URL(`https://tamird.github.io/gvisor/draft.html?draft=${key}#pr%3A16522`);
  c.fetch = async name => ({ ok: true, json: async () => name === 'registry.json' ? c.registryInput : c.snapshotInput });
  c.markdownit = () => ({ render: body => body });
  const reader = readFileSync(new URL('./draft-reader.js', import.meta.url), 'utf8');
  vm.runInContext(reader.slice(0, -'readDraft();\n'.length), c);
  await vm.runInContext('readDraft()', c);
  assert.match(elements['draft-context'].textContent, /^History/);
  assert.match(elements['draft-body'].children[0].textContent, /Already delivered.*not an outstanding request/);
  assert.equal(elements['draft-body'].innerHTML, receipt.body);
});


test('source receipts retain pending companion prose across head changes and reject foreign-fork branch publications', () => {
  const c = client(), head = 'a'.repeat(40), base = 'b'.repeat(40);
  const proposal = { status: 'pending', head, baseHead: base, title: 'Proposal', body: 'Enable',
    url: `https://github.com/tamird/gvisor/compare/${base.slice(0, 9)}...${head.slice(0, 9)}` };
  const node = { id: 'branch:analysis', type: 'branch', repo: 'tamird/gvisor', ref: 'topic', head, contributorReview: proposal };
  const pr = { ...attentionNode().github, repo: 'google/gvisor', headRepo: 'tamird/gvisor', ref: 'topic' };
  c.node = node; c.decision = proposal; c.pr = pr;
  assert.ok(vm.runInContext('sourcePublication(node, decision, [pr], "google/gvisor")', c));
  c.pr = { ...pr, repo: 'other/gvisor', url: 'https://github.com/other/gvisor/pull/1' };
  assert.equal(vm.runInContext('sourcePublication(node, decision, [pr], "google/gvisor")', c), null);
  proposal.kind = 'proposal'; proposal.replyBody = 'Fixed.';
  const receipt = { ...proposal, status: 'settled', outcome: 'posted', postedURL: pr.url };
  delete receipt.replyBody;
  c.snapshotInput.publishedDecisions = { [node.id]: [receipt] };
  c.snapshotInput.prs = [{ ...pr, head: 'c'.repeat(40), status: 'closed', feedback: {
    items: [{ kind: 'inline', body: 'Fixed.', author: { login: 'tamird' } }] } }];
  vm.runInContext('liveSnapshot = snapshotInput', c);
  assert.equal(vm.runInContext('pendingDecisions(node).length', c), 1);
  assert.equal(vm.runInContext('contributorDecisionNeedsRefresh(node)', c), false);
  node.settledReviews = [{ ...proposal, outcome: 'posted', postedURL: pr.url }];
  assert.equal(vm.runInContext('pendingDecisions(node).length', c), 0);
  proposal.replyBody = 'Another reply.';
  assert.equal(vm.runInContext('pendingDecisions(node).length', c), 1);
});


test('details expose current source-bound actions before curated history', () => {
  const c = client(), node = attentionNode();
  Object.assign(node, { repo: 'google/gvisor', head: node.github.head, summary: 'Earlier qualification diary.',
    followup: { owner: 'root', sourceHead: node.github.head, nextAction: 'Identify the coverage performance producer.',
      recheckCondition: 'Exact runtime release provenance and an authorized next step.' } });
  const create = () => ({ children: [], dataset: {}, append(...items) { this.children.push(...items); },
    replaceChildren() { this.children = []; }, setAttribute() {}, addEventListener() {} });
  const details = create();
  c.document = { createElement: create, createTextNode: textContent => ({ textContent }), getElementById: id => id === 'details' ? details : {} };
  c.location = new URL('https://tamird.github.io/gvisor/'); c.nodeInput = node;
  const render = () => {
    vm.runInContext('model = {nodes: [nodeInput], edges: []}; selected = nodeInput.id; drawDetails()', c);
    return details.children.find(child => child.className === 'detail-section current-work');
  };
  const text = el => [el.textContent || '', ...(el.children || []).map(text)].join(' ');
  let work = render();
  for (const expected of ['Current work', 'Owner: root', node.followup.nextAction, node.followup.recheckCondition])
    assert.ok(text(work).includes(expected), expected);
  assert.ok(!text(work).includes(node.summary));
  assert.ok(details.children.indexOf(work) < details.children.findIndex(child => child.className === 'curated-notes'));
  assert.ok(details.children.findIndex(child => child.className === 'detail-section pr-attributes') < details.children.indexOf(work));
  node.followup.sourceHead = 'b'.repeat(40);
  assert.equal(render(), undefined);
  node.followup.sourceHead = node.head;
  node.github.head = 'c'.repeat(40);
  assert.equal(render(), undefined);
  delete node.github.head;
  c.workParent = create();
  vm.runInContext('appendFollowupWork(workParent, nodeInput)', c);
  assert.equal(c.workParent.children.length, 0);
  node.github.head = node.head; node.github.status = 'closed';
  assert.equal(render(), undefined);
  node.github.status = 'open'; node.github.branchHead = 'd'.repeat(40);
  assert.equal(render(), undefined);
  delete node.github.branchHead;
  delete node.github;
  assert.equal(render(), undefined);
  Object.assign(node, { id: 'branch:coverage', type: 'branch', repo: 'tamird/gvisor', status: 'Agent work' });
  work = render();
  assert.ok(text(work).includes(node.followup.nextAction));
  node.status = 'retired';
  assert.equal(render(), undefined);
});

test('review planning uses the head project gate including author credit', () => {
  const c = client();
  c.pr = { repo: 'google/gvisor', checks: { contexts: [{ kind: 'status', name: 'maintainer-approval/master',
    state: 'PENDING', url: 'https://github.com/gvisor/gvisor/actions/runs/123',
    description: 'Maintainer approvals: 1, needs 2.' }] } };
  const count = () => vm.runInContext('reviewAgreements(pr)', c);
  assert.equal(count().remaining, 1);
  c.pr.checks.contexts[0].description = 'Maintainer approvals: 0, needs 1 (the author is a maintainer).';
  assert.equal(count().remaining, 1);
  c.pr.checks.contexts[0].description = 'Maintainer approvals: 1, needs 1 (the author is a maintainer).';
  c.pr.checks.contexts[0].state = 'SUCCESS';
  assert.equal(count().remaining, 0);
  c.pr.checks.contexts[0].description = "#17836: Maintainer approvals: 1, needs 1 (the author is a maintainer).";
  assert.equal(count().remaining, 0);
  c.pr.checks.contexts[0].description = 'Maintainer approvals: 0, needs 1 (2 if the author did not push the head commit).';
  c.pr.checks.contexts[0].state = 'PENDING';
  assert.equal(count().known, false);
  assert.equal(count().upper, 2);
  c.pr.checks.contexts[0].description = "Maintainer approvals: 1, needs 1 (2 if the author did not push the head commit).";
  assert.equal(count().remaining, 1);
});

test('review suggestions preserve native approvals independently of merge readiness', () => {
  const c = client(), head = 'b2b018bfebc6ecd5e1f7e4b8dd32ad66d0b6e8b3';
  c.pr = { repo: 'google/gvisor', authorLogin: 'writer', head, reviewsComplete: true,
    reviewRequestsComplete: true, headHistoryComplete: true, headCommittedAt: '2026-11-28T10:00:00Z',
    headIntroducedAt: '2026-11-28T10:01:00Z', maintainerReviewers: ['zkoopmans'],
    feedback: { items: [{ kind: 'review', state: 'APPROVED', author: { __typename: 'User', login: 'zkoopmans' },
      submittedAt: '2026-11-28T10:02:00Z', commit: { oid: head } }] },
    files: ['pkg/foo/foo.go'], filesComplete: true, reviewRequests: [{ login: 'requested' }] };
  c.snapshot = { reviewerActivity: { logins: ['zkoopmans', 'writer', 'requested', 'other'] },
    reviewerSpecialties: { 'pkg/foo': ['zkoopmans', 'writer', 'requested', 'other'] } };
  const candidates = () => vm.runInContext('reviewCandidates(pr, snapshot)', c);
  assert.deepEqual(Array.from(candidates(), x => x.login), ['requested', 'other']);
  assert.equal(candidates()[0].requested, true);
  c.snapshot.reviewerActivity.logins.push('recent');
  c.snapshot.reviewerActivity.observations = [{ login: 'recent', at: '2026-11-30T10:00:00Z' }];
  c.snapshot.reviewerSpecialties['pkg/foo'].push('recent');
  assert.deepEqual(Array.from(candidates(), x => x.login), ['requested', 'recent', 'other']);
  c.snapshot.checkedAt = '2026-12-01T10:00:00Z';
  c.pr.reviewTimeline = { items: [{ kind: 'request', reviewer: { login: 'requested' }, at: '2026-11-01T10:00:00Z' }] };
  assert.deepEqual(Array.from(candidates(), x => x.login), ['recent', 'other', 'requested']);
  assert.equal(candidates().at(-1).requested, true);
  assert.equal(candidates().at(-1).oldRequest, true);
  c.pr.reviewRequests.push({ login: 'on-hiatus' }, { __typename: 'Team', login: 'team' });
  const outsideRoster = () => vm.runInContext('requestsOutsideMaintainerRoster(pr, snapshot)', c);
  assert.deepEqual(Array.from(outsideRoster(), x => x.login), ['on-hiatus']);
  assert.deepEqual(Array.from(candidates(), x => x.login), ['recent', 'other', 'requested']);

  c.pr.reviewTimeline.items[0].at = '2026-11-30T10:00:00Z';
  assert.equal(candidates()[0].login, 'requested');
  // #16962: native approval survives reassociation to a head pushed later.
  c.pr.feedback.items[0].submittedAt = '2026-11-25T20:05:23Z';
  c.pr.headCommittedAt = '2026-11-25T21:11:01Z';
  c.pr.headIntroducedAt = '2026-11-25T23:51:51Z';
  assert.ok(!candidates().some(x => x.login === 'zkoopmans'));
  c.pr.feedback.items[0].commit.oid = 'b'.repeat(40);
  assert.ok(!candidates().some(x => x.login === 'zkoopmans'));
  c.pr.filesComplete = false;
  assert.ok(candidates().some(x => x.login === "requested"));
  delete c.pr.headIntroducedAt;
  c.pr.feedback.items[0].commit.oid = head;
  assert.ok(!candidates().some(x => x.login === "zkoopmans"));
  c.pr.reviewRequests.push({ login: 'zkoopmans' });
  c.pr.reviewTimeline = { items: [{ kind: 'request', reviewer: { login: 'zkoopmans' },
    actor: { __typename: 'User', login: 'writer' }, at: '2026-11-26T10:00:00Z' }] };
  assert.ok(candidates().some(x => x.login === 'zkoopmans' && x.requested));
  c.pr.reviewTimeline.items = [];
  assert.ok(!candidates().some(x => x.login === 'zkoopmans'));
});

test('review ranking rewards smaller diffs, remaining approvals and active dependencies', () => {
  const c = client();
  c.nodes = [1, 2, 3].map(number => ({ id: `pr:${number}`, type: 'pr', number,
    github: { repo: 'google/gvisor', changedFiles: 2, additions: 20, deletions: 10,
      checks: { contexts: [{ kind: 'status', name: 'maintainer-approval/master', state: 'PENDING',
        url: 'https://github.com/gvisor/gvisor/actions/runs/123', description: 'Maintainer approvals: 0, needs 2.' }] } } }));
  vm.runInContext('model = { nodes, edges: [] }; impact = () => ({ prs: 0 })', c);
  const score = n => { c.n = n; return vm.runInContext('reviewPlan(nodes[n], {})', c); };
  c.nodes[1].github.additions = 2000;
  assert.ok(score(0).score > score(1).score);
  c.nodes[1].github = JSON.parse(JSON.stringify(c.nodes[0].github));
  c.nodes[1].github.checks.contexts[0].description = 'Maintainer approvals: 1, needs 2.';
  assert.ok(score(1).score > score(0).score);
  delete c.nodes[2].github.additions;
  assert.equal(score(2).score, null);
  vm.runInContext('impact = id => ({ prs: id === "pr:1" ? 3 : 0 })', c);
  assert.equal(score(0).value, 4);
});


test('review footprint separates retired patch text without discounting code or fixtures', () => {
  const c = client();
  c.pr = { head: 'a'.repeat(40), changedFiles: 5, additions: 5, deletions: 188,
    fileChanges: { head: 'a'.repeat(40), complete: true, items: [
      { path: 'MODULE.bazel', additions: 1, deletions: 12, changeType: 'MODIFIED' },
      { path: 'tools/BUILD', additions: 0, deletions: 2, changeType: 'MODIFIED' },
      { path: 'tools/licensecheck/dependencies.yaml', additions: 4, deletions: 4, changeType: 'MODIFIED' },
      { path: 'tools/one.patch', additions: 0, deletions: 56, changeType: 'DELETED' },
      { path: 'tools/two.patch', additions: 0, deletions: 114, changeType: 'DELETED' },
    ] } };
  const footprint = () => vm.runInContext('reviewFootprint(pr)', c);
  assert.equal(footprint().label, 'Trivial');
  assert.equal(footprint().lines, 193);
  assert.equal(footprint().editedLines, 23);
  assert.equal(footprint().retiredLines, 170);
  c.pr.fileChanges.items[3].path = 'pkg/old.go';
  assert.equal(footprint().editedLines, 79);
  assert.equal(footprint().label, 'Small');
  c.pr.fileChanges.items[4].path = 'tools/testdata/license.txt';
  assert.equal(footprint().editedLines, 193);
  c.pr.fileChanges.items[4].path = 'pkg/example_test.go';
  assert.equal(footprint().editedLines, 193);
});

test('incomplete, inconsistent and stale file data never lightens a patch', () => {
  const c = client();
  c.pr = { head: 'a'.repeat(40), changedFiles: 1, additions: 0, deletions: 1000,
    fileChanges: { head: 'a'.repeat(40), complete: true,
      items: [{ path: 'old.patch', additions: 0, deletions: 1000, changeType: 'DELETED' }] } };
  const footprint = () => vm.runInContext('reviewFootprint(pr)', c);
  assert.equal(footprint().label, 'Trivial');
  c.pr.fileChanges.complete = false;
  assert.equal(footprint().label, 'Large');
  c.pr.fileChanges.complete = true; c.pr.fileChanges.head = 'b'.repeat(40);
  assert.equal(footprint().retiredLines, 0);
  c.pr.fileChanges.head = c.pr.head; c.pr.fileChanges.items[0].deletions = 999;
  assert.equal(footprint().label, 'Large');
  delete c.pr.additions;
  assert.equal(footprint().label, 'Unknown');
  assert.equal(footprint().weight, null);
});

test('unrecorded repository approval policy has no invented review-cost rank', () => {
  const c = client();
  c.node = { id: 'pr:other:1', github: { repo: 'other/repo', additions: 1, deletions: 1, changedFiles: 1 } };
  vm.runInContext('impact = () => ({ prs: 0 })', c);
  const plan = vm.runInContext('reviewPlan(node, {})', c);
  assert.equal(plan.score, null);
  assert.equal(vm.runInContext('reviewAgreementLabel(node.github, reviewAgreements(node.github))', c), 'Review requirement unknown');
  c.node.github.head = 'a'.repeat(40);
  c.node.github.authorLogin = 'writer';
  c.node.github.reviewOpinions = { head: c.node.github.head, complete: true, items: ['one', 'two'].map(login =>
    ({ state: 'APPROVED', author: { login, __typename: 'User' } })) };
  assert.equal(vm.runInContext('reviewPlan(node, {}).reviewComplete', c), false);
  assert.equal(vm.runInContext('reviewAgreementLabel(node.github, reviewAgreements(node.github))', c), 'Review requirement unknown');
  delete c.node.github.reviewOpinions;
  c.node.github.repo = 'google/gvisor';
  assert.equal(vm.runInContext('reviewAgreementLabel(node.github, reviewAgreements(node.github))', c), '1–2 more agreements (unverified)');
});

test('live review planning retires closed rows and separates re-review from current-head credit', () => {
  const c = client();
  const head = 'b'.repeat(40), prior = 'a'.repeat(40);
  c.old = { github: { head: prior, files: ['old.go'], checks: { contexts: [{ state: 'SUCCESS' }] } } };
  c.row = { id: 'pr:3', repo: 'google/gvisor', events: [
    { id: 1, event: 'reviewed', user: { type: 'User', login: 'alice' }, state: 'approved', commit_id: prior,
      submitted_at: '2026-10-12T12:00:00Z' },
    { id: 2, event: 'reviewed', user: { type: 'User', login: 'bob' }, state: 'approved', commit_id: head,
      submitted_at: '2026-10-12T13:00:00Z' },
    { event: 'review_requested', requested_reviewer: { login: 'alice' }, actor: { type: 'Bot' }, created_at: '2026-10-12T14:00:00Z' },
  ], detail: { number: 3, title: 'Changed', head: { sha: head }, user: { login: 'writer' }, state: 'open',
    requested_reviewers: [{login:'alice'}], labels: [], changed_files: 1, additions: 2, deletions: 0 } };
  vm.runInContext("liveSnapshot = { reviewerActivity: { logins: ['alice','bob'] } }", c);
  const node = () => vm.runInContext('liveReviewNode(row, old)', c);
  c.pr = node().github;
  assert.deepEqual(Array.from(c.pr.files), []);
  assert.deepEqual(Array.from(c.pr.checks.contexts), []);
  assert.deepEqual(Array.from(vm.runInContext('planningApprovers(pr)', c)), ['alice', 'bob']);
  assert.equal(vm.runInContext('reviewAgreements(pr).approvals', c), 1);
  c.row.events.at(-1).actor.type = 'User';
  c.pr = node().github;
  assert.deepEqual(Array.from(vm.runInContext('planningApprovers(pr)', c)), ['bob']);
  c.item = { repository_url: 'https://api.github.com/repos/gvisor/gvisor', number: 3, pull_request: {}, state: 'closed',
    updated_at: '2026-10-12T15:00:00Z' };
  const state = () => vm.runInContext("recordReviewActivity(item, new Map()); reviewUpdates.get('pr:3').state", c);
  assert.equal(state(), 'closed');
  c.item.state = 'open';
  assert.equal(state(), 'open');
});

test('an open review page discovers changed PRs and reports a failed later check', async () => {
  const c = client(), head = 'e'.repeat(40);
  const result = (data, status = 200) => ({ ok: status === 200, status, json: async () => data, headers: { get: () => null } });
  c.document = { visibilityState: 'visible' };
  c.location = { hostname: 'tamird.github.io' };
  c.AbortSignal = AbortSignal;
  const calls = [];
  c.fetch = async (url, options) => {
    assert.equal(options.credentials, 'omit');
    calls.push(url);
    if (url.includes('search/issues')) return result({ items: [{ number: 42, repository_url: 'https://api.github.com/repos/gvisor/gvisor',
      pull_request: {}, state: 'open', updated_at: '2026-10-12T12:00:00Z' }] });
    if (url.endsWith('/pulls/42')) return result({ number: 42, state: 'open', draft: false, head: { sha: head } });
    if (url.includes('/timeline?')) return result([]);
    if (url.includes('/commits/' + head + '/status')) return result({ statuses: [] });
    assert.fail(url);
  };
  vm.runInContext("view='reviews'; liveSnapshot=snapshotInput; model={nodes:[]}; drawReviewPlans=()=>{}", c);
  await vm.runInContext('refreshReviewActivity()', c);
  assert.equal(calls.length, 4);
  assert.equal(vm.runInContext("reviewUpdates.get('pr:42').ready", c), true);
  const checked = vm.runInContext('reviewScanAt', c);
  c.fetch = () => result({}, 429);
  await vm.runInContext('reviewAttemptAt=0; refreshReviewActivity()', c);
  assert.equal(vm.runInContext('reviewScanAt', c), checked);
  assert.match(vm.runInContext('reviewScanMessage', c), /429/);
});

test('withdrawn opening proposals need no comparison until approved or published', () => {
  const c = client(), before = 'a'.repeat(40), after = 'b'.repeat(40);
  c.node = { type: 'branch', repo: 'tamird/gvisor', ref: 'proposal', head: after };
  c.decision = { kind: 'proposal', head: after };
  c.prs = []; c.receipts = [];
  const needsComparison = () => vm.runInContext(
    'proposalNeedsComparison(node, decision, prs, "google/gvisor", receipts)', c);
  for (const outcome of ['withdrawn', 'revision-requested']) {
    const review = { kind: 'proposal', head: before, outcome,
      url: 'https://github.com/tamird/gvisor/commit/' + before };
    c.node.settledReviews = [review];
    assert.equal(needsComparison(), false, outcome);
    for (const approval of [{ outcome: 'approved' }, { outcome: 'APPROVED' },
      { outcome: 'approved-with-changes' }, { approvalOutcome: 'approved' },
      { status: 'delivered' }, { postedURL: 'https://github.com/google/gvisor/pull/1' }]) {
      c.receipts = [{ kind: 'proposal', head: before, ...approval }];
      assert.equal(needsComparison(), true, JSON.stringify(approval));
    }
    c.receipts = [];
    c.prs = [{ repo: 'google/gvisor', number: 1, head: before,
      url: 'https://github.com/google/gvisor/pull/1', headRepo: 'tamird/gvisor',
      ref: 'proposal', status: 'merged' }];
    assert.equal(needsComparison(), true, 'published predecessor');
    c.prs[0].status = 'closed';
    assert.equal(needsComparison(), true, 'closed published predecessor');
    c.prs = [];
    c.node.refinement = { before: { head: before }, after: { head: after } };
    assert.equal(needsComparison(), true, 'explicit refinement');
    delete c.node.refinement;
  }
  for (const outcome of ['approved', 'changes-requested', undefined]) {
    c.node.settledReviews = [{ kind: 'proposal', head: before, outcome }];
    assert.equal(needsComparison(), true, String(outcome));
  }
});
