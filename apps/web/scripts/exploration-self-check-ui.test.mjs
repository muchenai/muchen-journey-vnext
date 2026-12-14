import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import * as jsxRuntime from 'react/jsx-runtime';
import { renderToStaticMarkup } from 'react-dom/server';
import ts from 'typescript';

function hooks() {
  const slots = []; let cursor = 0; let effects = [];
  const same = (a, b) => a && b && a.length === b.length && a.every((item, index) => Object.is(item, b[index]));
  return {
    react: {
      useState(initial) { const index = cursor++; if (!(index in slots)) slots[index] = typeof initial === 'function' ? initial() : initial; return [slots[index], value => { slots[index] = typeof value === 'function' ? value(slots[index]) : value; }]; },
      useRef(initial) { return slots[cursor++] ??= { current: initial }; },
      useCallback(callback, dependencies) { const index = cursor++; if (!slots[index] || !same(slots[index].dependencies, dependencies)) slots[index] = { callback, dependencies }; return slots[index].callback; },
      useEffect(callback, dependencies) { const index = cursor++; if (!slots[index] || !same(slots[index].dependencies, dependencies)) { const previous = slots[index]; effects.push(() => { previous?.cleanup?.(); slots[index].cleanup = callback(); }); slots[index] = { dependencies }; } },
      useLayoutEffect(callback, dependencies) { const index = cursor++; if (!slots[index] || !same(slots[index].dependencies, dependencies)) { const previous = slots[index]; effects.push(() => { previous?.cleanup?.(); slots[index].cleanup = callback(); }); slots[index] = { dependencies }; } },
    },
    render(callback) { cursor = 0; return callback(); },
    commit() { const pending = effects; effects = []; pending.forEach(effect => effect()); },
    unmount() { slots.forEach(slot => slot?.cleanup?.()); },
  };
}
const compiled = new Map();
function load(file, dependencies, globals = {}) {
  const loadedModule = { exports: {} };
  if (!compiled.has(file)) compiled.set(file, ts.transpileModule(readFileSync(new URL(`../src/app/project29/${file}`, import.meta.url), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText);
  const source = compiled.get(file);
  vm.runInNewContext(source, { window: { setTimeout(callback) { callback(); return 0; } }, clearTimeout() {}, module: loadedModule, exports: loadedModule.exports, URL, require: name => name === './useGraduationWindow' ? load('useGraduationWindow.ts', dependencies, globals) : name === './explorationTaskState' ? load('explorationTaskState.ts', {}) : ({ 'react/jsx-runtime': jsxRuntime, './useCanvasDialogBounds': { useCanvasDialogBounds: () => true }, ...dependencies })[name] ?? {}, ...globals });
  return loadedModule.exports;
}
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done; }); return { promise, resolve }; };
const response = (data, ok = true) => ({ ok, json: async () => data });
const settle = () => new Promise(resolve => setImmediate(resolve));
const answer = '通过阅读任务材料，我记录了对公司业务和价值观的理解，并准备结合自己的岗位实践，补充具体行动和待确认的问题。';
const task = { id: 'task-one', title: '后台配置任务', versionId: 'version-one', assignmentId: 'assignment-one', revision: 4, status: 'active', reviewMode: 'HUMAN', completionMode: 'assessment', answer };
function find(node, predicate) {
  if (Array.isArray(node)) { for (const child of node) { const found = find(child, predicate); if (found) return found; } return undefined; }
  if (!node || typeof node !== 'object') return undefined;
  if (predicate(node)) return node;
  return find(node.props?.children, predicate);
}
test('graduation refreshes at 14:00 and redacts the issued code at midnight even if the refresh fails', async () => {
  let timer, delay, posts = 0, offline = false;
  let graduation = { status: 'AVAILABLE', timeOpen: false, serverNow: '2026-12-13T05:59:59Z', nextTimeChangeAt: '2026-12-13T06:00:00Z' };
  const h = hooks();
  const { useExplorationTasks } = load('ExplorationTaskHall.tsx', { react: h.react }, {
    crypto: { randomUUID: () => 'unlock-test' },
    fetch: async (_url, options) => {
      if (offline) throw Error('offline');
      if (options.method === 'POST') {
        posts++;
        graduation = { ...graduation, status: 'READY', code: 'MJ-TEST0000', serverNow: '2026-12-13T15:59:58Z' };
      }
      return response({ items: [], treasures: { items: [], pendingDrops: [], graduation } });
    },
    window: { setTimeout(callback, ms) { timer = callback; delay = ms; return 1; }, clearTimeout() {}, setInterval: () => 1, addEventListener() {}, removeEventListener() {} },
    document: { hidden: false, addEventListener() {}, removeEventListener() {} }, clearInterval() {},
  });
  const render = () => { const flow = h.render(() => useExplorationTasks(true)); h.commit(); return flow; };
  render();
  await settle();
  assert.equal(await render().unlockGraduation(), false);
  assert.equal(posts, 0);
  assert.equal(delay, 1000);
  graduation = { status: 'AVAILABLE', timeOpen: true, serverNow: '2026-12-13T06:00:00Z', nextTimeChangeAt: '2026-12-13T16:00:00Z' };
  timer();
  await settle();
  assert.equal(await render().unlockGraduation(), true);
  assert.equal(posts, 1);
  assert.equal(render().treasures.graduation.code, 'MJ-TEST0000');
  assert.equal(delay, 2000);
  offline = true;
  timer();
  await settle();
  assert.equal(render().treasures.graduation.timeOpen, false);
  assert.equal(render().treasures.graduation.code, null);
  assert.equal(await render().unlockGraduation(), false);
  h.unmount();
});

