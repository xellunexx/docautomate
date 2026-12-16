// Runs static/help.js in a DOM (jsdom). Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const data = {
  page: { id: 'p', title: 'Страница', purpose: 'За какво е.', steps: ['първо'],
          controls: [{ key: 'a', label: 'Бутон А', text: 'Прави А.' },
                     { key: 'b', label: 'Връзка Б', text: 'Отваря Б.' },
                     { key: 'gone', label: 'Няма го', text: 'Само понякога.' }] },
  layout: [{ key: 'help', label: 'Помощ', text: 'Тази помощ.' }],
  index_url: null, hub_url: null,
  hint: true,   // the server says someone is signed in (help.py; the portal: after the e-mail code)
};
const html = `<!doctype html><body>
<button id="help-open" data-help="help">Помощ</button>
<button data-help="a">А</button>
<a href="/somewhere" data-help="b" title="отваря б">Б</a>
<span data-help="hidden-x" hidden>скрит</span>
<script id="help-data" type="application/json">${JSON.stringify(data)}</script></body>`;
const dom = new JSDOM(html, { runScripts: 'outside-only', url: 'http://localhost/page' });
const w = dom.window, d = w.document;
// jsdom has no layout: an element counts as on screen unless it (or a parent) is hidden
w.Element.prototype.getClientRects = function () { return this.closest('[hidden]') ? [] : [{}]; };
w.Element.prototype.scrollIntoView = function () {};
w.eval(readFileSync(new URL('../../docautomate/static/help.js', import.meta.url), 'utf8'));

let bad = 0;
function check(name, ok) { if (!ok) { bad++; console.log('FAIL ' + name); } }
const cardText = () => (d.querySelector('.help-card') || {}).textContent || '';

check('first-visit hint is offered', !!d.querySelector('.help-hint'));
w.docHelp.startTour();
check('tour: intro + the two controls on screen (the missing one is skipped)', w.docHelp.steps().length === 3);
check('tour starts with the page purpose', cardText().includes('За какво е.') && cardText().includes('Стъпка 1 от 3'));
check('hint is gone once the tour started', !d.querySelector('.help-hint'));
d.querySelector('.help-next').click();
check('Напред shows the first control', cardText().includes('Бутон А') && cardText().includes('Стъпка 2 от 3'));
d.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape' }));
check('Esc closes the tour', !d.querySelector('.help-card'));

w.docHelp.setPick(true);
const link = d.querySelector('a[data-help="b"]');
const ev = new w.MouseEvent('click', { bubbles: true, cancelable: true });
link.dispatchEvent(ev);
check('„Какво е това?“ stops the link from opening', ev.defaultPrevented);
check('„Какво е това?“ explains the clicked control', cardText().includes('Отваря Б.'));
w.docHelp.setPick(false);
const ev2 = new w.MouseEvent('click', { bubbles: true, cancelable: true });
link.dispatchEvent(ev2);
check('after „Какво е това?“ the link works again', !ev2.defaultPrevented);

const hits = w.docHelp.search([{ ...data.page, url: '/page' }], 'отваря');
check('search finds a control by the words of its text', hits.length === 1 && hits[0].c.key === 'b');
check('search needs real words', w.docHelp.search([data.page], 'а').length === 0);
// Bulgarian endings differ between the question and the text: „изтрия работник“ must find „Изтрий работника“
// first, not just anything that mentions a worker
const pages2 = [{ id: 'x', title: 'Профил на работник', purpose: '', url: null, controls: [
  { key: 'new', label: '+ Нов работник', text: 'Отваря празен профил за нов работник.' },
  { key: 'del', label: 'Изтрий работника', text: 'Изтрива работника, случаите му и файловете.' }] }];
const h2 = w.docHelp.search(pages2, 'изтрия работник');
check('search tolerates word endings and ranks the full match first', h2.length && h2[0].c.key === 'del');

d.getElementById('help-open').click();
const panel = d.getElementById('help-panel');
check('the panel opens with the page title', panel && !panel.hidden && panel.textContent.includes('Страница'));
check('the panel lists the controls on screen', panel.textContent.includes('Бутон А') && panel.textContent.includes('Връзка Б'));
check('controls not on screen are listed apart', panel.querySelector('.help-more') && panel.querySelector('.help-more').textContent.includes('Няма го'));

// „Първи път тук?“ is offered once per browser, on the first page with help - not once on every page until the
// user closes it there (13.12.2026: it came up on every hub and tab). A page only passed by counts too.
function boot(id, stored, extra) {
  const page = { ...data.page, id };
  const dm = new JSDOM(`<!doctype html><body><button id="help-open" data-help="help">Помощ</button>
<button data-help="a">А</button>
<script id="help-data" type="application/json">${JSON.stringify({ ...data, page, ...(extra || {}) })}</script></body>`,
    { runScripts: 'outside-only', url: `http://${id}.test/page` });   // own origin = own storage
  const ww = dm.window;
  ww.Element.prototype.getClientRects = function () { return this.closest('[hidden]') ? [] : [{}]; };
  ww.Element.prototype.scrollIntoView = function () {};
  Object.entries(stored || {}).forEach(([k, v]) => ww.localStorage.setItem(k, v));
  ww.eval(readFileSync(new URL('../../docautomate/static/help.js', import.meta.url), 'utf8'));
  return ww;
}
const storedIn = (ww) => Object.fromEntries(Array.from({ length: ww.localStorage.length },
  (_, i) => ww.localStorage.key(i)).map((k) => [k, ww.localStorage.getItem(k)]));
const firstPage = boot('q');
const firstHint = firstPage.document.querySelector('.help-hint');
check('a new browser gets the hint on its first page with help', !!firstHint);
check('its ✕ does not say „on this page“ only',
      !!firstHint && !(firstHint.querySelector('.help-x').title || '').includes('на тази страница'));
check('the next page in the same browser has no hint, though the first one was only passed by',
      !boot('r', storedIn(firstPage)).document.querySelector('.help-hint'));
check('a browser that closed the hint before (the old per-page record) gets no hint',
      !boot('s', { 'help.seen.other': '1' }).document.querySelector('.help-hint'));

// 13.12.2026: the hint was spent on the login page (it has help too), so nobody saw it inside the program. It is
// offered only where the server says someone is signed in; a page before that neither shows nor uses it up.
const door = boot('t', {}, { hint: false });
check('a page before signing in (login, the portal code page) shows no hint', !door.document.querySelector('.help-hint'));
check('... and does not use it up', !('help.hint' in storedIn(door)));
check('so the first page after signing in still gets it', !!boot('u', storedIn(door)).document.querySelector('.help-hint'));
check('help data that does not say someone is signed in (an older page) offers no hint',
      !boot('v', {}, { hint: undefined }).document.querySelector('.help-hint'));

console.log(bad ? `${bad} failed` : 'all passed');
process.exit(bad ? 1 : 0);
