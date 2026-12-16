/* Помощ - the help in the left column (modelled on the "Как работи" guides of the office ERP).

   The page tells this script what it is for and what every control on it does (JSON in #help-data,
   written by docautomate/help.py - the one source of all help texts). Controls are found on the page by
   their data-help="key" attribute. Five ways in:
     1. the panel: what the page is for, the usual steps, every button/field with „Покажи къде“;
     2. „Разходка“: step by step, each step lights up the real control (skips what is not on screen);
     3. „Какво е това?“: click any button or field and its explanation appears instead of the action;
     4. search across the help of all pages (opens the right page and shows the control);
     5. a one-time hint, once per browser, on the first page with help after signing in (never starts the tour). */
(function () {
  'use strict';
  const dataEl = document.getElementById('help-data');
  if (!dataEl) return;
  const H = JSON.parse(dataEl.textContent || '{}');
  const page = H.page || null;
  const layout = H.layout || [];
  const byKey = {};
  layout.forEach(function (c) { byKey[c.key] = c; });
  if (page) page.controls.forEach(function (c) { byKey[c.key] = c; });
  const openBtn = document.getElementById('help-open');
  let panel = null, overlay = null, ring = null, card = null, pickOn = false, tour = null, index = null;

  // ------------------------------------------------------------------ helpers
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function button(text, cls, onClick, title) {
    const b = el('button', cls || 'btn small', text);
    b.type = 'button';
    if (title) b.title = title;
    b.addEventListener('click', onClick);
    return b;
  }
  function visible(node) {
    if (!node || !node.isConnected) return false;
    if (node.closest('[hidden], details:not([open]) > :not(summary)')) return false;
    const st = window.getComputedStyle(node);
    return st.display !== 'none' && st.visibility !== 'hidden' && node.getClientRects().length > 0;
  }
  function targetFor(key) {
    const all = document.querySelectorAll('[data-help="' + key + '"]');
    for (let i = 0; i < all.length; i++) {
      if (!all[i].closest('.help-ui') && visible(all[i])) return all[i];
    }
    return null;
  }
  function norm(s) { return (s || '').toLowerCase().replace(/ё/g, 'е'); }
  // „Първи път тук?“ is offered once per browser, not once per page: one record for the whole program, written as
  // soon as the hint is shown, so a page only passed by counts too. A record of the old per-page kind
  // (help.seen.<page>) means the user closed it before: that counts as well.
  const HINT_KEY = 'help.hint';
  function hintSeen() {
    try {
      if (localStorage.getItem(HINT_KEY)) return true;
      for (let i = 0; i < localStorage.length; i++) {
        if ((localStorage.key(i) || '').indexOf('help.seen.') === 0) return true;
      }
      return false;
    } catch (e) { return true; }   // no storage (private mode): no hint, as before
  }
  function markSeen() { try { localStorage.setItem(HINT_KEY, '1'); } catch (e) { /* private mode */ } }

  // ------------------------------------------------------------------ spotlight + card
  function clearSpot() {
    [overlay, ring, card].forEach(function (n) { if (n) n.remove(); });
    overlay = ring = card = null;
    window.removeEventListener('resize', place, true);
    window.removeEventListener('scroll', place, true);
  }
  let current = null;   // {target, build}
  function place() {
    if (!card) return;
    const t = current && current.target;
    const vw = window.innerWidth, vh = window.innerHeight, pad = 6, gap = 14;
    if (!t || !visible(t)) {
      overlay.className = 'help-ui help-dim';
      ring.style.display = 'none';
      card.style.left = Math.max(12, (vw - card.offsetWidth) / 2) + 'px';
      card.style.top = Math.max(12, (vh - card.offsetHeight) / 3) + 'px';
      return;
    }
    const r = t.getBoundingClientRect();
    overlay.className = 'help-ui help-dim clear';
    ring.style.display = '';
    ring.style.left = (r.left - pad) + 'px'; ring.style.top = (r.top - pad) + 'px';
    ring.style.width = (r.width + pad * 2) + 'px'; ring.style.height = (r.height + pad * 2) + 'px';
    const cw = card.offsetWidth || 340, ch = card.offsetHeight || 180;
    let top = r.bottom + gap, left = r.left;
    if (top + ch > vh - 12) top = r.top - ch - gap;                 // no room below: above
    if (top < 12) { top = Math.max(12, Math.min(vh - ch - 12, r.top)); left = r.right + gap; }  // beside
    if (left + cw > vw - 12) left = Math.max(12, r.left - cw - gap);
    if (left + cw > vw - 12) left = vw - cw - 12;
    card.style.left = Math.max(12, left) + 'px';
    card.style.top = Math.max(12, top) + 'px';
  }
  function showCard(target, fill) {
    clearSpot();
    overlay = el('div', 'help-ui help-dim');
    overlay.addEventListener('click', endAll);
    ring = el('div', 'help-ui help-ring');
    card = el('div', 'help-ui help-card');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-modal', 'true');
    fill(card);
    document.body.append(overlay, ring, card);
    current = { target: target };
    if (target) target.scrollIntoView({ block: 'center', inline: 'nearest' });
    place();
    window.addEventListener('resize', place, true);
    window.addEventListener('scroll', place, true);
    const focus = card.querySelector('.help-next') || card.querySelector('button');
    if (focus) focus.focus();
  }
  function cardHead(box, kicker, title) {
    const head = el('div', 'help-card-head');
    const k = el('div', 'help-kicker', kicker);
    const x = button('✕', 'help-x', endAll, 'Затваря');
    x.setAttribute('aria-label', 'Затваря');
    head.append(k, x);
    box.append(head, el('h3', 'help-card-title', title));
  }

  // ------------------------------------------------------------------ 1. show one control
  function explain(key, node) {
    const c = byKey[key];
    const target = node || targetFor(key);
    const label = c ? c.label : (target && (target.getAttribute('aria-label') || target.textContent.trim())) || 'Елемент';
    const text = c ? c.text : (target && target.getAttribute('title')) || 'Тук още няма обяснение. Кажете на супер юзъра.';
    showCard(target, function (box) {
      cardHead(box, 'КАКВО Е ТОВА', label);
      box.append(el('p', 'help-card-body', text));
      const foot = el('div', 'help-card-foot');
      foot.append(el('span', 'muted small', pickOn ? 'Кликнете друг елемент или натиснете Esc за край' : ''),
                  button('Разбрах', 'btn small primary help-next', function () { clearSpot(); }));
      box.append(foot);
    });
  }

  // ------------------------------------------------------------------ 2. the tour
  function startTour() {
    if (!page) return;
    markSeen(); hideHint(); setPick(false); closePanel();
    const steps = [{ intro: true }];
    page.controls.forEach(function (c) { const t = targetFor(c.key); if (t) steps.push({ c: c, t: t }); });
    tour = { steps: steps, i: 0 };
    stepTo(0);
  }
  function stepTo(i) {
    if (!tour) return;
    tour.i = Math.max(0, Math.min(i, tour.steps.length - 1));
    const s = tour.steps[tour.i], n = tour.steps.length;
    showCard(s.intro ? null : s.t, function (box) {
      cardHead(box, 'КАК РАБОТИ · ' + page.title, s.intro ? page.title : s.c.label);
      if (s.intro) {
        box.append(el('p', 'help-card-body', page.purpose));
        if (page.steps && page.steps.length) {
          const ol = el('ol', 'help-steps');
          page.steps.forEach(function (t) { ol.append(el('li', null, t)); });
          box.append(ol);
        }
      } else {
        box.append(el('p', 'help-card-body', s.c.text));
      }
      const foot = el('div', 'help-card-foot');
      const dots = el('span', 'help-count', 'Стъпка ' + (tour.i + 1) + ' от ' + n);
      const nav = el('span', 'help-nav');
      if (tour.i > 0) nav.append(button('← Назад', 'btn small', function () { stepTo(tour.i - 1); }));
      const last = tour.i === n - 1;
      nav.append(button(last ? 'Готово' : 'Напред →', 'btn small primary help-next',
        function () { if (last) endAll(); else stepTo(tour.i + 1); }));
      foot.append(dots, nav);
      box.append(foot);
    });
  }

  // ------------------------------------------------------------------ 3. „Какво е това?“
  function setPick(on) {
    pickOn = on;
    document.body.classList.toggle('help-pick', on);
    const b = document.getElementById('help-pick-btn');
    if (b) { b.setAttribute('aria-pressed', String(on)); b.textContent = on ? '✕ Край на „Какво е това?“' : '? Какво е това?'; }
    if (!on) document.querySelectorAll('.help-pick-hover').forEach(function (n) { n.classList.remove('help-pick-hover'); });
  }
  function pickTarget(e) {
    if (!pickOn || e.target.closest('.help-ui, #help-open, #help-panel')) return null;
    return e.target.closest('[data-help], [title], button, a, input, select, textarea, summary, label');
  }
  ['mousedown', 'click'].forEach(function (type) {
    document.addEventListener(type, function (e) {
      const t = pickTarget(e);
      if (!t) return;
      e.preventDefault(); e.stopPropagation();
      if (type === 'click') explain(t.getAttribute('data-help') || '', t);
    }, true);
  });
  document.addEventListener('mouseover', function (e) {
    if (!pickOn) return;
    document.querySelectorAll('.help-pick-hover').forEach(function (n) { n.classList.remove('help-pick-hover'); });
    const t = pickTarget(e);
    if (t) t.classList.add('help-pick-hover');
  }, true);

  // ------------------------------------------------------------------ 4. search
  function loadIndex() {
    if (index || !H.index_url) return Promise.resolve(index || []);
    return fetch(H.index_url, { credentials: 'same-origin' }).then(function (r) { return r.ok ? r.json() : []; })
      .then(function (d) { index = d; return d; }).catch(function () { return []; });
  }
  // Bulgarian words change their endings („изтрия“ / „Изтрий“ / „изтрива“): a word is compared by its stem
  function stem(w) { return w.length > 5 ? w.slice(0, Math.max(4, w.length - 2)) : w; }
  function search(items, q) {
    const words = norm(q).split(/[\s,.?!]+/).filter(function (w) { return w.length > 1; }).map(stem);
    if (!words.length) return [];
    const out = [];
    items.forEach(function (p) {
      [{ key: '', label: p.title, text: p.purpose }].concat(p.controls).forEach(function (c) {
        const label = norm(c.label), hay = norm(p.title + ' ' + c.label + ' ' + c.text);
        let found = 0, score = 0;
        words.forEach(function (w) {
          if (label.indexOf(w) >= 0) { found += 1; score += 3; } else if (hay.indexOf(w) >= 0) { found += 1; score += 1; }
        });
        if (found) out.push({ page: p, c: c, found: found, score: score });
      });
    });
    // entries that have every word come first; only if none has all of them, the closest ones are shown
    const best = out.reduce(function (m, h) { return Math.max(m, h.found); }, 0);
    const keep = out.filter(function (h) { return h.found === best && (best === words.length || best > 0); });
    keep.sort(function (a, b) { return b.score - a.score; });
    return keep.slice(0, 12);
  }
  function go(hit) {
    if (page && hit.page.id === page.id) {
      closePanel();
      if (hit.c.key) explain(hit.c.key); else startTour();
    } else if (hit.page.url) {
      window.location.href = hit.page.url + (hit.c.key ? '#help=' + encodeURIComponent(hit.c.key) : '#help=');
    }
  }
  function renderHits(box, hits, q) {
    box.textContent = '';
    if (!q.trim()) return;
    if (!hits.length) { box.append(el('p', 'muted small', 'Нищо не е намерено. Опитайте с друга дума (напр. „изтрия“, „PDF“, „статус“).')); return; }
    hits.forEach(function (h) {
      const item = el('div', 'help-hit');
      const head = el('div', 'help-hit-head');
      head.append(el('span', 'help-hit-page', h.page.title), el('b', null, h.c.key ? h.c.label : 'За страницата'));
      item.append(head, el('p', 'small', h.c.text));
      if ((page && h.page.id === page.id) || h.page.url) {
        item.append(button(page && h.page.id === page.id ? 'Покажи на тази страница' : 'Отвори страницата и покажи',
                           'btn small link', function () { go(h); }));
      } else {
        item.append(el('p', 'muted small', 'Тази страница се отваря от записа (работник, работодател, случай).'));
      }
      box.append(item);
    });
  }

  // ------------------------------------------------------------------ the panel
  function closePanel() { if (panel) { panel.hidden = true; if (openBtn) openBtn.setAttribute('aria-expanded', 'false'); } }
  function openPanel() {
    markSeen(); hideHint();
    if (!panel) buildPanel();
    panel.hidden = false;
    if (openBtn) openBtn.setAttribute('aria-expanded', 'true');
    const s = panel.querySelector('input[type=search]');
    (s || panel.querySelector('button')).focus();
  }
  function buildPanel() {
    panel = el('aside', 'help-ui help-panel');
    panel.id = 'help-panel';
    panel.setAttribute('aria-label', 'Помощ');
    const head = el('div', 'help-panel-head');
    head.append(el('b', null, 'Помощ'), button('✕', 'help-x', closePanel, 'Затваря помощта'));
    panel.append(head);
    if (page) {
      panel.append(el('h2', null, page.title), el('p', null, page.purpose));
      if (page.steps && page.steps.length) {
        panel.append(el('div', 'help-sub', 'Обичайният ред'));
        const ol = el('ol', 'help-steps');
        page.steps.forEach(function (t) { ol.append(el('li', null, t)); });
        panel.append(ol);
      }
      const acts = el('div', 'help-acts');
      acts.append(button('▶ Разходка по страницата', 'btn small primary', startTour,
                         'Показва стъпка по стъпка всеки бутон и поле на тази страница'));
      const pick = button('? Какво е това?', 'btn small', function () { const on = !pickOn; setPick(on); if (on) closePanel(); },
                          'Кликнете след това който и да е бутон или поле – ще видите какво прави, без да се изпълни');
      pick.id = 'help-pick-btn';
      pick.setAttribute('aria-pressed', 'false');
      acts.append(pick);
      panel.append(acts);
    }
    if (H.index_url) {
      panel.append(el('div', 'help-sub', 'Търсене в цялата помощ'));
      const q = el('input');
      q.type = 'search'; q.placeholder = 'напр. как да изтрия, PDF, Airtable…';
      q.setAttribute('aria-label', 'Търсене в помощта');
      const hits = el('div', 'help-hits');
      let timer = null;
      q.addEventListener('input', function () {
        clearTimeout(timer);
        timer = setTimeout(function () { loadIndex().then(function (d) { renderHits(hits, search(d, q.value), q.value); }); }, 150);
      });
      panel.append(q, hits);
    }
    if (page) {
      const on = [], off = [];
      page.controls.forEach(function (c) { (targetFor(c.key) ? on : off).push(c); });
      function list(items, withShow) {
        const dl = el('dl', 'help-list');
        items.forEach(function (c) {
          const dt = el('dt', null, c.label);
          const dd = el('dd', null, c.text);
          if (withShow) dd.append(' ', button('Покажи къде', 'btn small link', function () { closePanel(); explain(c.key); }));
          dl.append(dt, dd);
        });
        return dl;
      }
      if (on.length) { panel.append(el('div', 'help-sub', 'Бутони и полета на тази страница')); panel.append(list(on, true)); }
      if (off.length) {
        const d = el('details', 'help-more');
        d.append(el('summary', null, 'Не се виждат в момента на страницата (' + off.length + ')'), list(off, false));
        panel.append(d);
      }
    }
    if (H.hub_url) {
      const a = el('a', 'help-hub-link', 'Цялото ръководство – всички страници');
      a.href = H.hub_url;
      panel.append(a);
    }
    panel.hidden = true;
    document.body.append(panel);
  }

  // ------------------------------------------------------------------ 5. first-visit hint
  let hint = null;
  function hideHint() { if (hint) { hint.remove(); hint = null; } }
  function maybeHint() {
    if (!page || !openBtn || !page.controls.length) return;
    if (H.hint !== true) return;   // not signed in yet (login, portal code page): neither shown nor used up
    if (hintSeen()) return;
    markSeen();   // shown once: not again on the next page, even if the user just goes on
    hint = el('div', 'help-ui help-hint');
    hint.setAttribute('role', 'status');
    hint.append(el('span', null, 'Първи път тук? '),
                button('▶ Разходка за 1 минута', 'btn small primary', startTour),
                button('✕', 'help-x', function () { markSeen(); hideHint(); }, 'Не показвай повече'));
    openBtn.insertAdjacentElement('afterend', hint);
  }

  // ------------------------------------------------------------------ wiring
  function endAll() { tour = null; clearSpot(); }
  if (openBtn) openBtn.addEventListener('click', function () { if (panel && !panel.hidden) closePanel(); else openPanel(); });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { if (card) endAll(); else if (pickOn) setPick(false); else closePanel(); }
    if (tour && card) {
      if (e.key === 'ArrowRight') stepTo(tour.i + 1);
      if (e.key === 'ArrowLeft') stepTo(tour.i - 1);
    }
  });
  const m = /^#help=(.*)$/.exec(window.location.hash || '');
  if (m) {
    const key = decodeURIComponent(m[1]);
    history.replaceState(null, '', window.location.pathname + window.location.search);
    setTimeout(function () { if (key) explain(key); else startTour(); }, 50);
  } else {
    maybeHint();
  }

  // the full manual (/help): filter the sections by the words typed
  const hub = document.getElementById('help-hub');
  const hubQ = document.getElementById('help-hub-q');
  if (hub && hubQ) {
    hubQ.addEventListener('input', function () {
      const words = norm(hubQ.value).split(/\s+/).filter(Boolean);
      hub.querySelectorAll('[data-hub-item]').forEach(function (it) {
        const hay = norm(it.textContent);
        it.hidden = words.length > 0 && !words.every(function (w) { return hay.indexOf(w) >= 0; });
      });
      hub.querySelectorAll('[data-hub-page]').forEach(function (sec) {
        sec.hidden = words.length > 0 && !sec.querySelector('[data-hub-item]:not([hidden])');
      });
    });
  }

  window.docHelp = { startTour: startTour, explain: explain, setPick: setPick, openPanel: openPanel,
                     search: search, targetFor: targetFor, steps: function () { return tour && tour.steps; } };
})();
