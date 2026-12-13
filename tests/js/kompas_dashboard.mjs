// Компас stage 5 on the real Табло: a KPI card opens its list in the side sheet (the card itself stays closed),
// the sheet's title names the list, Esc/close returns the focus to the card. Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.KOMPAS_DASH, 'utf8').replace(/<script[\s\S]*?<\/script>/g, '');
const dom = new JSDOM(page, { runScripts: 'outside-only', url: 'http://localhost/' });
const w = dom.window, d = w.document;
let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); } }
w.fetch = () => Promise.reject(new Error('the Табло lists are on the page: nothing is fetched'));
w.eval(readFileSync(process.env.KOMPAS_SHEET_JS, 'utf8'));

const det = d.querySelector('details.kpi[data-sheet-title="Забавяния"]');
const sum = det.querySelector('summary');
sum.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
const sheet = d.getElementById('sheet');
check('the card opens the sheet', sheet && sheet.open);
check('the card itself stays closed', !det.open);
check('the sheet is titled by the card', d.getElementById('sheet-title').textContent === 'Забавяния');
const links = [...sheet.querySelectorAll('.sheet-body a[data-help="worker-link"]')];
check('the delayed workers are listed with links to the profile', links.length === Number(process.env.KOMPAS_DELAYED)
  && links.every(a => /^\/candidates\/\d+$/.test(a.getAttribute('href'))), links.length + ' links');
check('nothing is posted from the sheet', !sheet.querySelector('form'));
sheet.querySelector('.sheet-x').click();
check('closing returns the focus to the card', !sheet.open && d.activeElement === sum);

const st = d.querySelector('details.kpi[data-sheet-title="Работници по статус"] summary');
st.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
check('the status card lists its counts in the sheet', sheet.open && sheet.querySelectorAll('.status-counts li').length > 0);

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
