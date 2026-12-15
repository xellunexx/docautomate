/* Компас (Stage 6 — Справки): calendar date picker popover + flexible Bulgarian date parser.
   Exposes window.daDatePick. Works offline with zero dependencies and preserves дд.мм.гггг format. */
window.daDatePick = (function () {
  'use strict';
  var MONTHS = [
    'Януари', 'Февруари', 'Март', 'Април', 'Май', 'Юни',
    'Юли', 'Август', 'Септември', 'Октомври', 'Ноември', 'Декември'
  ];
  var WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Нд'];
  var DAYS_LONG = ['неделя', 'понеделник', 'вторник', 'сряда', 'четвъртък', 'петък', 'събота'];

  function pad(n) { return (n < 10 ? '0' : '') + n; }

  function todayIso() {
    var d = new Date();
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
  }

  function parts(iso) {
    var p = String(iso || '').split('-');
    return { y: +p[0], m: +p[1], d: +p[2] };
  }

  function toIso(y, m, d) {
    if (!Number.isFinite(y) || !Number.isFinite(m) || !Number.isFinite(d)) return null;
    if (y < 1900 || y > 2199 || m < 1 || m > 12 || d < 1 || d > 31) return null;
    var dt = new Date(Date.UTC(y, m - 1, d));
    if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
    return y + '-' + pad(m) + '-' + pad(d);
  }

  function addDays(iso, delta) {
    var p = parts(iso);
    var dt = new Date(Date.UTC(p.y, p.m - 1, p.d + delta));
    return dt.getUTCFullYear() + '-' + pad(dt.getUTCMonth() + 1) + '-' + pad(dt.getUTCDate());
  }

  function weekday(iso) {
    var p = parts(iso);
    return new Date(Date.UTC(p.y, p.m - 1, p.d)).getUTCDay();
  }

  function formatBg(iso) {
    if (!iso) return '';
    var p = parts(iso);
    if (!p.y || !p.m || !p.d) return '';
    return pad(p.d) + '.' + pad(p.m) + '.' + p.y;
  }

  function formatLong(iso) {
    var p = parts(iso);
    return DAYS_LONG[weekday(iso)] + ', ' + p.d + ' ' + MONTHS[p.m - 1].toLowerCase() + ' ' + p.y;
  }

  /* Accepts: dd.mm.yyyy, yyyy-mm-dd, dd/mm/yy, dd.mm, d (current month),
     ddmmyyyy, today / днес, утре, вчера, +N / -N, "" (clear).
     Returns ISO YYYY-MM-DD, "" for empty, or null if invalid. */
  function parseDate(text, baseIso) {
    var t = String(text === undefined || text === null ? '' : text).trim().toLowerCase();
    var base = baseIso || todayIso();
    if (!t) return '';
    if (t === 'today' || t === 'днес') return base;
    if (t === 'утре') return addDays(base, 1);
    if (t === 'вчера') return addDays(base, -1);
    var m;
    if ((m = t.match(/^([+-])\s*(\d{1,3})$/))) {
      return addDays(base, (m[1] === '-' ? -1 : 1) * +m[2]);
    }
    var b = parts(base);
    if ((m = t.match(/^(\d{1,2})$/))) {
      return toIso(b.y, b.m, +m[1]);
    }
    if ((m = t.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/))) {
      return toIso(+m[1], +m[2], +m[3]);
    }
    if ((m = t.match(/^(\d{1,2})[.\/\-\s](\d{1,2})(?:[.\/\-\s](\d{2}|\d{4}))?\.?$/))) {
      var y = m[3] ? (m[3].length === 2 ? 2000 + +m[3] : +m[3]) : b.y;
      return toIso(y, +m[2], +m[1]);
    }
    if ((m = t.match(/^(\d{2})(\d{2})(\d{4})$/))) {
      return toIso(+m[3], +m[2], +m[1]);
    }
    return null;
  }

  // Shared popover instance
  var pop = null;
  var activeInput = null;
  var activeOpts = null;
  var viewIso = null; // first day of displayed month (YYYY-MM-01)
  var docBound = false;

  function ensurePop(doc) {
    if (pop && pop.ownerDocument === doc && pop.isConnected) return pop;
    pop = doc.createElement('div');
    pop.className = 'dp';
    pop.id = 'da-datepick';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Календар');
    pop.hidden = true;
    doc.body.appendChild(pop);

    // Prevent mouse/pointer presses inside popover from blurring the grid input prematurely
    pop.addEventListener('mousedown', function (e) { e.preventDefault(); });
    pop.addEventListener('pointerdown', function (e) { e.preventDefault(); });

    pop.addEventListener('click', function (e) {
      var nav = e.target.closest ? e.target.closest('.dp-nav') : null;
      if (nav) {
        e.preventDefault();
        var c = parts(viewIso);
        var m = c.m + Number(nav.dataset.step);
        var y = c.y;
        if (m < 1) { m = 12; y -= 1; }
        if (m > 12) { m = 1; y += 1; }
        viewIso = toIso(y, m, 1);
        render();
        return;
      }
      var act = e.target.closest ? e.target.closest('[data-action]') : null;
      if (act) {
        e.preventDefault();
        var action = act.dataset.action;
        if (action === 'today') {
          var t = (activeOpts && activeOpts.baseIso) || todayIso();
          pick(t);
        } else if (action === 'clear') {
          pick('');
        } else if (action === 'close') {
          close();
          if (activeInput) try { activeInput.focus(); } catch (_) {}
        }
        return;
      }
      var day = e.target.closest ? e.target.closest('.dp-day[data-date]') : null;
      if (day) {
        e.preventDefault();
        pick(day.dataset.date);
      }
    });

    pop.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        var inp = activeInput;
        close();
        if (inp) try { inp.focus(); } catch (_) {}
      }
    });

    if (!docBound) {
      docBound = true;
      doc.addEventListener('mousedown', function (e) {
        if (!pop || pop.hidden) return;
        if (pop.contains(e.target) || (activeInput && activeInput === e.target)) return;
        close();
      });
    }
    return pop;
  }

  function render() {
    if (!pop || !viewIso) return;
    var c = parts(viewIso);
    var today = (activeOpts && activeOpts.baseIso) || todayIso();
    var sel = activeInput ? parseDate(activeInput.value, today) : '';
    var first = toIso(c.y, c.m, 1);
    var lead = (weekday(first) + 6) % 7; // Monday = 0
    var start = addDays(first, -lead);

    var html = '<div class="dp-head">' +
      '<button type="button" class="dp-nav" data-step="-1" aria-label="Предишен месец" title="Предишен месец">‹</button>' +
      '<b class="dp-title" aria-live="polite">' + MONTHS[c.m - 1] + ' ' + c.y + '</b>' +
      '<button type="button" class="dp-nav" data-step="1" aria-label="Следващ месец" title="Следващ месец">›</button>' +
      '</div><div class="dp-grid" role="grid"><div class="dp-row dp-wd" role="row">';
    for (var w = 0; w < 7; w++) {
      html += '<span role="columnheader">' + WEEKDAYS[w] + '</span>';
    }
    html += '</div>';
    for (var r = 0; r < 6; r++) {
      html += '<div class="dp-row" role="row">';
      for (var k = 0; k < 7; k++) {
        var iso = addDays(start, r * 7 + k);
        var dp = parts(iso);
        var cls = 'dp-day' + (dp.m !== c.m ? ' is-out' : '') +
          (iso === today ? ' is-today' : '') + (iso === sel ? ' is-sel' : '');
        html += '<button type="button" role="gridcell" class="' + cls + '" data-date="' + iso + '"' +
          ' aria-label="' + formatLong(iso) + '"' + (iso === sel ? ' aria-selected="true"' : '') + '>' +
          dp.d + '</button>';
      }
      html += '</div>';
    }
    html += '</div><div class="dp-foot">' +
      '<button type="button" class="dp-today" data-action="today" title="Избира днешната дата">Днес</button>' +
      '<button type="button" class="dp-clear" data-action="clear" title="Изчиства датата">Изчисти</button>' +
      '<button type="button" class="dp-close" data-action="close" title="Затваря календара">Затвори</button>' +
      '</div>';
    pop.innerHTML = html;
  }

  function place() {
    if (!pop || pop.hidden || !activeInput) return;
    var win = pop.ownerDocument.defaultView || window;
    var r = activeInput.getBoundingClientRect();
    var h = pop.offsetHeight || 310;
    var w = pop.offsetWidth || 288;
    var vh = win.innerHeight || 768;
    var vw = win.innerWidth || 1024;
    var top = r.bottom + 6;
    if (top + h > vh - 8) top = Math.max(8, r.top - h - 6);
    var left = Math.min(Math.max(8, r.left), Math.max(8, vw - w - 8));
    pop.style.position = 'fixed';
    pop.style.top = top + 'px';
    pop.style.left = left + 'px';
  }

  function pick(iso) {
    var inp = activeInput;
    var opts = activeOpts;
    var bg = iso ? formatBg(iso) : '';
    if (inp) {
      inp.value = bg;
      inp.dispatchEvent(new (inp.ownerDocument.defaultView.Event)('input', { bubbles: true }));
    }
    close();
    if (opts && typeof opts.onPick === 'function') opts.onPick(bg, iso);
  }

  function open(input, opts) {
    if (!input) return null;
    var doc = input.ownerDocument;
    ensurePop(doc);
    activeInput = input;
    activeOpts = opts || {};
    var base = activeOpts.baseIso || todayIso();
    var parsed = parseDate(input.value, base);
    var cur = (parsed && parsed.length === 10) ? parsed : base;
    viewIso = cur.slice(0, 8) + '01';
    pop.hidden = false;
    render();
    place();
    return pop;
  }

  function close() {
    if (!pop || pop.hidden) {
      activeInput = null;
      activeOpts = null;
      return;
    }
    var opts = activeOpts;
    pop.hidden = true;
    activeInput = null;
    activeOpts = null;
    if (opts && typeof opts.onClose === 'function') opts.onClose();
  }

  function sync() {
    if (!pop || pop.hidden || !activeInput) return;
    var base = (activeOpts && activeOpts.baseIso) || todayIso();
    var parsed = parseDate(activeInput.value, base);
    if (parsed && parsed.length === 10) {
      viewIso = parsed.slice(0, 8) + '01';
    }
    render();
  }

  function isOpen() { return !!(pop && !pop.hidden); }
  function contains(el) { return !!(pop && el && pop.contains(el)); }

  return {
    parseDate: parseDate,
    formatBg: formatBg,
    todayIso: todayIso,
    open: open,
    close: close,
    place: place,
    sync: sync,
    isOpen: isOpen,
    contains: contains
  };
})();
