/* Компас shell (MIGRATION stage 1): fold the menu to icons and the search palette (Ctrl K).
   Everything here is an extra: without this script the menu, the links and the search field (a GET to База
   Работници) all work as they are. Choices are kept in this browser only (localStorage):
   da-rail = min|open, da-settings = open|closed.
   The palette lists the menu's own pages, three actions, and what the existing searches find
   (/candidates?q=, /employers?q=, /cases?q=): it fetches those pages and reads their rows. No new route. */
(function () {
  'use strict';
  var doc = document, root = doc.documentElement;
  var store = {
    get: function (k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode: not kept */ } }
  };
  var isMac = /Mac|iPhone|iPad/.test(navigator.platform || '');
  // the shortcut label is written here, not in the template (the interface text stays Bulgarian; R-K3)
  doc.querySelectorAll('.search-k').forEach(function (k) { k.textContent = isMac ? '⌘ K' : 'Ctrl K'; });

  // ---------------------------------------------------------------- fold the menu to icons
  var fold = doc.getElementById('rail-fold');
  function setFold(min, keep) {
    root.classList.toggle('rail-min', min);
    if (fold) {
      fold.setAttribute('aria-pressed', String(min));
      var t = fold.querySelector('.nav-t');
      if (t) t.textContent = min ? 'Разгъни менюто' : 'Сгъни менюто';
    }
    if (keep) store.set('da-rail', min ? 'min' : 'open');
  }
  if (fold) {
    setFold(root.classList.contains('rail-min'), false);
    fold.addEventListener('click', function () {
      var go = function () { setFold(!root.classList.contains('rail-min'), true); };
      var still = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
      if (doc.startViewTransition && !still) doc.startViewTransition(go); else go();
    });
  }

  // ---------------------------------------------------------------- compact program switcher: close on outside click / Esc
  var appSwitch = doc.querySelector('details.app-switch');
  if (appSwitch) {
    doc.addEventListener('click', function (e) {
      if (appSwitch.open && !appSwitch.contains(e.target)) appSwitch.open = false;
    });
    doc.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && appSwitch.open) appSwitch.open = false;
    });
  }

  // ---------------------------------------------------------------- Настройки: open or closed, remembered
  var settings = doc.querySelector('details.nav-set');
  if (settings) {
    if (!settings.open && store.get('da-settings') === 'open') settings.open = true;
    settings.addEventListener('toggle', function () { store.set('da-settings', settings.open ? 'open' : 'closed'); });
  }

  // ---------------------------------------------------------------- the search palette
  var form = doc.getElementById('top-search');
  if (!form) { window.daShell = { setFold: setFold }; return; }
  var topInput = form.querySelector('input[name="q"]');
  var SOURCES = [
    { group: 'Работници', url: form.getAttribute('data-src-workers') },
    { group: 'Работодатели', url: form.getAttribute('data-src-employers') },
    { group: 'Случаи', url: form.getAttribute('data-src-cases') }
  ].filter(function (s) { return s.url; });
  var ACTIONS = [
    { group: 'Действия', label: 'Нов работник', sub: 'Празен профил за нов работник', href: form.getAttribute('data-new-worker') },
    { group: 'Действия', label: 'Нов работодател', sub: 'Празен профил за нов работодател', href: form.getAttribute('data-new-employer') },
    { group: 'Действия', label: 'Нов случай', sub: 'Празен формуляр за нов случай', href: form.getAttribute('data-new-case') }
  ].filter(function (a) { return a.href; });

  function pages() {
    var out = [];
    doc.querySelectorAll('#main-nav a[href]').forEach(function (a) {
      var t = a.querySelector('.nav-t'), g = a.closest('.nav-g'), h = g && g.querySelector('.nav-h');
      out.push({ group: 'Страници', label: (t ? t.textContent : a.textContent).trim(),
                 sub: h ? h.textContent.trim() : '', href: a.getAttribute('href') });
    });
    return out;
  }
  function norm(s) { return (s || '').toLocaleLowerCase('bg').replace(/\s+/g, ' ').trim(); }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; }); }

  // the rows a list page shows: the first link of each row (not one inside a form) and a few of its other cells
  function rowsOf(html, group, max) {
    var page = new DOMParser().parseFromString(html, 'text/html'), out = [];
    var trs = page.querySelectorAll('table.list tbody tr');
    for (var i = 0; i < trs.length && out.length < max; i++) {
      var tr = trs[i], link = null;
      tr.querySelectorAll('a[href]').forEach(function (a) { if (!link && !a.closest('form')) link = a; });
      if (!link) continue;
      var sub = [];
      Array.prototype.forEach.call(tr.children, function (td) {
        if (sub.length >= 3 || td.contains(link) || td.querySelector('form, button')) return;
        var t = td.textContent.replace(/\s+/g, ' ').trim();
        if (t) sub.push(t);
      });
      out.push({ group: group, label: link.textContent.replace(/\s+/g, ' ').trim(), sub: sub.join(' · '), href: link.getAttribute('href') });
    }
    return out;
  }

  var dlg = null, input = null, list = null, items = [], sel = 0, timer = null, ctl = null, seq = 0;
  function build() {
    dlg = doc.createElement('dialog');
    dlg.className = 'palette';
    dlg.id = 'palette';
    dlg.setAttribute('aria-label', 'Търсене');
    dlg.innerHTML = '<div class="pal-in"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M10.5 17.5a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM15.5 15.5 20.5 20.5"/></svg>' +
      '<input id="pal-q" type="search" autocomplete="off" spellcheck="false" role="combobox" aria-expanded="true" aria-controls="pal-list" aria-autocomplete="list"' +
      ' placeholder="Име, паспорт, №, фирма, случай или страница" aria-label="Търсене" data-help="palette-input" title="Търси работник, работодател, случай или страница. Стрелки – избор, Enter – отваря, Esc – затваря">' +
      '<kbd>Esc</kbd></div><div class="pal-list" id="pal-list" role="listbox" aria-label="Резултати"></div>' +
      '<div class="pal-foot"><span><kbd>↑</kbd><kbd>↓</kbd> избор</span><span><kbd>Enter</kbd> отваря</span><span><kbd>Esc</kbd> затваря</span></div>';
    doc.body.appendChild(dlg);
    input = dlg.querySelector('#pal-q');
    list = dlg.querySelector('#pal-list');
    input.addEventListener('input', function () { sel = 0; query(input.value); });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); sel = Math.min(items.length - 1, sel + 1); draw(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); sel = Math.max(0, sel - 1); draw(); }
      else if (e.key === 'Enter') { e.preventDefault(); go(items[sel]); }
    });
    list.addEventListener('click', function (e) {
      var o = e.target.closest('.pal-i');
      if (o) go(items[+o.getAttribute('data-i')]);
    });
    dlg.addEventListener('click', function (e) { if (e.target === dlg) close(); });
    dlg.addEventListener('close', function () { if (ctl) ctl.abort(); });
  }
  function draw(note) {
    if (!items.length) {
      list.innerHTML = '<p class="pal-none">' + (note || 'Нищо не е намерено. Опитайте с № или част от името на латиница.') + '</p>';
      input.setAttribute('aria-activedescendant', '');
      return;
    }
    var html = '', g = '';
    items.forEach(function (it, i) {
      if (it.group !== g) { g = it.group; html += '<div class="pal-g" role="presentation">' + esc(g) + '</div>'; }
      html += '<div class="pal-i' + (i === sel ? ' on' : '') + '" role="option" id="pal-' + i + '" aria-selected="' + (i === sel) + '" data-i="' + i + '">' +
        '<span class="pal-t"><b>' + esc(it.label) + '</b>' + (it.sub ? '<small>' + esc(it.sub) + '</small>' : '') + '</span></div>';
    });
    if (note) html += '<p class="pal-none">' + note + '</p>';
    list.innerHTML = html;
    input.setAttribute('aria-activedescendant', 'pal-' + sel);
    var on = list.querySelector('.on');
    if (on && on.scrollIntoView) on.scrollIntoView({ block: 'nearest' });
  }
  function query(q) {
    var n = norm(q), my = ++seq;
    clearTimeout(timer);
    if (ctl) ctl.abort();
    var local = n ? pages().concat(ACTIONS).filter(function (it) { return norm(it.label).indexOf(n) >= 0; })
                  : ACTIONS.concat(pages());
    items = local;
    if (!n || n.length < 2 || !SOURCES.length) { draw(); return Promise.resolve(items); }
    draw('Търся…');
    return new Promise(function (resolve) {
      timer = setTimeout(function () {
        ctl = window.AbortController ? new AbortController() : null;
        var opts = { credentials: 'same-origin', signal: ctl ? ctl.signal : undefined };
        Promise.all(SOURCES.map(function (s) {
          var sep = s.url.indexOf('?') >= 0 ? '&' : '?';
          return fetch(s.url + sep + 'q=' + encodeURIComponent(q.trim()), opts)
            .then(function (r) { return r.ok ? r.text() : Promise.reject(r.status); })
            .then(function (html) { return { rows: rowsOf(html, s.group, 6) }; })
            .catch(function (e) { return { rows: [], failed: e && e.name === 'AbortError' ? null : s.group }; });
        })).then(function (res) {
          if (my !== seq) return resolve(items);             // a newer query is on its way
          var found = [], failed = [];
          res.forEach(function (r) { found = found.concat(r.rows); if (r.failed) failed.push(r.failed); });
          items = found.concat(local);
          draw(failed.length ? 'Не отговори: ' + esc(failed.join(', ')) + '.' : '');
          resolve(items);
        });
      }, 200);
    });
  }
  function go(it) { if (it && it.href) { close(); location.href = it.href; } }
  function open(text) {
    if (!dlg) build();
    input.value = text || '';
    sel = 0;
    if (!dlg.open) { if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', ''); }
    var p = query(input.value);
    input.focus();
    return p;
  }
  function close() {
    if (!dlg || !dlg.open) return;
    if (dlg.close) dlg.close(); else dlg.removeAttribute('open');
    if (topInput) topInput.value = '';
  }
  // the field in the top bar: typing or Enter moves into the palette (without this script it searches База Работници)
  form.addEventListener('submit', function (e) { e.preventDefault(); open(topInput ? topInput.value : ''); });
  if (topInput) {
    topInput.addEventListener('input', function () { open(topInput.value); });
    topInput.addEventListener('click', function () { open(topInput.value); });
  }
  doc.addEventListener('keydown', function (e) {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.code === 'KeyK' || e.key === 'k' || e.key === 'K' || e.key === 'к' || e.key === 'К')) {
      e.preventDefault();
      if (dlg && dlg.open) close(); else open('');
      return;
    }
    if (fold && !e.ctrlKey && !e.metaKey && !e.altKey && e.key === '[') {
      var t = e.target;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
      e.preventDefault();
      setFold(!root.classList.contains('rail-min'), true);
    }
  });
  window.daShell = { open: open, close: close, query: query, rowsOf: rowsOf, setFold: setFold,
                     items: function () { return items; } };
})();
