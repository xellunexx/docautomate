// Mobile navigation drawer toggle and table.list data-label annotation on the real rendered page.
// Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.MOBILE_HTML, 'utf8');
const baseScript = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)]
  .map(m => m[1])
  .find(s => s.includes('nav-toggle'));

const dom = new JSDOM(page.replace(/<script[\s\S]*?<\/script>/g, ''), {
  runScripts: 'outside-only',
  url: 'http://localhost/candidates'
});
const w = dom.window, d = w.document;
w.eval(baseScript);

let bad = 0;
function check(name, ok, detail) {
  if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); }
}

const hdr = d.querySelector('header.top');
const toggle = d.getElementById('nav-toggle');
check('header has has-nav class and toggle button', !!hdr && hdr.classList.contains('has-nav') && !!toggle);
check('drawer starts closed with aria-expanded=false',
  !hdr.classList.contains('nav-open') && toggle.getAttribute('aria-expanded') === 'false');

toggle.click();
check('clicking toggle opens drawer and sets aria-expanded=true',
  hdr.classList.contains('nav-open') && toggle.getAttribute('aria-expanded') === 'true');

d.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
check('Escape closes drawer and resets aria-expanded=false',
  !hdr.classList.contains('nav-open') && toggle.getAttribute('aria-expanded') === 'false');

const firstRowCells = [...d.querySelectorAll('table.list tbody tr:first-child td')];
check('table.list cells receive Bulgarian data-label from thead',
  firstRowCells.length >= 4 && firstRowCells[0].getAttribute('data-label') === '№'
  && firstRowCells[1].getAttribute('data-label') === 'Име на кирилица'
  && firstRowCells[3].getAttribute('data-label') === 'Статус',
  firstRowCells.slice(0, 4).map(td => td.getAttribute('data-label')).join(' | '));

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
