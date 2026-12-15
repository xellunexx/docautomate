// Компас Stage 6 (Справки): datepick.js popover & parser, arrow-key cell cursor (.is-cur),
// row density switch (da-sched-density), and active-filter chips (.chips). Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const datepickJs = readFileSync(process.env.KOMPAS_DATEPICK_JS, 'utf8');
const agridJs = readFileSync(process.env.KOMPAS_AGRID_JS, 'utf8');

const HTML = `<!doctype html><html lang="bg"><body>
  <input type="search" id="grid-search" value="">
  <button type="button" id="grid-density" aria-pressed="false">Стандартна</button>
  <div id="sched-chips" class="chips" hidden></div>
  <div class="agrid-wrap" id="sched">
    <table class="agrid">
      <thead><tr><th data-col="ref">№</th><th data-col="name_cyr">Име</th><th data-col="contact">Контакт</th><th data-col="filed_date">Подаден</th></tr></thead>
      <tbody>
        <tr data-id="1">
          <td data-col="ref">1</td>
          <td data-col="name_cyr"><a href="/candidates/1">Анна Първа</a></td>
          <td data-col="contact" data-field="contact" data-kind="text" data-value="Иван" tabindex="0">Иван</td>
          <td data-col="filed_date" data-field="filed_date" data-kind="date" data-value="10.05.2026" tabindex="0">10.05.2026</td>
        </tr>
        <tr data-id="2">
          <td data-col="ref">2</td>
          <td data-col="name_cyr"><a href="/candidates/2">Борис Втори</a></td>
          <td data-col="contact" data-field="contact" data-kind="text" data-value="Петър" tabindex="0">Петър</td>
          <td data-col="filed_date" data-field="filed_date" data-kind="date" data-value="" tabindex="0"></td>
        </tr>
      </tbody>
    </table>
    <input id="grid-ed" class="agrid-ed" hidden>
    <select id="grid-ed-sel" class="agrid-ed" hidden></select>
  </div>
</body></html>`;

const dom = new JSDOM(HTML, { runScripts: 'outside-only', url: 'http://localhost/schedule?status=%D0%9D%D0%BE%D0%B2&delay=red' });
const w = dom.window, d = w.document;
let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); } }

w.eval(datepickJs);
w.eval(agridJs);

// 1. parseDate formats
const P = w.daDatePick;
check('daDatePick exposed', !!P && typeof P.parseDate === 'function');
check('parseDate dd.mm.yyyy', P.parseDate('15.03.2027', '2026-12-15') === '2027-03-15');
check('parseDate yyyy-mm-dd', P.parseDate('2026-11-05', '2026-12-15') === '2026-11-05');
check('parseDate dd/mm/yy', P.parseDate('05/11/26', '2026-12-15') === '2026-11-05');
check('parseDate single day d -> current month', P.parseDate('9', '2026-12-15') === '2026-12-09');
check('parseDate днес', P.parseDate('днес', '2026-12-15') === '2026-12-15');
check('parseDate today', P.parseDate('today', '2026-12-15') === '2026-12-15');
check('parseDate empty -> ""', P.parseDate('', '2026-12-15') === '');
check('parseDate invalid leap day -> null', P.parseDate('31.02.2026', '2026-12-15') === null);
check('parseDate garbage -> null', P.parseDate('невалидна', '2026-12-15') === null);
check('formatBg formats dd.mm.yyyy', P.formatBg('2026-05-10') === '10.05.2026');

// 2. Attach editor and test date popover
const wrap = d.getElementById('sched');
const inp = d.getElementById('grid-ed');
const saved = [];
const editor = w.agridSearch.attachEditor(wrap, { lists: { status: [], visa: [], users: [] } }, function (td, val) {
  saved.push({ id: td.closest('tr').dataset.id, field: td.dataset.field, val: val });
  w.agridSearch.commitValue(td, val, {});
});
check('editor attached', !!editor);

const r1Contact = wrap.querySelector('tr[data-id="1"] td[data-col="contact"]');
const r1Date = wrap.querySelector('tr[data-id="1"] td[data-col="filed_date"]');
const r2Contact = wrap.querySelector('tr[data-id="2"] td[data-col="contact"]');
const r2Date = wrap.querySelector('tr[data-id="2"] td[data-col="filed_date"]');

// Click date cell -> opens input + calendar popover
r1Date.click();
const pop = d.getElementById('da-datepick');
check('clicking date cell opens input', !inp.hidden && inp.value === '10.05.2026');
check('clicking date cell opens .dp popover', !!pop && !pop.hidden && P.isOpen());
check('popover shows Bulgarian month title', pop.querySelector('.dp-title').textContent === 'Май 2026', pop.querySelector('.dp-title').textContent);
check('popover shows Bulgarian weekdays Пн..Нд', pop.querySelector('.dp-wd').textContent === 'ПнВтСрЧтПтСбНд', pop.querySelector('.dp-wd').textContent);

