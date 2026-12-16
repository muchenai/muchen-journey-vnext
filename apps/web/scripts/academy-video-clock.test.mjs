import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

const source = readFileSync(new URL('../src/lib/academy-media-clock.ts', import.meta.url), 'utf8');
const code = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const flush = () => new Promise(resolve => setImmediate(resolve));

function fixture(required = 1800, handler) {
  const events = [], times = [], requests = [], errors = [], opens = [];
  let elapsed = 0, total = 0, ticker;
  const sessions = new Map();
  const window = Object.assign(new EventTarget(), {
    setInterval(fn) { ticker = fn; return 1; }, clearInterval() { ticker = undefined; },
  });
  const document = Object.assign(new EventTarget(), {hidden:false, hasFocus:() => true});
  const video = Object.assign(new EventTarget(), {
    paused:true, ended:false, seeking:false, playbackRate:1, currentTime:0, readyState:4,
    pause() { if (!this.paused) { this.paused = true; this.emit('pause'); } },
    play() { this.paused = false; this.emit('playing'); },
    emit(type) { this.dispatchEvent(new Event(type)); },
  });
  const exports = {};
  vm.runInNewContext(code, {
    exports, window, document, crypto, Event, performance:{now:() => elapsed},
    fetch:async (url, options) => {
      assert.equal(url, '/api/learner/course-link-time');
      const body = JSON.parse(options.body);
      requests.push(body);
      const { sessionId, action, playedMs } = body;
      if (handler) await handler(body);
      total += playedMs - (sessions.get(sessionId) ?? 0);
      sessions.set(sessionId, playedMs);
      return {ok:true, json:async () => ({active:action !== 'stop', totalMs:total, sessionMs:playedMs})};
    },
  });
  const timer = new exports.AcademyMediaTimer({
    target: {scope:'academy', courseId:'course', materialId:'m1', revision:1},
    initialSeconds:0, required:() => required,
    onStart:() => opens.push(requests.length), onTime:value => times.push(value),
    onPhase:phase => events.push(phase), onFailure:error => errors.push(error),
  });
  const detach = timer.attach(video);
  const step = (seconds, movement = 0) => {
    elapsed += 1000 * seconds;
    video.currentTime += movement;
    ticker?.();
  };
  return { video, window, document, timer, detach, step, events, times, requests, errors, opens, exports, total:() => total };
}

test('opening, loading, pausing and waiting at the end of an Academy video earn no time', async () => {
  const {video, step, requests, events, detach, total, errors, opens} = fixture();
  step(20);
  video.emit('play');
  await flush();
  assert.deepEqual(requests, []);
  assert.deepEqual(opens, []);
  video.play();
  step(4, 4);
  video.pause();
  step(120);
  video.emit('timeupdate');
  await flush();
  assert.equal(total(), 4000);
  assert.deepEqual(opens, [1]);
  assert.equal(events.at(-1), 'paused');
  video.play();
  step(3, 3);
  video.ended = true;
  video.emit('ended');
  step(24);
  detach();
  await flush();
  assert.equal(total(), 7000);
  assert.deepEqual(requests.map(r => r.action), ['start','stop','start','stop']);
  assert.equal(requests[0].sessionId, requests[1].sessionId);
  assert.notEqual(requests[0].sessionId, requests[2].sessionId);
  assert.deepEqual(errors, []);
});

test('speed changes affect content but not study time, seeking and buffering never earn time', async () => {
  const {video, step, total, times, requests, detach, exports} = fixture();
  for (const rate of [0.5, 0.75, 1, 1.25, 1.5, 2]) assert.ok(exports.supportedSpeed(rate));
  assert.equal(exports.supportedSpeed(3), false);
  video.playbackRate = 2;
  video.play();
  step(3, 6);
  video.playbackRate = 0.5;
  video.emit('ratechange');
  step(4, 2);
  assert.equal(times.at(-1), 7);
  video.emit('waiting');
  step(15);
  video.play();
  step(2, 1);
  video.seeking = true;
  video.currentTime = 350;
  video.emit('seeking');
  step(5);
  video.seeking = false;
  video.emit('seeked');
  step(4, 2);
  step(20);
  detach();
  await flush();
  assert.equal(total(), 13000);
  assert.equal(requests.at(-1).action, 'stop');
  assert.equal(requests.at(-1).playedMs, 4000);
});

test('manual timer hold leaves video running, survives buffering and cannot credit paused time', async () => {
  const {video, timer, step, total, requests, detach} = fixture();
  video.play();
  step(3,3);
  timer.setManualPause(video, true);
  assert.equal(video.paused,false);
  step(12,12);
  video.emit('waiting');
  video.emit('playing');
  step(5,5);
  await flush();
  assert.equal(total(),3000);
  timer.setManualPause(video, false);
  step(2,2);
  video.pause();
  step(15);
  timer.setManualPause(video, false);
  step(5);
  await flush();
  assert.deepEqual(requests.map(r=>r.action), ['start','stop','start','stop']);
  assert.equal(total(),5000);
  detach();
});

test('leaving an Academy player pauses playback and does not restart on focus alone', async () => {
  for (const type of ['blur', 'pagehide', 'visibilitychange']) {
    const {video, step, document, window, total, detach} = fixture();
    video.play();
    step(4, 4);
    if (type === 'visibilitychange') { document.hidden = true; document.dispatchEvent(new Event(type)); }
    else window.dispatchEvent(new Event(type));
    assert.equal(video.paused, true);
    step(20);
    document.hidden = false;
    window.dispatchEvent(new Event('focus'));
    step(5);
    await flush();
    assert.equal(total(), 4000);
    detach();
  }
});

test('a delayed heartbeat cannot unlock homework before confirmation or rewind a paused episode', async () => {
  let release;
  const waiting = new Promise(resolve => { release = resolve; });
  const {video, step, times, total, requests, detach} = fixture(5, async body => {
    if (body.action === 'heartbeat') await waiting;
  });
  video.play();
  await flush();
  step(4, 4);
  step(1, 1);
  await flush();
  assert.equal(requests.at(-1).action, 'heartbeat');
  assert.equal(times.at(-1), 4);
  release();
  await flush();
  assert.equal(times.at(-1), 5);
  step(2, 2);
  video.pause();
  video.play();
  step(3, 3);
  video.pause();
  await flush();
  assert.equal(total(), 10000);
  assert.deepEqual(times, [4, 5, 7, 10]);
  detach();
});

test('a failed checkpoint reports an interruption and restores the last confirmed time', async () => {
  const {video, step, times, errors, events, total, detach} = fixture(1800, async body => {
    if (body.action === 'heartbeat') throw new Error('offline');
  });
  video.play();
  await flush();
  step(10, 10);
  await flush();
  step(20, 20);
  assert.equal(events.at(-1), 'interrupted');
  assert.equal(errors.length, 1);
  assert.equal(total(), 0);
  assert.equal(times.at(-1), 0);
  detach();
});