test('exploration cancellation never sends a write or changes the claimed task or saved answer', async () => {
  for (const extra of [{ reviewMode: 'AI' }, { reviewMode: 'HUMAN' }, { completionMode: 'learning' }, { completionMode: 'checkin' }]) {
    const h = hooks(), posts = [], current = { ...task, ...extra };
    const { useExplorationTasks } = load('ExplorationTaskHall.tsx', { react: h.react }, {
      fetch: async (_url, options) => {
        if (options?.method === 'POST') posts.push(JSON.parse(options.body));
        return response({ items: [current] });
      },
      window: { setInterval: () => 1, addEventListener() {}, removeEventListener() {} },
      document: { hidden: false, addEventListener() {}, removeEventListener() {} }, clearInterval() {},
    });
    const render = () => h.render(() => useExplorationTasks(true));
    render(); h.commit(); await settle();
    const before = render().tasks[0];
    assert.equal(await render().mutate(current, 'cancel', '尚未保存的修改'), null);
    assert.equal(await render().mutate(current, 'cancel', ''), null);
    const after = render();
    assert.equal(posts.length, 0);
    assert.equal(after.tasks[0], before);
    assert.equal(after.tasks[0].answer, answer);
    assert.equal(after.tasks[0].status, 'active');
    assert.equal(after.busy, false);
    assert.match(after.error, /探索营任务接取后不能取消/);
    h.unmount();
  }
});

test('the server-provided training mode sends one submit, records completion and blocks a stale retry', async () => {
  const h = hooks(), posts = [];
  const direct = { ...task, submitToComplete: true };
  const { useExplorationTasks } = load('ExplorationTaskHall.tsx', { react: h.react }, {
    crypto: { randomUUID: () => 'submission-key' },
    fetch: async (_url, options) => {
      if (options?.method !== 'POST') return response({ items: [direct] });
      posts.push(JSON.parse(options.body));
      return response({ ...direct, status: 'completed', revision: 5 });
    },
    window: { setInterval: () => 1, addEventListener() {}, removeEventListener() {} },
    document: { addEventListener() {}, removeEventListener() {} }, clearInterval() {},
  });
  const flow = () => h.render(() => useExplorationTasks(true));
  flow(); h.commit(); await settle();
  assert.equal(flow().runSelfCheck, undefined);
  assert.equal((await flow().mutate(direct, 'submit', answer)).status, 'completed');
  assert.equal(await flow().mutate(direct, 'submit', answer), null);
  assert.equal(posts.length, 1);
  assert.equal(posts[0].command, 'submit');
  assert.equal(posts[0].answer, answer);
  h.unmount();
});

const taskListComponents = load('ExplorationTaskList.tsx', {});
function detailHarness(tasks, selectedId, overrides = {}) {
  const h = hooks();
  const Learning = () => null;
  const Assessment = () => null;
  const Entry = () => null;
  const Material = () => null;
  const { ExplorationTaskHall } = load('ExplorationTaskHall.tsx', { react: h.react,
    './ExplorationTaskList': taskListComponents,
    './ExplorationLearningActions': { ExplorationLearningActions: Learning, ExplorationAssessmentActions: Assessment, ExplorationAssessmentEntry: Entry },
    './ExplorationLearningMaterial': { ExplorationLearningMaterial: Material },
    './useVillageTasks': { isVillageTaskClaimed: item => item.claimed ?? !!item.assignmentId },
  });
  let blocked = 0;
  let closed = 0;
  const shared = { tasks, loading: false, error: '', busy: false, refresh: async () => shared.tasks,
    mutate: async () => null, completeLearning: async () => null, ...overrides };
  const props = { detailOnly: true, initialTaskId: selectedId, sharedExploration: shared,
    onTaskClose() { closed++; }, onTaskBlocked() { blocked++; } };
  return { ...h, shared, Learning, Assessment, Entry, Material,
    get blocked() { return blocked; }, get closed() { return closed; },
    render: (patch = {}) => { Object.assign(props, patch); return h.render(() => ExplorationTaskHall(props)); } };
}

