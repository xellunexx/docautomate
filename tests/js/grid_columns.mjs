// The column hiding of Справки (График), run on the real rendered page (GRID_HTML) in jsdom.
// Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.GRID_HTML, 'utf8');
const gridScript = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes('agrid-cols'));

function open(saved) {
  const dom = new JSDOM(page.replace(/<script[\s\S]*?<\/script>/g, ''), { runScripts: 'outside-only', url: 'http://localhost/schedule' });
  const w = dom.window;
  if (saved) w.localStorage.setItem('agrid-cols', JSON.stringify(saved));
  w.eval(readFileSync(new URL('../../docautomate/static/agrid.js', import.meta.url), 'utf8'));
  w.eval(gridScript);
  return w;
}

let bad = 0;
function check(name, ok) { if (!ok) { bad++; console.log('FAIL ' + name); } }
const hidden = (d, col) => [...d.querySelectorAll('[data-col="' + col + '"]')].every(c => c.style.display === 'none');
const shown = (d, col) => [...d.querySelectorAll('[data-col="' + col + '"]')].every(c => c.style.display === '');
const xlsx = d => d.querySelector('a[data-help="xlsx"]').getAttribute('href');
const counter = d => d.getElementById('col-hidden-n').textContent;

let w = open(), d = w.document;
check('starts with every column shown', shown(d, 'employer') && shown(d, 'days') && counter(d) === '');
check('export link without hidden columns', !xlsx(d).includes('hide='));
check('one checkbox per column except № and Име', d.querySelectorAll('#col-man .col-list input').length ===
      d.querySelectorAll('th[data-col]').length - 2);

d.querySelector('.col-hide[data-hide="employer"]').click();
check('× hides the column, header and cells', hidden(d, 'employer'));
check('counter says how many are hidden', counter(d) === ' (1 скрити)');
check('the export leaves it out', xlsx(d).includes('hide=employer'));
check('remembered in this browser', JSON.parse(w.localStorage.getItem('agrid-cols')).employer === false);
check('its checkbox in „Колони“ is unticked', [...d.querySelectorAll('#col-man .col-list label')]
      .find(l => l.textContent.trim() === 'Фирма').querySelector('input').checked === false);

const addinfo = d.getElementById('addinfo-toggle');
addinfo.checked = false; addinfo.dispatchEvent(new w.Event('change'));
check('Addition info hides the app-only columns', hidden(d, 'days') && hidden(d, 'delay') && hidden(d, 'visa_date'));
check('…through the same state', counter(d) === ' (9 скрити)' && xlsx(d).includes('hide=days'));
check('the client columns stay', shown(d, 'status') && shown(d, 'filed_date'));

d.getElementById('col-all').click();
check('„Покажи всички“ shows everything again', shown(d, 'employer') && shown(d, 'days') && counter(d) === '');
check('…and the shortcut follows', addinfo.checked === true && !xlsx(d).includes('hide='));

w = open({ employer: false }); d = w.document;
check('a saved choice is applied on the next visit', hidden(d, 'employer') && counter(d) === ' (1 скрити)'
      && xlsx(d).includes('hide=employer'));

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
