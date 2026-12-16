// The lists that follow another choice (a worker's job and workplace address follow the employer; the case form's
// job follows the employer and its worker list follows the quick search). Safari on Mac and iPhone ignores
// <option hidden>: every <option> left in a <select> is on screen there, greyed when disabled. So the check is
// what the list HOLDS, not what is hidden. Bug of 04.12.2026: „Нов работник“ in Safari listed the jobs of all
// employers (greyed), the same title many times. Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const ids = JSON.parse(process.env.FILTER_IDS);
let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); } }

// Load a rendered page the way the browser runs it: its scripts in order, /static/ files from disk (help.js left out).
function open(file) {
  const page = readFileSync(file, 'utf8');
  const scripts = [...page.matchAll(/<script([^>]*)>([\s\S]*?)<\/script>/g)];
  const dom = new JSDOM(page.replace(/<script[\s\S]*?<\/script>/g, ''), { runScripts: 'outside-only',
    url: 'http://localhost/' });
  for (const [, attrs, body] of scripts) {
    if (/type="application\/json"/.test(attrs)) continue;
    const src = (attrs.match(/src="([^"]+)"/) || [])[1];
    if (src) {
      const name = src.replace(/^.*\/static\//, '').replace(/\?.*$/, '');
      if (name === 'help.js') continue;
      dom.window.eval(readFileSync(join(process.env.STATIC_DIR, name), 'utf8'));
    } else dom.window.eval(body);
  }
  return dom.window;
}
const vals = sel => [...sel.options].map(o => o.value).filter(Boolean);
const texts = sel => [...sel.options].filter(o => o.value).map(o => o.text);
const same = (a, b) => JSON.stringify([...a].map(String).sort()) === JSON.stringify([...b].map(String).sort());
function choose(w, sel, value) { sel.value = String(value); sel.dispatchEvent(new w.Event('change')); }

// --- „Нов работник“ ---
{
  const w = open(process.env.CAND_NEW_HTML), d = w.document;
  const emp = d.getElementById('f-employer_id'), pos = d.getElementById('f-position_id'),
        addr = d.getElementById('f-workplace_address'), nkpd = d.getElementById('f-position_nkpd');
  check('new worker, no employer yet: no job and no address to choose', !vals(pos).length && !vals(addr).length,
    JSON.stringify([texts(pos), texts(addr)]));
  choose(w, emp, ids.a);
  check('employer A: the job list holds only A\'s jobs', same(vals(pos), ids.a_pos), JSON.stringify(texts(pos)));
  check('employer A: no job title twice', new Set(texts(pos)).size === texts(pos).length, JSON.stringify(texts(pos)));
  check('employer A: the address list holds only A\'s addresses', same(vals(addr), ids.a_addr), JSON.stringify(vals(addr)));
  check('no option is left disabled (greyed in Safari)', ![...pos.options, ...addr.options].some(o => o.disabled));
  choose(w, pos, ids.a_general);
  check('choosing a job still fills its НКПД', nkpd.value === '96220001', nkpd.value);
  choose(w, emp, ids.b);
  check('employer B: A\'s job is cleared', pos.value === '', pos.value);
  check('employer B: only B\'s jobs', same(vals(pos), ids.b_pos), JSON.stringify(texts(pos)));
  check('employer B: only B\'s addresses', same(vals(addr), ids.b_addr), JSON.stringify(vals(addr)));
  choose(w, emp, ids.c);
  check('employer C with one job: the list holds it and it is chosen',
    same(vals(pos), [ids.c_pos]) && pos.value === String(ids.c_pos), JSON.stringify([texts(pos), pos.value]));
  choose(w, emp, ids.a);
  check('back to employer A: A\'s jobs come back', same(vals(pos), ids.a_pos), JSON.stringify(texts(pos)));
}

// --- a saved worker (employer A, job Мотокарист, address А2): the saved choices stay, the lists are A's ---
{
  const w = open(process.env.CAND_EDIT_HTML), d = w.document;
  const pos = d.getElementById('f-position_id'), addr = d.getElementById('f-workplace_address');
  check('saved worker: only A\'s jobs, the saved job chosen',
    same(vals(pos), ids.a_pos) && pos.value === String(ids.a_moto), JSON.stringify([texts(pos), pos.value]));
  check('saved worker: only A\'s addresses, the saved address chosen',
    same(vals(addr), ids.a_addr) && addr.value === 'Обект А2', JSON.stringify([vals(addr), addr.value]));
}

// --- „Нов случай“ ---
{
  const w = open(process.env.CASE_NEW_HTML), d = w.document;
  const emp = d.getElementById('f-employer'), pos = d.getElementById('f-position'),
        sel = d.getElementById('f-candidate'), search = d.getElementById('cand-search');
  check('new case, no employer yet: no job to choose', !vals(pos).length, JSON.stringify(texts(pos)));
  choose(w, emp, ids.a);
  check('case, employer A: only A\'s jobs', same(vals(pos), ids.a_pos), JSON.stringify(texts(pos)));
  choose(w, pos, ids.a_moto);
  choose(w, emp, ids.b);
  check('case, employer B: A\'s job cleared, only B\'s jobs', pos.value === '' && same(vals(pos), ids.b_pos),
    JSON.stringify([texts(pos), pos.value]));
  const all = vals(sel);
  search.value = 'алим'; search.dispatchEvent(new w.Event('input'));
  check('quick search: the worker list holds only the matches, the first chosen',
    same(vals(sel), [ids.cand_alim]) && sel.value === String(ids.cand_alim), JSON.stringify([texts(sel), sel.value]));
  search.value = 'zzz'; search.dispatchEvent(new w.Event('input'));
  check('quick search with no match: empty list, nothing chosen', !vals(sel).length && sel.value === '',
    JSON.stringify([texts(sel), sel.value]));
  search.value = ''; search.dispatchEvent(new w.Event('input'));
  check('quick search cleared: every worker is back', same(vals(sel), all), JSON.stringify(texts(sel)));
}

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
