import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import vm from 'node:vm';
import ts from 'typescript';
import * as learningDuration from '../public/review-native/learning-duration.js';

const nativeRequire = createRequire(import.meta.url);
const moduleAccess = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL('../src/lib/learner-module-access.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText, { module: moduleAccess, exports: moduleAccess.exports });

function find(node, predicate) {
  if (!node || typeof node !== 'object') return null;
  if (Array.isArray(node)) return node.map(child => find(child, predicate)).find(Boolean) ?? null;
  return predicate(node) ? node : find(node.props?.children, predicate);
}

function createFlow(initialScreen = 'dashboard', { configurableExploration = true, originalTasks = [], explorationOnly = false, exploration: explorationOverrides = {} } = {}) {
  const slots = [];
  let cursor = 0;
  let changed = false;
  let href = `http://localhost:3000/app?view=${initialScreen}`;
  const calls = { assign: [], reload: 0, refresh: 0, push: 0, replace: [] };
  const historyState = { framework: 'retained' };
  const window = {
    location: { get href() { return href; }, assign(url) { calls.assign.push(url); }, reload() { calls.reload += 1; } },
    history: { state: historyState, replaceState(state, title, url) {
      assert.equal(state, historyState, 'framework history state must be preserved');
      href = String(url);
      calls.replace.push(href);
    } },
  };
  const react = {
    useState(initial) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = typeof initial === 'function' ? initial() : initial;
      return [slots[index], value => {
        const next = typeof value === 'function' ? value(slots[index]) : value;
        changed ||= !Object.is(next, slots[index]);
        slots[index] = next;
      }];
    },
    useRef(initial) { return slots[cursor++] ??= { current: initial }; },
    useCallback(callback) { return callback; },
    useEffect() {}, useLayoutEffect() {}, useId() { return 'test-id'; },
  };
  const ModuleHub = () => null;
  const ExplorationTaskList = () => null;
  const ExplorationTaskHall = () => null;
  const ExplorationTreasureExperience = () => null;
  const component = () => null;
  const experience = { assignmentId: 'current-assignment', currentAssignmentId: 'current-assignment',
    stagePosition: 1, taskVersion: 1, revision: 1, status: 'AVAILABLE', materials: [],
    allowedCommands: [], journeyTasks: originalTasks, reviewFeedback: [] };
  const exploration = { tasks: [], treasures: { total: 4, count: 0, items: [], pendingDrops: [] }, busy: false, ...explorationOverrides };
  const treasurePresentationModule = { exports: {} };
  vm.runInNewContext(ts.transpileModule(readFileSync(new URL('../src/app/project29/useExplorationTreasurePresentation.ts', import.meta.url), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText, { module: treasurePresentationModule, exports: treasurePresentationModule.exports,
    require: name => name === 'react' ? react : nativeRequire(name) });
  const dependencies = {
    react,
    'next/navigation': { useRouter: () => ({ refresh() { calls.refresh += 1; }, push() { calls.push += 1; } }) },
    './index.css': {}, './loader.css': {}, './retained-controls.css': {},
    '@/lib/text-length': {}, '@/lib/feishu-client-login': {}, '../actions': {},
    '@/lib/learner-module-access': moduleAccess.exports,
    '@/app/project-ui/CompanyLoginNotice': { default: component },
    '@/lib/phone-password-validation': {}, '../project-ui/PhonePasswordField': { PhonePasswordField: component },
    './ExecutionPages': { ExecutionDetail: component, ExecutionView: component, TaskCards: component,
      executionTasks: [{ id: 'first', label: '探索启航' }] },
    './UpdatedDashboard': { UpdatedDashboard: component },
    './ModuleHub': { ModuleHub },
    './ExplorationTaskHall': { ExplorationTaskHall, useExplorationTasks: () => exploration },
    './ExplorationTaskList': { ExplorationTaskList },
    './explorationTaskState': { canOpenExplorationTask: task => !['locked', 'unavailable'].includes(task.status) },
    './ExplorationTreasureExperience': { ExplorationTreasureExperience },
    './useExplorationTreasurePresentation': treasurePresentationModule.exports,
    './useCanvasScale': { useCanvasScale: () => 0.8 },
    './SelfCheckHistory': { SelfCheckHistory: component },
    './TaskFeedbackDialog': { TaskFeedbackDialog: component },
    './useWorkspaceRecovery': { useWorkspaceRecovery: () => ({ record: '', updateRecord() {},
      selfCheckInFlight: { current: false }, beginSelfCheck() {}, finishSelfCheck() {} }) },
    './journey-context': { JourneyProvider: component,
      useJourney: () => ({ learnerName: '真实学员', experience, initialScreen, configurableExploration, explorationOnly, joinPhase: 'invite', joinError: '' }),
      useTaskStatus: () => () => 'active' },
    './EntryLoader': { ProjectResourceLoader: component },
  };
  const input = readFileSync(new URL('../src/app/project29/App.tsx', import.meta.url), 'utf8')
    + '\nexport const returnProbe = { ExperienceScreen, Tasks, ClickBurst };';
  const source = ts.transpileModule(input, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022,
  } }).outputText;
  const compiledModule = { exports: {} };
  vm.runInNewContext(source, { module: compiledModule, exports: compiledModule.exports, window, URL,
    require: name => Object.hasOwn(dependencies, name) ? dependencies[name] : nativeRequire(name) });
  const { ExperienceScreen, Tasks, ClickBurst } = compiledModule.exports.returnProbe;
  const renderOnce = () => { cursor = 0; changed = false; return ExperienceScreen(); };
  return { calls, ModuleHub, ExplorationTaskList, ExplorationTaskHall, ExplorationTreasureExperience, ClickBurst, experience, exploration, renderOnce, get href() { return href; },
    render() {
      for (let pass = 0; pass < 10; pass++) { const tree = renderOnce(); if (!changed) return tree; }
      assert.fail('App presentation state did not settle');
    },
    returnButton() {
      const button = find(Tasks(), node => node.type === 'button' && node.props['data-node-id'] === '2006:454');
      assert.ok(button, 'the actual task list must expose its return button');
      assert.equal(button.props['data-action'], 'dashboard');
      return { textContent: '返回主页面', dataset: { action: button.props['data-action'], nodeId: '2006:454' } };
    },
  };
}