test('a locked task deep link never renders learning materials or a result form', () => {
  const h = detailHarness([{ ...task, status: 'locked', claimed: false, assignmentId: null,
    materials: [{ name: '锁定二维码', type: 'image' }], completionMode: 'learning' }], task.id);
  let tree = h.render();
  assert.equal(find(tree, node => node.type === h.Material || node.type === h.Learning || node.type === h.Assessment), undefined);
  h.commit();
  assert.equal(h.blocked, 1);
  assert.equal(h.closed, 1);
  tree = h.render();
  assert.equal(find(tree, node => node.type === h.Material), undefined);
  h.unmount();
});

test('review notification opens and focuses only the explicitly requested task feedback', () => {
  const h = hooks(), calls = [];
  const { ExplorationTaskHall } = load('ExplorationTaskHall.tsx', { react: h.react,
    './ExplorationTaskList': taskListComponents,
    './useVillageTasks': { isVillageTaskClaimed: item => !!item.assignmentId } });
  const reviewed = { ...task, status: 'returned', reviewMode: 'HUMAN', completionMode: 'assessment', materials: [], requirements: [], criteria: [],
    feedback: { text: '请补充你的实际行动', at: '2026-11-18T10:00:00Z', decision: 'REQUEST_REVISION' } };
  const props = { detailOnly: true, initialTaskId: task.id, openFeedback: true,
    sharedExploration: { tasks: [reviewed], loading: false, error: '', busy: false } };
  const render = () => h.render(() => ExplorationTaskHall(props));
  let tree = render();
  const panel = find(tree, node => node.props?.className === 'ex-review-feedback');
  assert.equal(panel.props.tabIndex, -1);
  assert.equal(panel.props['aria-label'], '任务反馈');
  assert.match(renderToStaticMarkup(panel), /请补充你的实际行动/);
  const body = { scrollTop: 20 };
  const element = { open: false, querySelector: () => body, showModal() { this.open = true; }, close() { this.open = false; } };
  find(tree, node => node.type === 'dialog').props.ref.current = element;
  panel.props.ref.current = { scrollIntoView: options => calls.push(['scroll', options.block]), focus: options => calls.push(['focus', options.preventScroll]) };
  h.commit();
  assert.equal(element.open, true);
  assert.deepEqual(calls, [['scroll', 'center'], ['focus', true]]);
  props.openFeedback = false;
  tree = render(); h.commit();
  assert.equal(calls.length, 2, 'Opening a task normally does not jump to review feedback');
  props.openFeedback = true;
  props.initialTaskId = 'other-task';
  render(); h.commit();
  assert.equal(calls.length, 2, 'The previous task feedback must not be focused for a different notification target');
  h.unmount();
});

test('historical assessment feedback remains available without offering a new self check', () => {
  for (const [reviewMode, source] of [['HUMAN', 'AI'], ['AI', 'HUMAN'], ['AI', undefined], ['HUMAN', undefined]]) {
    const current = { ...task, status: 'completed', reviewMode, materials: [], requirements: [], criteria: [],
      feedback: { text: '按真实评分标准完成。', at: '2026-11-18T10:00:00Z', decision: 'PASS', source } };
    const h = detailHarness([current], current.id);
    const panel = find(h.render(), node => node.props?.className === 'ex-review-feedback');
    assert.equal(panel.props['aria-label'], '任务反馈');
    const html = renderToStaticMarkup(panel);
    assert.match(html, /审核通过 · 这一步完成了/);
    assert.doesNotMatch(html, /重新评测|自测/);
    h.unmount();
  }
});

test('completion by submission has its own feedback label', () => {
  const direct = { ...task, status: 'completed', submitToComplete: true, materials: [], requirements: [], criteria: [],
    feedback: { text: '已保存任务成果。', at: '2026-11-30T10:00:00Z', decision: 'PASS', source: 'SUBMISSION' } };
  const h = detailHarness([direct], direct.id);
  const panel = find(h.render(), node => node.props?.className === 'ex-review-feedback');
  assert.equal(panel.props['aria-label'], '成果提交记录');
  assert.match(renderToStaticMarkup(panel), /成果已提交 · 任务已完成/);
  assert.doesNotMatch(renderToStaticMarkup(panel), /AI 评测通过|审核通过/);
  h.unmount();
});

test('learning completion waits for the fresh catalog and uses it to enter the newly unlocked next task', async () => {
  const first = { ...task, id: 'first', order: 1, completionMode: 'learning', materials: [] };
  const next = { ...task, id: 'next', order: 2, status: 'locked', claimed: false, assignmentId: null,
    completionMode: 'learning', materials: [] };
  const fresh = deferred();
  let reads = 0;
  const h = detailHarness([first, next], first.id, {
    completeLearning: async () => ({ ...first, status: 'completed' }),
    refresh: async () => { reads++; h.shared.tasks = await fresh.promise; return h.shared.tasks; },
  });
  const completing = find(h.render(), node => node.type === h.Learning).props.onComplete(false);
  await settle();
  assert.equal(reads, 1);
  const waiting = find(h.render(), node => node.type === h.Learning);
  assert.equal(waiting.props.task.id, first.id);
  assert.equal(waiting.props.busy, true);
  fresh.resolve([{ ...first, status: 'completed' }, { ...next, status: 'active' }]);
  assert.equal(await completing, true);
  h.render(); h.commit();
  const continued = find(h.render(), node => node.type === h.Learning);
  assert.equal(continued.props.task.id, next.id);
  assert.equal(continued.props.task.status, 'active');
  assert.equal(continued.props.busy, false);
  h.unmount();
});

