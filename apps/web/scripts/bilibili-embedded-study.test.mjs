import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import * as React from 'react';
import * as jsx from 'react/jsx-runtime';
import { renderToStaticMarkup } from 'react-dom/server';
import ts from 'typescript';
import * as taskLabels from '../public/review-native/academy-task-label.js';

const root = new URL('../src/', import.meta.url);
const courseId = '11111111-1111-4111-8111-111111111111';

function load(path, dependencies = {}, extras = {}) {
  const source = readFileSync(new URL(path, root), 'utf8');
  const code = ts.transpileModule(source, {
    fileName: path,
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      jsx: ts.JsxEmit.ReactJSX,
    },
  }).outputText;
  const compiledModule = { exports: {} };
  vm.runInNewContext(code, {
    module: compiledModule,
    exports: compiledModule.exports,
    require: name => dependencies[name],
    Request,
    Response,
    Headers,
    URL,
    URLSearchParams,
    Buffer,
    crypto,
    ...extras,
  });
  return compiledModule.exports;
}

test('parseBilibiliEmbed extracts BV/av/episode/timestamp into locked official player URL and ignores non-video URLs', () => {
  const media = load('lib/academy-learning-media.ts');
  const bv = media.parseBilibiliEmbed('https://www.bilibili.com/video/BV1GJ411x7h7/?p=3&t=45&vd_source=share');
  assert.ok(bv);
  assert.equal(bv.embedUrl, 'https://player.bilibili.com/player.html?bvid=BV1GJ411x7h7&page=3&t=45&high_quality=1&danmaku=0&autoplay=0');
  assert.equal(bv.videoLabel, 'BV1GJ411x7h7 · P3');
  assert.equal(bv.page, 3);

  const bareHost = media.parseBilibiliEmbed('www.bilibili.com/video/BV1xx411c7mD');
  assert.ok(bareHost);
  assert.equal(bareHost.embedUrl, 'https://player.bilibili.com/player.html?bvid=BV1xx411c7mD&page=1&high_quality=1&danmaku=0&autoplay=0');
  assert.equal(bareHost.videoLabel, 'BV1xx411c7mD');

  const av = media.parseBilibiliEmbed('https://m.bilibili.com/video/av170001?p=2');
  assert.ok(av);
  assert.equal(av.embedUrl, 'https://player.bilibili.com/player.html?aid=170001&page=2&high_quality=1&danmaku=0&autoplay=0');
  assert.equal(av.videoLabel, 'av170001 · P2');

  const shortBv = media.parseBilibiliEmbed('https://b23.tv/BV1GJ411x7h7');
  assert.ok(shortBv);
  assert.match(shortBv.embedUrl, /bvid=BV1GJ411x7h7/);

  const directPlayer = media.parseBilibiliEmbed('https://player.bilibili.com/player.html?bvid=BV1GJ411x7h7&cid=998877&page=1');
  assert.ok(directPlayer);
  assert.match(directPlayer.embedUrl, /bvid=BV1GJ411x7h7/);
  assert.match(directPlayer.embedUrl, /cid=998877/);

  for (const nonVideo of [
    '',
    'https://www.bilibili.com/',
    'https://space.bilibili.com/123456',
    'https://training.feishu.cn/share/base/form/shrcnExample',
    'javascript:alert(1)',
  ]) {
    assert.equal(media.parseBilibiliEmbed(nonVideo), null);
  }
});

test('page CSP allows player.bilibili.com in frame-src while blocking arbitrary www.bilibili.com navigation', () => {
  const { proxy } = load('proxy.ts', {
    'next/server': { NextResponse: { next: () => new Response() } },
    '@/lib/auth/cookies': { STAFF_SESSION_COOKIE: 'staff-session' },
  }, { process });

  const response = proxy({
    nextUrl: { pathname: '/app' },
    headers: new Headers(),
    cookies: { get: () => ({ value: 'staff' }) },
  });
  const directives = response.headers.get('Content-Security-Policy').split('; ');
  const frameSrc = directives.find(value => value.startsWith('frame-src '));
  assert.equal(frameSrc, "frame-src 'self' https://player.bilibili.com");
  assert.doesNotMatch(frameSrc, /www\.bilibili\.com|\*/);
});

