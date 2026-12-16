// The light Справки (График) grid: plain-text cells and ONE shared editor over the clicked cell, on the real
// rendered page (GRID_HTML, ~40 workers seeded by tests/test_schedule.py::_seed_grid). Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.GRID_HTML, 'utf8');
const IDS = JSON.parse(process.env.GRID_IDS || '{}');
const gridScript = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes('agrid-cols'));

const dom = new JSDOM(page.replace(/<script[\s\S]*?<\/script>/g, ''), { runScripts: 'outside-only', url: 'http://localhost/schedule' });
const w = dom.window, d = w.document;
w.scrollTo = () => {};
let copied = null;
w.navigator.clipboard = { writeText: async (t) => { copied = t; } };
const submitted = [];
w.HTMLFormElement.prototype.submit = function () {
  submitted.push({ action: this.getAttribute('action'), next: (this.querySelector('[name=next]') || {}).value });
};

// the server: records every request; answers like POST /schedule/<cid> (echo of the saved values)
const calls = [];
let answer = null;
function okAnswer(body, extra) {
  return {
    ok: true, status: 200,
    json: async () => Object.assign({
      ok: true, errors: {}, status: body.status, delay: '', days_in_status: 3, days_word: 'дни', residence_days: null,
      residence_band: 'none',
      assigned_user_id: 'assigned_user_id' in body ? (body.assigned_user_id ? Number(body.assigned_user_id) : null) : undefined,
      values: Object.fromEntries(Object.entries(body).filter(([k]) => k !== 'assigned_user_id'))
    }, extra || {})
  };
}
w.fetch = async (url, opts) => {
  const body = JSON.parse(opts.body);
  calls.push({ url: String(url), body });
  return answer ? answer(body) : okAnswer(body);
};
w.eval(readFileSync(new URL('../../docautomate/static/agrid.js', import.meta.url), 'utf8'));
w.eval(gridScript);

let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail !== undefined ? ': ' + detail : '')); } }
const tick = (ms) => new Promise(r => setTimeout(r, ms || 25));
const key = (el, k, opts) => el.dispatchEvent(new w.KeyboardEvent('keydown', Object.assign({ key: k, bubbles: true, cancelable: true }, opts || {})));
const click = (el) => el.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
const hover = (el) => el.dispatchEvent(new w.Event('pointerover', { bubbles: true }));
const change = (el) => el.dispatchEvent(new w.Event('change', { bubbles: true }));

const wrap = d.getElementById('sched');
const table = wrap.querySelector('table.agrid');
const ed = d.getElementById('grid-ed');
const sel = d.getElementById('grid-ed-sel');
const msg = d.getElementById('save-msg');
const row = (name) => [...wrap.querySelectorAll('tr[data-id]')].find(r => r.querySelector('td[data-col="name_cyr"] a').textContent.trim() === name);
const cell = (r, field) => r.querySelector('td[data-field="' + field + '"]');
const groupOf = (tr) => tr.closest('tbody').querySelector('.grp-head .pill').textContent.trim();
const statusList = [...d.querySelectorAll('select[name="status"][data-help="f-status"] option')].map(o => o.value).filter(Boolean);

// ---------------------------------------------------------------- 0. markup: no form controls in the table
check('the table holds no input/select/textarea/form',
  table.querySelectorAll('input, select, textarea, form').length === 0,
  [...table.querySelectorAll('input, select, textarea, form')].length);
check('one shared input and one shared select, inside the grid wrapper',
  ed && sel && ed.tagName === 'INPUT' && sel.tagName === 'SELECT' && wrap.contains(ed) && wrap.contains(sel) && !table.contains(ed));
check('the editor is hidden until a cell is opened', ed.hidden && sel.hidden);
check('the shared editor has help and a hover text', ed.dataset.help && ed.title && sel.dataset.help && sel.title);