test('a learning reward suspends the completed task and waits for collection before entering the next task once', async () => {
  const first = { ...task, id: 'first', order: 1, completionMode: 'learning', materials: [] };
  const next = { ...task, id: 'next', order: 2, status: 'locked', completionMode: 'learning', materials: [] };
  let completions = 0, refreshes = 0;
  const h = detailHarness([first, next], first.id, {
    completeLearning: async () => { completions++; return { ...first, status: 'completed' }; },
    refresh: async () => {
      refreshes++;
      h.shared.tasks = [{ ...first, status: 'completed' }, { ...next, status: 'active' }];
      return h.shared.tasks;
    },
  });
  const events = [];
  const nativeDialog = {
    open: false,
    showModal() { this.open = true; events.push('open-task'); },
    close() { this.open = false; events.push('hide-task'); },
    querySelector: () => null,
  };
  let tree = h.render();
  find(tree, node => node.type === 'dialog').props.ref.current = nativeDialog;
  h.commit();
  assert.equal(nativeDialog.open, true);
  await find(tree, node => node.type === h.Learning).props.onComplete(false);
  tree = h.render({ suspended: true }); h.commit();
  assert.equal(nativeDialog.open, false, 'The task dialog must leave the top layer for the chest');
  assert.equal(find(tree, node => node.type === h.Learning).props.task.id, first.id);
  assert.equal(find(tree, node => node.type === h.Learning).props.task.status, 'completed');
  assert.equal(find(tree, node => node.type === h.Learning).props.busy, true);
  h.shared.busy = true;
  tree = h.render(); h.commit();
  assert.equal(nativeDialog.open, false, 'Acknowledgment writes must not reopen the task over the chest');
  assert.equal(find(tree, node => node.type === h.Learning).props.task.id, first.id);
  h.shared.busy = false;
  tree = h.render(); h.commit();
  assert.equal(find(tree, node => node.type === h.Learning).props.task.id, first.id, 'A failed acknowledgment still waits');
  h.render({ suspended: false }); h.commit();
  tree = h.render(); h.commit();
  assert.equal(find(tree, node => node.type === h.Learning).props.task.id, next.id);
  assert.equal(nativeDialog.open, true);
  h.render(); h.commit();
  assert.equal(completions, 1);
  assert.equal(refreshes, 1);
  assert.deepEqual(events, ['open-task', 'hide-task', 'open-task']);
  h.unmount();
});

test('completion holds the treasure gate through catalog refresh and waits for the parent presentation decision', async () => {
  for (const dropped of [false, true]) {
    const first = { ...task, id: 'first', order: 1, completionMode: 'learning', materials: [] };
    const next = { ...first, id: 'next', order: 2, status: 'locked' };
    const fresh = deferred(), transitions = [];
    const report = busy => transitions.push(busy);
    const h = detailHarness([first, next], first.id, {
      completeLearning: async () => {
        h.shared.tasks = [{ ...first, status: 'completed' }, next];
        return h.shared.tasks[0];
      },
      refresh: async () => { h.shared.tasks = await fresh.promise; return h.shared.tasks; },
    });
    let tree = h.render({ onTransitionBusyChange: report });
    h.commit();
    const completing = find(tree, node => node.type === h.Learning).props.onComplete(false);
    await settle();
    tree = h.render(); h.commit();
    assert.equal(transitions.at(-1), true, 'The parent cannot start chest acknowledgment during catalog refresh');
    assert.equal(find(tree, node => node.type === h.Learning).props.task.id, first.id);
    fresh.resolve([{ ...first, status: 'completed' }, { ...next, status: 'active' }]);
    await completing;
    h.render({ continuationReady: false }); h.commit();
    assert.equal(transitions.at(-1), false);
    assert.equal(find(h.render(), node => node.type === h.Learning).props.task.id, first.id,
      'The old render must not continue before the parent decides whether to present a treasure');
    h.render({ continuationReady: true, suspended: dropped }); h.commit();
    tree = h.render();
    assert.equal(find(tree, node => node.type === h.Learning).props.task.id, dropped ? first.id : next.id);
    if (dropped) {
      h.render({ suspended: false }); h.commit();
      assert.equal(find(h.render(), node => node.type === h.Learning).props.task.id, next.id);
    }
    h.unmount();
  }
});

