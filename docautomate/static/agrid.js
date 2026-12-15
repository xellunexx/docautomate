/* Справки (График): searching, live re-grouping, sorting, filtering, error revert and the ONE shared editor.
   The cells are plain text (no form controls: Safari re-processed thousands of them on every typed key, 04.12.2026).
   An editable cell is <td data-field data-kind="text|date|status|visa|assigned" data-value="raw value">: it shows
   the value (a coloured chip for Статус / Тип виза, the user's name for Отговорник) and the shared editor - one
   <input> for text and dates, one <select> for the lists - opens over the cell that is being changed.
   A row is matched on what the user SEES in it: the text of the cells, the chosen value of a list - not the other
   options of the list. Group headings stay visible while one of their rows matches. When a cell changes, the row
   moves to its group and sorted place at once; if the server rejects the change, the cell reverts. */
window.agridSearch = (function () {
  const ROTATION = ['#cfdfff', '#d0f0fd', '#c2f5e9', '#d1f7c4', '#ffeab6', '#fee2d5', '#ffdce5', '#ffdaf6', '#ede2fe', '#eeeeee'];

  function crc32(str) {
    const bytes = new TextEncoder().encode(String(str));
    let c = 0xffffffff;
    for (let i = 0; i < bytes.length; i++) {
      c ^= bytes[i];
      for (let k = 0; k < 8; k++) c = (c >>> 1) ^ (0xedb88320 & -(c & 1));
    }
    return (c ^ 0xffffffff) >>> 0;
  }

  function chipColor(value, kind, colors) {
    if (!value) return '';
    const byKind = (colors && colors[kind]) || {};
    if (byKind[value]) return byKind[value];
    return ROTATION[crc32(value) % ROTATION.length];
  }

  function styleChip(el, value, kind, colors) {
    const bg = chipColor(value, kind, colors);
    el.style.background = bg;
    el.style.color = bg ? (bg === '#f82b60' ? '#ffffff' : '#1d1f25') : '';
  }

  // the lists of the shared select (cfg.lists), as the per-row selects offered them before
  const PICK = { status: 1, visa: 1, assigned: 1 };
  const INACTIVE = ' (неактивен)';

  function fieldCell(tr, field) {
    return tr ? tr.querySelector('td[data-field="' + field + '"]') : null;
  }

  function cellValue(td) {
    if (!td) return '';
    return td.dataset.value !== undefined ? td.dataset.value : td.textContent.trim();
  }

  function userLabel(cfg, id) {
    const users = (cfg && cfg.lists && cfg.lists.users) || [];
    for (let i = 0; i < users.length; i++) {
      if (String(users[i].id) === String(id)) return users[i].name + (users[i].active ? '' : INACTIVE);
    }
    return null;
  }

  // shows `value` in the cell the way the page renders it (chip, name, text) and keeps it in data-value
  function setCellValue(td, value, cfg) {
    const v = value === undefined || value === null ? '' : String(value);
    const kind = td.dataset.kind;
    const doc = td.ownerDocument;
    const old = td.dataset.value || '';
    td.dataset.value = v;
    if (kind === 'status' || kind === 'visa') {
      if (!v) { td.textContent = ''; return; }
      let pill = td.querySelector('.pill');
      if (!pill) {
        pill = doc.createElement('span');
        pill.className = kind === 'status' ? 'pill delay-none' : 'pill';
        td.textContent = '';
        td.appendChild(pill);
      }
      pill.textContent = v;
      styleChip(pill, v, kind, cfg && cfg.colors);
    } else if (kind === 'assigned') {
      if (!v) {
        const ph = doc.createElement('span');
        ph.className = 'ph';
        ph.textContent = 'Без отговорник';
        td.textContent = '';
        td.appendChild(ph);
        return;
      }
      const name = userLabel(cfg, v);
      td.textContent = name !== null ? name : (v === old ? td.textContent : v);
    } else {
      td.textContent = v;
    }
  }

  // the server accepted `val`: show it and keep it as the value to go back to
  function commitValue(td, val, cfg) {
    setCellValue(td, val, cfg);
    td.dataset.prev = td.dataset.value;
  }

  // the server refused: back to `fallback` (or the last accepted value)
  function revertValue(td, fallback, cfg) {
    const v = fallback !== undefined ? String(fallback ?? '') : (td.dataset.prev !== undefined ? td.dataset.prev : '');
    setCellValue(td, v, cfg);
    td.dataset.prev = td.dataset.value;
  }

  function cellText(td) {
    return td.textContent;
  }

  function rowText(tr) {
    return Array.from(tr.cells).map(cellText).join(' ').toLowerCase();
  }

  function apply(wrap, query) {
    const q = (query || '').trim().toLowerCase();
    let shown = 0;
    wrap.querySelectorAll('tr[data-id]').forEach(function (tr) {
      const filteredOut = tr.classList.contains('filter-miss');
      const hit = !filteredOut && (!q || rowText(tr).includes(q));
      tr.classList.toggle('search-miss', !hit);
      if (hit) shown += 1;
    });
    wrap.querySelectorAll('tbody.grp').forEach(function (body) {
      const head = body.querySelector('.grp-head');
      if (head) {
        const hasVisible = !!body.querySelector('tr[data-id]:not(.search-miss):not(.filter-miss)');
        head.classList.toggle('search-miss', (!!q || !!body.querySelector('tr.filter-miss')) && !hasVisible);
      }
    });
    return shown;
  }

  function rowStatus(tr) {
    return cellValue(fieldCell(tr, 'status'));
  }

  function rowVisa(tr) {
    return cellValue(fieldCell(tr, 'visa_type'));
  }

  function rowDelay(tr) {
    const tag = tr.querySelector('[data-out="delay"] .tag');
    if (!tag) return '';
    if (tag.classList.contains('delay-red')) return 'red';
    if (tag.classList.contains('delay-orange')) return 'orange';
    return '';
  }

  function rowAssignedId(tr) {
    return cellValue(fieldCell(tr, 'assigned_user_id'));
  }

  function rowAssignedName(tr) {
    const td = fieldCell(tr, 'assigned_user_id');
    if (!td || !cellValue(td)) return 'Без отговорник';
    return td.textContent.replace(/\s*\(неактивен\)$/, '').trim() || 'Без отговорник';
  }

  function rowEmployer(tr) {
    const td = tr.querySelector('td[data-col="employer"]');
    return td ? td.textContent.trim() : '';
  }

  function rowContact(tr) {
    return cellValue(fieldCell(tr, 'contact')).trim();
  }

  function rowRefNo(tr) {
    const td = tr.querySelector('td[data-col="ref"]');
    return td ? (parseInt(td.textContent.trim(), 10) || 0) : 0;
  }

  function isoDate(s) {
    const m = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec((s || '').trim());
    return m ? (m[3] + '-' + m[2] + '-' + m[1]) : '';
  }

  function rowSortDate(tr, sortCol) {
    if (!sortCol) return '';
    const cell = fieldCell(tr, sortCol);
    if (cell) return isoDate(cellValue(cell));
    const td = tr.querySelector('td[data-col="' + sortCol + '"]');
    return td ? isoDate(td.textContent) : '';
  }

  function compareRows(trA, trB, cfg) {
    const sortCol = (cfg && cfg.sort) || '';
    if (sortCol) {
      const dA = rowSortDate(trA, sortCol);
      const dB = rowSortDate(trB, sortCol);
      if (!dA && dB) return 1;
      if (dA && !dB) return -1;
      if (dA && dB && dA !== dB) {
        return cfg.desc ? (dA > dB ? -1 : 1) : (dA < dB ? -1 : 1);
      }
    }
    return rowRefNo(trA) - rowRefNo(trB);
  }

  function groupRawForRow(tr, group) {
    if (group === 'status') return rowStatus(tr);
    if (group === 'visa') return rowVisa(tr);
    if (group === 'employer') return rowEmployer(tr);
    if (group === 'contact') return rowContact(tr);
    if (group === 'assigned') return rowAssignedName(tr);
    return '';
  }

  function compareGroups(labelA, labelB, cfg) {
    const group = (cfg && cfg.group) || 'status';
    const vA = labelA === '(празно)' ? '' : labelA;
    const vB = labelB === '(празно)' ? '' : labelB;
    if (group === 'status') {
      const statuses = (cfg && cfg.statuses) || [];
      const iA = statuses.indexOf(vA) >= 0 ? statuses.indexOf(vA) : 99;
      const iB = statuses.indexOf(vB) >= 0 ? statuses.indexOf(vB) : 99;
      if (iA !== iB) return iA - iB;
      return vA < vB ? -1 : (vA > vB ? 1 : 0);
    }
    const eA = vA === '' ? 1 : 0;
    const eB = vB === '' ? 1 : 0;
    if (eA !== eB) return eA - eB;
    return vA < vB ? -1 : (vA > vB ? 1 : 0);
  }

  function matchesFilters(tr, filters) {
    if (!filters) return true;
    if (filters.status && rowStatus(tr) !== filters.status) return false;
    if (filters.visa && rowVisa(tr) !== filters.visa) return false;
    if (filters.delay && rowDelay(tr) !== filters.delay) return false;
    if (filters.assigned === '-' && rowAssignedId(tr) !== '') return false;
    if (filters.assigned && filters.assigned !== '-' && rowAssignedId(tr) !== String(filters.assigned)) return false;
    return true;
  }

  function groupBodyLabel(tbody) {
    const pill = tbody.querySelector('.grp-head .pill');
    return pill ? pill.textContent.trim() : '';
  }

  function buildGroupBody(doc, label, cfg) {
    const tbody = doc.createElement('tbody');
    tbody.className = 'grp';
    const tr = doc.createElement('tr');
    tr.className = 'grp-head';
    const td = doc.createElement('td');
    td.colSpan = 99;
    const btn = doc.createElement('button');
    btn.type = 'button';
    btn.className = 'grp-toggle';
    btn.setAttribute('aria-expanded', 'true');
    btn.dataset.help = 'grp-toggle';
    btn.title = 'Свива / разгъва групата';
    btn.textContent = '▾';
    const lbl = doc.createElement('span');
    lbl.className = 'grp-label';
    lbl.textContent = (cfg && cfg.groupLabel) || '';
    const pill = doc.createElement('span');
    pill.className = 'pill';
    pill.textContent = label;
    const kind = (cfg && (cfg.group === 'status' || cfg.group === 'visa')) ? cfg.group : '';
    styleChip(pill, label, kind, cfg && cfg.colors);
    const n = doc.createElement('span');
    n.className = 'grp-n';
    n.textContent = '0';
    const inner = doc.createElement('span');
    inner.className = 'grp-head-in';
    inner.append(btn, ' ', lbl, ' ', pill, ' ', n);
    td.appendChild(inner);
    tr.appendChild(td);
    tbody.appendChild(tr);
    return tbody;
  }

  function insertRowSorted(tbody, tr, cfg) {
    const rows = Array.from(tbody.querySelectorAll('tr[data-id]')).filter(function (r) { return r !== tr; });
    const next = rows.find(function (other) { return compareRows(tr, other, cfg) < 0; });
    // already in its place: leave it (moving a row takes the keyboard focus out of its cell)
    if (tr.parentNode === tbody && (tr.nextElementSibling || null) === (next || null)) return;
    if (next) tbody.insertBefore(tr, next);
    else tbody.appendChild(tr);
  }

  function findScrollAnchor(wrap, table, excludeTr) {
    if (!wrap || typeof wrap.getBoundingClientRect !== 'function') return null;
    const wRect = wrap.getBoundingClientRect();
    if (!wRect || wRect.height <= 0) return null;
    const thead = table.querySelector('thead');
    const headBottom = thead ? thead.getBoundingClientRect().bottom : wRect.top;
    const minTop = Math.max(wRect.top, headBottom) - 1;
    const rows = table.querySelectorAll('tr[data-id]:not(.filter-miss):not(.search-miss)');
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i];
      if (r === excludeTr || r.hidden) continue;
      const rr = r.getBoundingClientRect();
      if (rr.height > 0 && rr.bottom > minTop && rr.top < wRect.bottom) {
        return { el: r, offset: rr.top - wRect.top };
      }
    }
    return null;
  }

  function regroup(wrap, cfg, changedTr) {
    cfg = cfg || {};
    const table = wrap.querySelector('table.agrid') || wrap.querySelector('table');
    if (!table) return 0;
    const doc = wrap.ownerDocument;
    const win = doc.defaultView;
    const scrollTop = wrap.scrollTop, scrollLeft = wrap.scrollLeft;
    const winX = win ? win.scrollX : 0, winY = win ? win.scrollY : 0;
    const anchor = findScrollAnchor(wrap, table, changedTr);

    const rowsToUpdate = changedTr ? [changedTr] : Array.from(table.querySelectorAll('tr[data-id]'));
    rowsToUpdate.forEach(function (tr) {
      const ok = matchesFilters(tr, cfg.filters);
      tr.classList.toggle('filter-miss', !ok);
    });

    const group = cfg.group || 'none';
    if (group !== 'none') {
      rowsToUpdate.forEach(function (tr) {
        if (tr.classList.contains('filter-miss')) return;
        const targetLabel = groupRawForRow(tr, group) || '(празно)';
        let targetBody = Array.from(table.querySelectorAll('tbody.grp')).find(function (b) {
          return groupBodyLabel(b) === targetLabel;
        });
        if (!targetBody) {
          targetBody = buildGroupBody(doc, targetLabel, cfg);
          const nextBody = Array.from(table.querySelectorAll('tbody.grp')).find(function (b) {
            return compareGroups(targetLabel, groupBodyLabel(b), cfg) < 0;
          });
          if (nextBody) {
            table.insertBefore(targetBody, nextBody);
          } else {
            const addRow = table.querySelector('tr.addrow');
            const addBody = addRow ? addRow.closest('tbody') : null;
            if (addBody) table.insertBefore(targetBody, addBody);
            else table.appendChild(targetBody);
          }
        }
        insertRowSorted(targetBody, tr, cfg);
        const toggle = targetBody.querySelector('.grp-toggle');
        const isOpen = !toggle || toggle.getAttribute('aria-expanded') !== 'false';
        tr.hidden = !isOpen;
      });

      Array.from(table.querySelectorAll('tbody.grp')).forEach(function (b) {
        const active = b.querySelectorAll('tr[data-id]:not(.filter-miss)');
        if (!active.length) {
          b.remove();
        } else {
          const n = b.querySelector('.grp-n');
          if (n) n.textContent = String(active.length);
        }
      });
    } else if (changedTr && !changedTr.classList.contains('filter-miss')) {
      const body = changedTr.closest('tbody');
      if (body) insertRowSorted(body, changedTr, cfg);
    }

    const shown = apply(wrap, cfg.query || '');
    let nextTop = scrollTop;
    if (anchor && anchor.el.isConnected && !anchor.el.hidden
        && !anchor.el.classList.contains('filter-miss') && !anchor.el.classList.contains('search-miss')) {
      const wRectAfter = wrap.getBoundingClientRect();
      const aRectAfter = anchor.el.getBoundingClientRect();
      if (wRectAfter.height > 0 && aRectAfter.height > 0) {
        const delta = (aRectAfter.top - wRectAfter.top) - anchor.offset;
        if (Math.abs(delta) >= 1) nextTop = Math.max(0, scrollTop + delta);
      }
    }
    wrap.scrollTop = nextTop;
    wrap.scrollLeft = scrollLeft;
    if (win && typeof win.scrollTo === 'function') {
      try { win.scrollTo(winX, winY); } catch (_) { /* jsdom */ }
    }
    return shown;
  }

  function visibleRows(wrap) {
    return Array.from(wrap.querySelectorAll('tr[data-id]:not(.search-miss):not(.filter-miss)'));
  }

  function visibleRowIds(wrap) {
    return visibleRows(wrap).map(function (tr) { return tr.dataset.id; }).filter(Boolean);
  }

  function copyCellText(td) {
    if (!td) return '';
    const col = td.dataset.col || '';
    if (col === 'name_cyr') {
      const a = td.querySelector('a');
      return a ? a.textContent.trim() : td.textContent.replace('⤢', '').trim();
    }
    if (col.startsWith('att_')) {
      const att = td.querySelector('.att');
      if (!att) return '';
      return (att.getAttribute('title') || att.textContent || '').trim();
    }
    if (td.dataset.kind) {
      // a list cell copies what it shows (the status, the visa type, the user's name); empty stays empty
      if (PICK[td.dataset.kind]) return cellValue(td) ? td.textContent.trim() : '';
      return cellValue(td).trim();
    }
    return td.textContent.trim();
  }

  function clearColumnSelection(wrap) {
    wrap.querySelectorAll('.col-sel').forEach(function (el) { el.classList.remove('col-sel'); });
    wrap.querySelectorAll('.col-sel-head').forEach(function (el) { el.classList.remove('col-sel-head'); });
    delete wrap.dataset.selCol;
  }

  function columnLabel(wrap, col) {
    const th = wrap.querySelector('th[data-col="' + col + '"]');
    if (!th) return col;
    return (th.querySelector('.th-in') || th).textContent.replace(/[×↑↓]/g, '').trim();
  }

  function selectColumn(wrap, col) {
    clearColumnSelection(wrap);
    if (!col) return { col: '', label: '', count: 0, values: [] };
    const th = wrap.querySelector('th[data-col="' + col + '"]');
    if (th) th.classList.add('col-sel-head');
    const values = [];
    visibleRows(wrap).forEach(function (tr) {
      if (tr.hidden) return;
      const td = tr.querySelector('td[data-col="' + col + '"]');
      if (td && td.style.display !== 'none') {
        td.classList.add('col-sel');
        values.push(copyCellText(td));
      }
    });
    if (values.length) wrap.dataset.selCol = col;
    return { col: col, label: columnLabel(wrap, col), count: values.length, values: values };
  }

  function selectColumnRange(wrap, col, trA, trB) {
    clearColumnSelection(wrap);
    if (!col || !trA || !trB) return { col: '', label: '', count: 0, values: [] };
    const rows = visibleRows(wrap).filter(function (tr) { return !tr.hidden; });
    const iA = rows.indexOf(trA), iB = rows.indexOf(trB);
    if (iA < 0 || iB < 0) return { col: '', label: '', count: 0, values: [] };
    const lo = Math.min(iA, iB), hi = Math.max(iA, iB);
    const th = wrap.querySelector('th[data-col="' + col + '"]');
    if (th) th.classList.add('col-sel-head');
    const values = [];
    for (let i = lo; i <= hi; i++) {
      const td = rows[i].querySelector('td[data-col="' + col + '"]');
      if (td && td.style.display !== 'none') {
        td.classList.add('col-sel');
        values.push(copyCellText(td));
      }
    }
    if (values.length) wrap.dataset.selCol = col;
    return { col: col, label: columnLabel(wrap, col), count: values.length, values: values };
  }

  function getColumnSelection(wrap) {
    const col = wrap.dataset.selCol || '';
    if (!col) return { col: '', label: '', count: 0, text: '' };
    const values = [];
    visibleRows(wrap).forEach(function (tr) {
      if (tr.hidden) return;
      const td = tr.querySelector('td.col-sel[data-col="' + col + '"]');
      if (td && td.style.display !== 'none') values.push(copyCellText(td));
    });
    return { col: col, label: columnLabel(wrap, col), count: values.length, text: values.join('\n') };
  }

  /* The ONE shared editor of the grid: an <input> for text and dates and a <select> for Статус, Тип виза and
     Отговорник, both inside the grid wrapper (position: relative) and placed over the cell being changed.
     - text / date: a click on the cell (or Enter / F2 / a typed character on a focused cell) opens the input over
       it. Enter saves and leaves the focus on the cell; Tab / Shift+Tab save and open the next / previous editable
       cell (along the row, then the next row); Escape cancels; clicking away saves.
     - lists: the select is put over the list cell under the pointer (pointerover / pointerdown / touchstart),
       invisible, so the real click or tap lands on it and the native list opens at once; the choice saves at
       once ('change'). From the keyboard (Enter / F2 / a character / Tab) it opens visibly.
     save(td, value) does the saving: it gets the cell, so it does not depend on the editor still being there.
     Only the user's own actions save (Enter, Tab, a click away, a choice from the list). When the PROGRAM hides
     the cell being typed in (the answer to an earlier save moves its row out of the filter or the search), the
     editor closes without saving and dropped(td, text) is told what was typed and not sent. */
  function attachEditor(wrap, cfg, save, dropped) {
    const doc = wrap.ownerDocument;
    const win = doc.defaultView;
    const inp = wrap.querySelector('input.agrid-ed');
    const sel = wrap.querySelector('select.agrid-ed');
    if (!inp || !sel) return null;
    const raf = win.requestAnimationFrame ? win.requestAnimationFrame.bind(win) : function (f) { return win.setTimeout(f, 16); };
    let it = null;          // the cell the input is open over
    let base = '';          // that cell's value as the input holds it: an <input> drops line breaks, so a value is
                            // "unchanged" when the input still shows what it was given, not when it equals the cell
    let st = null;          // { td, kb }: the cell the select is over; kb = opened from the keyboard (visible)
    let filled = '';        // the options now in the select
    let selTd = null;       // the cell the select's options and value belong to (kept for a late 'change')
    let curTd = null;       // the cell carrying the keyboard cursor (.is-cur)
    let queued = false;

    function isCell(el) { return !!(el && el.matches && el.matches('td[data-field]')); }
    function setCur(td) {
      if (curTd && curTd !== td) curTd.classList.remove('is-cur');
      curTd = (td && isCell(td) && shown(td)) ? td : null;
      if (curTd) curTd.classList.add('is-cur');
    }
    function shown(td) {
      if (!td || !td.isConnected || td.style.display === 'none') return false;
      const tr = td.parentNode;
      return !!tr && !tr.hidden && !tr.classList.contains('search-miss') && !tr.classList.contains('filter-miss');
    }
    function place(el, td) {
      const w = wrap.getBoundingClientRect();
      const r = td.getBoundingClientRect();
      el.style.left = (r.left - w.left + wrap.scrollLeft - (wrap.clientLeft || 0)) + 'px';
      el.style.top = (r.top - w.top + wrap.scrollTop - (wrap.clientTop || 0)) + 'px';
      el.style.width = r.width + 'px';
      el.style.height = r.height + 'px';
    }
    function dress(el, td) {
      // „Какво е това?“ and the hover text are the cell's own; the name says which column of which worker (the
      // cells carry no aria-label: a screen reader names them by their value, their column and the row header)
      if (td.dataset.help) el.dataset.help = td.dataset.help;
      el.title = td.title || '';
      const who = td.parentNode.querySelector('td[data-col="name_cyr"] a');
      el.setAttribute('aria-label', columnLabel(wrap, td.dataset.col) + (who ? ' на ' + who.textContent.trim() : ''));
    }
    function focusCell(td) {
      if (!shown(td)) return;
      setCur(td);
      try { td.focus({ preventScroll: true }); } catch (_) { td.focus(); }
    }
    // the part of the grid's window that the sticky header and the frozen №/Име columns of the row do not cover
    function openArea(tr) {
      const w = wrap.getBoundingClientRect();
      const left = w.left + (wrap.clientLeft || 0), top = w.top + (wrap.clientTop || 0);
      const area = { left: left, top: top, right: left + wrap.clientWidth, bottom: top + wrap.clientHeight };
      const th = wrap.querySelector('thead th');                   // the th cells are sticky, the thead is not
      if (th) area.top = Math.max(area.top, th.getBoundingClientRect().bottom);
      Array.prototype.forEach.call(tr.querySelectorAll('td.fz'), function (fz) {
        area.left = Math.max(area.left, fz.getBoundingClientRect().right);
      });
      return area;
    }
    // an editor that opens where it can be seen: its cell first into view and clear of the sticky header and
    // columns (they cover the editor as they cover the cell)
    function reveal(td) {
      if (typeof td.scrollIntoView === 'function') {
        try { td.scrollIntoView({ block: 'nearest', inline: 'nearest' }); } catch (_) { /* older browsers */ }
      }
      if (!wrap.clientWidth || !wrap.clientHeight) return;         // no layout (a DOM without a browser engine)
      const a = openArea(td.parentNode);
      const r = td.getBoundingClientRect();
      if (r.top < a.top) wrap.scrollTop -= a.top - r.top;
      else if (r.bottom > a.bottom) wrap.scrollTop += Math.min(r.bottom - a.bottom, r.top - a.top);
      if (r.left < a.left) wrap.scrollLeft -= a.left - r.left;
      else if (r.right > a.right) wrap.scrollLeft += Math.min(r.right - a.right, r.left - a.left);
    }

    function fill(td) {
      const kind = td.dataset.kind;
      const v = td.dataset.value || '';
      const lists = (cfg && cfg.lists) || {};
      const opts = [];
      if (kind === 'status') {
        const all = lists.status || [];
        all.forEach(function (x) { opts.push([x, x]); });
        if (all.indexOf(v) < 0) opts.push([v, v]);                 // an old status that is not in the list
      } else if (kind === 'visa') {
        const all = lists.visa || [];
        opts.push(['', '—']);
        all.forEach(function (x) { opts.push([x, x]); });
        if (v && all.indexOf(v) < 0) opts.push([v, v]);
      } else {
        let found = false;
        opts.push(['', 'Без отговорник']);
        (lists.users || []).forEach(function (u) {
          const id = String(u.id);
          if (id === v) found = true;
          if (u.active || id === v) opts.push([id, u.name + (u.active ? '' : INACTIVE)]);   // inactive: only where chosen
        });
        if (v && !found) opts.push([v, td.textContent.trim() || v]);
      }
      const sig = JSON.stringify(opts);
      if (sig !== filled) {
        sel.textContent = '';
        opts.forEach(function (o) {
          const op = doc.createElement('option');
          op.value = o[0];
          op.textContent = o[1];
          sel.appendChild(op);
        });
        filled = sig;
      }
      sel.value = v;
      selTd = td;
    }

    // --- the input (text and dates)
    function endInput(commit) {
      if (!it) return;
      const td = it;
      it = null;
      td.classList.remove('ed-on');
      if (win.daDatePick && win.daDatePick.isOpen()) win.daDatePick.close();
      const v = inp.value;
      inp.hidden = true;
      if (commit && v !== base) save(td, v);
    }
    // the PROGRAM hid the cell being typed in (the answer to an earlier save moved its row out of the filter or
    // the search): close without saving - only the user's own actions save - and say what was typed and not sent
    function dropInput() {
      const td = it, typed = inp.value, was = base;
      endInput(false);
      if (typed !== was && dropped) dropped(td, typed);
    }
    function openInput(td, text) {
      if (it && it !== td) endInput(true);
      if (st && (st.kb || doc.activeElement === sel)) endSelect();
      reveal(td);
      setCur(td);
      it = td;
      inp.value = td.dataset.value || '';
      base = inp.value;
      if (text !== undefined) inp.value = text;
      dress(inp, td);
      place(inp, td);
      inp.hidden = false;
      td.classList.add('ed-on');
      if (doc.activeElement !== inp) inp.focus();
      try { inp.setSelectionRange(inp.value.length, inp.value.length); } catch (_) { /* not a text field */ }
      if (td.dataset.kind === 'date' && win.daDatePick) {
        win.daDatePick.open(inp, {
          onPick: function (bgVal) {
            if (it !== td) return;
            inp.value = bgVal;
            endInput(true);
            focusCell(td);
          }
        });
      }
    }

    // --- the select (Статус, Тип виза, Отговорник)
    function endSelect() {
      if (!st) return;
      st.td.classList.remove('ed-on');
      st = null;
      sel.hidden = true;
      sel.classList.remove('ghost');
    }
    function armSelect(td, kb) {
      if (st && st.td !== td) endSelect();
      if (!st) st = { td: td, kb: false };
      if (kb) st.kb = true;
      fill(td);
      dress(sel, td);
      if (kb) reveal(td);
      place(sel, td);
      sel.hidden = false;
      sel.classList.toggle('ghost', !st.kb);
    }
    function openSelect(td) {
      if (it) endInput(true);
      armSelect(td, true);
      sel.focus();
      td.classList.add('ed-on');
    }

    function open(td, text) {
      if (PICK[td.dataset.kind]) openSelect(td);
      else openInput(td, text, true);
    }
    function editableIn(tr) {
      return Array.prototype.filter.call(tr.querySelectorAll('td[data-field]'), shown);
    }
    // Tab / Shift+Tab: the next / previous editable cell that is shown, along the row and then the next row
    function move(td, dir) {
      const tr = td.parentNode;
      let cells = editableIn(tr);
      const i = cells.indexOf(td);
      if (i >= 0 && cells[i + dir]) return open(cells[i + dir]);
      const rows = Array.prototype.slice.call(wrap.querySelectorAll('tr[data-id]'));
      const at = rows.indexOf(tr);
      for (let r = at + dir; at >= 0 && r >= 0 && r < rows.length; r += dir) {
        cells = editableIn(rows[r]);
        if (cells.length) return open(dir > 0 ? cells[0] : cells[cells.length - 1]);
      }
      focusCell(td);
    }

    inp.addEventListener('keydown', function (e) {
      if (!it || e.isComposing) return;
      const td = it;
      if (e.key === 'Enter') { e.preventDefault(); endInput(true); focusCell(td); }
      else if (e.key === 'Escape') { e.preventDefault(); endInput(false); focusCell(td); }
      else if (e.key === 'Tab') { e.preventDefault(); endInput(true); move(td, e.shiftKey ? -1 : 1); }
    });
    inp.addEventListener('input', function () {
      if (it && it.dataset.kind === 'date' && win.daDatePick && win.daDatePick.isOpen()) win.daDatePick.sync();
    });
    inp.addEventListener('blur', function (e) {
      if (win.daDatePick && win.daDatePick.isOpen() && e.relatedTarget && win.daDatePick.contains(e.relatedTarget)) return;
      endInput(true);
    });          // clicking away saves

    // the choice saves at once; a list closed with Enter or Tab may report it after the editor has closed
    function pick() {
      const td = st ? st.td : selTd;
      if (td && td.isConnected && sel.value !== (td.dataset.value || '')) save(td, sel.value);
    }
    sel.addEventListener('change', pick);
    sel.addEventListener('focus', function () { if (st) st.td.classList.add('ed-on'); });
    sel.addEventListener('blur', function () {
      if (!st) return;
      if (st.kb) { endSelect(); return; }
      st.td.classList.remove('ed-on');
      sel.classList.add('ghost');            // stays over its cell, invisible, for the next click
    });
    sel.addEventListener('keydown', function (e) {
      if (!st) return;
      const td = st.td;
      // Escape: nothing more is saved; Enter (left to the open list, if any) and Tab: a choice not saved yet is
      if (e.key === 'Escape') { e.preventDefault(); endSelect(); focusCell(td); }
      else if (e.key === 'Enter') { pick(); endSelect(); focusCell(td); }
      else if (e.key === 'Tab') { e.preventDefault(); pick(); endSelect(); move(td, e.shiftKey ? -1 : 1); }
    });

    // the pointer over a list cell: the select goes over it before the click, so the click opens the list
    function onPointer(e) {
      if (e.target === sel || e.target === inp) return;
      const td = e.target.closest ? e.target.closest('td[data-field]') : null;
      const dragging = e.type === 'pointerover' && e.buttons;       // a column is being selected by dragging
      if (!td || !PICK[td.dataset.kind] || !shown(td) || dragging) {
        if (st && doc.activeElement !== sel) endSelect();
        return;
      }
      if (st && st.td === td) return;
      if (st && doc.activeElement === sel) {
        // the keyboard is in the list: passing over another cell does not take it away, pressing on it does
        if (st.kb && e.type === 'pointerover') return;
        sel.blur();
      }
      armSelect(td, false);
    }
    wrap.addEventListener('pointerover', onPointer);
    wrap.addEventListener('pointerdown', onPointer);
    wrap.addEventListener('touchstart', onPointer, { passive: true });
    wrap.addEventListener('pointerleave', function () { if (st && doc.activeElement !== sel) endSelect(); });

    wrap.addEventListener('click', function (e) {
      if (e.target === sel || e.target === inp || e.shiftKey) return;     // Shift+click marks a part of a column
      const td = e.target.closest ? e.target.closest('td[data-field]') : null;
      if (!td || !shown(td)) return;
      if (PICK[td.dataset.kind]) {
        // the click landed on the cell, not on the list (it was not under the pointer yet): open it here
        if (it) endInput(true);
        armSelect(td, false);
        sel.classList.remove('ghost');
        sel.focus();
        td.classList.add('ed-on');
        if (typeof sel.showPicker === 'function') { try { sel.showPicker(); } catch (_) { /* not allowed here */ } }
      } else {
        openInput(td, undefined, false);
      }
    });

    // track cell cursor when focusing any editable cell
    wrap.addEventListener('focusin', function (e) {
      if (isCell(e.target)) setCur(e.target);
    });

    function visibleRows() {
      return Array.prototype.filter.call(wrap.querySelectorAll('tr[data-id]'), function (tr) {
        return !tr.hidden && !tr.classList.contains('search-miss') && !tr.classList.contains('filter-miss');
      });
    }
    function stepCell(td, key) {
      if (key === 'ArrowLeft' || key === 'ArrowRight') {
        const cells = editableIn(td.parentNode);
        const idx = cells.indexOf(td);
        const next = cells[idx + (key === 'ArrowRight' ? 1 : -1)];
        return next || null;
      }
      if (key === 'ArrowUp' || key === 'ArrowDown') {
        const rows = visibleRows();
        const rIdx = rows.indexOf(td.parentNode);
        const nextRow = rows[rIdx + (key === 'ArrowDown' ? 1 : -1)];
        if (!nextRow) return null;
        const col = td.dataset.col;
        const same = col ? nextRow.querySelector('td[data-field][data-col="' + col + '"]') : null;
        if (same && shown(same)) return same;
        const cells = editableIn(nextRow);
        return cells.length ? cells[0] : null;
      }
      return null;
    }

    // a focused cell: arrows move cursor without opening editor; Enter/F2/printable key opens editor
    wrap.addEventListener('keydown', function (e) {
      const td = e.target;
      if (!isCell(td) || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight' || e.key === 'ArrowUp' || e.key === 'ArrowDown') {
        e.preventDefault();
        const next = stepCell(td, e.key);
        if (next) { reveal(next); focusCell(next); }
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setCur(td);
        return;
      }
      let text;
      if (e.key === 'Enter' || e.key === 'F2') text = undefined;
      else if (e.key && e.key.length === 1) text = e.key;
      else return;
      e.preventDefault();
      open(td, text);
    });

    // the editor follows its cell (scroll, resize, rows that move); a cell that is no longer shown closes it
    function reposition() {
      queued = false;
      if (it) {
        if (shown(it)) {
          place(inp, it);
          if (it.dataset.kind === 'date' && win.daDatePick && win.daDatePick.isOpen()) win.daDatePick.place();
        } else {
          dropInput();
        }
      }
      if (st) { if (shown(st.td)) place(sel, st.td); else endSelect(); }
    }
    function later() {
      if (queued) return;
      queued = true;
      raf(reposition);
    }
    wrap.addEventListener('scroll', later, { passive: true });
    win.addEventListener('resize', later);

    return {
      // the cell an editor element stands for (null for anything else)
      cellOf: function (el) { return el === inp ? it : (el === sel && st ? st.td : null); },
      // after a save of `td`: the select shows the value the cell has now; the editor follows the moved row
      refresh: function (td) {
        if (st && st.td === td) {
          if (doc.activeElement !== sel) fill(td);
          else if (sel.value !== (td.dataset.value || '')) sel.value = td.dataset.value || '';
        }
        later();
      },
      reposition: later,
      close: function () { endInput(true); endSelect(); }
    };
  }

  // --- Stage 6: row density switch (da-sched-density: comfortable | compact)
  function attachDensity(wrap, btn, opts) {
    if (!wrap || !btn) return null;
    const doc = wrap.ownerDocument;
    const win = doc.defaultView;
    const key = (opts && opts.key) || 'da-sched-density';
    const onToggle = opts && opts.onToggle;
    function read() {
      try { return win.localStorage.getItem(key) === 'compact' ? 'compact' : 'comfortable'; }
      catch (_) { return 'comfortable'; }
    }
    function write(mode) {
      try { win.localStorage.setItem(key, mode); } catch (_) {}
    }
    function applyMode(mode, persist) {
      const compact = mode === 'compact';
      const val = compact ? 'compact' : 'comfortable';
      wrap.setAttribute('data-density', val);
      if (doc.body) doc.body.setAttribute('data-density', val);
      btn.setAttribute('aria-pressed', String(compact));
      btn.textContent = compact ? 'Компактна' : 'Стандартна';
      if (persist) write(val);
      if (onToggle) onToggle(val);
    }
    applyMode(read(), false);
    btn.addEventListener('click', function () {
      const next = wrap.getAttribute('data-density') === 'compact' ? 'comfortable' : 'compact';
      applyMode(next, true);
    });
    return { set: function (m) { applyMode(m, true); }, get: function () { return wrap.getAttribute('data-density') || 'comfortable'; } };
  }

  // --- Stage 6: active-filter chips strip (URL query filters + client-side #grid-search)
  function renderChips(host, opts) {
    if (!host) return [];
    const doc = host.ownerDocument;
    const win = doc.defaultView;
    const searchInput = opts && opts.searchInput;
    const onNavigate = (opts && opts.onNavigate) || function (url) { win.location.href = url; };
    const url = new URL((opts && opts.href) || win.location.href, 'http://localhost');
    const params = url.searchParams;
    const chips = [];

    const empLabels = (opts && opts.empLabels) || {};
    const userLabels = (opts && opts.userLabels) || {};
    const delayLabels = { red: 'само червени', orange: 'само оранжеви' };

    params.getAll('employer').forEach(function (eid) {
      if (!eid) return;
      chips.push({ key: 'employer', val: eid, label: 'Работодател', text: empLabels[eid] || ('№' + eid) });
    });
    const visa = params.get('visa');
    if (visa) chips.push({ key: 'visa', val: visa, label: 'Тип виза', text: visa });
    const status = params.get('status');
    if (status) chips.push({ key: 'status', val: status, label: 'Статус', text: status });
    const delay = params.get('delay');
    if (delay) chips.push({ key: 'delay', val: delay, label: 'Забавяне', text: delayLabels[delay] || delay });
    const assigned = params.get('assigned');
    if (assigned) {
      chips.push({
        key: 'assigned',
        val: assigned,
        label: 'Отговорник',
        text: assigned === '-' ? 'Без отговорник' : (userLabels[assigned] || assigned)
      });
    }
    const q = searchInput ? searchInput.value.trim() : '';
    if (q) chips.push({ key: 'search', val: q, label: 'Търсене', text: q });

    host.textContent = '';
    if (!chips.length) {
      host.hidden = true;
      return chips;
    }
    host.hidden = false;

    chips.forEach(function (ch) {
      const btn = doc.createElement('button');
      btn.type = 'button';
      btn.className = 'chip';
      btn.dataset.filterKey = ch.key;
      btn.dataset.filterVal = ch.val;
      btn.dataset.help = 'chip';
      btn.title = 'Премахва филтъра „' + ch.label + ': ' + ch.text + '“';
      btn.setAttribute('aria-label', 'Премахни филтър ' + ch.label + ': ' + ch.text);

      const kSpan = doc.createElement('span');
      kSpan.className = 'chip-k';
      kSpan.textContent = ch.label + ':';
      const vSpan = doc.createElement('span');
      vSpan.className = 'chip-v';
      vSpan.textContent = ch.text;
      const xSpan = doc.createElement('span');
      xSpan.className = 'chip-x';
      xSpan.setAttribute('aria-hidden', 'true');
      xSpan.textContent = '×';

      btn.appendChild(kSpan);
      btn.appendChild(vSpan);
      btn.appendChild(xSpan);

      btn.addEventListener('click', function () {
        if (ch.key === 'search') {
          if (searchInput) {
            searchInput.value = '';
            searchInput.dispatchEvent(new win.Event('input', { bubbles: true }));
          }
          return;
        }
        const next = new URL(url.toString());
        if (ch.key === 'employer') {
          const rest = next.searchParams.getAll('employer').filter(function (v) { return v !== ch.val; });
          next.searchParams.delete('employer');
          rest.forEach(function (v) { next.searchParams.append('employer', v); });
        } else {
          next.searchParams.delete(ch.key);
        }
        onNavigate(next.pathname + next.search);
      });
      host.appendChild(btn);
    });

    if (chips.length > 1) {
      const clr = doc.createElement('button');
      clr.type = 'button';
      clr.className = 'btn link chips-clear';
      clr.dataset.help = 'chips-clear';
      clr.title = 'Маха всички активни филтри и търсенето';
      clr.textContent = 'Изчисти всички';
      clr.addEventListener('click', function () {
        if (searchInput && searchInput.value) {
          searchInput.value = '';
          searchInput.dispatchEvent(new win.Event('input', { bubbles: true }));
        }
        const hasUrlFilters = ['employer', 'visa', 'status', 'delay', 'assigned'].some(function (k) { return params.has(k); });
        if (hasUrlFilters) {
          const next = new URL(url.toString());
          ['employer', 'visa', 'status', 'delay', 'assigned'].forEach(function (k) { next.searchParams.delete(k); });
          onNavigate(next.pathname + next.search);
        }
      });
      host.appendChild(clr);
    }
    return chips;
  }

  return {
    attachEditor: attachEditor,
    attachDensity: attachDensity,
    renderChips: renderChips,
    setCellValue: setCellValue,
    cellValue: cellValue,
    cellText: cellText,
    copyCellText: copyCellText,
    rowText: rowText,
    apply: apply,
    regroup: regroup,
    commitValue: commitValue,
    revertValue: revertValue,
    styleChip: styleChip,
    visibleRowIds: visibleRowIds,
    selectColumn: selectColumn,
    selectColumnRange: selectColumnRange,
    clearColumnSelection: clearColumnSelection,
    getColumnSelection: getColumnSelection
  };
})();