const A = row('Работник 01'), B = row('Работник 02'), C3 = row('Работник 03'), ODD = row(IDS.odd || 'Работник 05');
check('seeded rows rendered', A && B && C3 && ODD && wrap.querySelectorAll('tr[data-id]').length === 40,
  wrap.querySelectorAll('tr[data-id]').length);
check('a status cell shows the coloured chip with its value',
  cell(A, 'status').dataset.value === 'Подаден Миграция'
  && cell(A, 'status').querySelector('.pill').textContent === 'Подаден Миграция'
  && cell(A, 'status').querySelector('.pill').style.background !== '');
check('an empty date cell has no text (the CSS shows дд.мм.гггг)', cell(A, 'filed_date').textContent === ''
  && cell(A, 'filed_date').dataset.value === '');
check('the assigned cell shows the user name', cell(B, 'assigned_user_id').textContent.trim() === 'Мария Активна'
  && cell(B, 'assigned_user_id').dataset.value === String(IDS.maria));
check('the odd status still shows', cell(ODD, 'status').dataset.value === 'Стар статус'
  && cell(ODD, 'status').textContent.trim() === 'Стар статус');
// a screen reader names a cell by what it shows (its value) and its column header: an aria-label on the cell would
// replace the value; the worker's name is the row header
check('the cells carry no aria-label (their name is their value)', table.querySelectorAll('td[data-field][aria-label]').length === 0,
  table.querySelectorAll('td[data-field][aria-label]').length);
check('the worker name is the row header', [...wrap.querySelectorAll('tr[data-id] td[data-col="name_cyr"]')]
  .every(td => td.getAttribute('role') === 'rowheader'));
const colName = (col) => wrap.querySelector('th[data-col="' + col + '"] .th-in').textContent.replace(/[×↑↓]/g, '').trim();

// ---------------------------------------------------------------- 1. click a date cell: the editor opens over it
const dateA = cell(A, 'filed_date');
wrap.getBoundingClientRect = () => ({ left: 10, top: 20, right: 810, bottom: 620, width: 800, height: 600 });
dateA.getBoundingClientRect = () => ({ left: 300, top: 150, right: 400, bottom: 184, width: 100, height: 34 });
wrap.scrollTop = 40; wrap.scrollLeft = 5;
click(dateA);
check('click on a date cell opens the editor', !ed.hidden && d.activeElement === ed);
check('…over that cell (left/top/width/height)',
  ed.style.left === '295px' && ed.style.top === '170px' && ed.style.width === '100px' && ed.style.height === '34px',
  [ed.style.left, ed.style.top, ed.style.width, ed.style.height].join(' '));
check('…with the cell value, help and hover text', ed.value === '' && ed.dataset.help === dateA.dataset.help
  && ed.title === dateA.title && dateA.classList.contains('ed-on'));
check('…named after its column and the worker', ed.getAttribute('aria-label') === colName('filed_date') + ' на Работник 01',
  ed.getAttribute('aria-label'));

// the editor follows the cell when the grid scrolls
dateA.getBoundingClientRect = () => ({ left: 300, top: 110, right: 400, bottom: 144, width: 100, height: 34 });
wrap.scrollTop = 80;
wrap.dispatchEvent(new w.Event('scroll'));
await tick(40);
check('the editor follows the cell on scroll', ed.style.top === '170px', ed.style.top);

// ---------------------------------------------------------------- 2. type + Enter: one POST, the cell shows it
ed.value = '05.11.2026';
ed.dispatchEvent(new w.Event('input', { bubbles: true }));
key(ed, 'Enter');
await tick();
check('Enter sends ONE request', calls.length === 1, calls.length);
check('…to /schedule/<cid> with {field: value}', calls[0] && calls[0].url.endsWith('/schedule/' + A.dataset.id)
  && JSON.stringify(calls[0].body) === JSON.stringify({ filed_date: '05.11.2026' }), JSON.stringify(calls[0]));