test('resuming after a chest uses the current task catalog when the next task was archived', async () => {
  const first = { ...task, id: 'first', order: 1, completionMode: 'learning', materials: [] };
  const next = { ...first, id: 'next', order: 2 };
  const remaining = { ...first, id: 'remaining', order: 3 };
  const done = { ...first, status: 'completed' };
  const h = detailHarness([first, next, remaining], first.id, {
    completeLearning: async () => { h.shared.tasks = [done, next, remaining]; return done; },
  });
  await find(h.render(), node => node.type === h.Learning).props.onComplete(false);
  h.render({ suspended: true }); h.commit();
  h.shared.tasks = [done, remaining];
  h.render({ suspended: false }); h.commit();
  assert.equal(find(h.render(), node => node.type === h.Learning).props.task.id, remaining.id);
  h.unmount();
});

test('a reward pauses AI and human task dialogs without losing input or advancing their selection', () => {
  for (const reviewMode of ['AI', 'HUMAN']) {
    const current = { ...task, reviewMode, materials: [], requirements: [], criteria: [] };
    const h = detailHarness([current], current.id);
    const formType = h.Assessment;
    let tree = h.render();
    find(tree, node => node.type === formType).props.onAnswer('尚未保存的输入需要保留');
    tree = h.render({ suspended: true }); h.commit();
    assert.equal(find(tree, node => node.type === formType).props.answer, '尚未保存的输入需要保留');
    assert.equal(find(tree, node => node.type === formType).props.busy, true);
    tree = h.render({ suspended: false }); h.commit();
    const resumed = find(h.render(), node => node.type === formType);
    assert.equal(resumed.props.task.id, current.id);
    assert.equal(resumed.props.answer, '尚未保存的输入需要保留');
    assert.equal(resumed.props.busy, false);
    assert.equal(h.closed, 0);
    h.unmount();
  }
});

test('closing or selecting another task while a reward waits cancels the old automatic continuation', async () => {
  for (const leave of ['close', 'switch', 'switch-on-resume', 'version']) {
    const first = { ...task, id: 'first', order: 1, completionMode: 'learning', materials: [] };
    const next = { ...task, id: 'next', order: 2, status: 'active', completionMode: 'learning', materials: [] };
    const other = { ...next, id: 'other', order: 3 };
    const h = detailHarness([first, next, other], first.id, {
      completeLearning: async () => { const done = { ...first, status: 'completed' }; h.shared.tasks = [done, next, other]; return done; },
    });
    const initial = h.render(); h.commit();
    await find(initial, node => node.type === h.Learning).props.onComplete(false);
    if (leave === 'close') {
      const back = find(h.render(), node => node.type === taskListComponents.ExplorationTaskBack);
      assert.equal(back.props.label, '返回任务列表');
      back.type(back.props).props.onClick({ stopPropagation() {} });
      h.render({ initialTaskId: undefined, suspended: true }); h.commit();
    } else if (leave === 'switch') {
      h.render({ initialTaskId: other.id, suspended: true }); h.commit();
      h.render(); h.commit();
    } else if (leave === 'switch-on-resume') {
      h.render({ suspended: true }); h.commit();
      h.render({ initialTaskId: other.id, suspended: false }); h.commit();
    } else {
      h.shared.tasks = h.shared.tasks.map(item => item.id === first.id ? { ...item, versionId: 'new-version' } : item);
      h.render({ suspended: true }); h.commit();
    }
    h.render({ suspended: false }); h.commit();
    const form = find(h.render(), node => node.type === h.Learning);
    if (leave === 'close') assert.equal(form, undefined);
    else assert.equal(form.props.task.id, leave.startsWith('switch') ? other.id : first.id);
    h.unmount();
  }
});

test('collecting the final signout reward closes the finished task without repeating completion', async () => {
  const last = { ...task, id: 'signout', order: 8, completionMode: 'checkin', materials: [] };
  let completions = 0;
  const h = detailHarness([last], last.id, {
    completeLearning: async (_task, confirmed) => {
      assert.equal(confirmed, true);
      completions++;
      h.shared.tasks = [{ ...last, status: 'completed' }];
      return h.shared.tasks[0];
    },
  });
  await find(h.render(), node => node.type === h.Learning).props.onComplete(true);
  h.render({ suspended: true }); h.commit();
  assert.equal(h.closed, 0);
  h.render({ suspended: false }); h.commit();
  assert.equal(h.closed, 1);
  assert.equal(find(h.render(), node => node.type === h.Learning), undefined);
  assert.equal(completions, 1);
  h.unmount();
});

test('assessment submission refreshes the next lock state before the learner can continue', async () => {
  const first = { ...task, order: 1, reviewMode: 'HUMAN', completionMode: 'assessment', claimed: true };
  const next = { ...task, id: 'next', order: 2, status: 'locked', claimed: false, assignmentId: null };
  const calls = [];
  const h = detailHarness([first, next], first.id, {
    mutate: async (_task, command) => { calls.push(command); return { ...first, status: 'pending' }; },
    refresh: async () => { calls.push('refresh'); h.shared.tasks = [{ ...first, status: 'pending' }, { ...next, status: 'active' }]; return h.shared.tasks; },
  });
  assert.equal(await find(h.render(), node => node.type === h.Assessment).props.onAction('submit'), true);
  assert.deepEqual(calls, ['submit', 'refresh']);
  const submitted = find(h.render(), node => node.type === h.Assessment);
  assert.equal(submitted.props.task.status, 'pending');
  assert.equal(h.shared.tasks[1].status, 'active');
  assert.equal(submitted.props.busy, false);
  h.unmount();
});

