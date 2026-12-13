/* Компас side sheet and live chips (MIGRATION stages 3 and 5). Everything here is an extra: without it the rows
   open the profile through their name link and the filter form works with „Покажи“.
   - Side sheet: one <dialog> at the right edge. A row with data-card="<url>" opens that page's card in it (the
     existing /schedule/<cid>/card); an element with data-sheet="<id>" opens the content of the hidden element with
     that id; a <details data-sheet-details> (a Табло card) opens its list there instead of unfolding. Focus goes
     in and comes back to what opened it; Esc closes it. Links, buttons and forms inside a row keep working;
     Ctrl/Cmd or the middle button on a row opens the profile in a new tab.
   - Chips: a filter form with data-chips shows one chip per filled GET parameter. Changing a filter or removing a
     chip fetches the same address „Покажи“ would give, swaps the results (the element with data-results) in place
     and puts that address in the address bar. Nothing is posted. */
(function () {
  'use strict';
  var doc = document;

  // ---------------------------------------------------------------- the sheet
  var dlg = null, body = null, head = null, opener = null, ctl = null;
  function build() {
    dlg = doc.createElement('dialog');
    dlg.className = 'sheet';
    dlg.id = 'sheet';
    dlg.setAttribute('aria-labelledby', 'sheet-title');
    dlg.innerHTML = '<div class="sheet-head"><h2 id="sheet-title"></h2>' +
      '<button type="button" class="sheet-x" data-help="sheet-close" title="Затваря страничния панел (или Esc)" aria-label="Затвори">' +
      '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 6l12 12M18 6 6 18"/></svg></button></div>' +
      '<div class="sheet-body" tabindex="-1"></div>';
    doc.body.appendChild(dlg);
    head = dlg.querySelector('#sheet-title');
    body = dlg.querySelector('.sheet-body');
    dlg.querySelector('.sheet-x').addEventListener('click', close);
    dlg.addEventListener('click', function (e) { if (e.target === dlg) close(); });   // the dimmed page around it
    dlg.addEventListener('close', restore);                   // also when Esc closed it
  }
  function show(title, from) {
    if (!dlg) build();
    opener = from || doc.activeElement;
    head.textContent = title || '';
    if (!dlg.open) { if (dlg.showModal) dlg.showModal(); else dlg.setAttribute('open', ''); }
    body.focus();
  }
  function openHTML(title, html, from) {
    show(title, from);
    body.innerHTML = html;
    labelTables(body);
    return Promise.resolve(body);
  }
  function openURL(url, title, from, fallback) {
    show(title || 'Зареждам…', from);
    body.innerHTML = '<p class="muted">Зареждам…</p>';
    if (ctl) ctl.abort();
    ctl = window.AbortController ? new AbortController() : null;
    return fetch(url, { credentials: 'same-origin', signal: ctl ? ctl.signal : undefined })
      .then(function (r) { return r.ok ? r.text() : Promise.reject(r.status); })
      .then(function (html) {
        body.innerHTML = html;
        var t = body.querySelector('[data-title]');
        if (t) head.textContent = t.getAttribute('data-title');
        labelTables(body);
        return body;
      })
      .catch(function (e) {
        if (e && e.name === 'AbortError') return body;
        body.innerHTML = '<p>Картата не се зареди.' + (fallback ? ' <a href="' + fallback + '">Отворете профила</a>.' : '') + '</p>';
        return body;
      });
  }
  // focus goes back to what opened the sheet (once: close() and the dialog's own close event both land here)
  function restore() {
    if (ctl) ctl.abort();
    var back = opener;
    opener = null;
    if (back && back.focus && doc.contains(back)) back.focus();
  }
  function close() {
    if (dlg && dlg.open) { if (dlg.close) dlg.close(); else dlg.removeAttribute('open'); }
    restore();
  }

  // the same Bulgarian column names on the cells as base.html gives the first page (for the narrow screen)
  function labelTables(scope) {
    scope.querySelectorAll('table.list').forEach(function (t) {
      var heads = Array.prototype.map.call(t.querySelectorAll('thead th'), function (th) { return th.textContent.trim(); });
      if (!heads.length) return;
      t.querySelectorAll('tbody tr').forEach(function (tr) {
        Array.prototype.forEach.call(tr.children, function (td, i) {
          if (td.tagName === 'TD' && heads[i] && !td.hasAttribute('data-label')) td.setAttribute('data-label', heads[i]);
        });
      });
    });
  }

  // one listener for every row and every opener, also for rows swapped in by the chips
  doc.addEventListener('click', function (e) {
    // a Табло card: its list opens in the sheet; without this script the card unfolds in place as before
    var sum = e.target.closest('details[data-sheet-details] > summary');
    if (sum) {
      e.preventDefault();
      var det = sum.parentNode, html = '';
      Array.prototype.forEach.call(det.children, function (ch) { if (ch !== sum) html += ch.outerHTML; });
      openHTML(det.getAttribute('data-sheet-title') || sum.textContent.trim(), html, sum);
      return;
    }
    var src = e.target.closest('[data-sheet]');
    if (src) {
      var box = doc.getElementById(src.getAttribute('data-sheet'));
      if (box) { e.preventDefault(); openHTML(src.getAttribute('data-sheet-title') || '', box.innerHTML, src); }
      return;
    }
    var tr = e.target.closest('tr[data-card]');
    if (!tr || e.target.closest('a, button, input, select, label, form, summary')) return;
    if (e.ctrlKey || e.metaKey) { window.open(tr.getAttribute('data-href'), '_blank'); return; }
    openURL(tr.getAttribute('data-card'), '', tr.querySelector('a') || tr, tr.getAttribute('data-href'));
  });
  doc.addEventListener('auxclick', function (e) {
    var tr = e.button === 1 && e.target.closest('tr[data-card]');
    if (tr && !e.target.closest('a')) window.open(tr.getAttribute('data-href'), '_blank');
  });

  // ---------------------------------------------------------------- live chips
  function chipsFor(form) {
    var bar = doc.createElement('div');
    bar.className = 'chips';
    bar.setAttribute('aria-live', 'polite');
    form.parentNode.insertBefore(bar, form.nextSibling);
    var target = doc.querySelector('[data-results]');
    var timer = null, req = null;

    function filled() {
      var out = [];
      Array.prototype.forEach.call(form.elements, function (el) {
        if (!el.name || el.disabled || el.type === 'submit' || el.tagName === 'BUTTON') return;
        var label = el.getAttribute('data-chip') || el.getAttribute('aria-label') || el.name, text = '';
        if (el.type === 'checkbox') { if (!el.checked) return; text = el.closest('label') ? el.closest('label').textContent.trim() : label; label = ''; }
        else if (el.tagName === 'SELECT') { if (!el.value) return; text = el.options[el.selectedIndex].textContent.trim(); }
        else { if (!el.value.trim()) return; text = '„' + el.value.trim() + '“'; }
        out.push({ el: el, label: label, text: text });
      });
      return out;
    }
    function draw() {
      var list = filled();
      bar.innerHTML = '';
      list.forEach(function (c) {
        var b = doc.createElement('button');
        b.type = 'button';
        b.className = 'chip';
        b.dataset.help = 'chip';
        b.title = 'Маха този филтър';
        b.innerHTML = (c.label ? '<span class="chip-k"></span>' : '') + '<span class="chip-v"></span><span class="chip-x" aria-hidden="true">×</span>';
        if (c.label) b.querySelector('.chip-k').textContent = c.label.replace(/^Филтър по /, '') + ': ';
        b.querySelector('.chip-v').textContent = c.text;
        b.setAttribute('aria-label', 'Махни филтъра ' + (c.label ? c.label + ' ' : '') + c.text);
        b.addEventListener('click', function () {
          if (c.el.type === 'checkbox') c.el.checked = false; else c.el.value = '';
          update(true);
        });
        bar.appendChild(b);
      });
      if (list.length > 1) {
        var all = doc.createElement('button');
        all.type = 'button';
        all.className = 'btn link chips-clear';
        all.dataset.help = 'chips-clear';
        all.title = 'Маха всички филтри наведнъж';
        all.textContent = 'Изчисти всички';
        all.addEventListener('click', function () {
          list.forEach(function (c) { if (c.el.type === 'checkbox') c.el.checked = false; else c.el.value = ''; });
          update(true);
        });
        bar.appendChild(all);
      }
      bar.hidden = !list.length;
    }
    function address() {
      var p = new URLSearchParams();
      filled().forEach(function (c) { p.append(c.el.name, c.el.type === 'checkbox' ? c.el.value : c.el.value.trim()); });
      var qs = p.toString();
      return (form.getAttribute('action') || location.pathname) + (qs ? '?' + qs : '');
    }
    function update(now) {
      draw();
      clearTimeout(timer);
      timer = setTimeout(function () {
        var url = address();
        if (!target) { location.href = url; return; }
        if (req) req.abort();
        req = window.AbortController ? new AbortController() : null;
        target.setAttribute('aria-busy', 'true');
        fetch(url, { credentials: 'same-origin', signal: req ? req.signal : undefined })
          .then(function (r) { return r.ok ? r.text() : Promise.reject(r.status); })
          .then(function (html) {
            var fresh = new DOMParser().parseFromString(html, 'text/html').querySelector('[data-results]');
            if (!fresh) { location.href = url; return; }
            target.innerHTML = fresh.innerHTML;
            labelTables(target);
            if (history.replaceState) history.replaceState(null, '', url);
          })
          .catch(function (e) { if (!e || e.name !== 'AbortError') location.href = url; })
          .then(function () { target.removeAttribute('aria-busy'); });
      }, now ? 0 : 300);
    }
    form.addEventListener('change', function (e) { if (e.target.name && e.target.name !== 'q') update(true); });
    form.addEventListener('input', function (e) { if (e.target.name === 'q') update(false); });
    form.addEventListener('submit', function (e) { if (target) { e.preventDefault(); update(true); } });
    draw();
    return { update: update, address: address, draw: draw };
  }
  var chipForms = [];
  doc.querySelectorAll('form[data-chips]').forEach(function (f) { chipForms.push(chipsFor(f)); });

  window.daSheet = { openURL: openURL, openHTML: openHTML, close: close, chips: chipForms };
})();
