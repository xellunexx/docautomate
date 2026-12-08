// Компас notices (stage 2): a form with data-confirm asks in one <dialog>; „Отказ“ sends nothing, „Изтрий“ sends the
// same form once with the same button; Notice.ask answers scripts; flash messages float as toasts (errors stay).
// Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const src = readFileSync(process.env.KOMPAS_NOTICE_JS, 'utf8');
const page = '<!doctype html><html><body><main>' +
  '<div class="flash ok" role="status">Записано.</div><div class="flash error" role="status">Грешка.</div>' +
  '<div class="flash error" role="alert">Поправете полетата.</div>' +
  '<form method="post" action="/x/delete" class="danger-zone" data-confirm="Да изтрия ли това?" data-confirm-ok="Изтрий">' +
  '<button class="btn danger" name="go" value="1">изтрий</button></form>' +
  '<form method="post" action="/y"><button>запиши</button></form></main></body></html>';
const dom = new JSDOM(page, { runScripts: 'outside-only', url: 'http://localhost/' });
const w = dom.window, d = w.document;
let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); } }
const tick = () => new Promise(r => setTimeout(r, 0));

const sent = [];
d.querySelectorAll('form').forEach(f => f.addEventListener('submit', e => {
  e.preventDefault(); sent.push(f.getAttribute('action') + '|' + (e.submitter ? e.submitter.name : ''));
}));
w.eval(src);

// toasts: the status flashes move into the corner stack, the form's own error box stays where it is
const stack = d.getElementById('toasts');
check('status flashes move into the toast stack', !!stack && stack.querySelectorAll('.flash.toast').length === 2);
check('a form error (role=alert) stays in the page', d.querySelector('main > .flash[role="alert"]') !== null);
const x = stack.querySelector('.toast-x');
check('a toast has a close button with help and a hover text', x && x.dataset.help === 'toast-close' && !!x.title);
stack.querySelector('.flash.error .toast-x').click();
check('closing an error toast removes it', stack.querySelectorAll('.flash.error').length === 0);

// a form without data-confirm is sent at once
d.querySelector('form[action="/y"] button').click();
check('a form without a question is sent directly', sent.join() === '/y|', sent.join());
sent.length = 0;

// the delete form asks first
const btn = d.querySelector('form[data-confirm] button');
btn.click();
const dlg = d.getElementById('notice-dlg');
check('the question opens in the dialog, nothing sent yet', dlg && dlg.open && sent.length === 0);
check('the dialog shows the form\'s question', d.getElementById('notice-q').textContent === 'Да изтрия ли това?');
const yes = dlg.querySelector('[data-act="yes"]'), no = dlg.querySelector('[data-act="no"]');
check('the yes button is named and red, the safe answer has the focus', yes.textContent === 'Изтрий'
  && yes.classList.contains('danger-solid') && d.activeElement === no);
check('dialog buttons carry help and hover texts', yes.dataset.help === 'notice-ok' && no.dataset.help === 'notice-cancel' && !!yes.title && !!no.title);
no.click();
await tick();
check('„Отказ“ closes and sends nothing', !dlg.open && sent.length === 0);

btn.click();
yes.click();
await tick(); await tick();
check('„Изтрий“ sends the same form once with the same button', sent.join() === '/x/delete|go', sent.join());
check('the dialog is closed after the answer', !dlg.open);

// Esc (the dialog's cancel) is a no
sent.length = 0;
btn.click();
dlg.dispatchEvent(new w.Event('cancel', { cancelable: true }));
await tick();
check('Esc sends nothing', !dlg.open && sent.length === 0);

// scripts ask the same way
const p = w.Notice.ask('Да се замени ли?', 'Замени');
check('Notice.ask opens the dialog with the question', dlg.open && d.getElementById('notice-q').textContent === 'Да се замени ли?'
  && yes.textContent === 'Замени' && yes.classList.contains('primary'));
yes.click();
check('Notice.ask resolves true on yes', (await p) === true);
const p2 = w.Notice.ask('Още веднъж?');
no.click();
check('Notice.ask resolves false on no', (await p2) === false);

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