test('locked tasks cannot send claim, material or completion commands and expose no AI command', async () => {
  const h = hooks();
  const requests = [];
  const locked = { ...task, status: 'locked', claimed: false, assignmentId: null };
  const { useExplorationTasks } = load('ExplorationTaskHall.tsx', { react: h.react }, {
    fetch: async (url, options) => { requests.push({ url, options }); return response({ items: [locked] }); },
    window: { setInterval: () => 1, addEventListener() {}, removeEventListener() {} },
    document: { hidden: false, addEventListener() {}, removeEventListener() {} }, clearInterval() {},
  });
  const render = () => h.render(() => useExplorationTasks(true));
  render(); h.commit(); await settle();
  const flow = render();
  assert.equal(await flow.mutate(locked, 'claim', ''), null);
  assert.equal(await flow.readMaterial(locked, 0), null);
  assert.equal(await flow.completeLearning(locked), null);
  assert.equal(flow.runSelfCheck, undefined);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].options.method, undefined);
  h.unmount();
});

test('foreground catalog refresh shares polling reads and survives an obsolete pre-submission read', async () => {
  const h = hooks();
  const oldRead = deferred();
  const freshRead = deferred();
  const listeners = {};
  let poll;
  let reads = 0;
  const next = { ...task, id: 'next', status: 'locked', claimed: false, assignmentId: null };
  const manual = { ...task, reviewMode: 'HUMAN' };
  const updated = { ...manual, status: 'pending', revision: 5 };
  const fresh = [updated, { ...next, status: 'active' }];
  const { useExplorationTasks } = load('ExplorationTaskHall.tsx', { react: h.react }, {
    crypto: { randomUUID: () => 'submission-key' },
    fetch: (_url, options) => {
      if (options?.method === 'POST') return Promise.resolve(response(updated));
      reads++;
      return reads === 1 ? Promise.resolve(response({ items: [manual, next] })) : reads === 2 ? oldRead.promise : freshRead.promise;
    },
    window: { setInterval: callback => { poll = callback; return 1; }, addEventListener: (event, callback) => { listeners[event] = callback; }, removeEventListener() {} },
    document: { hidden: false, addEventListener() {}, removeEventListener() {} }, clearInterval() {},
  });
  const render = () => h.render(() => useExplorationTasks(true));
  render(); h.commit(); await settle();
  const flow = render();
  const obsolete = flow.refresh();
  assert.equal((await flow.mutate(manual, 'submit', answer)).status, 'pending');
  const foreground = flow.refresh();
  listeners.focus();
  poll();
  assert.equal(flow.refresh(), foreground);
  assert.equal(reads, 3);
  oldRead.resolve(response({ items: [task, next] }));
  assert.equal(await obsolete, undefined);
  assert.equal(flow.refresh(), foreground, 'An obsolete request must not clear the current shared request');
  freshRead.resolve(response({ items: fresh }));
  assert.deepEqual(JSON.parse(JSON.stringify(await foreground)), fresh);
  assert.equal(render().tasks[1].status, 'active');
  h.unmount();
});

test('a failed post-completion refresh preserves completion and never continues from the stale locked catalog', async () => {
  const first = { ...task, id: 'first', order: 1, completionMode: 'learning', materials: [] };
  const next = { ...task, id: 'next', order: 2, status: 'locked', completionMode: 'learning', materials: [] };
  const h = detailHarness([first, next], first.id, {
    completeLearning: async () => { const done = { ...first, status: 'completed' }; h.shared.tasks = [done, next]; return done; },
    refresh: async () => undefined,
  });
  assert.equal(await find(h.render(), node => node.type === h.Learning).props.onComplete(false), true);
  const tree = h.render();
  assert.equal(find(tree, node => node.type === h.Learning).props.task.id, first.id);
  assert.equal(find(tree, node => node.type === h.Learning).props.task.status, 'completed');
  assert.equal(find(tree, node => node.props?.className === 'ex-detail-notice').props.children,
    '完成记录已保存，任务状态暂未刷新，请稍后重试。');
  h.unmount();
});