test('Academy keeps timing and episode actions above the video and six playback rates inside it', () => {
  const media = load('lib/academy-learning-media.ts');
  const clock = load('lib/academy-media-clock.ts');
  const list = load('app/project29/BilibiliEpisodeList.tsx', {'react/jsx-runtime':jsx});
  const controls = load('app/project29/BilibiliPlayerControls.tsx', {
    react:React, 'react/jsx-runtime':jsx, '@/lib/academy-media-clock':clock, './BilibiliEpisodeList':list,
  });
  const episode = {index:1, page:1, bvid:'BV1NGVo6BEgu', cid:'101', aid:'10', title:'第一集', durationSeconds:460};
  const playlist = {mode:'pages', episodes:[episode, {...episode, index:2, page:2, cid:'102', title:'第二集'}],
    index:1, sources:['https://media.bilivideo.com/lesson.mp4']};
  const hooks = {...React, useState(initial) {
    return React.useState(initial === null ? playlist : initial === true ? false : initial);
  }};
  const embedded = load('app/project29/AcademyBilibiliStudy.tsx', {
    react:hooks, 'react/jsx-runtime':jsx, '@/lib/academy-media-clock':clock,
    './BilibiliPlayerControls':controls, './BilibiliEpisodeList':list,
  });
  const {ExternalLinkStudy} = load('app/project29/ExternalLinkStudy.tsx', {
    react:React, 'react/jsx-runtime':jsx, '@/lib/academy-learning-media':media,
    './AcademyBilibiliStudy':embedded, './BilibiliEpisodeList':list,
  });
  const render = scope => renderToStaticMarkup(React.createElement(ExternalLinkStudy, {
    target:{scope, courseId, revision:1, materialId:scope === 'legacy' ? 'link' : 'm1'},
    href:'https://www.bilibili.com/video/BV1NGVo6BEgu/', label:'课程视频', savedSeconds:8, chapterRequiredSeconds:30,
  }));
  for (const scope of ['academy', 'legacy']) {
    const html = render(scope);
    const toolbar = html.slice(0,html.indexOf('academy-embedded-gate'));
    assert.doesNotMatch(toolbar, /倍速|<select|播放视频|暂停视频/);
    assert.deepEqual([...toolbar.matchAll(/<button[^>]*>([^<]+)<\/button>/g)].map(m => m[1]),
      ['← 上一集','下一集 →','恢复计时','重置当前集']);
    assert.match(toolbar, /class="academy-embedded-lock">P1\/2<\/span>/);
    assert.doesNotMatch(toolbar, /受控学习框|锁定|BV1NGVo6BEgu/);
    assert.match(html, /正在播放：<strong>第 1 集 · 第一集<\/strong>/);
    const stage = html.slice(html.indexOf('academy-embedded-stage'), html.indexOf('<aside'));
    assert.match(stage, /<video /);
    assert.doesNotMatch(stage, /<video[^>]* controls(?:=|[ >])|<select/);
    assert.match(html, /等待播放 · 未计时/);
    assert.match(html, /还需 22 秒/);
    assert.match(stage, /aria-label="播放视频".*aria-label="视频播放进度"|aria-label="视频播放进度".*aria-label="播放视频"/);
    assert.match(stage, /aria-label="播放倍速"[^>]*>倍速<\/button>.*aria-label="静音".*aria-label="全屏"/);
    assert.deepEqual([...stage.matchAll(/>([0-9.]+)x<\/button>/g)].map(m => m[1]),
      ['2.0','1.5','1.25','1.0','0.75','0.5']);
    assert.match(stage, /aria-checked="true"[^>]*>1.0x<\/button>/);
    assert.equal(html.match(/aria-label="播放倍速"/g).length,1);
    assert.doesNotMatch(html, /<iframe/);
  }
  playlist.index = 2;
  assert.match(render('academy'), /class="academy-embedded-lock">P2\/2<\/span>/);
  playlist.index = 1;
  playlist.episodes = [episode];
  assert.doesNotMatch(render('academy'), /academy-embedded-lock|受控学习框|BV1NGVo6BEgu/);
  playlist.sources = [];
  const fallback = render('academy');
  assert.match(fallback, /<iframe[^>]+sandbox="allow-scripts allow-same-origin"/);
  assert.match(fallback, /无法读取播放状态，暂不计时/);
  assert.doesNotMatch(fallback, /<video|播放倍速|data-running="true"/);
  playlist.episodes = [];
  assert.match(render('academy'), /class="academy-embedded-lock">P1<\/span>/);
  assert.match(render('academy'), /aria-label="快速选集"/);
});