check('…the cell shows the new value', dateA.textContent === '05.11.2026' && dateA.dataset.value === '05.11.2026',
  dateA.textContent);
check('…the editor is hidden and the focus is on the cell', ed.hidden && d.activeElement === dateA
  && !dateA.classList.contains('ed-on'), [ed.hidden, d.activeElement && d.activeElement.tagName, dateA.className].join(' '));
check('…„Записано.“', msg.textContent.includes('Записано'), msg.textContent);

// ---------------------------------------------------------------- 3. Escape restores, unchanged sends nothing
click(dateA);
ed.value = '01.01.2020';
key(ed, 'Escape');
await tick();
check('Escape: no request', calls.length === 1, calls.length);
check('Escape: the old value stays, focus back on the cell', dateA.dataset.value === '05.11.2026'
  && dateA.textContent === '05.11.2026' && ed.hidden && d.activeElement === dateA);
click(dateA);
check('reopened with the saved value', ed.value === '05.11.2026', ed.value);
key(ed, 'Enter');
await tick();
check('unchanged value: no request', calls.length === 1, calls.length);

// ---------------------------------------------------------------- 4. keyboard on a focused cell
const contactA = cell(A, 'contact');
contactA.focus();
key(contactA, 'Enter');
check('Enter on a focused cell opens the editor with its value', !ed.hidden && ed.value === 'Контакт 01' && d.activeElement === ed);
key(ed, 'Escape');
key(contactA, 'F2');
check('F2 opens it too', !ed.hidden && ed.value === 'Контакт 01');
key(ed, 'Escape');
key(contactA, 'к');
check('a typed character opens the editor with that character', !ed.hidden && ed.value === 'к', ed.value);
key(ed, 'Escape');
await tick();
check('…and Escape leaves the cell as it was, without a request', contactA.dataset.value === 'Контакт 01' && calls.length === 1);

// ---------------------------------------------------------------- 5. Tab commits and moves to the next editable cell
click(contactA);
ed.value = 'Нов контакт';
key(ed, 'Tab');
await tick();
check('Tab saves the cell', calls.length === 2 && JSON.stringify(calls[1].body) === JSON.stringify({ contact: 'Нов контакт' })
  && contactA.textContent === 'Нов контакт', JSON.stringify(calls[1]));
const inNoA = cell(A, 'in_no');
check('…and opens the next editable cell of the row (Входящ номер)', !ed.hidden && d.activeElement === ed
  && inNoA.classList.contains('ed-on') && !contactA.classList.contains('ed-on'));
key(ed, 'Tab', { shiftKey: true });
await tick();
check('Shift+Tab goes back (no request for the unchanged cell)', contactA.classList.contains('ed-on') && calls.length === 2
  && ed.value === 'Нов контакт');
key(ed, 'Escape');
// a hidden column is skipped
d.querySelector('.col-hide[data-hide="in_no"]').click();
click(contactA);
key(ed, 'Tab');
check('Tab skips a hidden column', cell(A, 'filed_date').classList.contains('ed-on'));
key(ed, 'Escape');
d.getElementById('col-all').click();
// from the last editable cell of a row to the first of the next row: a list cell -> the shared select
const visibleRows = [...wrap.querySelectorAll('tr[data-id]')].filter(r => !r.hidden && !r.classList.contains('search-miss'));
const afterA = visibleRows[visibleRows.indexOf(A) + 1];
const lastA = [...A.querySelectorAll('td[data-field]')].pop();
click(lastA);
key(ed, 'Tab');
check('Tab from the last cell of a row goes to the first editable cell of the next row',
  afterA && cell(afterA, 'status').classList.contains('ed-on') && ed.hidden && !sel.hidden && d.activeElement === sel);
check('…the shared select holds the statuses and that row\'s value',
  JSON.stringify([...sel.options].map(o => o.value)) === JSON.stringify(statusList) && sel.value === cell(afterA, 'status').dataset.value,
  JSON.stringify([...sel.options].map(o => o.value)));