test('a file-only assessment claims its real pinned task before exposing question downloads', async () => {
  const assessment = { ...task, claimed: false, assignmentId: null, completionMode: 'assessment',
    materials: [{ name: '学习材料.pdf', type: 'file' }], taskFiles: [{ name: '入营题目.docx', type: 'file' }] };
  const calls = [];
  const claim = deferred();
  const h = detailHarness([assessment], task.id, {
    mutate: async (selected, command) => {
      calls.push({ selected, command });
      const updated = await claim.promise;
      h.shared.tasks = [updated];
      return updated;
    },
    readMaterial: async () => { throw new Error('Question documents must not record learning material indices'); },
  });
  let tree = h.render();
  assert.equal(find(tree, node => node.type === h.Entry), undefined, 'A file-only assessment has no missing test-link warning');
  assert.equal(find(tree, node => node.type === h.Material && node.props.group === 'task'), undefined);
  const section = find(tree, node => node.props?.className === 'ex-detail-section ex-task-files-section');
  const start = find(section, node => node.type === 'button');
  start.props.onClick();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].command, 'claim');
  assert.equal(calls[0].selected.versionId, task.versionId);
  assert.equal(calls[0].selected.revision, task.revision);
  tree = h.render();
  assert.equal(find(tree, node => node.type === h.Material && node.props.group === 'task'), undefined);
  assert.equal(find(find(tree, node => node.props?.className?.includes('ex-task-files-section')),
    node => node.type === 'button').props.disabled, true);
  claim.resolve({ ...assessment, claimed: true, assignmentId: 'new-assignment', revision: 1 });
  await settle();
  tree = h.render();
  const question = find(tree, node => node.type === h.Material && node.props.group === 'task');
  assert.equal(question.props.taskId, task.id);
  assert.equal(question.props.index, 0);
  assert.equal(question.props.material.name, '入营题目.docx');
  assert.equal(question.props.onOpened, undefined);
  assert.equal(question.props.opened, undefined);
  assert.match(question.key, /version-one:task:0:/);
  const reading = find(tree, node => node.type === h.Material && !node.props.group);
  assert.equal(reading.props.index, 0, 'Learning and question documents have independent indices');
  assert.equal(reading.props.material.name, '学习材料.pdf');
  assert.equal(reading.props.onOpened, undefined, 'Assessment learning attachments preserve the existing non-reading-completion flow');
  h.unmount();
});

test('a failed claim does not expose question documents and remains retryable', async () => {
  const assessment = { ...task, claimed: false, assignmentId: null, completionMode: 'assessment',
    materials: [], taskFiles: [{ name: '题目.pdf', type: 'file' }] };
  let claims = 0;
  const h = detailHarness([assessment], task.id, { mutate: async () => { claims++; return null; } });
  let tree = h.render();
  find(find(tree, node => node.props?.className?.includes('ex-task-files-section')),
    node => node.type === 'button').props.onClick();
  await settle();
  tree = h.render();
  assert.equal(claims, 1);
  assert.equal(find(tree, node => node.type === h.Material && node.props.group === 'task'), undefined);
  assert.equal(find(find(tree, node => node.props?.className?.includes('ex-task-files-section')),
    node => node.type === 'button').props.disabled, false);
  h.unmount();
});

test('the list and task detail use one panel surface and keep detail actions outside the reading scroller', () => {
  const list = taskListComponents.ExplorationTaskList({ tasks: [], identity: '测试学员' });
  const h = detailHarness([task], task.id);
  const panel = find(h.render(), el => el.props?.className === 'extd-panel');
  assert.equal(panel.type, taskListComponents.ExplorationTaskPanel);
  assert.ok(find(list, el => el.type === panel.type));
  const surface = panel.type(panel.props);
  assert.match(surface.props.className, /exploration-panel-surface/);
  assert.ok(find(surface, el => el.props?.className?.includes('journey-task-panel-tint')));
  const [reader, footer] = panel.props.children;
  assert.equal(reader.props.className, 'extd-content ex-detail-scroll');
  assert.equal(footer.type, 'footer');
  assert.ok(find(footer, el => el.props?.className === 'extd-actions ex-detail-actions'));
  assert.equal(find(reader, el => el.type === 'footer'), undefined);
  h.unmount();
});

test('execution page orders the four sections and shows overlapping requirements only once', () => {
  const current = { ...task, completionMode: 'assessment', requirements: ['提交练习结果。'],
    criteria: ['提交练习结果。', '说明操作依据。'], materials: [], taskFiles: [] };
  const h = detailHarness([current], current.id);
  const body = find(h.render(), el => el.props?.className === 'extd-content ex-detail-scroll');
  const sections = body.props.children.filter(el => el?.type === 'section');
  const headings = Array.from(sections, section => find(section, el => el.type === 'h2').props.id);
  assert.deepEqual(headings, ['ex-detail-requirements-title', 'ex-detail-materials-title', 'ex-detail-files-title', 'ex-detail-submit-title']);
  const requirements = renderToStaticMarkup(sections[0]);
  assert.equal(requirements.split('提交练习结果。').length - 1, 1);
  assert.match(requirements, /说明操作依据。/);
  h.unmount();
});

test('the learner requirements section uses the published author text verbatim for every task mode', () => {
  const description = '摸清各部门职责与办事路径。\n遇到事情知道该找谁、怎么找。';
  for (const completionMode of ['learning', 'assessment', 'checkin']) {
    const current = { ...task, completionMode, description, requirements: ['通用流程提示'], criteria: ['通用流程提示', description], materials: [], taskFiles: [] };
    const h = detailHarness([current], current.id);
    const section = find(h.render(), el => el.props?.['aria-labelledby'] === 'ex-detail-requirements-title');
    assert.equal(find(section, el => el.props?.className === 'extd-requirement-text').props.children, description);
    assert.doesNotMatch(renderToStaticMarkup(section), /通用流程提示|完成标准/);
    h.unmount();
  }
});

