// Справки (График) in a real engine (headless Chromium through Playwright): the shared editor and the sticky parts
// of the grid. The header row and the frozen №/Име columns stay on top while the cells scroll under them; the
// shared editor stands for a cell, so it must stay under them too - otherwise it takes their clicks (a click on a
// column title or a worker's name opened the status list). A cell opened from the keyboard or by a click is first
// scrolled clear of them, and a screen reader hears a cell's value (the cells carry no aria-label).
// GRID_HTML: /schedule?group=none with 40 workers (tests/test_schedule.py::_seed_grid); STATIC_DIR: the static
// files of this tree; CHROMIUM: the browser. Exit code 0 = all good.
import { readFileSync, existsSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { chromium } = require('playwright');

const html = readFileSync(process.env.GRID_HTML, 'utf8');
const STATIC = process.env.STATIC_DIR;
let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail !== undefined ? ': ' + JSON.stringify(detail) : '')); } }
const step = (what) => console.log('step ' + what);   // where the script got to, if it runs out of time

const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROMIUM });
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  const posts = [];
  await page.route('**/*', async (route) => {
    const req = route.request();
    const u = new URL(req.url());
    if (u.pathname.startsWith('/static/')) {
      const f = path.join(STATIC, u.pathname.slice('/static/'.length));
      return existsSync(f) ? route.fulfill({ path: f }) : route.fulfill({ status: 404, body: '' });
    }
    if (req.method() === 'POST') {
      const body = JSON.parse(req.postData() || '{}');
      posts.push(body);
      return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ok: true, errors: {}, status: body.status,
        delay: '', days_in_status: 1, residence_days: null, residence_band: 'none', values: body }) });
    }
    if (u.pathname === '/schedule') return route.fulfill({ contentType: 'text/html; charset=utf-8', body: html });
    return route.fulfill({ contentType: 'text/html; charset=utf-8', body: '<p>друга страница</p>' });
  });
  await page.goto('http://grid.test/schedule');

  const cellSel = (i, field) => '#sched tbody tr[data-id]:nth-child(' + (i + 1) + ') td[data-field="' + field + '"]';
  const nameSel = (i) => '#sched tbody tr[data-id]:nth-child(' + (i + 1) + ') td[data-col="name_cyr"]';
  const box = (s) => page.evaluate((s) => {
    const r = document.querySelector(s).getBoundingClientRect();
    return { x: r.left, y: r.top, w: r.width, h: r.height, right: r.right, bottom: r.bottom };
  }, s);
  // what a click at (x, y) would hit: the editor, a header cell, a frozen cell or something else
  const hit = (x, y) => page.evaluate(([x, y]) => {
    const e = document.elementFromPoint(x, y);
    if (!e) return null;
    if (e.id) return e.id;
    if (e.closest('th')) return 'TH';
    if (e.closest('td.fz')) return 'FROZEN';
    return e.tagName;
  }, [x, y]);
  const scroll = (top, left) => page.evaluate(([t, l]) => { const w = document.getElementById('sched'); w.scrollTop = t; w.scrollLeft = l; }, [top, left]);
  const scrollBy = (dy, dx) => page.evaluate(([t, l]) => { const w = document.getElementById('sched'); w.scrollTop += t; w.scrollLeft += l; }, [dy, dx]);
  const headBottom = async () => (await box('#sched thead th[data-col="ref"]')).bottom;   // the th cells are the sticky ones
  const frozenRight = async (i) => (await box(nameSel(i))).right;
  const settle = () => page.waitForTimeout(80);
  const reset = async () => {
    await page.mouse.move(5, 5);
    await page.keyboard.press('Escape');
    await page.evaluate(() => { if (document.activeElement) document.activeElement.blur(); });
    await scroll(0, 0);
    await settle();
  };

  // ------------------------------------------------ 1. a status cell partly under the sticky header
  step('1. a status cell partly under the sticky header');
  {
    await reset();
    const c0 = await box(cellSel(2, 'status'));
    await scrollBy((c0.y - await headBottom()) + 15, 0);       // its top 15 px under the header
    await settle();
    const c = await box(cellSel(2, 'status'));
    const hb = await headBottom();
    await page.mouse.move(c.x + c.w / 2, c.bottom - 5);          // over its visible part: the list goes over it
    await settle();
    check('the visible part of a list cell: a click lands on the shared list (one click opens it)',
      await hit(c.x + c.w / 2, c.bottom - 5) === 'grid-ed-sel', await hit(c.x + c.w / 2, c.bottom - 5));
    const p = { x: c.x + c.w / 2, y: hb - 6 };                   // up into the header, still inside the cell's box
    await page.mouse.move(p.x, p.y, { steps: 4 });
    await settle();
    check('over the header a click lands on the header, not on the list under it', await hit(p.x, p.y) === 'TH',
      { hit: await hit(p.x, p.y), headerBottom: hb, cellTop: c.y });
    await page.mouse.down(); await page.mouse.up();
    await settle();
    const after = await page.evaluate(() => ({ col: document.getElementById('sched').dataset.selCol || null,
      active: document.activeElement && (document.activeElement.id || document.activeElement.tagName) }));
    check('…the click on the header selects its column, the list stays closed', after.col === 'status' && after.active !== 'grid-ed-sel', after);
  }

  // ------------------------------------------------ 2. a status cell partly under the frozen Име column
  step('2. a status cell partly under the frozen Име column');
  {
    await reset();
    const c0 = await box(cellSel(1, 'status'));
    await scrollBy(0, (c0.x - await frozenRight(1)) + 60);       // 60 px of it under the frozen column
    await settle();
    const c = await box(cellSel(1, 'status'));
    const fr = await frozenRight(1);
    await page.mouse.move(fr + 20, c.y + c.h / 2);
    await settle();
    check('its visible part still takes the list', await hit(fr + 20, c.y + c.h / 2) === 'grid-ed-sel', await hit(fr + 20, c.y + c.h / 2));
    const p = { x: fr - 30, y: c.y + c.h / 2 };                   // into the name cell, still inside the cell's box
    await page.mouse.move(p.x, p.y, { steps: 4 });
    await settle();
    check('over the frozen name a click lands on the name, not on the list under it', await hit(p.x, p.y) === 'FROZEN',
      { hit: await hit(p.x, p.y), frozenRight: fr, cellLeft: c.x });
  }

  // ------------------------------------------------ 3. the open editor scrolled under the frozen column
  step('3. the open editor scrolled under the frozen column');
  {
    await reset();
    await page.click(cellSel(2, 'filed_date'));
    await settle();
    check('a click on a date cell opens the editor', await page.evaluate(() => document.activeElement.id) === 'grid-ed');
    const c0 = await box(cellSel(2, 'filed_date'));
    await scrollBy(0, (c0.x - await frozenRight(2)) + 40);        // the user scrolls: 40 px of it under the name
    await settle();
    const c = await box(cellSel(2, 'filed_date'));
    const fr = await frozenRight(2);
    const ed = await box('#grid-ed');
    check('the editor follows its cell', Math.abs(ed.x - c.x) < 1 && Math.abs(ed.y - c.y) < 1, { ed, c });
    check('the frozen name column covers the editor as it covers the cell', await hit(fr - 20, c.y + c.h / 2) === 'FROZEN',
      await hit(fr - 20, c.y + c.h / 2));
    check('…and the editor stays open for typing', await page.evaluate(() => document.activeElement.id) === 'grid-ed');
    await page.keyboard.press('Escape');
  }

  // ------------------------------------------------ 4. opening a partly covered cell scrolls it clear first
  step('4. opening a partly covered cell scrolls it clear first');
  for (const how of ['keyboard', 'click']) {
    await reset();
    const c0 = await box(cellSel(3, 'contact'));
    await scrollBy((c0.y - await headBottom()) + 12, (c0.x - await frozenRight(3)) + 40);
    await settle();
    const c1 = await box(cellSel(3, 'contact'));
    if (how === 'keyboard') {
      await page.evaluate((s) => document.querySelector(s).focus({ preventScroll: true }), cellSel(3, 'contact'));
      await page.keyboard.press('Enter');
    } else {
      await page.mouse.click(c1.right - 10, c1.bottom - 8);       // its visible corner
    }
    await settle();
    const c = await box(cellSel(3, 'contact'));
    const ed = await box('#grid-ed');
    const hb = await headBottom(), fr = await frozenRight(3);
    check(how + ': the cell was under the header and the frozen column', c1.y < hb && c1.x < fr, { c1, hb, fr });
    check(how + ': opening scrolls the cell clear of them', c.y >= hb - 0.5 && c.x >= fr - 0.5, { c, hb, fr });
    check(how + ': the editor is over the whole cell and focused', Math.abs(ed.x - c.x) < 1 && Math.abs(ed.y - c.y) < 1
      && Math.abs(ed.w - c.w) < 1 && await page.evaluate(() => document.activeElement.id) === 'grid-ed', { ed, c });
    await page.keyboard.press('Escape');
  }

  // ------------------------------------------------ 5. what a screen reader hears
  step('5. what a screen reader hears');
  {
    await reset();
    const cdp = await ctx.newCDPSession(page);
    await cdp.send('DOM.enable');
    await cdp.send('Accessibility.enable');
    async function ax(selector) {
      const { root } = await cdp.send('DOM.getDocument', { depth: 0 });
      const { nodeId } = await cdp.send('DOM.querySelector', { nodeId: root.nodeId, selector });
      const { nodes } = await cdp.send('Accessibility.getPartialAXTree', { nodeId, fetchRelatives: false });
      const n = nodes.find(x => !x.ignored) || nodes[0];
      return { role: n.role && n.role.value, name: (n.name && n.name.value) || '' };
    }
    const shown = (s) => page.evaluate((s) => document.querySelector(s).textContent.trim(), s);
    for (const field of ['status', 'visa_type', 'filed_date', 'assigned_user_id', 'contact']) {
      const s = cellSel(2, field);
      const value = await shown(s);
      const a = await ax(s);
      check('a screen reader hears the value of the ' + field + ' cell', value !== '' && a.name.includes(value), { value, a });
    }
    const nm = await ax(nameSel(2));
    check('the worker name is the row header', nm.role === 'rowheader' && nm.name.includes('Работник 03'), nm);
    await page.click(cellSel(2, 'filed_date'));
    await settle();
    const label = await page.evaluate(() => document.querySelector('#sched th[data-col="filed_date"] .th-in').textContent.replace(/[×↑↓]/g, '').trim());
    const e = await ax('#grid-ed');
    check('the open editor is named after its column and the worker', e.name === label + ' на Работник 03', e);
    await page.keyboard.press('Escape');
  }
  check('no request was sent by any of this', posts.length === 0, posts);
} finally {
  await browser.close();
}

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
