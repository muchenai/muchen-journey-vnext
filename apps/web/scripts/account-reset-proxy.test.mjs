import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

const id = 'ab0c0000-1122-3344-8899-000000000001';
const key = 'ab0c0000-1122-3344-8899-000000000002';
const base = 'http://localhost:3000/api/review-native/account-reset/accounts';

function compile(file, dependencies) {
  const source = readFileSync(new URL('../src/' + file, import.meta.url), 'utf8');
  const code = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const mod = { exports: {} };
  vm.runInNewContext(code, {
    require: name => dependencies[name], exports: mod.exports, module: mod, URL, URLSearchParams, TextDecoder,
  });
  return mod.exports;
}

function setup() {
  const calls = [];
  const next = { NextResponse: Response };
  const shared = compile('lib/server/review-management-json.ts', {
    'next/server': next, '@/lib/server/api': {
      ApiRequestError: class extends Error {},
      apiRequest: async (...args) => { calls.push(args); return { reset: true }; },
    },
  });
  const api = compile('app/api/review-native/account-reset/accounts/[[...segments]]/route.ts', {
    'next/server': next, '@/lib/server/review-management-json': shared,
  });
  const send = (method, segments, url, options) => {
    const request = new Request(url, { method, ...options });
    request.nextUrl = new URL(url);
    return api[method](request, { params: Promise.resolve({ segments }) });
  };
  return { calls, send };
}

test('account search and preview only forward whitelisted read requests', async () => {
  const { calls, send } = setup();
  const response = await send('GET', [], base + '?q=小林&offset=50&other=ignore');
  assert.equal(response.status, 200);
  assert.match(response.headers.get('Cache-Control'), /no-store/);
  assert.equal(calls[0][0], '/api/v1/review-admin/account-reset/accounts?q=%E5%B0%8F%E6%9E%97&offset=50');
  await send('GET', [id, 'preview'], base + '/' + id + '/preview');
  assert.equal(calls[1][1], 'REVIEWER');
  assert.equal(calls[1][2].method, 'GET');
  assert.equal((await send('GET', [id, 'reset'], base + '/' + id + '/reset')).status, 404);
  assert.equal(calls.length, 2);
});

test('account reset preserves one operation key and enforces same-origin JSON', async () => {
  const { calls, send } = setup();
  const url = base + '/' + id + '/reset';
  const body = JSON.stringify({ confirmedAccountId: id, previewToken: 'test-preview' });
  const headers = {
    host: 'localhost:3000', origin: 'http://localhost:3000', 'Content-Type': 'application/json', 'Idempotency-Key': key,
  };
  for (const [change, status] of [
    [{ origin: 'http://other.local' }, 403], [{ 'Idempotency-Key': '' }, 400], [{ 'Content-Type': 'text/plain' }, 415],
  ]) {
    const response = await send('POST', [id, 'reset'], url, { headers: { ...headers, ...change }, body });
    assert.equal(response.status, status);
  }
  assert.equal(calls.length, 0);
  const response = await send('POST', [id, 'reset'], url, { headers, body });
  assert.equal(response.status, 200);
  const [path, role, options] = calls[0];
  assert.equal(path, '/api/v1/review-admin/account-reset/accounts/' + id + '/reset');
  assert.equal(role, 'REVIEWER');
  assert.equal(options.headers['Idempotency-Key'], key);
  assert.equal(options.body, body);
});
