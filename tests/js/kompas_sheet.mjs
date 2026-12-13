// Компас stage 3 on the real База Работници page: live chips (one per GET parameter, removing one re-fetches the same
// address „Покажи“ gives and swaps the results in place) and the quick-view sheet loading /schedule/<cid>/card.
// Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const strip = s => s.replace(/<script[\s\S]*?<\/script>/g, '');
const list = readFileSync(process.env.KOMPAS_LIST, 'utf8');
const card = readFileSync(process.env.KOMPAS_CARD, 'utf8');
const narrow = readFileSync(process.env.KOMPAS_NARROW, 'utf8');
const cid = process.env.KOMPAS_CID;
const dom = new JSDOM(strip(list), { runScripts: 'outside-only', url: 'http://localhost/candidates?visa=-' });
const w = dom.window, d = w.document;
let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); } }
const wait = ms => new Promise(r => setTimeout(r, ms));

const asked = [];
w.fetch = function (url) {
  url = String(url); asked.push(url);
  const body = url.includes('/card') ? card : url.includes('q=') ? narrow : list;
  return Promise.resolve({ ok: true, text: () => Promise.resolve(body) });
};
w.eval(readFileSync(process.env.KOMPAS_SHEET_JS, 'utf8'));

// chips from the filled filter (visa=-)
let chips = [...d.querySelectorAll('.chips .chip')];
check('one chip for the filled filter', chips.length === 1 && chips[0].textContent.includes('без тип виза'), chips.map(c => c.textContent).join(' | '));
check('a chip carries help and a hover text', chips[0].dataset.help === 'chip' && !!chips[0].title);
check('both workers listed before', d.querySelectorAll('[data-results] tbody tr').length === 2);

// typing a name narrows the list live with the same ?q= as „Покажи“
const q = d.querySelector('form.filters input[name="q"]');
q.value = 'Алия';
q.dispatchEvent(new w.Event('input', { bubbles: true }));
await wait(400);
const last = asked[asked.length - 1];
check('typing fetches the same address the form gives', last.startsWith('/candidates?') && last.includes('q=' + encodeURIComponent('Алия'))
  && last.includes('visa=-'), last);
check('the results are swapped in place', d.querySelectorAll('[data-results] tbody tr').length === 1);
check('the address bar holds that address', w.location.search.includes('visa=-') && w.location.search.includes('q='), w.location.search);
chips = [...d.querySelectorAll('.chips .chip')];
check('two chips and „Изчисти всички“', chips.length === 2 && !!d.querySelector('.chips .chips-clear')
  && d.querySelector('.chips .chips-clear').dataset.help === 'chips-clear');

// removing every chip clears the parameters
d.querySelector('.chips .chips-clear').click();
await wait(50);
check('clearing all asks the plain list', asked[asked.length - 1] === '/candidates', asked[asked.length - 1]);
check('the fields are empty again', q.value === '' && d.querySelector('select[name="visa"]').value === '');
check('no chips left', d.querySelectorAll('.chips .chip').length === 0);
check('both workers back', d.querySelectorAll('[data-results] tbody tr').length === 2);

// a click on a row (not on its link) opens the card in the side sheet
const row = d.querySelector(`[data-results] tr[data-card="/schedule/${cid}/card"]`);
check('the row knows its card', !!row);
row.querySelector('td:nth-child(3)').dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
await wait(20);
const sheet = d.getElementById('sheet');
check('the sheet opens', sheet && sheet.open);
check('it reads the existing card page', asked.includes(`/schedule/${cid}/card`));
check('its title comes from the card', d.getElementById('sheet-title').textContent.includes('Карим Алиев'), d.getElementById('sheet-title').textContent);
check('the card offers the full profile', !!sheet.querySelector('a[data-help="card-open"]'));
const x = sheet.querySelector('.sheet-x');
check('the close button carries help and a hover text', x.dataset.help === 'sheet-close' && !!x.title);
x.click();
check('the sheet closes and the focus returns to the row link', !sheet.open && d.activeElement === row.querySelector('a'));

// the name link is left alone (it opens the profile)
const link = row.querySelector('a');
link.addEventListener('click', e => e.preventDefault());
const before = asked.length;
link.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
await wait(10);
check('a click on the name does not open the sheet', !sheet.open && asked.length === before);

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
