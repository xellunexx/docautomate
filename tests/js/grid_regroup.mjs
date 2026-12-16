// Live inline status re-grouping, sorting, filtering and error revert on the real rendered Справки (График) page.
// Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.GRID_HTML, 'utf8');
const gridScript = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes('agrid-cols'));

let nextFetch = null;
const dom = new JSDOM(page.replace(/<script[\s\S]*?<\/script>/g, ''), {
  runScripts: 'outside-only',
  url: 'http://localhost/schedule'
});
const w = dom.window, d = w.document;
w.scrollTo = () => {};
w.fetch = async (url, opts) => nextFetch(url, opts);
w.eval(readFileSync(new URL('../../docautomate/static/agrid.js', import.meta.url), 'utf8'));
w.eval(gridScript);

// cells are plain text now: Статус is changed through the ONE shared select that sits over the cell under the pointer
const shared = d.getElementById('grid-ed-sel');
function choose(td, value) {
  td.dispatchEvent(new w.Event('pointerover', { bubbles: true }));
  shared.value = value;
  shared.dispatchEvent(new w.Event('change', { bubbles: true }));
}

let bad = 0;
function check(name, ok, detail) {
  if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); }
}

const wrap = d.getElementById('sched');
const groups = () => [...wrap.querySelectorAll('tbody.grp')].map(b => ({
  name: b.querySelector('.grp-head .pill').textContent.trim(),
  n: b.querySelector('.grp-n').textContent.trim(),
  rows: [...b.querySelectorAll('tr[data-id]:not(.filter-miss)')].map(r => r.querySelector('td[data-col="name_cyr"] a').textContent.trim())
}));

// Initial state: Нов has Анна (ref 1) and Борис (ref 3); Подаден Миграция has Виктор (ref 2)
check('initial groups rendered in status order',
  JSON.stringify(groups()) === JSON.stringify([
    { name: 'Нов', n: '2', rows: ['Анна Първа', 'Борис Третия'] },
    { name: 'Подаден Миграция', n: '1', rows: ['Виктор Втори'] }
  ]),
  JSON.stringify(groups()));

// Keep an in-progress edit in another row and non-zero scroll position
const allRows = [...wrap.querySelectorAll('tr[data-id]')];
const rowAnna = allRows.find(r => r.textContent.includes('Анна Първа'));
const rowBoris = allRows.find(r => r.textContent.includes('Борис Третия'));
const rowViktor = allRows.find(r => r.textContent.includes('Виктор Втори'));

// an edit in progress in another row: the shared editor is open over Виктор's Контакт with unsaved text
const editor = d.getElementById('grid-ed');
const viktorContact = rowViktor.querySelector('td[data-field="contact"]');
viktorContact.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
editor.value = 'Чернова контакт';
wrap.scrollTop = 140;
wrap.scrollLeft = 85;

// 1. Move Борис from „Нов“ to a brand-new group „Готови документи“ (must sit between Нов and Подаден Миграция)
nextFetch = async () => ({
  ok: true,
  status: 200,
  json: async () => ({
    ok: true, errors: {}, status: 'Готови документи', delay: '',
    days_in_status: 0, days_word: 'дни', residence_days: null, residence_band: 'none',
    values: { status: 'Готови документи' }
  })
});
const borisSel = rowBoris.querySelector('td[data-field="status"]');
const chip = (td) => td.querySelector('.pill');
choose(borisSel, 'Готови документи');
await new Promise(r => setTimeout(r, 20));

check('new status group created in ALL_STATUSES order and counts updated',
  JSON.stringify(groups()) === JSON.stringify([
    { name: 'Нов', n: '1', rows: ['Анна Първа'] },
    { name: 'Готови документи', n: '1', rows: ['Борис Третия'] },
    { name: 'Подаден Миграция', n: '1', rows: ['Виктор Втори'] }
  ]),
  JSON.stringify(groups()));
check('scroll position preserved after re-grouping', wrap.scrollTop === 140 && wrap.scrollLeft === 85);
check('in-progress edit in another row preserved', !editor.hidden && editor.value === 'Чернова контакт'
  && viktorContact.classList.contains('ed-on') && viktorContact.dataset.value === '');
