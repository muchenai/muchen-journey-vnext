import assert from 'node:assert/strict';
import test from 'node:test';

import { filterRecipients, pinyinInitialVariants } from '../public/review-native/pinyin-search.js';
import { createExcelTemplate } from '../public/review-native/offline-experience-excel.js';
import { readWorkbook } from '../public/review-native/offline-experience-workbook.js';
import { applyRosterMatches, parseRosterTable, reviewRoster } from '../public/review-native/offline-experience-roster.js';
import { failureReviewPanel } from '../public/review-native/offline-experience.js';

test('single recipient search supports Chinese name, employee number, and Pinyin initials (including polyphonic surnames)', () => {
  const people = [
    { key: 'feishu:1', openId: 'ou_1', name: '李忠旭', employeeNo: 'MCE00001352', department: '产品开发部', isFeishu: true },
    { key: 'feishu:2', openId: 'ou_2', name: '李鑫波', employeeNo: 'MCE00002305', department: '技术管理部', isFeishu: true },
    { key: 'feishu:3', openId: 'ou_3', name: '曾单', employeeNo: 'MCE00003001', department: '运营部', isFeishu: true },
    { key: 'feishu:4', openId: 'ou_4', name: '张三', employeeNo: 'MCE00001001', department: '培训部', isFeishu: true },
  ];

  assert.ok(pinyinInitialVariants('李忠旭').includes('lzx'));
  assert.ok(pinyinInitialVariants('李鑫波').includes('lxb'));
  assert.ok(pinyinInitialVariants('曾单').includes('zs'));
  assert.ok(pinyinInitialVariants('曾单').includes('cd'));

  assert.deepEqual(filterRecipients(people, 'lzx').map(p => p.name), ['李忠旭']);
  assert.deepEqual(filterRecipients(people, 'LXB').map(p => p.name), ['李鑫波']);
  assert.deepEqual(filterRecipients(people, '1352').map(p => p.name), ['李忠旭']);
  assert.deepEqual(filterRecipients(people, 'MCE00002305').map(p => p.name), ['李鑫波']);
  assert.deepEqual(filterRecipients(people, '忠旭').map(p => p.name), ['李忠旭']);
  assert.deepEqual(filterRecipients(people, 'zs').map(p => p.name), ['曾单', '张三']);
});

test('batch template includes employeeNo as primary key and rejects legacy two-column tables', async () => {
  const bytes = await createExcelTemplate();
  const rows = await readWorkbook(bytes.buffer, false);
  assert.deepEqual(rows[0], ['工号', '姓名', '线下积分']);

  assert.throws(
    () => parseRosterTable([['姓名', '线下积分'], ['张三', '2']]),
    /工号/,
  );

  const parsed = parseRosterTable([
    ['工号', '姓名', '线下积分'],
    ['MCE00001001', '张三（表内别名）', '3'],
    ['MCE00001002', '张三', '4'],
    ['MCE99999999', '不存在人员', '2'],
    ['MCE00001001', '重复工号', '1'],
    ['', '缺工号', '5'],
  ]);
  assert.equal(parsed.length, 5);

  applyRosterMatches(parsed, [
    { employeeNo: 'MCE00001001', candidates: [{ openId: 'ou_a', employeeNo: 'MCE00001001', name: '张三', department: '产品部' }] },
    { employeeNo: 'MCE00001002', candidates: [{ openId: 'ou_b', employeeNo: 'MCE00001002', name: '张三', department: '开发部' }] },
    { employeeNo: 'MCE99999999', candidates: [] },
  ]);

  const verdict = reviewRoster(parsed);
  assert.equal(verdict.ready, true);
  assert.equal(verdict.validCount, 2);
  assert.equal(verdict.failedCount, 3);
  assert.equal(verdict.totalPoints, 7);
  assert.equal(verdict.totalXp, 70);
  assert.match(verdict.reviewed[2].issue, /MCE99999999.*不存在.*不入账/);
  assert.match(verdict.reviewed[3].issue, /第 2 行工号重复.*不入账/);
  assert.match(verdict.reviewed[4].issue, /未填写工号.*不入账/);
});

test('post-grant failure review panel renders failed rows and reasons safely', () => {
  const html = failureReviewPanel([{
    batch: '12月新员工培训',
    source: '飞书云文档：12月签到表',
    time: '2026-12-08T12:00:00Z',
    added: 2,
    skipped: 0,
    failedRows: [{
      rowNumber: 4,
      employeeNo: 'MCE<999>',
      displayName: '王五',
      points: '2',
      reason: '工号「MCE<999>」不存在，不入账',
    }],
  }]);
  assert.match(html, /批量导入失败行回看（未入账）/);
  assert.match(html, /MCE&lt;999&gt;/);
  assert.match(html, /不存在，不入账/);
});