test('exploration task list returns to the retained dashboard without document or router navigation', async () => {
  for (const initialScreen of ['dashboard', 'tasks']) {
    const flow = createFlow(initialScreen);
    let tree = flow.render();
    const firstWrapper = tree.props.children[0];
    const firstModule = firstWrapper.props.children;
    assert.equal(firstModule.type, flow.ModuleHub);
    for (let pass = 0; pass < 2; pass++) {
      const moduleHub = find(tree, node => node.type === flow.ModuleHub);
      moduleHub.props.onExplorationMenu('tasks');
      tree = flow.render();
      const wrapper = tree.props.children[0];
      assert.equal(wrapper.type, firstWrapper.type);
      assert.equal(wrapper.key, firstWrapper.key);
      assert.equal(wrapper.props.hidden, true);
      assert.equal(wrapper.props.children.type, firstModule.type);
      assert.equal(wrapper.props.children.key, firstModule.key);
      assert.equal(wrapper.props.children.props.active, false);
      assert.equal(new URL(flow.href).searchParams.get('view'), 'tasks');
      const taskPage = find(tree, node => node.type === 'main' && node.props['data-screen'] === 'tasks');
      assert.ok(taskPage);
      const publishedList = find(taskPage, node => node.type === flow.ExplorationTaskList);
      assert.ok(publishedList, 'the default task screen uses the published exploration list');
      if (pass === 0) publishedList.props.onBack();
      else {
        const button = flow.returnButton();
        await taskPage.props.onClick({ clientX: 10, clientY: 10, target: { closest: () => button } });
      }
      tree = flow.render();
      assert.equal(tree.props.children[0].type, firstWrapper.type);
      assert.equal(tree.props.children[0].props.hidden, false);
      const returned = tree.props.children[0].props.children;
      assert.equal(returned.type, firstModule.type);
      assert.equal(returned.key, firstModule.key);
      assert.equal(returned.props.active, true);
      assert.equal(returned.props.module, 'dashboard');
      assert.equal(new URL(flow.href).pathname, '/app');
      assert.equal(new URL(flow.href).searchParams.get('view'), 'dashboard');
      assert.equal(find(tree, node => node.type === 'main'), null);
    }
    assert.deepEqual(flow.calls.assign, []);
    assert.equal(flow.calls.reload, 0);
    assert.equal(flow.calls.push, 0);
    assert.equal(flow.calls.refresh, 0);
  }
});

test('phone module navigation stays in exploration before the destination or its course media can mount', () => {
  const flow = createFlow('dashboard', { explorationOnly: true });
  for (const destination of ['village', 'academy', 'guild']) {
    find(flow.render(), node => node.type === flow.ModuleHub).props.onNavigate(destination);
    const hub = find(flow.render(), node => node.type === flow.ModuleHub);
    assert.equal(hub.props.module, 'dashboard');
    assert.equal(hub.props.explorationOnly, true);
    assert.equal(hub.props.navigationNotice, '请用公司认证的飞书账号进行登录和使用');
    assert.equal(new URL(flow.href).searchParams.get('view'), 'dashboard');
  }
  assert.deepEqual(flow.calls.replace, []);
  assert.deepEqual(flow.calls.assign, []);
});

