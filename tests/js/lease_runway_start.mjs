// Battery round 2 (M-1/X2): the runway's reservation form starts on the latest day the workers in it can start
// (lease_portal.start_default), never before the server's default. Run in jsdom on the real rendered /naem/ page.
// RUNWAY_START_EXPECT: {"cases": [{"team": [ids], "start": "yyyy-mm-dd", "duration"?: "unit:n",
// "limits"?: ["text"]}], "after_remove": "yyyy-mm-dd", "typed"?: {"value": "yyyy-mm-dd", "early": "yyyy-mm-dd",
// "floor": "yyyy-mm-dd"}}. Battery 3 (LEASING-2/3): the default period ends before the next booking, and a start
// the employer typed survives „Махни“ (it only ever moves later). Review round 3 (REV-LEASING-2): a case may give
// "members" (the team entries as stored, for workers the page does not show), "after_remove" is optional, and
// "store_busy_of": id checks that adding that card to „Избран екип“ stores its bookings with it. Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.RUNWAY_HTML, 'utf8');
const X = JSON.parse(readFileSync(process.env.RUNWAY_START_EXPECT, 'utf8'));
const script = readFileSync(new URL('../../docautomate/static/lease-runway.js', import.meta.url), 'utf8');

function open(team) {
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

// one window, the team changed between openings: a later, smaller team must not keep the earlier, later start
const w = X.after_remove ? open(X.cases[0].team.map(id => ({ id, name: 'x', initials: 'X', profession: '' }))) : null;
const d = w && w.document;
const start = d && d.querySelector('[data-rw-form] input[name="start"]');
for (const c of X.cases) {
  const w2 = open(c.members || c.team.map(id => ({ id, name: 'x', initials: 'X', profession: '' })));
  w2.document.querySelector('[data-t-reserve]').click();
  const got = w2.document.querySelector('[data-rw-form] input[name="start"]').value;
  check(`team ${JSON.stringify(c.team)} starts on ${c.start}`, got === c.start, got);
  if (c.duration) {
    const dur = w2.document.querySelector('[data-rw-form] select[name="duration"]').value;
    check(`team ${JSON.stringify(c.team)} period ${c.duration}`, dur === c.duration, dur);
  }
  if (c.limits) {
    const box = w2.document.querySelector('[data-rw-form] [data-f-limits]');
    const lines = [...box.querySelectorAll('p:not([data-f-nofit])')].map(p => p.textContent);
    check(`team ${JSON.stringify(c.team)} limits`, JSON.stringify(lines) === JSON.stringify(c.limits) &&
          box.hidden === (c.limits.length === 0), [lines, box.hidden]);
  }
}
if (X.after_remove) {
  d.querySelector('[data-t-reserve]').click();
  check('first opening', start.value === X.cases[0].start, start.value);
  d.querySelectorAll('[data-f-members] button')[0].click();            // „Махни“ the first (the preparing one)
  check('after „Махни“ the start follows the rest', start.value === X.after_remove, [start.value, X.after_remove]);
}

if (X.store_busy_of) {
  // the card is the only one shown, so it is the centred one a click acts on (jsdom has no layout)
  const w4 = open(null);
  const d4 = w4.document;
  const D = JSON.parse(d4.getElementById('lp-rw-data').textContent);
  const card = D.cards.find(c => c.id === X.store_busy_of);
  const cells = [...d4.querySelectorAll('[data-rw-cell]')];
  cells.forEach(c => { c.hidden = +c.getAttribute('data-id') !== X.store_busy_of; });
  const cell = cells.find(c => !c.hidden);
  cell.querySelector('[data-rw-team]').click();
  const team = JSON.parse(w4.sessionStorage.getItem('lp-rw-team:/naem/') || '[]');
  const entry = team.find(m => m.id === X.store_busy_of);
  check('the team entry stores the bookings', !!entry && card.busy.length > 0 &&
        JSON.stringify(entry.busy) === JSON.stringify(card.busy), [entry, card.busy]);
}

if (X.typed) {
  // a start the employer typed survives „Махни“; one typed earlier than the rest can start is moved later, never earlier
  for (const [label, typed, want] of [['a later typed start stays', X.typed.value, X.typed.value],
                                      ['an earlier typed start is moved to the rest', X.typed.early, X.typed.floor]]) {
    const w3 = open(X.cases[0].team.map(id => ({ id, name: 'x', initials: 'X', profession: '' })));
    const d3 = w3.document;
    d3.querySelector('[data-t-reserve]').click();
    const s3 = d3.querySelector('[data-rw-form] input[name="start"]');
    s3.value = typed;
    s3.dispatchEvent(new w3.Event('change', { bubbles: true }));
    d3.querySelectorAll('[data-f-members] button')[0].click();
    check(label, s3.value === want, [s3.value, want]);
  }
}

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