key(sel, 'Escape');
check('Escape closes the select and returns to the cell', d.activeElement === cell(afterA, 'status'));

// ---------------------------------------------------------------- 6. blur commits; saving does not need the editor
const contactB = cell(B, 'contact');
click(contactB);
ed.value = 'Контакт чрез клик навън';
ed.blur();
await tick();
check('blur (clicking away) saves', calls.length === 3 && calls[2].url.endsWith('/schedule/' + B.dataset.id)
  && calls[2].body.contact === 'Контакт чрез клик навън' && contactB.textContent === 'Контакт чрез клик навън' && ed.hidden,
  JSON.stringify(calls[2]));
// slow server: the user is already in another cell when the answer comes
answer = async (body) => { await tick(40); return okAnswer(body); };
click(contactA);
ed.value = 'Бавен запис';
const contactC = cell(C3, 'contact');
click(contactC);                       // a click on another cell, no blur in between
await tick(5);                         // the request leaves at once; the slow answer comes 40 ms later
check('opening another cell saves the first one', calls.length === 4 && calls[3].url.endsWith('/schedule/' + A.dataset.id)
  && calls[3].body.contact === 'Бавен запис');
check('…and the editor is now over the other cell with its value', contactC.classList.contains('ed-on') && ed.value === 'Контакт 03');
await tick(80);
check('…the answer lands in the first cell, the editor is untouched',
  contactA.dataset.value === 'Бавен запис' && contactA.textContent === 'Бавен запис' && ed.value === 'Контакт 03' && !ed.hidden);
answer = null;
key(ed, 'Escape');

// ---------------------------------------------------------------- 7. server error: red mark + revert
answer = async () => ({ ok: false, status: 422, json: async () => ({ ok: false, errors: { filed_date: 'Дата на входиране: невалидна дата' },
  status: 'Подаден Миграция', delay: '', days_in_status: 3, days_word: 'дни', residence_days: null, residence_band: 'none',
  values: { filed_date: '05.11.2026' } }) });
click(dateA);
ed.value = '32.13.2026';
key(ed, 'Enter');
await tick();
check('server error: red mark, value reverted, message', dateA.classList.contains('bad') && dateA.dataset.value === '05.11.2026'
  && dateA.textContent === '05.11.2026' && msg.textContent.includes('невалидна дата'), dateA.className + ' / ' + dateA.textContent + ' / ' + msg.textContent);
answer = async () => { throw new Error('offline'); };
click(contactB);
ed.value = 'Без мрежа';
key(ed, 'Enter');
await tick();
check('no network: reverted and „Няма връзка“', contactB.dataset.value === 'Контакт чрез клик навън'
  && contactB.textContent === 'Контакт чрез клик навън' && contactB.classList.contains('bad') && msg.textContent.includes('Няма връзка'));
answer = null;

// ---------------------------------------------------------------- 7b. unchanged = what the user did not change
// an <input> drops the line breaks of the value it is given: a contact on two lines (from Airtable), opened and
// left without typing, must not be sent back joined into one line
const R4 = row('Работник 04');
const nl = cell(R4, 'contact');
check('a contact on two lines keeps its line break in the cell', nl.dataset.value === 'Посредник Иван\n+359 888 000 111',
  JSON.stringify(nl.dataset.value));
const n0 = calls.length;
click(nl); key(ed, 'Enter'); await tick();
click(nl); key(ed, 'Tab'); await tick(); key(ed, 'Escape');
click(nl); ed.blur(); await tick();
check('a value with a line break, opened and left without typing, sends nothing (Enter, Tab, blur)',
  calls.length === n0 && nl.dataset.value === 'Посредник Иван\n+359 888 000 111', JSON.stringify(calls.slice(n0)));
