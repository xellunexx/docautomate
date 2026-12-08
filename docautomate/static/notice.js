/* Компас notices (MIGRATION stage 2): one question dialog instead of the browser's confirm(), and the server's
   messages as toasts.
   - A form with data-confirm="въпрос" asks in a <dialog> before it is sent; „Да“ sends the same form with the same
     button (requestSubmit), „Отказ“ or Esc sends nothing. data-confirm-ok names the yes button (e.g. „Изтрий“);
     a form with class danger-zone or a .danger button gets a red yes button.
   - Notice.ask(text, okLabel) is the same question for scripts: a promise of true/false.
   - The messages the server writes (main > .flash[role=status]) stay in the page as they are (the fallback without
     this script); with it they move into a corner stack: a success fades after a few seconds, an error stays until
     it is closed. Nothing here posts anything by itself. */
(function () {
  'use strict';
  var doc = document;

  // ---------------------------------------------------------------- the question dialog
  var dlg = null, resolveAsk = null;
  function build() {
    dlg = doc.createElement('dialog');
    dlg.className = 'notice';
    dlg.id = 'notice-dlg';
    dlg.setAttribute('aria-labelledby', 'notice-q');
    dlg.innerHTML = '<p class="notice-q" id="notice-q"></p><div class="notice-acts">' +
      '<button type="button" class="btn" data-act="no" data-help="notice-cancel" title="Затваря въпроса, без да прави нищо">Отказ</button>' +
      '<button type="button" class="btn primary" data-act="yes" data-help="notice-ok" title="Потвърждава и изпълнява действието">Да</button></div>';
    doc.body.appendChild(dlg);
    dlg.addEventListener('click', function (e) {
      var b = e.target.closest('[data-act]');
      if (b) finish(b.getAttribute('data-act') === 'yes');
      else if (e.target === dlg) finish(false);                 // a click on the dimmed page around it
    });
    dlg.addEventListener('cancel', function (e) { e.preventDefault(); finish(false); });   // Esc
  }
  function finish(yes) {
    if (dlg && dlg.open) { if (dlg.close) dlg.close(); else dlg.removeAttribute('open'); }
    var r = resolveAsk; resolveAsk = null;
    if (r) r(yes);
  }
  function ask(text, okLabel, danger) {
    if (!dlg) build();
    if (resolveAsk) finish(false);
    dlg.querySelector('.notice-q').textContent = text;
    var yes = dlg.querySelector('[data-act="yes"]');
    yes.textContent = okLabel || 'Да';
    yes.className = 'btn ' + (danger ? 'danger-solid' : 'primary');
    return new Promise(function (resolve) {
      resolveAsk = resolve;
      if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', '');
      dlg.querySelector('[data-act="no"]').focus();             // the safe answer has the focus
    });
  }

  // forms that ask first: caught before any other handler of the form, sent again unchanged after „Да“
  doc.addEventListener('submit', function (e) {
    var f = e.target;
    if (!f || !f.hasAttribute || !f.hasAttribute('data-confirm')) return;
    if (f.__daAsked) { f.__daAsked = false; return; }
    e.preventDefault();
    e.stopPropagation();
    var sub = e.submitter && e.submitter.form === f ? e.submitter : null;
    var danger = f.classList.contains('danger-zone') || !!f.querySelector('.danger');
    ask(f.getAttribute('data-confirm'), f.getAttribute('data-confirm-ok'), danger).then(function (yes) {
      if (!yes) return;
      f.__daAsked = true;
      if (f.requestSubmit) f.requestSubmit(sub || undefined); else { f.__daAsked = false; f.submit(); }
    });
  }, true);

  // ---------------------------------------------------------------- toasts from the server's messages
  function toasts() {
    var stack = doc.getElementById('toasts');
    if (!stack) {
      stack = doc.createElement('div');
      stack.id = 'toasts';
      stack.className = 'toasts';
      doc.body.appendChild(stack);
    }
    return stack;
  }
  function toast(el) {
    var stay = el.classList.contains('error') || el.classList.contains('warn') || el.classList.contains('warning');
    el.classList.add('toast');
    var x = doc.createElement('button');
    x.type = 'button';
    x.className = 'toast-x';
    x.dataset.help = 'toast-close';
    x.title = 'Скрива съобщението';
    x.setAttribute('aria-label', 'Скрий съобщението');
    x.textContent = '×';
    x.addEventListener('click', function () { el.remove(); });
    el.appendChild(x);
    toasts().appendChild(el);
    if (!stay) setTimeout(function () { el.classList.add('toast-out'); setTimeout(function () { el.remove(); }, 300); }, 6000);
    return el;
  }
  doc.querySelectorAll('main > .flash[role="status"]').forEach(toast);

  window.Notice = { ask: ask, toast: toast };
})();
