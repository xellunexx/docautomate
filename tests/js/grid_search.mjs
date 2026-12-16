// Runs agrid.js in a DOM (jsdom) and checks the Справки search. Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');
// the cells as the page renders them: plain text with data-value (no form controls; one shared editor elsewhere)
const html = `<div id="sched"><table><tbody class="grp">
 <tr class="grp-head"><td>Статус Нов</td></tr>
 <tr data-id="1"><td>Иванов</td><td data-field="status" data-kind="status" data-value="Отказ"><span class="pill">Отказ</span></td>
   <td data-field="contact" data-kind="text" data-value="Петър Контакт">Петър Контакт</td>
   <td data-field="filed_date" data-kind="date" data-value="12.03.2026">12.03.2026</td></tr>
 <tr data-id="2"><td>Петров</td><td data-field="status" data-kind="status" data-value="Нов"><span class="pill">Нов</span></td>
   <td data-field="contact" data-kind="text" data-value=""></td>
   <td data-field="filed_date" data-kind="date" data-value="01.01.2027">01.01.2027</td></tr>
</tbody></table></div>`;
const dom = new JSDOM(html, { runScripts: 'outside-only' });
dom.window.eval(readFileSync(new URL('../../docautomate/static/agrid.js', import.meta.url), 'utf8'));
const s = dom.window.agridSearch, wrap = dom.window.document.getElementById('sched');
const visible = () => [...wrap.querySelectorAll('tr[data-id]:not(.search-miss)')].map(t => t.dataset.id).join(',');
const checks = [
  ['typed contact is found', 'петър', '1'],
  ['typed date is found', '01.01.2027', '2'],
  ['chosen status only (not every option)', 'отказ', '1'],
  ['plain text', 'петров', '2'],
  ['empty query shows all', '', '1,2'],
];
let bad = 0;
for (const [name, q, want] of checks) {
  s.apply(wrap, q);
  const got = visible();
  if (got !== want) { bad++; console.log(`FAIL ${name}: query "${q}" -> [${got}], want [${want}]`); }
}
s.apply(wrap, 'няма такова');
if (!wrap.querySelector('.grp-head').classList.contains('search-miss')) { bad++; console.log('FAIL group head stays when nothing matches'); }
s.apply(wrap, 'петров');
if (wrap.querySelector('.grp-head').classList.contains('search-miss')) { bad++; console.log('FAIL group head hidden while a row matches'); }
console.log(bad ? `${bad} failed` : 'all passed');
process.exit(bad ? 1 : 0);
