const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const context = {window: {}, URL};
vm.runInNewContext(fs.readFileSync('data.js', 'utf8'), context);
const catalog = context.window.SuonData;

(async () => {
  const row = {id: 2039465455, title: '일정 미확인', site: '학교', recruitment_status: 'UNKNOWN',
    notice_kind: 'REVIEW', categories: ['MENTORING'], link: 'javascript:void(0)'};
  const adapted = catalog.mapProgram(row, 0);
  assert.equal(adapted.id, row.id);
  assert.equal(adapted.deadline, '');
  assert.equal(adapted.end, '');
  assert.equal(adapted.location, '');
  assert.equal(adapted.capacity, '');
  assert.equal(adapted.link, '');
  assert.equal(adapted.hasExactProgramPeriod, false);
  assert.equal(adapted.tags[0], '멘토링');
  const empty = await catalog.fetchPrograms('/api/v1', async () => ({ok: true, json: async () => ({items: [], total: 0})}));
  assert.equal(empty.length, 0);
  await assert.rejects(catalog.fetchPrograms('/api/v1', async () => ({ok: false})));
  const calls = [];
  const programs = await catalog.fetchPrograms('/api/v1', async url => {
    calls.push(url);
    const items = calls.length === 1 ? Array.from({length: 100}, (_, i) => ({...row, id: i + 1})) : [row];
    return {ok: true, json: async () => ({items, total: 101})};
  });
  assert.equal(calls.length, 2);
  assert.equal(programs.at(-1).id, row.id);
  console.log('Catalog frontend checks passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
