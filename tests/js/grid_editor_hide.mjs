// The shared editor of Справки (График) and a row that the PROGRAM hides while the user types in it: the answer to
// an earlier save moves the row out of the active filter or the search. Only the user's own actions (Enter, Tab,
// a click away) save; what was half typed in a row that disappeared is not sent, and the message says so.
// Real rendered page GRID_FILTERED_HTML (/schedule?status=Подаден Миграция&group=none, tests/test_schedule.py::
// _seed_grid). Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.GRID_FILTERED_HTML, 'utf8');
const gridScript = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes('agrid-cols'));
const dom = new JSDOM(page.replace(/<script[\s\S]*?<\/script>/g, ''), { runScripts: 'outside-only', url: 'http://localhost/schedule' });
const w = dom.window, d = w.document;
w.scrollTo = () => {};

// the server answers 40 ms late, like a real one under load: the user is already typing elsewhere in the row
const calls = [];
const tick = (ms) => new Promise(r => setTimeout(r, ms || 25));
// waits until cond() holds (at most 3 s), then one more frame for the editor to follow its cell
async function until(cond) {
  for (let t = 0; t < 3000 && !cond(); t += 5) await tick(5);
  await tick(60);
}
w.fetch = async (url, opts) => {
  const body = JSON.parse(opts.body);
  calls.push({ url: String(url), body });
  await tick(40);
  return { ok: true, status: 200, json: async () => ({ ok: true, errors: {}, status: body.status || 'Подаден Миграция', delay: '',
    days_in_status: 0, days_word: 'дни', residence_days: null, residence_band: 'none', values: body }) };
};
w.eval(readFileSync(new URL('../../docautomate/static/agrid.js', import.meta.url), 'utf8'));
w.eval(gridScript);

let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail !== undefined ? ': ' + detail : '')); } }
const key = (el, k, opts) => el.dispatchEvent(new w.KeyboardEvent('keydown', Object.assign({ key: k, bubbles: true, cancelable: true }, opts || {})));
const click = (el) => el.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
const hover = (el) => el.dispatchEvent(new w.Event('pointerover', { bubbles: true }));
const change = (el) => el.dispatchEvent(new w.Event('change', { bubbles: true }));

const wrap = d.getElementById('sched');
const ed = d.getElementById('grid-ed');
const sel = d.getElementById('grid-ed-sel');
const msg = d.getElementById('save-msg');
const row = (name) => [...wrap.querySelectorAll('tr[data-id]')].find(r => r.querySelector('td[data-col="name_cyr"] a').textContent.trim() === name);
const cell = (r, field) => r.querySelector('td[data-field="' + field + '"]');
const gone = (tr) => tr.classList.contains('filter-miss') || tr.classList.contains('search-miss') || !tr.isConnected;

const R1 = row('Работник 01'), R9 = row('Работник 09'), R13 = row('Работник 13');
check('the filtered page lists the workers in „Подаден Миграция“', R1 && R9 && R13
  && [...wrap.querySelectorAll('tr[data-id]')].every(r => cell(r, 'status').dataset.value === 'Подаден Миграция'));

// ---------------------------------------------------------------- 1. the active filter hides the row
hover(cell(R1, 'status'));
sel.focus();
sel.value = 'Готови документи';
change(sel);                                   // saved at once; the answer comes 40 ms later
sel.blur();
const contact1 = cell(R1, 'contact');
click(contact1);                               // the user goes on in the same row…
ed.value = 'Ив';                               // …and is half way through a word when the answer comes
await until(() => gone(R1) && !cell(R1, 'status').classList.contains('saving'));
check('the status was saved and the row left the filter', calls.length >= 1 && JSON.stringify(calls[0].body) === JSON.stringify({ status: 'Готови документи' })
  && gone(R1), JSON.stringify(calls));
check('the half-typed text in the row the filter hid is NOT sent', calls.length === 1, JSON.stringify(calls));
check('…the editor is closed and the cell keeps its value', ed.hidden && contact1.dataset.value === 'Контакт 01', contact1.dataset.value);
check('…and the message says what was not saved and why', msg.textContent.includes('„Ив“') && msg.textContent.includes('не е записано')
  && msg.textContent.includes('филтър'), msg.textContent);

// ---------------------------------------------------------------- 2. the search hides the row
const search = d.getElementById('grid-search');
search.value = '10.10.2026';                    // Работник 09 was filed on 10.10.2026
search.dispatchEvent(new w.Event('input', { bubbles: true }));
check('the search keeps only Работник 09', !R9.classList.contains('search-miss')
  && [...wrap.querySelectorAll('tr[data-id]:not(.search-miss):not(.filter-miss)')].length === 1);
const before = calls.length;
click(cell(R9, 'filed_date'));
ed.value = '11.10.2026';
key(ed, 'Enter');                               // saved; the row will no longer match the search
const in9 = cell(R9, 'in_no');
click(in9);
ed.value = '12';
await until(() => R9.classList.contains('search-miss'));
check('the date was saved and the row left the search', calls.length >= before + 1
  && JSON.stringify(calls[before].body) === JSON.stringify({ filed_date: '11.10.2026' }) && R9.classList.contains('search-miss'),
  JSON.stringify(calls.slice(before)));
check('the half-typed text in a row the search hid is NOT sent', calls.length === before + 1, JSON.stringify(calls.slice(before)));
check('…the message says so', msg.textContent.includes('„12“') && msg.textContent.includes('не е записано')
  && msg.textContent.includes('търсенето'), msg.textContent);
search.value = '';
search.dispatchEvent(new w.Event('input', { bubbles: true }));

// ---------------------------------------------------------------- 3. the list (keyboard) in a row the filter hides
const before3 = calls.length;
const st13 = cell(R13, 'status');
st13.focus();
key(st13, 'Enter');                             // the list opens from the keyboard, visible, focused
check('the list is open over the cell', !sel.hidden && d.activeElement === sel);
sel.value = 'Нов';
change(sel);                                    // the choice saves at once; the list stays open
await until(() => gone(R13));
check('the choice is saved once and the list closes with its row, sending nothing more', calls.length === before3 + 1
  && JSON.stringify(calls[before3].body) === JSON.stringify({ status: 'Нов' }) && sel.hidden && gone(R13), JSON.stringify(calls.slice(before3)));

// ---------------------------------------------------------------- 4. the user's own close still saves
const R17 = row('Работник 17');
const c17 = cell(R17, 'contact');
click(c17);
ed.value = 'Довършено';
key(ed, 'Enter');
await until(() => !c17.classList.contains('saving'));
check('Enter in a row that stays shown saves as before', calls.length === before3 + 2
  && JSON.stringify(calls[before3 + 1].body) === JSON.stringify({ contact: 'Довършено' }) && c17.dataset.value === 'Довършено');

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