test('Academy playback proxy forwards only course-scoped identifiers', async () => {
  const calls = [];
  const {GET} = load('app/api/learner/academy/bilibili-playback/route.ts', {
    'next/server':{NextResponse:Response},
    '@/lib/server/course-workspace': {courseProxy:(_request, role, path) => calls.push([role, path])},
  });
  const get = search => GET({nextUrl:new URL('http://localhost/?courseId='+courseId+'&revision=1&materialId=m1&'+search)});
  assert.equal((await get('scope=village')).status,400);
  assert.equal((await get('scope=academy&episode=301')).status,400);
  await get('scope=academy&episode=2&bvid=ignored&url=https://bad.example');
  assert.deepEqual(calls,[['LEARNER','/api/v1/me/academy/bilibili-playback?scope=academy&courseId='+courseId+'&revision=1&materialId=m1&episode=2']]);
});

test('Village AcademyStudyPage keeps the Bilibili iframe embedded while preserving external Feishu links', () => {
  const model = load('lib/academy-chapters.ts');
  const media = load('lib/academy-learning-media.ts');
  const externalStudy = load('app/project29/ExternalLinkStudy.tsx', {
    './BilibiliEpisodeList': load('app/project29/BilibiliEpisodeList.tsx', {'react/jsx-runtime': jsx}),
    react: React,
    'react/jsx-runtime': jsx,
    '@/lib/academy-learning-media': media,
  });

  let slot = 0;
  const state = [];
  const hooks = {
    ...React,
    useEffect: () => {},
    useCallback: fn => fn,
    useRef: value => ({ current: value }),
    useState(initial) {
      const idx = slot++;
      if (!(idx in state)) state[idx] = typeof initial === 'function' ? initial() : initial;
      return [state[idx], next => { state[idx] = typeof next === 'function' ? next(state[idx]) : next; }];
    },
  };
  const location = { href: 'http://localhost:3000/app?view=academy' };
  const { AcademyStudyPage } = load('app/project29/AcademyStudyPage.tsx', {
    react: hooks,
    'react/jsx-runtime': jsx,
    '@/lib/academy-learning-media': media,
    '@/lib/academy-chapters': model,
    '../../../public/review-native/academy-task-label.js': taskLabels,
    './AcademyStudyLayout': {
      AcademyStudyLayout: ({ launchHref, actionLabel, onStart, children }) =>
        jsx.jsxs('div', {
          className: 'layout-root',
          children: [
            launchHref
              ? jsx.jsx('a', { className: 'study-launch', href: launchHref, target: '_blank', children: actionLabel })
              : jsx.jsx('button', { type: 'button', className: 'study-launch', onClick: onStart, children: actionLabel }),
            children,
          ],
        }),
      goToSection: () => {},
    },
    './AcademyTrackedVideo': { AcademyTrackedVideo: () => null },
    './LearnerBack': { LearnerBack: ({ onClick, children }) => jsx.jsx('button', { type: 'button', onClick, children }) },
    './CourseworkSubmission': { CourseworkSubmission: () => null },
    './AcademyHomework': { AcademyHomework: () => null },
    './AcademyAssignmentFeedback': { AcademyAssignmentFeedback: () => null },
    './ExternalLinkStudy': externalStudy,
  }, {
    window: { location, history: { pushState(_s, _t, url) { location.href = url.href; } } },
    requestAnimationFrame: fn => fn(),
  });

  const biliUrl = 'https://www.bilibili.com/video/BV1GJ411x7h7?p=2';
  const course = {
    id: courseId,
    revision: 1,
    summary: '',
    progress: 0,
    completed: false,
    materials: [{ id: 'bili-1', kind: 'link', title: '吴恩达AI课程', url: biliUrl }],
    chapters: [{ id: 'ch-1', title: '第一章', sections: [{ id: 'sec-1', title: '视频学习', materialIds: ['bili-1'] }], assessments: [] }],
    openedMaterialIds: [],
    completedVideoIds: [],
    linkSecondsById: { 'bili-1': 125 },
  };

  function findNodes(node, match) {
    if (Array.isArray(node)) return node.flatMap(child => findNodes(child, match));
    if (!React.isValidElement(node)) return [];
    const expanded = typeof node.type === 'function' ? node.type(node.props) : node.props.children;
    return [...(match(node) ? [node] : []), ...findNodes(expanded, match)];
  }

  // Initial render: syllabus row & launch CTA must be <button>, NOT external <a target="_blank">
  slot = 0;
  let tree = AcademyStudyPage({ course, villageCourse: true });
  const syllabusMarkup = renderToStaticMarkup(tree);
  assert.doesNotMatch(syllabusMarkup, /target="_blank"/);
  assert.match(syllabusMarkup, /内置视频 · 吴恩达AI课程/);

  // Click "开始学习" -> opens in-page sandboxed Bilibili iframe without popups or top-navigation
  const launchButton = findNodes(tree, n => n.props?.className === 'study-launch')[0];
  assert.equal(launchButton.type, 'button');
  launchButton.props.onClick();

  slot = 0;
  tree = AcademyStudyPage({ course, villageCourse: true });
  const readerMarkup = renderToStaticMarkup(tree);
  assert.doesNotMatch(readerMarkup, /target="_blank"/);
  assert.match(readerMarkup, /<iframe[^>]+class="academy-embedded-frame"/);
  assert.match(readerMarkup, /src="https:\/\/player\.bilibili\.com\/player\.html\?bvid=BV1GJ411x7h7&amp;page=2&amp;high_quality=1&amp;danmaku=0&amp;autoplay=0"/);
  assert.match(readerMarkup, /sandbox="allow-scripts allow-same-origin"/);
  assert.doesNotMatch(readerMarkup, /allow-popups|allow-top-navigation/);
  assert.match(readerMarkup, /2 分 5 秒/);
});