test('opening a real assignment still loads its server-backed execution route', async () => {
  for (const button of [
    { textContent: '开始执行', dataset: { action: 'open-task', taskIndex: '0' } },
    { textContent: '继续当前任务', dataset: { action: 'true' } },
  ]) {
    const flow = createFlow('tasks', { configurableExploration: false });
    const tree = flow.render();
    const taskPage = find(tree, node => node.type === 'main');
    await taskPage.props.onClick({ clientX: 10, clientY: 10, target: { closest: () => button } });
    assert.deepEqual(flow.calls.assign, ['/app/tasks/current-assignment']);
    assert.deepEqual(flow.calls.replace, []);
  }
  const detail = createFlow('detail', { configurableExploration: false });
  const taskDetail = find(detail.render(), node => node.type === 'main');
  const returnButton = { textContent: '返回任务列表', dataset: { action: 'true' } };
  await taskDetail.props.onClick({ clientX: 10, clientY: 10, target: { closest: () => returnButton } });
  assert.deepEqual(detail.calls.assign, ['/app?view=legacy-tasks']);
  assert.deepEqual(detail.calls.replace, []);
});

test('the retained original task list returns to the new dashboard through its canonical entry',async()=>{
  const flow=createFlow('tasks',{configurableExploration:false});
  const taskPage=find(flow.render(),node=>node.type==='main');
  const button=flow.returnButton();
  await taskPage.props.onClick({clientX:10,clientY:10,target:{closest:()=>button}});
  assert.deepEqual(flow.calls.assign,['/app?view=dashboard']);
  assert.deepEqual(flow.calls.replace,[]);
});

test('the original-task entry uses actual retained assignments and stays outside the dashboard canvas content',()=>{
  for(const originalTasks of [[],[{assignmentId:'retained-assignment',position:1}]]){
    const flow=createFlow('dashboard',{originalTasks});
    const hub=find(flow.render(),node=>node.type===flow.ModuleHub);
    assert.equal(hub.props.legacyTasksAvailable,originalTasks.length>0);
    assert.equal(find(hub.props.dashboardContent,node=>node.type==='a'&&node.props.href==='/app?view=legacy-tasks'),null);
  }
  const legacy=createFlow('dashboard',{originalTasks:[{assignmentId:'retained-assignment',position:1}],configurableExploration:false});
  assert.equal(find(legacy.render(),node=>node.type===legacy.ModuleHub).props.legacyTasksAvailable,false);
});

test('return navigation clears click ripples while ordinary in-page clicks retain their feedback', async () => {
  for (const legacyTextAction of [false, true]) {
    const flow = createFlow('tasks');
    let tree = flow.render();
    let taskPage = find(tree, node => node.type === 'main');
    const ordinaryButton = { textContent: '暂未开放', dataset: { action: 'unavailable' } };
    await taskPage.props.onClick({ clientX: 120, clientY: 80, target: { closest: () => ordinaryButton } });
    tree = flow.render();
    taskPage = find(tree, node => node.type === 'main');
    assert.ok(find(taskPage, node => node.type === flow.ClickBurst), 'ordinary in-page clicks keep their feedback');
    assert.deepEqual(flow.calls.replace, [], 'feedback alone must not navigate');
    const returnButton = legacyTextAction
      ? { textContent: '返回主页面', dataset: { action: 'true' } }
      : flow.returnButton();
    await taskPage.props.onClick({ clientX: 200, clientY: 160, target: { closest: () => returnButton } });
    tree = flow.render();
    const dashboard = find(tree, node => node.type === flow.ModuleHub);
    assert.equal(dashboard.props.active, true);
    assert.equal(dashboard.props.module, 'dashboard');
    assert.equal(find(dashboard.props.dashboardContent, node => node.type === flow.ClickBurst), null,
      'the returned dashboard must not display either the previous ripple or a new return-button ripple');
    assert.deepEqual(flow.calls.assign, []);

    const dashboardPage = find(dashboard.props.dashboardContent, node => typeof node.props?.onClick === 'function');
    await dashboardPage.props.onClick({ clientX: 300, clientY: 240, target: { closest: () => ordinaryButton } });
    tree = flow.render();
    const afterClick = find(tree, node => node.type === flow.ModuleHub);
    assert.ok(find(afterClick.props.dashboardContent, node => node.type === flow.ClickBurst),
      'dashboard in-page feedback must still work after return');
    afterClick.props.onExplorationMenu('tasks');
    tree = flow.render();
    assert.equal(find(tree, node => node.type === flow.ClickBurst), null,
      'leaving through the exploration menu must also clear a preceding ripple');
    assert.equal(find(find(tree, node => node.type === flow.ModuleHub).props.dashboardContent,
      node => node.type === flow.ClickBurst), null);
  }
});