click(nl); ed.value = ed.value + ' (стар)'; key(ed, 'Enter'); await tick();
check('…a real change of it is sent (on one line, as an input holds it)', calls.length === n0 + 1
  && calls[n0].body.contact === 'Посредник Иван+359 888 000 111 (стар)', JSON.stringify(calls.slice(n0)));
// hiding the column of the open editor is the user's own action: what was typed is saved, as a click away saves
const c6 = cell(row('Работник 06'), 'contact');
click(c6);
ed.value = 'Преди скриване';
d.querySelector('.col-hide[data-hide="contact"]').click();
await tick(40);
check('the user hides the column of the open editor: what was typed is saved', ed.hidden
  && JSON.stringify(calls[calls.length - 1].body) === JSON.stringify({ contact: 'Преди скриване' }), JSON.stringify(calls[calls.length - 1]));
d.getElementById('col-all').click();

// ---------------------------------------------------------------- 8. status: the shared select, one click
const stB = cell(B, 'status');
const before = calls.length;
stB.getBoundingClientRect = () => ({ left: 500, top: 300, right: 620, bottom: 334, width: 120, height: 34 });
wrap.scrollTop = 0; wrap.scrollLeft = 0;
hover(stB);
check('pointer over a status cell puts the shared select over it (the click lands on the select)',
  !sel.hidden && sel.style.left === '490px' && sel.style.top === '280px' && sel.style.width === '120px', [sel.hidden, sel.style.left, sel.style.top].join(' '));
check('…with the statuses and the row\'s value', JSON.stringify([...sel.options].map(o => o.value)) === JSON.stringify(statusList)
  && sel.value === 'Готови документи' && sel.dataset.help === 'g-status', sel.value);
check('…named after its column and the worker', sel.getAttribute('aria-label') === colName('status') + ' на Работник 02',
  sel.getAttribute('aria-label'));
const permitBg = cell(C3, 'status').querySelector('.pill').style.background;
sel.focus();
sel.value = 'Получено разрешение';
change(sel);
await tick();
check('change of status: one POST {status}', calls.length === before + 1 && calls[before].url.endsWith('/schedule/' + B.dataset.id)
  && JSON.stringify(calls[before].body) === JSON.stringify({ status: 'Получено разрешение' }), JSON.stringify(calls[before]));
check('…the chip shows it in its colour', stB.dataset.value === 'Получено разрешение'
  && stB.querySelector('.pill').textContent === 'Получено разрешение' && stB.querySelector('.pill').style.background === permitBg, stB.innerHTML);
check('…the row moved to its group', groupOf(B) === 'Получено разрешение', groupOf(B));
check('…the days column follows the answer', B.querySelector('[data-out=days]').textContent === '3');
sel.blur();
// the odd status of an old Airtable record is offered as today
hover(cell(ODD, 'status'));
check('a status that is not in the list is still offered and chosen', [...sel.options].map(o => o.value).pop() === 'Стар статус'
  && sel.value === 'Стар статус' && sel.options.length === statusList.length + 1);

// ---------------------------------------------------------------- 9. assigned and visa
const asA = cell(A, 'assigned_user_id');
hover(asA);
const optUsers = [...sel.options].map(o => o.textContent);
check('Отговорник: „Без отговорник“ and the active users, not the inactive one',
  optUsers[0] === 'Без отговорник' && optUsers.includes('Мария Активна') && !optUsers.some(t => t.includes('Петър')) && sel.value === '',
  JSON.stringify(optUsers));
hover(cell(C3, 'assigned_user_id'));
check('…the inactive user still assigned to a row is offered for that row', sel.value === String(IDS.petar)
  && [...sel.options].some(o => o.textContent === 'Петър Неактивен (неактивен)'));
hover(asA);
sel.value = String(IDS.maria);
change(sel);
await tick();
check('Отговорник change: POST {assigned_user_id} and the name in the cell',
  JSON.stringify(calls[calls.length - 1].body) === JSON.stringify({ assigned_user_id: String(IDS.maria) })
  && asA.textContent.trim() === 'Мария Активна' && asA.dataset.value === String(IDS.maria), asA.textContent);