test('Village iframe timer tracks focus, survives iframe focus, pauses on tab/window blur, and resumes on return', async () => {
  const media = load('lib/academy-learning-media.ts');
  const slots = [];
  let cursor = 0;
  let effects = [];
  let now = 1_000_000;
  let intervalCallback = null;
  const winListeners = new Map();
  const docListeners = new Map();
  const doc = {
    hidden: false,
    focused: true,
    activeElement: null,
    hasFocus() { return this.focused; },
    addEventListener(type, fn) { docListeners.set(type, fn); },
    removeEventListener(type) { docListeners.delete(type); },
  };
  const win = {
    setInterval(fn) { intervalCallback = fn; return 1; },
    clearInterval() { intervalCallback = null; },
    setTimeout(fn) { fn(); return 1; },
    clearTimeout() {},
    addEventListener(type, fn) { winListeners.set(type, fn); },
    removeEventListener(type) { winListeners.delete(type); },
    dispatchEvent() {},
  };

  const apiCalls = [];
  let accruedMs = 0;
  let lastSeen = now;
  const fakeFetch = async (url, init = {}) => {
    if (String(url).startsWith('/api/learner/bilibili-episodes')) {
      return Response.json({
        title: '吴恩达AI入门课',
        mode: 'pages',
        episodes: [
          { index: 1, page: 1, bvid: 'BV1GJ411x7h7', aid: '', cid: '1001', title: '第一讲 什么是AI', durationSeconds: 460 },
          { index: 2, page: 2, bvid: 'BV1GJ411x7h7', aid: '', cid: '1002', title: '第二讲 机器学习', durationSeconds: 366 },
        ],
      });
    }
    const body = JSON.parse(init.body);
    apiCalls.push(body);
    if (body.action === 'start') {
      lastSeen = now;
      return Response.json({ active: true, seconds: Math.floor(accruedMs / 1000) });
    }
    const delta = Math.max(0, now - lastSeen);
    accruedMs += delta;
    lastSeen = now;
    return Response.json({ active: body.action !== 'stop', seconds: Math.floor(accruedMs / 1000) });
  };

  const sameDeps = (a, b) => a && b && a.length === b.length && b.every((v, i) => Object.is(v, a[i]));
  const hooks = {
    ...React,
    useState(initial) {
      const i = cursor++;
      if (!(i in slots)) slots[i] = typeof initial === 'function' ? initial() : initial;
      return [slots[i], next => { slots[i] = typeof next === 'function' ? next(slots[i]) : next; }];
    },
    useRef(initial) {
      const i = cursor++;
      return (slots[i] ??= { current: initial });
    },
    useCallback(fn) { return fn; },
    useEffect(fn, deps) {
      const i = cursor++;
      const prev = slots[i];
      if (!prev || !sameDeps(prev.deps, deps)) {
        effects.push(() => {
          prev?.cleanup?.();
          slots[i] = { deps, cleanup: fn() };
        });
      }
    },
  };

  const { ExternalLinkStudy } = load('app/project29/ExternalLinkStudy.tsx', {
    './BilibiliEpisodeList': load('app/project29/BilibiliEpisodeList.tsx', {'react/jsx-runtime': jsx}),
    react: hooks,
    'react/jsx-runtime': jsx,
    '@/lib/academy-learning-media': media,
  }, {
    window: win,
    document: doc,
    fetch: fakeFetch,
    Date: { now: () => now },
  });

  let openedCount = 0;
  const target = { scope: 'village', courseId, revision: 1, materialId: 'bili-1' };
  const render = () => {
    cursor = 0;
    effects = [];
    const rootTree = ExternalLinkStudy({
      target,
      href: 'https://www.bilibili.com/video/BV1GJ411x7h7',
      label: '打开学习链接',
      savedSeconds: 0,
      onOpen: () => { openedCount++; },
    });
    const innerTree = typeof rootTree.type === 'function' ? rootTree.type(rootTree.props) : rootTree;
    const batch = effects;
    effects = [];
    for (const run of batch) run();
    return innerTree;
  };

  const flush = () => new Promise(resolve => setImmediate(resolve));

  // 1. Mount while focused -> starts timer and records material open once
  render();
  await flush();
  assert.equal(openedCount, 1);
  assert.equal(apiCalls.length, 1);
  assert.equal(apiCalls[0].action, 'start');
  const firstSession = apiCalls[0].sessionId;

  // 2. Clicking inside the Bilibili iframe keeps document.hasFocus() === true -> must NOT stop timer, sends heartbeat at 15s
  winListeners.get('blur')();
  await flush();
  assert.equal(apiCalls.length, 1, 'focus moving into child Bilibili iframe must not pause timer');
  now += 15_000;
  intervalCallback();
  await flush();
  assert.equal(apiCalls.length, 2);
  assert.equal(apiCalls[1].action, 'heartbeat');
  assert.equal(apiCalls[1].sessionId, firstSession);

  // 3. Learner switches to another browser tab / external page -> stops billing immediately!
  now += 5_000;
  doc.hidden = true;
  doc.focused = false;
  docListeners.get('visibilitychange')();
  await flush();
  assert.equal(apiCalls.length, 3);
  assert.equal(apiCalls[2].action, 'stop');
  assert.equal(apiCalls[2].sessionId, firstSession);

  // 4. 30 minutes spent on other pages -> zero heartbeats or seconds billed!
  now += 30 * 60 * 1000;
  intervalCallback();
  await flush();
  assert.equal(apiCalls.length, 3, 'time spent outside the course window must never accrue study time');

  // 5. Learner returns to Journey course tab -> starts a new study session automatically
  doc.hidden = false;
  doc.focused = true;
  docListeners.get('visibilitychange')();
  await flush();
  assert.equal(apiCalls.length, 4);
  assert.equal(apiCalls[3].action, 'start');
  assert.notEqual(apiCalls[3].sessionId, firstSession);
  const markup = renderToStaticMarkup(render());
  assert.match(markup, /20 秒/);
  assert.match(markup, /课程视频选集/);
  assert.match(markup, /1 \/ 2 集/);
  assert.match(markup, /第一讲 什么是AI/);
  assert.match(markup, /第二讲 机器学习/);
});

