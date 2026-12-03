// Employer page: the address rows. Each row carries the text it was loaded with (hidden „addresses_orig“),
// so an edited address follows into the workers who had it. A row added with „+ Още адрес“ is a NEW address:
// it must not inherit the first row's original text. Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.EMPLOYER_HTML, 'utf8');
const script = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes('addr-list'));
const dom = new JSDOM(page.replace(/<script[\s\S]*?<\/script>/g, ''), { runScripts: 'outside-only',
  url: 'http://localhost/employers/1' });
const w = dom.window, d = w.document;
w.eval(script);

let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); } }
const rows = () => [...d.querySelectorAll('#addr-list .addr-row')];
const pair = r => [r.querySelector('input[name="addresses"]').value, r.querySelector('input[name="addresses_orig"]').value];

check('loaded rows carry their own text as the original',
  rows().length === 2 && pair(rows()[0])[0] === 'Обект А' && pair(rows()[0])[1] === 'Обект А'
  && pair(rows()[1])[1] === 'Обект Б', JSON.stringify(rows().map(pair)));
d.getElementById('addr-add').click();
check('a new row is empty, original included', rows().length === 3 && pair(rows()[2]).join('|') === '|',
  JSON.stringify(rows().map(pair)));
check('the loaded rows are untouched by adding', pair(rows()[0]).join('|') === 'Обект А|Обект А');
rows()[1].querySelector('.addr-del').click();
check('„махни“ removes the whole row, original included',
  rows().length === 2 && !rows().some(r => pair(r)[1] === 'Обект Б'), JSON.stringify(rows().map(pair)));

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
