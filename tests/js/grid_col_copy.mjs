// Single-column selection, copy, and export row-order tracking on the real rendered Справки (График) page.
// Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.GRID_HTML, 'utf8');
const gridScript = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes('agrid-cols'));

const dom = new JSDOM(page.replace(/<script[\s\S]*?<\/script>/g, ''), {
  runScripts: 'outside-only',
  url: 'http://localhost/schedule'
});
const w = dom.window, d = w.document;
let copiedViaNav = null;
w.navigator.clipboard = { writeText: async (txt) => { copiedViaNav = txt; } };
w.eval(readFileSync(new URL('../../docautomate/static/agrid.js', import.meta.url), 'utf8'));
w.eval(gridScript);

let bad = 0;
function check(name, ok, detail) {
  if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); }
}

const wrap = d.getElementById('sched');
const xlsx = () => d.querySelector('a[data-help="xlsx"]').getAttribute('href');
const pdf = () => d.querySelector('a[data-help="pdf"]').getAttribute('href');
const bar = d.getElementById('col-copy-bar');

// 1. Export links carry exact grouped visible row IDs on initial load
const initialIds = [...wrap.querySelectorAll('tr[data-id]')].map(tr => tr.dataset.id).join(',');
check('xlsx link carries grouped DOM ids', new URL(xlsx(), 'http://localhost').searchParams.get('ids') === initialIds, xlsx());
check('pdf link carries grouped DOM ids', new URL(pdf(), 'http://localhost').searchParams.get('ids') === initialIds, pdf());

// 2. Clicking column header selects ONLY that column and shows copy bar
const nameTh = wrap.querySelector('th[data-col="name_cyr"]');
nameTh.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
check('copy bar visible after header click', bar.hidden === false);
check('only name_cyr cells selected',
  wrap.querySelectorAll('td.col-sel').length === 3 &&
  wrap.querySelectorAll('td.col-sel:not([data-col="name_cyr"])').length === 0);

// 3. Copied text contains clean names (no ⤢ expand glyph) in grouped on-screen order
const sel = w.agridSearch.getColumnSelection(wrap);
check('selected column text has clean names in on-screen order',
  sel.text === 'Анна Първа\nБорис Третия\nВиктор Втори',
  JSON.stringify(sel.text));

// 4. Clicking „Копирай колоната“ writes single-column text to clipboard
d.getElementById('col-copy-btn').click();
await new Promise(r => setTimeout(r, 10));
check('copy button writes selected column to clipboard',
  copiedViaNav === 'Анна Първа\nБорис Третия\nВиктор Втори',
  JSON.stringify(copiedViaNav));

// 5. Native copy event (Ctrl+C) writes ONLY selected column to clipboardData
let clipText = null;
const copyEv = new w.Event('copy', { bubbles: true, cancelable: true });
copyEv.clipboardData = { setData: (t, v) => { if (t === 'text/plain') clipText = v; } };
d.dispatchEvent(copyEv);
check('copy event intercepts and writes only selected column',
  copyEv.defaultPrevented && clipText === 'Анна Първа\nБорис Третия\nВиктор Втори',
  String(copyEv.defaultPrevented) + ' / ' + JSON.stringify(clipText));

// 6. Vertical drag from row 1 to row 2 in status column selects ONLY those 2 status cells (even drifting horizontally)
const rows = [...wrap.querySelectorAll('tr[data-id]')];
const td0 = rows[0].querySelector('td[data-col="status"]');
const td1OtherCol = rows[1].querySelector('td[data-col="contact"]');
td0.dispatchEvent(new w.MouseEvent('mousedown', { bubbles: true, button: 0 }));
td1OtherCol.dispatchEvent(new w.MouseEvent('mousemove', { bubbles: true }));
d.dispatchEvent(new w.MouseEvent('mouseup', { bubbles: true }));
const dragSel = w.agridSearch.getColumnSelection(wrap);
check('vertical drag locks strictly to origin column',
  dragSel.col === 'status' && dragSel.count === 2 && dragSel.text === 'Нов\nНов',
  JSON.stringify(dragSel));

// 7. Search narrows export ids and column selection to visible rows
const search = d.getElementById('grid-search');
search.value = 'Виктор';
search.dispatchEvent(new w.Event('input', { bubbles: true }));
const viktorId = rows.find(r => r.textContent.includes('Виктор')).dataset.id;
check('export ids update to match search-filtered rows',
  new URL(xlsx(), 'http://localhost').searchParams.get('ids') === viktorId,
  xlsx());

// 8. Escape clears column selection and hides bar
nameTh.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
check('selecting column after search selects only visible row', w.agridSearch.getColumnSelection(wrap).text === 'Виктор Втори');
d.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
check('Escape clears column selection and hides bar',
  wrap.querySelectorAll('td.col-sel').length === 0 && bar.hidden === true);

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