test('bilibili-episodes route enforces learner session, validates BV/av identifiers, and extracts multi-part or ugc_season episodes', async () => {
  const upstreamCalls = [];
  const route = load('app/api/learner/bilibili-episodes/route.ts', {
    'next/server': { NextResponse: { json: (data, init) => Response.json(data, init) } },
    '@/lib/auth/cookies': { SESSION_COOKIE: 'learner-session', STAFF_SESSION_COOKIE: 'staff-session' },
  }, {
    process: { env: { APP_ENV: 'production' } },
    AbortSignal,
    fetch: async url => {
      upstreamCalls.push(String(url));
      return Response.json({
        code: 0,
        data: {
          bvid: 'BV1NGVo6BEgu',
          aid: 999,
          title: '吴恩达AI入门课',
          pages: [
            { page: 1, cid: 38761203817, part: 'Week1 Introduction', duration: 460 },
            { page: 2, cid: 38760416765, part: 'Week1 Machine Learning', duration: 366 },
          ],
        },
      });
    },
  });

  const makeReq = (search, cookieVal = 'tok') => ({
    nextUrl: new URL(`http://localhost:3000/api/learner/bilibili-episodes${search}`),
    cookies: { get: name => (cookieVal && name === 'learner-session' ? { value: cookieVal } : undefined) },
  });

  assert.equal((await route.GET(makeReq('?bvid=BV1NGVo6BEgu', ''))).status, 401);
  assert.equal((await route.GET(makeReq('?bvid=../../etc/passwd'))).status, 400);
  assert.equal(upstreamCalls.length, 0);

  const ok = await route.GET(makeReq('?bvid=BV1NGVo6BEgu'));
  assert.equal(ok.status, 200);
  const data = await ok.json();
  assert.equal(data.mode, 'pages');
  assert.equal(data.episodes.length, 2);
  assert.equal(data.episodes[0].title, 'Week1 Introduction');
  assert.equal(data.episodes[1].cid, '38760416765');

  // Cloud-IP risk-control fallback: when view API returns -352, route refreshes spi buvid3 and recovers via pagelist / HTML __INITIAL_STATE__
  const riskRoute = load('app/api/learner/bilibili-episodes/route.ts', {
    'next/server': { NextResponse: { json: (payload, init) => Response.json(payload, init) } },
    '@/lib/auth/cookies': { SESSION_COOKIE: 'learner-session', STAFF_SESSION_COOKIE: 'staff-session' },
  }, {
    process: { env: { APP_ENV: 'production' } },
    AbortSignal,
    fetch: async (url, init) => {
      const href = String(url);
      assert.match(String(init?.headers?.Referer || ''), /^https:\/\/www\.bilibili\.com\//);
      assert.match(String(init?.headers?.['User-Agent'] || ''), /Chrome\//);
      if (href.includes('/x/frontend/finger/spi')) {
        return Response.json({ code: 0, data: { b_3: 'CLOUD-BUVID3-INFOC', b_4: 'CLOUD-BUVID4' } });
      }
      if (href.includes('/x/web-interface/view')) {
        return Response.json({ code: -352, message: '风控校验失败' });
      }
      if (href.includes('BV1NGVo6BEgu') && href.includes('/x/player/pagelist')) {
        assert.match(String(init?.headers?.Cookie || ''), /buvid3=CLOUD-BUVID3-INFOC/);
        return Response.json({
          code: 0,
          data: [
            { page: 1, cid: 101, part: 'P1 导论', duration: 460 },
            { page: 2, cid: 102, part: 'P2 机器学习', duration: 366 },
          ],
        });
      }
      if (href.includes('BV1WMyNzEEyE') && href.includes('/x/player/pagelist')) {
        return Response.json({ code: 0, data: [{ page: 1, cid: 201, part: '单P合集入口', duration: 180 }] });
      }
      if (href.includes('www.bilibili.com/video/BV1WMyNzEEyE/')) {
        const htmlState = JSON.stringify({
          videoData: {
            bvid: 'BV1WMyNzEEyE',
            aid: 888,
            title: 'AI 前端作品集',
            pages: [{ page: 1, cid: 201, part: '单P', duration: 180 }],
            ugc_season: {
              sections: [{
                episodes: [
                  { bvid: 'BV1aaaa1111A', aid: 801, cid: 301, title: '第1集 Kimi', arc: { duration: 170 } },
                  { bvid: 'BV1WMyNzEEyE', aid: 888, cid: 201, title: '第2集 Astra', arc: { duration: 477 } },
                ],
              }],
            },
          },
        });
        return new Response(`<script>window.__INITIAL_STATE__=${htmlState};(function(){})();</script>`, { status: 200 });
      }
      return new Response('', { status: 412 });
    },
  });

  const recoveredPages = await (await riskRoute.GET(makeReq('?bvid=BV1NGVo6BEgu'))).json();
  assert.equal(recoveredPages.mode, 'pages');
  assert.equal(recoveredPages.episodes.length, 2);
  assert.equal(recoveredPages.episodes[1].title, 'P2 机器学习');

  const recoveredSeason = await (await riskRoute.GET(makeReq('?bvid=BV1WMyNzEEyE'))).json();
  assert.equal(recoveredSeason.mode, 'season');
  assert.equal(recoveredSeason.episodes.length, 2);
  assert.equal(recoveredSeason.episodes[1].title, '第2集 Astra');
});

test('admin chapter required study duration locks learner homework links until study seconds reach the configured threshold', async () => {
  const { captureStructure, prepareChapters, structureFields } = await import('../public/review-native/academy-chapters.js');
  const { courseIssues } = await import('../public/review-native/academy-course-validation.ts').catch(() =>
    import('../public/review-native/academy-course-validation.js'),
  );

  const adminCourse = {
    title: '吴恩达AI必修',
    summary: '先看视频满30分钟再做表单',
    minutes: 30,
    rewardXp: 20,
    materials: [{ id: 'bili-1', kind: 'link', title: '吴恩达B站课程', url: 'https://www.bilibili.com/video/BV1NGVo6BEgu' }],
  };
  prepareChapters(adminCourse);
  const editor = { course: adminCourse, scope: 'academy', linkDrafts: new Map() };
  assert.match(structureFields(editor), /name="chapterRequiredMinutes"/);

  captureStructure(editor, {
    elements: {
      chapterTitle: { value: '第一章' },
      chapterRequiredMinutes: { value: '30' },
    },
    querySelectorAll: () => [],
  });
  assert.equal(adminCourse.chapters[0].requiredSeconds, 1800);
  assert.deepEqual(courseIssues(editor, true), []);

  captureStructure(editor, {
    elements: {
      chapterTitle: { value: '第一章' },
      chapterRequiredMinutes: { value: '-5' },
    },
    querySelectorAll: () => [],
  });
  assert.equal(courseIssues(editor, true)[0].selector, '[name=chapterRequiredMinutes]');

  // Learner side: before reaching 1800s, task/quiz links in 课后作业 tab and chapter shortcut are locked
  const model = load('lib/academy-chapters.ts');
  const media = load('lib/academy-learning-media.ts');
  const answer = load('lib/homework-answer.ts');
  const coursework = load('app/project29/CourseworkSubmission.tsx', {
    react: React,
    'react/jsx-runtime': jsx,
    '@/lib/academy-chapters': model,
    '@/lib/homework-answer': answer,
  });
  const externalStudy = load('app/project29/ExternalLinkStudy.tsx', {
    './BilibiliEpisodeList': load('app/project29/BilibiliEpisodeList.tsx', {'react/jsx-runtime': jsx}),
    react: React,
    'react/jsx-runtime': jsx,
    '@/lib/academy-learning-media': media,
  });
  const { AcademyStudyPage } = load('app/project29/AcademyStudyPage.tsx', {
    react: React,
    'react/jsx-runtime': jsx,
    '@/lib/academy-learning-media': media,
    '@/lib/academy-chapters': model,
    '../../../public/review-native/academy-task-label.js': taskLabels,
    './CourseworkSubmission': coursework,
    './ExternalLinkStudy': externalStudy,
    './AcademyHomework': { AcademyHomework: () => null },
    './AcademyAssignmentFeedback': { AcademyAssignmentFeedback: () => null },
    './LearnerBack': { LearnerBack: ({ children }) => jsx.jsx('button', { type: 'button', children }) },
    './AcademyStudyLayout': { AcademyStudyLayout: ({ children }) => jsx.jsx('div', { children }) },
  });

  const formUrl = 'https://training.feishu.cn/share/base/form/shrcnQuiz123';
  const baseCourse = {
    id: courseId,
    revision: 1,
    summary: '',
    progress: 20,
    completed: false,
    materials: [{ id: 'bili-1', kind: 'link', title: '吴恩达B站课程', url: 'https://www.bilibili.com/video/BV1NGVo6BEgu' }],
    chapters: [{
      id: 'ch-1',
      title: '第一章',
      requiredSeconds: 1800,
      sections: [{ id: 'sec-1', title: '学习材料', materialIds: ['bili-1'] }],
      assessments: [{ id: 'quiz-1', prompt: '完成考试表单', xp: 0, links: [formUrl], linkTitles: { [formUrl]: '吴恩达测验表单' } }],
    }],
    openedMaterialIds: ['bili-1'],
    completedVideoIds: [],
    chapterProgress: { 'ch-1': { assessments: {} } },
  };

  // Studied only 600s (< 1800s): Feishu quiz button must NOT be rendered, lock notice IS rendered
  const lockedHtml = renderToStaticMarkup(React.createElement(AcademyStudyPage, {
    course: { ...baseCourse, linkSecondsById: { 'bili-1': 600 } },
    villageCourse: true,
  }));
  assert.match(lockedHtml, /暂未达到规定学习时长，课后任务尚未解锁/);
  assert.match(lockedHtml, /要求学满 30 分 0 秒/);
  assert.doesNotMatch(lockedHtml, /吴恩达测验表单/);
  assert.doesNotMatch(lockedHtml, /去完成本章作业/);

  // Studied 1805s (>= 1800s): Feishu quiz button and 去完成本章作业 ARE unlocked!
  const unlockedHtml = renderToStaticMarkup(React.createElement(AcademyStudyPage, {
    course: { ...baseCourse, linkSecondsById: { 'bili-1': 1805 } },
    villageCourse: true,
  }));
  assert.doesNotMatch(unlockedHtml, /暂未达到规定学习时长，课后任务尚未解锁/);
  assert.match(unlockedHtml, /吴恩达测验表单/);
  assert.match(unlockedHtml, /去完成本章作业/);

  // Already-completed learner (with 0 recorded linkSeconds before duration gate existed) stays unlocked and completed!
  const grandfatheredHtml = renderToStaticMarkup(React.createElement(AcademyStudyPage, {
    course: {
      ...baseCourse,
      completed: true,
      progress: 100,
      linkSecondsById: {},
      chapterProgress: { 'ch-1': { durationSatisfied: true, assessments: { 'quiz-1': { status: 'passed', text: '已交卷', time: '2026-12-10T00:00:00Z', awardedXp: 0 } } } },
    },
    villageCourse: true,
  }));
  assert.doesNotMatch(grandfatheredHtml, /暂未达到规定学习时长，课后任务尚未解锁/);
  assert.doesNotMatch(grandfatheredHtml, /需累计学习满/);
  assert.match(grandfatheredHtml, /已完成 1 \/ 1 章/);
});

test('VillageTaskMaterials and ExplorationLearningMaterial render built-in locked Bilibili player instead of external links', () => {
  const downloadHelpers = load('app/project29/villageMaterialDownload.ts');
  const { VillageTaskMaterials } = load('app/project29/VillageTaskMaterials.tsx', {
    react: React,
    'react/jsx-runtime': jsx,
    './villageMaterialDownload': downloadHelpers,
  }, { window: { setTimeout } });

  const villageHtml = renderToStaticMarkup(React.createElement(VillageTaskMaterials, {
    task: {
      id: courseId,
      versionId: 'v1',
      materials: [
        { type: 'link', name: 'B站AI入门课', url: 'https://www.bilibili.com/video/BV1GJ411x7h7', text: '' },
        { type: 'link', name: '飞书手册', url: 'https://example.feishu.cn/docx/abc', text: '' },
      ],
    },
  }));
  assert.match(villageHtml, /内置观看：B站AI入门课/);
  assert.doesNotMatch(villageHtml, /href="https:\/\/www\.bilibili\.com/);
  assert.match(villageHtml, /href="https:\/\/example\.feishu\.cn\/docx\/abc"[^>]+target="_blank"/);

  const explorationState = load('app/project29/explorationTaskState.ts');
  const { ExplorationLearningMaterial } = load('app/project29/ExplorationLearningMaterial.tsx', {
    react: React,
    'react/jsx-runtime': jsx,
    './explorationTaskState': explorationState,
  });
  const explorationHtml = renderToStaticMarkup(React.createElement(ExplorationLearningMaterial, {
    taskId: 'task-1',
    index: 0,
    material: { type: 'link', name: '探索营B站课程', url: 'https://www.bilibili.com/video/BV1GJ411x7h7' },
  }));
  assert.match(explorationHtml, /探索营B站课程 · 内置观看/);
  assert.doesNotMatch(explorationHtml, /target="_blank"/);
});