check('delay class kept on the status chip', chip(borisSel).classList.contains('delay-none') && chip(borisSel).classList.contains('pill'));

// New group toggle button works via delegation
const newGrpBtn = [...wrap.querySelectorAll('tbody.grp')][1].querySelector('.grp-toggle');
newGrpBtn.click();
check('newly created group folds on toggle click', rowBoris.hidden === true && newGrpBtn.textContent === '▸');
newGrpBtn.click();
check('newly created group unfolds on second toggle click', rowBoris.hidden === false && newGrpBtn.textContent === '▾');

// 2. Move Анна (ref 1) from „Нов“ to „Подаден Миграция“ (which has Виктор, ref 2):
//    „Нов“ becomes empty and is removed; Анна lands before Виктор inside „Подаден Миграция“
nextFetch = async () => ({
  ok: true,
  status: 200,
  json: async () => ({
    ok: true, errors: {}, status: 'Подаден Миграция', delay: 'orange',
    days_in_status: 45, days_word: 'дни', residence_days: null, residence_band: 'none',
    values: { status: 'Подаден Миграция' }
  })
});
const annaSel = rowAnna.querySelector('td[data-field="status"]');
choose(annaSel, 'Подаден Миграция');
await new Promise(r => setTimeout(r, 20));

check('empty source group removed and row sorted by ref_no inside target group',
  JSON.stringify(groups()) === JSON.stringify([
    { name: 'Готови документи', n: '1', rows: ['Борис Третия'] },
    { name: 'Подаден Миграция', n: '2', rows: ['Анна Първа', 'Виктор Втори'] }
  ]),
  JSON.stringify(groups()));

// 3. Server error (422) reverts dropdown value, selected option, and chip colour, and does NOT move the row
const prevBg = chip(borisSel).style.background;
nextFetch = async () => ({
  ok: false,
  status: 422,
  json: async () => ({
    ok: false, errors: { status: 'Статус: невалиден статус' },
    status: 'Готови документи', delay: '',
    days_in_status: 0, days_word: 'дни', residence_days: null, residence_band: 'none',
    values: { status: 'Готови документи' }
  })
});
choose(borisSel, 'Отказ');
await new Promise(r => setTimeout(r, 20));

check('server rejection reverts the cell value', borisSel.dataset.value === 'Готови документи'
  && chip(borisSel).textContent === 'Готови документи', borisSel.dataset.value);
check('server rejection reverts chip colour', chip(borisSel).style.background === prevBg);
check('server rejection marks control bad and shows error',
  borisSel.classList.contains('bad') && d.getElementById('save-msg').textContent.includes('невалиден статус'));
check('server rejection keeps row in its original group',
  JSON.stringify(groups()) === JSON.stringify([
    { name: 'Готови документи', n: '1', rows: ['Борис Третия'] },
    { name: 'Подаден Миграция', n: '2', rows: ['Анна Първа', 'Виктор Втори'] }
  ]));

// 4. Network failure (fetch throws) also reverts dropdown and keeps row in its group
nextFetch = async () => { throw new Error('network down'); };
choose(borisSel, 'Работещ');
await new Promise(r => setTimeout(r, 20));

check('network failure reverts the cell value', borisSel.dataset.value === 'Готови документи', borisSel.dataset.value);
check('network failure shows offline message',
  d.getElementById('save-msg').textContent.includes('Няма връзка със сървъра'));

// 5. Delay tooltip & classes update accurately when delay changes on save
check('status tooltip reflects updated delay after move',
  annaSel.title.includes('Забавяне: 45 дни в този статус.') && chip(annaSel).classList.contains('delay-orange')
  && !chip(annaSel).classList.contains('delay-none'),
  annaSel.title + ' / ' + chip(annaSel).className);