// Clicking inside .dp (month nav) must NOT blur-cancel or close input prematurely
const nextBtn = pop.querySelector('.dp-nav[data-step="1"]');
inp.dispatchEvent(new w.FocusEvent('blur', { relatedTarget: nextBtn }));
check('blur into .dp does NOT close input', !inp.hidden && P.isOpen() && saved.length === 0);
nextBtn.click();
check('next month switches to Юни 2026 without closing editor', pop.querySelector('.dp-title').textContent === 'Юни 2026' && !inp.hidden && saved.length === 0);

// Clicking a day updates input, commits save, and closes popover
const day15 = pop.querySelector('.dp-day[data-date="2026-06-15"]');
check('day 15 button exists', !!day15);
day15.click();
check('clicking day commits 15.06.2026', saved.length === 1 && saved[0].val === '15.06.2026', JSON.stringify(saved));
check('popover and input closed after pick', inp.hidden && !P.isOpen());
check('cell displays 15.06.2026', r1Date.textContent === '15.06.2026' && r1Date.dataset.value === '15.06.2026');

// Clicking Изчисти clears the date
r1Date.click();
check('re-opening date cell opens popover', P.isOpen());
pop.querySelector('.dp-clear').click();
check('Изчисти commits empty string', saved.length === 2 && saved[1].val === '', JSON.stringify(saved));
check('cell cleared', r1Date.dataset.value === '');

// 3. Arrow-key cell cursor (.is-cur) without opening editor prematurely
r1Contact.focus();
check('focusing cell sets .is-cur', r1Contact.classList.contains('is-cur') && inp.hidden);

r1Contact.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
check('ArrowRight moves cursor to filed_date without opening editor',
  d.activeElement === r1Date && r1Date.classList.contains('is-cur') && !r1Contact.classList.contains('is-cur') && inp.hidden);

r1Date.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
check('ArrowDown moves cursor to row 2 filed_date without opening editor',
  d.activeElement === r2Date && r2Date.classList.contains('is-cur') && inp.hidden);

r2Date.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
check('ArrowLeft moves cursor to row 2 contact without opening editor',
  d.activeElement === r2Contact && r2Contact.classList.contains('is-cur') && inp.hidden);

r2Contact.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }));
check('ArrowUp moves cursor back to row 1 contact',
  d.activeElement === r1Contact && r1Contact.classList.contains('is-cur') && inp.hidden);

// Enter on focused cell opens editor; Escape closes without saving
r1Contact.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
check('Enter on focused cell opens editor', !inp.hidden && inp.value === 'Иван');
inp.value = 'Променено';
inp.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
check('Escape cancels edit and keeps original text', inp.hidden && r1Contact.dataset.value === 'Иван' && saved.length === 2);

// 4. Row density switch (da-sched-density)
const densityBtn = d.getElementById('grid-density');
w.agridSearch.attachDensity(wrap, densityBtn);
check('default density is comfortable', wrap.getAttribute('data-density') === 'comfortable'
  && densityBtn.getAttribute('aria-pressed') === 'false' && densityBtn.textContent === 'Стандартна');
densityBtn.click();
check('click toggles compact and persists in localStorage', wrap.getAttribute('data-density') === 'compact'
  && d.body.getAttribute('data-density') === 'compact'
  && w.localStorage.getItem('da-sched-density') === 'compact'
  && densityBtn.getAttribute('aria-pressed') === 'true'
  && densityBtn.textContent === 'Компактна');
densityBtn.click();
check('second click restores comfortable', wrap.getAttribute('data-density') === 'comfortable'
  && w.localStorage.getItem('da-sched-density') === 'comfortable'
  && densityBtn.textContent === 'Стандартна');

// 5. Active-filter chips strip (.chips)
const chipsHost = d.getElementById('sched-chips');
const searchInp = d.getElementById('grid-search');
searchInp.value = 'Анна';
let navigatedTo = null;
w.agridSearch.renderChips(chipsHost, {
  searchInput: searchInp,
  onNavigate: function (u) { navigatedTo = u; }
});
check('chips host is visible with 3 active filters (status, delay, search)',
  !chipsHost.hidden && chipsHost.querySelectorAll('.chip').length === 3);
check('chips clear-all button rendered when >1 chips', !!chipsHost.querySelector('.chips-clear'));

// Dismiss search chip clears #grid-search
let searchCleared = false;
searchInp.addEventListener('input', function () { searchCleared = searchInp.value === ''; });
chipsHost.querySelector('.chip[data-filter-key="search"]').click();
check('clicking search chip clears #grid-search', searchCleared && searchInp.value === '');

// Dismiss URL filter chip removes only that param
chipsHost.querySelector('.chip[data-filter-key="delay"]').click();
check('clicking delay chip navigates without delay param',
  navigatedTo !== null && navigatedTo.includes('status=') && !navigatedTo.includes('delay='), navigatedTo);

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