function createModuleFlow(moduleName = 'dashboard', { simulateEffects = false, tasks = [], explorationOnly = false } = {}) {
  const slots = [];
  let cursor = 0;
  let changed = false;
  let layoutEffects = [];
  let effects = [];
  const attachedRefs = new Set();
  const calls = [];
  const navigations = [];
  const scrolls = [];
  const ModuleSidebar = () => null;
  const ModuleHeader = () => null;
  const ExplorationProfile = () => null;
  const PersonalProfile = () => null;
  const DashboardSearchProvider = () => null;
  const DeliveryLab = () => null;
  const GuildGrowthPage = () => null;
  const WorldMap = () => null;
  const TaskClassifications = () => null;
  const component = () => null;
  const loadedModels = new Map();
  const loadModel = name => {
    if (loadedModels.has(name)) return loadedModels.get(name);
    const source = ts.transpileModule(readFileSync(new URL(`../src/app/project29/${name}.ts`, import.meta.url), 'utf8'),
      { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
    const loaded = { exports: {} };
    vm.runInNewContext(source, { module: loaded, exports: loaded.exports,
      require: dependency => loadModel(dependency.replace(/^\.\//, '')) });
    loadedModels.set(name, loaded.exports);
    return loaded.exports;
  };
  const registerEffect = (queue, callback, dependencies) => {
    if (!simulateEffects) return;
    const index = cursor++;
    const previous = slots[index];
    if (!previous || !dependencies || dependencies.some((value, i) => !Object.is(value, previous[i]))) queue.push(callback);
    slots[index] = dependencies;
  };
  const dependencies = {
    react: {
      Fragment: Symbol.for('react.fragment'),
      useState(initial) {
        const index = cursor++;
        if (!(index in slots)) slots[index] = typeof initial === 'function' ? initial() : initial;
        return [slots[index], value => {
          const next = typeof value === 'function' ? value(slots[index]) : value;
          changed ||= !Object.is(next, slots[index]);
          slots[index] = next;
        }];
      },
      useRef(initial) { return slots[cursor++] ??= { current: initial }; },
      useCallback(callback) { return callback; },
      useEffect(callback, dependencies) { registerEffect(effects, callback, dependencies); },
      useLayoutEffect(callback, dependencies) { registerEffect(layoutEffects, callback, dependencies); },
    },
    '../../../public/review-native/learning-duration.js': learningDuration,
    './useVillageTasks': { useVillageTasks: () => ({ tasks, loading: false, error: null, requiredCourses: [], electiveCourses: [], requiredTotal: 0, requiredRemaining: 0, ready: true }),
      isVillageTaskClaimed: task => task.claimed ?? task.status !== 'available' },
    './useCanvasScale': { useCanvasScale: () => 0.8 },
    './sharedAsset': { sharedAsset: path => path },
    './taskDepartments': loadModel('taskDepartments'),
    './villageTaskList': loadModel('villageTaskList'),
    './moduleDemoData': { moduleTitles: {} },
    './deliveryLabModel': { createDeliveryLabSession: () => ({ status: 'available', answers: {} }) },
    './DeliveryLab': { DeliveryLab },
    './GuildGrowthPage': { GuildGrowthPage },
    './dashboardSearch': { DashboardSearchProvider },
    '../actions': {}, './favoriteKnowledge.css': {}, './moduleHub.css': {},
  };
  for (const [file, names] of Object.entries({
    BadgeShop: ['BadgeShop'], TaskClassifications: ['TaskClassifications'], WelcomeNameDialog: ['WelcomeNameDialog'],
    ModuleShell: ['ModuleBorderProvider', 'ModuleHero', 'ModuleHeader', 'ModuleIcon', 'ModulePanel', 'ModuleSidebar', 'ModuleStatus'],
    VillageTaskCard: ['VillageTaskCard', 'VillageTaskRewards'], JourneyDialogSurface: ['JourneyDialogSurface'],
    AccountSwitchDialog: ['AccountSwitchDialog'], PersonalProfile: ['PersonalProfile'], WorldMap: ['WorldMap'],
    KnowledgeLibrary: ['KnowledgeLibrary'], FavoriteKnowledge: ['FavoriteKnowledge', 'KnowledgeSaveButton'],
    ModuleCourseArtwork: ['ModuleCourseArtwork'], AcademyLearning: ['AcademyLearning'], AcademyCourseEntry: ['AcademyCourseEntry'], VillageCourseCatalog: ['VillageCourseCatalog','VillageOrdinaryCourses'],
    VillageTaskForm: ['VillageTaskForm'], VillageTaskMaterials: ['VillageTaskMaterials'],
  })) dependencies[`./${file}`] = Object.fromEntries(names.map(name => [name, component]));
  Object.assign(dependencies['./ModuleShell'], { ModuleSidebar, ModuleHeader });
  dependencies['./WorldMap'] = { WorldMap };
  dependencies['./PersonalProfile'] = { ExplorationProfile, PersonalProfile };
  dependencies['./TaskClassifications'] = { TaskClassifications };
  const source = ts.transpileModule(readFileSync(new URL('../src/app/project29/ModuleHub.tsx', import.meta.url), 'utf8'),
    { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 } }).outputText;
  const loaded = { exports: {} };
  const timers = new Map();
  let timerId = 0;
  vm.runInNewContext(source, { module: loaded, exports: loaded.exports, URL, URLSearchParams, window: { location: { search: "", href: "https://journey.test/join" }, history: { replaceState() {} }, setTimeout(callback) { timers.set(++timerId, callback); return timerId; }, clearTimeout(id) { timers.delete(id); } },
    require: name => Object.hasOwn(dependencies, name) ? dependencies[name] : nativeRequire(name) });
  const render = (active = true) => {
    for (let pass = 0; pass < 10; pass++) {
      cursor = 0;
      changed = false;
      layoutEffects = [];
      effects = [];
      const tree = loaded.exports.ModuleHub({ active, module: moduleName, identity: '真实学员', explorationOnly,
        onNavigate: destination => navigations.push(destination),
        onExplorationMenu: menu => calls.push(menu), decoration: null, activeNavigationDecoration: null,
        idleNavigationDecoration: null, dashboardContent: 'retained-dashboard' });
      if (!simulateEffects) return tree;
      for (const ref of attachedRefs) ref.current = null;
      attachedRefs.clear();
      find(tree, node => {
        const ref = node.props?.ref;
        if (typeof node.type === 'string' && ref && typeof ref === 'object') {
          ref.current = { offsetTop: node.props.className === 'module-listing' ? 600 : 100,
            scrollTo: options => scrolls.push({ module: moduleName, ...options }), showModal() {}, close() {} };
          attachedRefs.add(ref);
        }
        return false;
      });
      for (const effect of layoutEffects) effect();
      for (const effect of effects) effect();
      const pendingTimers = [...timers.values()];
      timers.clear();
      for (const callback of pendingTimers) callback();
      if (!changed) return tree;
    }
    assert.fail('ModuleHub effects did not settle');
  };
  return { render, calls, navigations, scrolls, setModule(value) { moduleName = value; },
    ModuleSidebar, ModuleHeader, ExplorationProfile, PersonalProfile, DashboardSearchProvider, DeliveryLab, WorldMap, TaskClassifications, GuildGrowthPage };
}

const mapTasks = [
  { id: 'it', publishingDepartment: 'IT部', status: 'available' },
  { id: 'multilingual', publishingDepartment: '多语种数据交付线', status: 'available' },
  { id: 'quality', publishingDepartment: '高质量数据构建交付线', status: 'active' },
].map(task => ({ title: task.id, description: '任务说明', category: '实践', level: '入门', review: '导师评审',
  minutes: 20, experience: 50, rewardAllocations: [], ...task }));

test('world map from academy and guild retains the department when returning to the village hall', () => {
  for (const sourceModule of ['academy', 'guild']) {
    for (const department of ['it', 'delivery']) {
      const flow = createModuleFlow(sourceModule, { simulateEffects: true, tasks: mapTasks });
      let tree = flow.render();
      find(tree, node => node.type === flow.ModuleSidebar).props.onMenu('map');
      tree = flow.render();
      find(tree, node => node.type === flow.ModuleHeader).props.onQuery('旧地图搜索');
      tree = flow.render();
      flow.scrolls.length = 0;
      const map = find(tree, node => node.type === flow.WorldMap);
      assert.equal(map.props.active, true);
      map.props.onViewTasks(department);
      assert.deepEqual(flow.navigations, ['village']);
      tree = flow.render();
      assert.equal(find(tree, node => node.type === flow.ModuleHeader).props.menu, 'map',
        'the source module must retain its map until the destination module renders');
      assert.deepEqual(flow.scrolls, [], 'the source module must not consume the pending listing scroll');
      flow.setModule('village');
      tree = flow.render();
      const filters = find(tree, node => node.type === flow.TaskClassifications);
      assert.equal(find(tree, node => node.type === flow.ModuleHeader).props.menu, 'hall');
      assert.equal(find(tree, node => node.type === flow.ModuleHeader).props.query, '');
      assert.equal(filters.props.department, department);
      assert.equal(filters.props.visibleCount, department === 'delivery' ? 2 : 1);
      assert.deepEqual(flow.scrolls, [{ module: 'village', top: 476, behavior: 'auto' }]);
      flow.render();
      assert.equal(flow.scrolls.length, 1, 'the pending scroll is consumed exactly once');
    }
  }
});

test('world map within village clears stale task filters and keeps the selected department', () => {
  const flow = createModuleFlow('village', { simulateEffects: true, tasks: mapTasks });
  let tree = flow.render();
  find(tree, node => node.type === flow.ModuleSidebar).props.onMenu('mine');
  tree = flow.render();
  const oldFilters = find(tree, node => node.type === flow.TaskClassifications).props;
  oldFilters.onDepartment('it');
  oldFilters.onLevel('进阶');
  oldFilters.onReview('自动校验');
  oldFilters.onBadgeType('IT服务');
  oldFilters.onStatus('returned');
  find(tree, node => node.type === 'select' && node.props['aria-label'] === '排序方式').props.onChange({ target: { value: 'reward' } });
  find(tree, node => node.type === flow.ModuleSidebar).props.onMenu('map');
  tree = flow.render();
  find(tree, node => node.type === flow.ModuleHeader).props.onQuery('不匹配的旧搜索');
  tree = flow.render();
  flow.scrolls.length = 0;
  find(tree, node => node.type === flow.WorldMap).props.onViewTasks('delivery');
  tree = flow.render();
  const filters = find(tree, node => node.type === flow.TaskClassifications).props;
  assert.equal(filters.department, 'delivery');
  assert.equal(filters.level, '全部');
  assert.equal(filters.review, '全部');
  assert.equal(filters.badgeType, '全部');
  assert.equal(filters.visibleCount, 2);
  assert.equal(find(tree, node => node.type === flow.ModuleHeader).props.query, '');
  assert.equal(find(tree, node => node.type === 'select' && node.props['aria-label'] === '排序方式').props.value, 'recommended');
  assert.deepEqual(flow.navigations, []);
  assert.deepEqual(flow.scrolls, [{ module: 'village', top: 476, behavior: 'auto' }]);
  find(tree, node => node.type === flow.ModuleSidebar).props.onMenu('mine');
  tree = flow.render();
  assert.equal(find(tree, node => node.type === flow.TaskClassifications).props.status, 'all');
});

test('world map task navigation stays unavailable in dashboard and does not leak a superseded department', () => {
  const flow = createModuleFlow('academy', { simulateEffects: true, tasks: mapTasks });
  let tree = flow.render();
  find(tree, node => node.type === flow.ModuleSidebar).props.onMenu('map');
  tree = flow.render();
  find(tree, node => node.type === flow.WorldMap).props.onViewTasks('delivery');
  flow.setModule('dashboard');
  tree = flow.render();
  find(tree, node => node.type === flow.ModuleSidebar).props.onMenu('map');
  tree = flow.render();
  const dashboardMap = find(tree, node => node.type === flow.WorldMap);
  assert.equal(dashboardMap.props.active, true);
  assert.equal(dashboardMap.props.onViewTasks, undefined);
  flow.scrolls.length = 0;
  flow.setModule('village');
  tree = flow.render();
  const filters = find(tree, node => node.type === flow.TaskClassifications).props;
  assert.equal(filters.department, 'all');
  assert.equal(filters.visibleCount, 3);
  assert.ok(flow.scrolls.every(scroll => scroll.top === 0), 'normal navigation must not reuse the old map listing scroll');
  assert.deepEqual(flow.navigations, ['village']);
});

test('opening exploration tasks from a secondary section prepares the retained hall for return', () => {
  const { render, calls, ModuleSidebar, ModuleHeader, DashboardSearchProvider } = createModuleFlow();
  for (const section of ['map', 'knowledge', 'profile']) {
    let tree = render();
    if (section === 'profile') find(tree, node => node.type === ModuleHeader).props.onProfile();
    else find(tree, node => node.type === ModuleSidebar).props.onMenu(section);
    tree = render();
    assert.equal(find(tree, node => node.type === ModuleHeader).props.menu, section);
    find(tree, node => node.type === ModuleHeader).props.onQuery('搜索资料');
    tree = render();
    find(tree, node => node.type === ModuleSidebar).props.onMenu('tasks');
    render(false);
    tree = render(true);
    assert.equal(find(tree, node => node.type === ModuleSidebar).props.activeMenu, 'hall');
    assert.equal(find(tree, node => node.type === ModuleHeader).props.query, '');
    const dashboard = find(tree, node => node.props?.className === 'module-dashboard-content');
    assert.equal(dashboard.props.children.type, DashboardSearchProvider);
    assert.equal(dashboard.props.children.props.children, 'retained-dashboard');
    assert.equal(dashboard.props.children.props.query, '');
  }
  assert.deepEqual(calls, ['tasks', 'tasks', 'tasks']);
});

test('exploration identity opens its profile without mounting company account and Academy favorites requests', () => {
  for (const explorationOnly of [true, false]) {
    const flow = createModuleFlow('dashboard', { explorationOnly });
    find(flow.render(), node => node.type === flow.ModuleHeader).props.onProfile();
    const tree = flow.render();
    const allowedProfile = explorationOnly ? flow.ExplorationProfile : flow.PersonalProfile;
    const otherProfile = explorationOnly ? flow.PersonalProfile : flow.ExplorationProfile;
    const profile = find(tree, node => node.type === allowedProfile);
    assert.equal(profile.props.name, '真实学员');
    assert.equal(find(tree, node => node.type === otherProfile), null);
    profile.props.onBack();
    assert.equal(find(flow.render(), node => node.type === flow.ModuleHeader).props.menu, 'hall');
  }
});

test('exploration header search reaches the retained dashboard and clear resets the same header query', () => {
  const { render, ModuleHeader, DashboardSearchProvider } = createModuleFlow();
  let tree = render();
  find(tree, node => node.type === ModuleHeader).props.onQuery('  规则  ');
  tree = render();
  const provider = find(tree, node => node.type === DashboardSearchProvider);
  assert.equal(provider.props.query, '  规则  ');
  assert.equal(provider.props.children, 'retained-dashboard');
  assert.equal(find(tree, node => node.type === ModuleHeader).props.query, '  规则  ');
  provider.props.onClearSearch();
  tree = render();
  assert.equal(find(tree, node => node.type === ModuleHeader).props.query, '');
  assert.equal(find(tree, node => node.type === DashboardSearchProvider).props.query, '');
  assert.equal(find(tree, node => node.type === DashboardSearchProvider).props.children, 'retained-dashboard');
});

test('switching modules hides the previous search before any reset effect can run', () => {
  for (const source of ['academy', 'guild', 'village']) {
    const flow = createModuleFlow(source);
    let tree = flow.render();
    find(tree, node => node.type === flow.ModuleHeader).props.onQuery('上一板块的搜索');
    tree = flow.render();
    assert.equal(find(tree, node => node.type === flow.ModuleHeader).props.query, '上一板块的搜索');
    flow.setModule('dashboard');
    tree = flow.render();
    assert.equal(find(tree, node => node.type === flow.ModuleHeader).props.query, '', 'The destination header must be clear on its first render');
    assert.equal(find(tree, node => node.type === flow.DashboardSearchProvider).props.query, '', 'The first dashboard render must not briefly show the source module results');
    find(tree, node => node.type === flow.ModuleHeader).props.onQuery('规则');
    tree = flow.render();
    assert.equal(find(tree, node => node.type === flow.DashboardSearchProvider).props.query, '规则');
    flow.setModule(source);
    tree = flow.render();
    assert.equal(find(tree, node => node.type === flow.ModuleHeader).props.query, '', 'Dashboard searches must not leak to another module');
  }
});

test('module breadcrumbs clear the current search and return to their own hall', () => {
  for (const [module, menu] of [
    ['dashboard', 'knowledge'], ['village', 'badges'], ['academy', 'homework'], ['guild', 'multimodal'],
  ]) {
    const flow = createModuleFlow(module);
    const header = tree => find(tree, node => node.type === flow.ModuleHeader).props;
    const sidebar = tree => find(tree, node => node.type === flow.ModuleSidebar).props;
    sidebar(flow.render()).onMenu(menu);
    header(flow.render()).onQuery('搜索条件');
    const before = flow.render();
    assert.equal(header(before).menu, menu);
    assert.equal(header(before).query, '搜索条件');
    header(before).onModuleHome();
    const after = flow.render();
    assert.equal(header(after).menu, 'hall');
    assert.equal(header(after).query, '');
    assert.equal(sidebar(after).activeMenu, 'hall');
    assert.deepEqual(flow.calls, module === 'dashboard' ? ['hall'] : []);
    assert.deepEqual(flow.navigations, []);
  }
});

test('guild lab is available to real learners and retains search and work across hall navigation', () => {
  const { render, ModuleSidebar, ModuleHeader, DeliveryLab } = createModuleFlow('guild');
  let tree = render();
  find(tree, node => node.type === ModuleSidebar).props.onMenu('lab');
  tree = render();
  let lab = find(tree, node => node.type === DeliveryLab);
  assert.ok(lab, 'a real learner can enter the simulation lab without local preview flags');
  assert.equal(find(tree, node => node.type === ModuleSidebar).props.activeMenu, 'lab');
  assert.equal(find(tree, node => node.props?.className === 'module-page-content').props['data-delivery-lab'], true);

  const session = { ...lab.props.session, status: 'active', answers: { brief: { artifact: '已保存的需求澄清草稿' } } };
  lab.props.onChange(session);
  find(tree, node => node.type === ModuleHeader).props.onQuery('数据准备');
  tree = render();
  lab = find(tree, node => node.type === DeliveryLab);
  assert.ok(lab, 'searching lab stages must keep the learner inside the lab');
  assert.equal(lab.props.query, '数据准备');
  assert.equal(lab.props.session, session);
  lab.props.onClearSearch();
  tree = render();
  assert.equal(find(tree, node => node.type === ModuleHeader).props.query, '');

  find(tree, node => node.type === ModuleSidebar).props.onMenu('hall');
  tree = render();
  assert.equal(find(tree, node => node.type === DeliveryLab), null);
  assert.equal(find(tree, node => node.type === ModuleSidebar).props.activeMenu, 'hall');
  find(tree, node => node.type === ModuleSidebar).props.onMenu('lab');
  tree = render();
  assert.equal(find(tree, node => node.type === DeliveryLab).props.session, session,
    'returning to the lab must preserve this session\'s draft and progress');
  find(tree, node => node.type === ModuleHeader).props.onModuleHome();
  tree = render();
  assert.equal(find(tree, node => node.type === ModuleSidebar).props.activeMenu, 'hall');
  find(tree, node => node.type === ModuleSidebar).props.onMenu('lab');
  assert.equal(find(render(), node => node.type === DeliveryLab).props.session, session);
});

test('multimodal replaces only the guild content pane and the Journey sidebar returns to the hall', () => {
  const { render, ModuleSidebar, ModuleHeader, GuildGrowthPage } = createModuleFlow('guild');
  const hall = tree => find(tree, node => node.type === GuildGrowthPage);
  const sidebar = tree => find(tree, node => node.type === ModuleSidebar);
  const frame = tree => find(tree, node => node.type === 'iframe' && node.props.title === '多模态数据交付线');
  let tree = render();
  for (let attempt = 0; attempt < 2; attempt++) {
    assert.equal(hall(tree).props.view, 'hall');
    assert.equal(frame(tree), null);
    hall(tree).props.onView('multimodal');
    tree = render();
    const content = find(tree, node => node.props.className === 'module-content-frame');
    assert.equal(frame(content)?.props.src, '/guild/multimodal/enter');
    assert.equal(hall(tree), null);
    assert.equal(find(content, node => node.type === 'footer'), null);
    assert.ok(find(tree, node => node.type === ModuleHeader));
    assert.equal(sidebar(tree).props.activeMenu, 'hall');
    sidebar(tree).props.onMenu('hall');
    tree = render();
  }
  assert.equal(hall(tree).props.view, 'hall');
  assert.equal(frame(tree), null);
});

test('guild certification opens the real ability map without preview mode', () => {
  const { render, ModuleSidebar, GuildGrowthPage } = createModuleFlow('guild');
  let tree = render();
  find(tree, node => node.type === ModuleSidebar).props.onMenu('certification');
  tree = render();
  const page = find(tree, node => node.type === GuildGrowthPage);
  assert.ok(page, 'certification uses real persisted guild growth');
  assert.equal(page.props.view, 'certification');
  assert.equal(page.props.identity, '真实学员');
  assert.equal(find(tree, node => node.type === ModuleSidebar).props.activeMenu, 'certification');
});

test('task completion hands a newly dropped treasure priority before continuation and retains it through acknowledgment', () => {
  const first = { id: 'first-course', versionId: 'version-one', status: 'active', completionMode: 'learning' };
  const discovery = { id: 'first-discovery', taskId: first.id, taskTitle: '写给Muchener的信',
    treasureId: 'crystal', discoveredAt: '2026-11-18T08:10:00Z', acknowledgedAt: null };
  const flow = createFlow('tasks', { configurableExploration: true, exploration: { tasks: [first] } });
  let tree = flow.render();
  find(tree, node => node.type === flow.ExplorationTaskList).props.onOpenTask(first.id);
  tree = flow.render();
  let hall = find(tree, node => node.type === flow.ExplorationTaskHall);
  assert.equal(hall.props.initialTaskId, first.id);
  assert.equal(hall.props.identity, '真实学员');
  assert.equal(new URL(flow.href).searchParams.get('task'), first.id);
  assert.equal(hall.props.suspended, false);
  assert.equal(hall.props.continuationReady, true);

  hall.props.onTransitionBusyChange(true);
  flow.exploration.treasures = { total: 4, count: 1, items: [discovery], pendingDrops: [discovery] };
  tree = flow.render();
  hall = find(tree, node => node.type === flow.ExplorationTaskHall);
  let chest = find(tree, node => node.type === flow.ExplorationTreasureExperience);
  assert.equal(hall.props.suspended, false, 'The task finishes saving and refreshing before its dialog is suspended');
  assert.equal(hall.props.continuationReady, false, 'The absence of a visible chest must not allow an early continuation');
  assert.equal(chest.props.presentedDrop, null);
  assert.equal(chest.props.busy, true);

  hall.props.onTransitionBusyChange(false);
  tree = flow.renderOnce();
  hall = find(tree, node => node.type === flow.ExplorationTaskHall);
  chest = find(tree, node => node.type === flow.ExplorationTreasureExperience);
  assert.equal(hall.props.suspended, true, 'The first eligible render already pauses the task, before modal effects run');
  assert.equal(hall.props.continuationReady, true);
  assert.equal(hall.props.initialTaskId, first.id, 'Suspension retains the original task and its draft');
  assert.equal(chest.props.presentedDrop.id, discovery.id);
  tree = flow.render();

  flow.exploration.busy = true;
  flow.exploration.treasures = {
    total: 4, count: 1,
    items: [{ ...discovery, acknowledgedAt: '2026-11-18T08:10:15Z' }], pendingDrops: [],
  };
  tree = flow.render();
  hall = find(tree, node => node.type === flow.ExplorationTaskHall);
  chest = find(tree, node => node.type === flow.ExplorationTreasureExperience);
  assert.equal(hall.props.suspended, true, 'Server acknowledgment cannot reopen the task before the chest settles');
  assert.equal(chest.props.presentedDrop.id, discovery.id);
  assert.equal(chest.props.busy, true);
  chest.props.onDropSettled(discovery.id);
  tree = flow.render();
  assert.equal(find(tree, node => node.type === flow.ExplorationTaskHall).props.suspended, false);
  assert.equal(find(tree, node => node.type === flow.ExplorationTreasureExperience).props.presentedDrop, null);

  flow.exploration.busy = false;
  flow.exploration.treasures = { total: 4, count: 1, items: [discovery], pendingDrops: [discovery] };
  tree = flow.render();
  hall = find(tree, node => node.type === flow.ExplorationTaskHall);
  assert.equal(hall.props.suspended, false, 'An older catalog response cannot interrupt the task with the same chest again');
  assert.equal(hall.props.initialTaskId, first.id);
  assert.deepEqual(flow.calls.assign, []);
  assert.equal(flow.calls.reload, 0);
  assert.equal(flow.calls.push, 0);
});