// 6. Rapid consecutive status edits on the same cell serialize and never let the earlier response clobber the latest choice
const seenBodies = [];
nextFetch = async (_url, opts) => {
  const payload = JSON.parse(opts.body);
  seenBodies.push(payload.status);
  // First request is intentionally slower than the second
  await new Promise(r => setTimeout(r, seenBodies.length === 1 ? 35 : 5));
  return {
    ok: true, status: 200,
    json: async () => ({
      ok: true, errors: {}, status: payload.status, delay: '',
      days_in_status: 0, days_word: 'дни', residence_days: null, residence_band: 'none',
      values: { status: payload.status }
    })
  };
};
choose(borisSel, 'Получено разрешение');
shared.value = 'Работещ';                       // the same cell, a second choice before the first answer
shared.dispatchEvent(new w.Event('change', { bubbles: true }));
await new Promise(r => setTimeout(r, 90));

check('rapid edits serialize in order',
  JSON.stringify(seenBodies) === JSON.stringify(['Получено разрешение', 'Работещ']),
  JSON.stringify(seenBodies));
check('rapid edits settle on latest status and group',
  borisSel.dataset.value === 'Работещ' && JSON.stringify(groups()) === JSON.stringify([
    { name: 'Подаден Миграция', n: '2', rows: ['Анна Първа', 'Виктор Втори'] },
    { name: 'Работещ', n: '1', rows: ['Борис Третия'] }
  ]),
  borisSel.dataset.value + ' / ' + JSON.stringify(groups()));

// 7. Visual anchor scroll stabilization compensates when a group inserted above shifts layout down
let fakeShift = 0;
wrap.getBoundingClientRect = () => ({ top: 0, bottom: 300, height: 300, left: 0, right: 800, width: 800 });
rowViktor.getBoundingClientRect = () => ({ top: 80 + fakeShift, bottom: 114 + fakeShift, height: 34, left: 0, right: 800, width: 800 });
wrap.scrollTop = 200;
const origInsert = w.HTMLElement.prototype.insertBefore;
w.HTMLElement.prototype.insertBefore = function (...args) {
  if (args[0] && args[0].classList && args[0].classList.contains('grp')) fakeShift = 68;
  return origInsert.apply(this, args);
};
nextFetch = async () => ({
  ok: true, status: 200,
  json: async () => ({
    ok: true, errors: {}, status: 'Нов', delay: '',
    days_in_status: 0, days_word: 'дни', residence_days: null, residence_band: 'none',
    values: { status: 'Нов' }
  })
});
choose(borisSel, 'Нов');
await new Promise(r => setTimeout(r, 30));
w.HTMLElement.prototype.insertBefore = origInsert;
check('scrollTop compensates for group inserted above anchor row', wrap.scrollTop === 268, String(wrap.scrollTop));

// 8. Active status filter hides row on status change and informs user clearly
if (process.env.GRID_FILTERED_HTML) {
  const fpage = readFileSync(process.env.GRID_FILTERED_HTML, 'utf8');
  const fScript = [...fpage.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes('agrid-cols'));
  const fdom = new JSDOM(fpage.replace(/<script[\s\S]*?<\/script>/g, ''), {
    runScripts: 'outside-only', url: 'http://localhost/schedule?status=%D0%9D%D0%BE%D0%B2'
  });
  const fw = fdom.window, fd = fw.document;
  fw.scrollTo = () => {};
  fw.fetch = async () => ({
    ok: true, status: 200,
    json: async () => ({
      ok: true, errors: {}, status: 'Готови документи', delay: '',
      days_in_status: 0, days_word: 'дни', residence_days: null, residence_band: 'none',
      values: { status: 'Готови документи' }
    })
  });
  fw.eval(readFileSync(new URL('../../docautomate/static/agrid.js', import.meta.url), 'utf8'));
  fw.eval(fScript);
  const fSel = fd.querySelector('#sched tr[data-id] td[data-field="status"]');
  const fShared = fd.getElementById('grid-ed-sel');
  fSel.dispatchEvent(new fw.Event('pointerover', { bubbles: true }));
  fShared.value = 'Готови документи';
  fShared.dispatchEvent(new fw.Event('change', { bubbles: true }));
  await new Promise(r => setTimeout(r, 25));
  check('active status filter updates shown count and explains hidden row',
    fd.getElementById('shown-n').textContent === '1'
    && fd.getElementById('save-msg').textContent.includes('скрит от активния филтър'),
    fd.getElementById('shown-n').textContent + ' / ' + fd.getElementById('save-msg').textContent);
}

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