const visaA = cell(A, 'visa_type');
hover(visaA);
check('Тип виза: „—“ and the visa types, with the row\'s value',
  sel.options[0].value === '' && [...sel.options].map(o => o.value).includes('3 месеца') && sel.value === visaA.dataset.value);
const yearsBg = cell(C3, 'visa_type').querySelector('.pill').style.background;   // Работник 03 has „3 години“
const monthsBg = visaA.querySelector('.pill').style.background;                    // Работник 01 has „3 месеца“
sel.value = '3 години';
change(sel);
await tick();
check('Тип виза change: POST {visa_type}, chip and colour',
  JSON.stringify(calls[calls.length - 1].body) === JSON.stringify({ visa_type: '3 години' })
  && visaA.querySelector('.pill').textContent === '3 години' && visaA.querySelector('.pill').style.background === yearsBg
  && yearsBg !== monthsBg, visaA.innerHTML);
sel.blur();
// a pointer over a plain cell puts the ghost away
hover(A.querySelector('td[data-col="employer"]'));
check('the select leaves when the pointer is over a cell without a list', sel.hidden);

// ---------------------------------------------------------------- 10. interview documents: one shared form
const gen = A.querySelector('button[data-cid]');
check('the „Генерирай“ button is in the row, with help', gen && gen.dataset.cid === A.dataset.id && gen.dataset.help === 'g-interview-docs');
click(gen);
check('it submits the shared form for its own worker, back to the same view',
  submitted.length === 1 && submitted[0].action.endsWith('/candidates/' + A.dataset.id + '/interview-docs')
  && submitted[0].next === '/schedule?', JSON.stringify(submitted));

// ---------------------------------------------------------------- 11. search reads the display cells
const search = d.getElementById('grid-search');
const find = (q) => { search.value = q; search.dispatchEvent(new w.Event('input', { bubbles: true }));
  return [...wrap.querySelectorAll('tr[data-id]:not(.search-miss)')].map(r => r.dataset.id); };
check('search finds a date', JSON.stringify(find('05.11.2026')) === JSON.stringify([A.dataset.id]));
check('search finds a status', find('стар статус').length === 1 && find('стар статус')[0] === ODD.dataset.id);
check('search finds a user name', find('петър неактивен').join() === C3.dataset.id);
check('search finds a typed contact', find('бавен запис').join() === A.dataset.id);
find('');

// ---------------------------------------------------------------- 12. column copy copies what the cells show
const th = (col) => wrap.querySelector('th[data-col="' + col + '"]');
const colText = (col) => { th(col).dispatchEvent(new w.MouseEvent('click', { bubbles: true })); const s = w.agridSearch.getColumnSelection(wrap); return s.text.split('\n'); };
const rowsNow = [...wrap.querySelectorAll('tr[data-id]')];
const iA = rowsNow.indexOf(A), iC = rowsNow.indexOf(C3), iO = rowsNow.indexOf(ODD);
let t = colText('assigned');
check('copy of Отговорник: names, empty for none', t[iA] === 'Мария Активна' && t[iC] === 'Петър Неактивен (неактивен)'
  && t.filter(x => x === 'Без отговорник').length === 0 && t.length === 40, JSON.stringify([t[iA], t[iC]]));
t = colText('status');
check('copy of Статус: the statuses', t[iO] === 'Стар статус' && t[rowsNow.indexOf(B)] === 'Получено разрешение');
t = colText('filed_date');
check('copy of a date column: the dates', t[iA] === '05.11.2026' && t[iC] === '04.10.2026', JSON.stringify([t[iA], t[iC]]));
d.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));

check('the table still holds no form controls after all the editing', table.querySelectorAll('input, select, textarea, form').length === 0);

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
