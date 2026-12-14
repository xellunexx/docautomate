// Battery round 2 (M-1/X2): the runway's reservation form starts on the latest day the workers in it can start
// (lease_portal.start_default), never before the server's default. Run in jsdom on the real rendered /naem/ page.
// RUNWAY_START_EXPECT: {"cases": [{"team": [ids], "start": "yyyy-mm-dd"}]}. Exit code 0 = all good.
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
const w = open(X.cases[0].team.map(id => ({ id, name: 'x', initials: 'X', profession: '' })));
const d = w.document;
const start = d.querySelector('[data-rw-form] input[name="start"]');
for (const c of X.cases) {
  const w2 = open(c.team.map(id => ({ id, name: 'x', initials: 'X', profession: '' })));
  w2.document.querySelector('[data-t-reserve]').click();
  const got = w2.document.querySelector('[data-rw-form] input[name="start"]').value;
  check(`team ${JSON.stringify(c.team)} starts on ${c.start}`, got === c.start, got);
}
d.querySelector('[data-t-reserve]').click();
check('first opening', start.value === X.cases[0].start, start.value);
d.querySelectorAll('[data-f-members] button')[0].click();              // „Махни“ the first (the preparing one)
check('after „Махни“ the start follows the rest', start.value === X.after_remove, [start.value, X.after_remove]);

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
