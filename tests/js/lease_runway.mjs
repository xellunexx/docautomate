// The employer portal's runway (lease-runway.js), run in jsdom on the real rendered /naem/ page (RUNWAY_HTML).
// RUNWAY_EXPECT holds what the SERVER shows for the same filters (lease_portal._matches): the script filters
// without a reload and must arrive at exactly the same cards and stop counts. Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.RUNWAY_HTML, 'utf8');
const X = JSON.parse(readFileSync(process.env.RUNWAY_EXPECT, 'utf8'));
const script = readFileSync(new URL('../../docautomate/static/lease-runway.js', import.meta.url), 'utf8');

function open(team) {
  // the page as served, without its <script src> files (the JSON data block stays)
  const dom = new JSDOM(page.replace(/<script\b[^>]*\bsrc=[^>]*><\/script>/g, ''),
                        { runScripts: 'outside-only', url: 'http://localhost/naem/', pretendToBeVisual: true });
  const w = dom.window;
  w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  w.Element.prototype.scrollTo = function () {};
  w.Element.prototype.scrollBy = function () {};
  w.scrollTo = () => {};
  w.scrollBy = () => {};
  if (team) w.sessionStorage.setItem('lp-rw-team:/naem/', JSON.stringify(team));
  w.eval(script);
  return w;
}

let bad = 0;
function check(name, ok, extra) { if (!ok) { bad++; console.log('FAIL ' + name + (extra !== undefined ? ' :: ' + JSON.stringify(extra) : '')); } }
const visible = d => [...d.querySelectorAll('[data-rw-cell]')].filter(c => !c.hidden).map(c => +c.getAttribute('data-id')).sort((a, b) => a - b);
const stops = d => Object.fromEntries([...d.querySelectorAll('[data-rw-stop]')].map(a => [a.getAttribute('data-rw-stop'), +a.querySelector('[data-rw-stop-count]').textContent]));

// ---------------------------------------------------------------- the stops: a click shows what the server shows
let w = open(), d = w.document;
check('the page arrived unfiltered (the script filters itself)', JSON.parse(d.getElementById('lp-rw-data').textContent).partial === false);
check('stop counts as rendered', JSON.stringify(stops(d)) === JSON.stringify(X.stops), stops(d));
for (const [key, want] of Object.entries(X.stop_ids)) {
  d.querySelector(`[data-rw-stop="${key}"]`).dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
  check(`stop ${key}: the same cards as the server`, JSON.stringify(visible(d)) === JSON.stringify(want), [visible(d), want]);
  check(`stop ${key}: „Показани“ says so`, +d.querySelector('[data-rw-shown]').textContent === want.length);
  check(`stop ${key}: marked as the current one`, d.querySelector(`[data-rw-stop="${key}"]`).getAttribute('aria-current') === 'true');
}
d.querySelector('[data-rw-stop="now"]').dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
check('a worker still preparing documents (arrives in 40 days) is not „Сега“', !visible(d).includes(X.preparing));
d.querySelector('[data-rw-stop="week"]').dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
check('…nor „До 7 дни“', !visible(d).includes(X.preparing));

// ---------------------------------------------------------------- every filter, through the form
for (const f of X.combos) {
  w = open(); d = w.document;
  d.querySelector('[data-rw-q]').value = f.q;
  d.querySelector('[data-rw-status]').value = f.status;
  d.querySelector('[data-rw-rated]').checked = f.rated;
  d.querySelector('[data-rw-prof-input]').value = f.prof;
  d.querySelector('[data-rw-by]').value = f.by;
  d.querySelector('[data-rw-filters]').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
  const label = JSON.stringify(f.query);
  check(`${label}: the same cards as the server`, JSON.stringify(visible(d)) === JSON.stringify(f.ids), [visible(d), f.ids]);
  check(`${label}: the same stop counts as the server`, JSON.stringify(stops(d)) === JSON.stringify(f.stops), [stops(d), f.stops]);
  const table = d.querySelector('[data-rw-view="b"]').getAttribute('href');
  const params = new URLSearchParams(table.split('?')[1] || '');
  check(`${label}: „Таблица“ keeps the filters`, params.get('view') === 'b' && (params.get('q') || '') === f.q.trim().toLowerCase()
        && (params.get('status') || '') === f.status && (params.get('rated') === '4') === f.rated
        && (params.get('prof') || '') === f.prof && (params.get('by') || '') === f.by, table);
}

// ---------------------------------------------------------------- the team survives a refusal
w = open(X.team); d = w.document;
const kept = JSON.parse(w.sessionStorage.getItem('lp-rw-team:/naem/')).map(m => m.id);
check('a member the server now holds for you leaves the team, the others stay', JSON.stringify(kept) === JSON.stringify(X.keep), kept);
check('the tray counts what is left', d.querySelector('[data-t-label]').textContent === 'Избран екип · ' + X.keep.length);
d.querySelector('[data-t-reserve]').click();
const panel = d.querySelector('[data-rw-form]');
check('the form holds one `worker` per member', [...panel.querySelectorAll('input[name="worker"]')].map(i => +i.value).join() === X.keep.join());
const removes = [...panel.querySelectorAll('[data-f-members] button')];
check('each „Махни“ has its help key and hover text', removes.length === X.keep.length
      && removes.every(b => b.getAttribute('data-help') === 'f-remove' && b.title.trim() && b.textContent.trim() === 'Махни'));
panel.dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
const after = JSON.parse(w.sessionStorage.getItem('lp-rw-team:/naem/')).map(m => m.id);
check('sending the form does not empty the team (the server may refuse)', JSON.stringify(after) === JSON.stringify(X.keep), after);
removes[0].click();
const left = JSON.parse(w.sessionStorage.getItem('lp-rw-team:/naem/')).map(m => m.id);
check('„Махни“ takes the member out of the team', JSON.stringify(left) === JSON.stringify(X.keep.slice(1)), left);

// ---------------------------------------------------------------- a member with no card on the page still leaves
// (a team kept in the tab from an earlier page: the worker is no longer shown, or no longer reservable)
const onPage = [...open().document.querySelectorAll('[data-rw-cell]')].map(c => +c.getAttribute('data-id'));
const ghost = Math.max(0, ...onPage, ...X.keep) + 1;
w = open([...X.team.filter(m => X.keep.includes(m.id)), { id: ghost, name: 'y', initials: 'Y', profession: '' }]); d = w.document;
d.querySelector('[data-t-reserve]').click();
const panel2 = d.querySelector('[data-rw-form]');
const rows2 = [...panel2.querySelectorAll('input[name="worker"]')].map(i => +i.value);
check('the form lists the cardless member too', rows2.join() === [...X.keep, ghost].join(), rows2);
[...panel2.querySelectorAll('[data-f-members] button')][rows2.indexOf(ghost)].click();
const left2 = JSON.parse(w.sessionStorage.getItem('lp-rw-team:/naem/')).map(m => m.id);
check('„Махни“ takes a member with no card out of the team', JSON.stringify(left2) === JSON.stringify(X.keep), left2);
check('…and the tray counts what is left', d.querySelector('[data-t-label]').textContent === 'Избран екип · ' + X.keep.length);

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
