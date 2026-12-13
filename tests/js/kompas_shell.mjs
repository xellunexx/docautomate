// Компас shell (stage 1) on the real rendered page: the head script restores the kept choices, shell.js folds the
// menu, switches light/dark, writes the shortcut label, and its palette (Ctrl K) lists pages, actions and what the
// existing searches (/candidates?q=, /employers?q=, /cases?q=) return. Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const page = readFileSync(process.env.KOMPAS_HTML, 'utf8');
const shell = readFileSync(process.env.KOMPAS_SHELL_JS, 'utf8');
const inline = [...page.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const headScript = inline.find(s => s.includes('da-theme'));

const dom = new JSDOM(page.replace(/<script[\s\S]*?<\/script>/g, ''), { runScripts: 'outside-only', url: 'http://localhost/' });
const w = dom.window, d = w.document, root = d.documentElement;
let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); } }

// a list page as the existing searches render it: the palette reads its rows
const LIST = '<table class="list"><thead><tr><th>№</th><th>Име</th><th>Статус</th></tr></thead><tbody>' +
  '<tr><td>7</td><td><a href="/candidates/7">Алишер Каримов</a></td><td>Нов</td></tr>' +
  '<tr><td><form><a href="/x">в форма</a></form></td><td>без връзка</td><td></td></tr>' +
  '<tr><td>9</td><td><a href="/candidates/9">Алия Юсупова</a></td><td>Подаден Миграция</td></tr></tbody></table>';
const asked = [];
w.fetch = function (url) { asked.push(String(url)); return Promise.resolve({ ok: true, text: () => Promise.resolve(LIST) }); };

check('head script is on the page', !!headScript);
w.localStorage.setItem('da-theme', 'dark');
w.localStorage.setItem('da-rail', 'min');
w.eval(headScript);
check('head script marks js and restores dark + folded', root.classList.contains('js')
  && root.getAttribute('data-theme') === 'dark' && root.classList.contains('rail-min'));
check('data-brand is on <html>', root.getAttribute('data-brand') === 'docautomate', root.getAttribute('data-brand'));

w.eval(shell);
check('shortcut label written by the script', d.querySelector('.search-k').textContent === 'Ctrl K', d.querySelector('.search-k').textContent);

const fold = d.getElementById('rail-fold');
check('fold button shows the folded state', fold.getAttribute('aria-pressed') === 'true'
  && fold.querySelector('.nav-t').textContent === 'Разгъни менюто');
fold.click();
check('fold click opens the menu and keeps it', !root.classList.contains('rail-min')
  && w.localStorage.getItem('da-rail') === 'open' && fold.getAttribute('aria-pressed') === 'false'
  && fold.querySelector('.nav-t').textContent === 'Сгъни менюто');
fold.click();
check('fold click again folds and keeps it', root.classList.contains('rail-min') && w.localStorage.getItem('da-rail') === 'min');

const theme = d.getElementById('theme-toggle');
check('theme button shows dark', theme.getAttribute('aria-pressed') === 'true' && theme.querySelector('.nav-t').textContent === 'Светъл вид');
theme.click();
check('theme click goes light and keeps it', !root.hasAttribute('data-theme') && w.localStorage.getItem('da-theme') === 'light'
  && theme.querySelector('.nav-t').textContent === 'Тъмен вид');
theme.click();
check('theme click again goes dark', root.getAttribute('data-theme') === 'dark' && w.localStorage.getItem('da-theme') === 'dark');

// Ctrl K opens the palette: pages from the menu and the three actions, before anything is typed
d.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'k', code: 'KeyK', ctrlKey: true, bubbles: true }));
const dlg = d.getElementById('palette');
check('Ctrl K opens the palette', !!dlg && dlg.open);
const labels = w.daShell.items().map(i => i.label);
check('palette lists the menu pages', ['Табло', 'База Работници', 'По статуси', 'Бланки'].every(l => labels.includes(l)), labels.join(', '));
check('palette lists the three actions', ['Нов работник', 'Нов работодател', 'Нов случай'].every(l => labels.includes(l)));
check('the palette field has help and a hover text', d.getElementById('pal-q').getAttribute('data-help') === 'palette-input'
  && !!d.getElementById('pal-q').getAttribute('title'));
d.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'k', code: 'KeyK', ctrlKey: true, bubbles: true }));
check('Ctrl K again closes it', !dlg.open);

// Cyrillic layout: Ctrl + к is the same key
d.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'к', code: 'KeyK', ctrlKey: true, bubbles: true }));
check('Ctrl К (Cyrillic) opens it too', dlg.open);

const items = await w.daShell.query('Али');
check('the three existing searches are asked with ?q=', asked.length === 3
  && asked.some(u => u.startsWith('/candidates?q=')) && asked.some(u => u.startsWith('/employers?q='))
  && asked.some(u => u.startsWith('/cases?q=')) && asked.every(u => u.endsWith('q=' + encodeURIComponent('Али'))), asked.join(' '));
const workers = items.filter(i => i.group === 'Работници');
check('rows come back as results, links inside a form skipped', workers.length === 2
  && workers[0].label === 'Алишер Каримов' && workers[0].href === '/candidates/7' && workers[0].sub.includes('Нов'),
  JSON.stringify(workers));
check('results are drawn as options', d.querySelectorAll('#pal-list [role="option"]').length === items.length);
check('the first option is selected', d.querySelector('#pal-list .pal-i.on') && d.getElementById('pal-q').getAttribute('aria-activedescendant') === 'pal-0');
d.getElementById('pal-q').dispatchEvent(new w.KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
check('arrow down moves the selection', d.getElementById('pal-q').getAttribute('aria-activedescendant') === 'pal-1');
w.daShell.close();

// typing in the top bar moves into the palette with the same text; nothing is posted anywhere
const top = d.querySelector('#top-search input[name="q"]');
top.value = 'Ал';
top.dispatchEvent(new w.Event('input', { bubbles: true }));
check('typing in the top field opens the palette with that text', dlg.open && d.getElementById('pal-q').value === 'Ал');
check('the top search stays a GET to База Работници without the script', d.getElementById('top-search').getAttribute('method') === 'get'
  && d.getElementById('top-search').getAttribute('action') === '/candidates');

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