test('the current station shows the opened task and the same live completion count as the list', () => {
  const title = '公司部门分工';
  const description = '先看材料。\n再完成测试。';
  const tasks = [
    { ...task, id: 'first', status: 'completed' },
    { ...task, id: 'current', title, description, status: 'active' },
    { ...task, id: 'last', status: 'pending' },
  ];
  const h = detailHarness(tasks, 'current');
  const progressBar = view => find(view, el => el.type === taskListComponents.ExplorationTaskProgress);
  for (const expected of [1, 2]) {
    const rail = find(h.render(), el => el.props?.className === 'extd-intro-body');
    const list = taskListComponents.ExplorationTaskList({ tasks, identity: '测试学员' });
    const station = find(rail, el => el.props?.className === 'extd-station');
    const card = find(list, el => el.props?.['data-task-id'] === 'current');
    const cardNumber = find(card, el => el.props?.className === 'journey-task-number').props.children;
    assert.equal(cardNumber, expected === 1 ? '02' : '12');
    assert.equal(station.props.children.join(''), `本站 - ${cardNumber}`);
    assert.match(renderToStaticMarkup(rail), /<\/span>公司部门分工/);
    assert.equal(find(rail, el => el.props?.className === 'extd-intro-requirement').props.children, description);
    assert.deepEqual({ ...progressBar(rail).props }, { ...progressBar(list).props });
    const meter = taskListComponents.ExplorationTaskProgress(progressBar(rail).props);
    assert.equal(meter.props['aria-valuenow'], expected);
    assert.equal(meter.props['aria-valuemax'], 3);
    assert.match(renderToStaticMarkup(meter), /\/03/);
    tasks[1].status = 'completed';
    tasks[1].order = 12;
  }
  h.unmount();
});

test('reference tasks show unclaimed files immediately while signout hides them and both keep learning-material indices', async () => {
  for (const completionMode of ['learning', 'checkin']) {
    const current = { ...task, completionMode, claimed:false, assignmentId:null, materials: [{ name: '学习说明', type: 'link' }],
      taskFiles: [{ name: '入营手册.pdf', type: 'file' }], assessmentUrl: 'https://example.com/old-test' };
    const reads = [];
    const h = detailHarness([current], current.id, {
      readMaterial: async (selected, index) => { reads.push({ id: selected.id, index }); return current; },
    });
    const tree = h.render();
    assert.equal(find(tree, node => node.type === h.Entry), undefined);
    const files = find(tree, node => node.props?.className?.includes('ex-task-files-section'));
    const handout = find(files, node => node.type === h.Material && node.props.group === 'task');
    if (completionMode === 'learning') {
      assert.equal(handout.props.material.name, '入营手册.pdf');
      assert.equal(handout.props.previewMedia, false);
      assert.equal(handout.props.onOpened, undefined);
      assert.equal(find(files, node => node.type === 'button'), undefined);
      assert.equal(find(files, node => node.type === 'a').props.href, current.assessmentUrl);
    } else {
      assert.match(renderToStaticMarkup(files), /本任务暂无任务文件/);
      assert.equal(handout, undefined);
    }
    await find(tree, node => node.type === h.Material).props.onOpened();
    assert.deepEqual(reads, [{ id: task.id, index: 0 }]);
    assert.equal(find(tree, node => node.type === h.Assessment), undefined);
    h.unmount();
  }
});

test('owned assessment files remain readable through review and history while locked deep links expose none', () => {
  for (const status of ['active', 'returned', 'pending', 'completed', 'locked']) {
    const current = { ...task, status, reviewMode: 'HUMAN', claimed: status !== 'locked', completionMode: 'assessment',
      versionId: 'owned-original-version', materials: [], taskFiles: [{ name: '原版本题目.pdf', type: 'file' }],
      assessmentUrl: 'https://example.com/original-test' };
    const h = detailHarness([current], current.id);
    const tree = h.render();
    const file = find(tree, node => node.type === h.Material && node.props.group === 'task');
    if (status === 'locked') {
      assert.equal(file, undefined);
      assert.equal(find(tree, node => node.type === h.Entry || node.type === h.Assessment), undefined);
    } else {
      assert.equal(file.props.material.name, '原版本题目.pdf');
      assert.match(file.key, /owned-original-version:task:0:/);
      assert.equal(find(tree, node => node.type === h.Entry).props.url, current.assessmentUrl);
      assert.equal(find(tree, node => node.type === h.Entry).props.onStart, undefined);
      assert.equal(find(find(tree, node => node.props?.className?.includes('ex-task-files-section')),
        node => node.type === 'button'), undefined);
    }
    h.unmount();
  }
});
