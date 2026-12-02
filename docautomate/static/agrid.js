/* Справки (График): searching, live re-grouping, sorting, filtering and error revert of the grid.
   A row is matched on what the user SEES in it: the text of plain cells, the value typed in a field
   (Контакт, Входящ номер, the dates) and the chosen option of a list (Статус, Тип виза, Отговорник) -
   not the other options of the list, which every row carries. Group headings stay visible while one of
   their rows matches. When a cell changes inline, the row moves to its group and sorted place at once;
   if the server rejects the change, the control reverts to its previous value. */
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

  function syncSelectOptions(sel) {
    if (!sel || sel.tagName !== 'SELECT') return;
    Array.from(sel.options).forEach(function (opt) {
      const on = opt.value === sel.value;
      opt.selected = on;
      if (on) opt.setAttribute('selected', '');
      else opt.removeAttribute('selected');
    });
  }

  function remember(wrap) {
    wrap.querySelectorAll('.cell').forEach(function (el) {
      syncSelectOptions(el);
      el.dataset.prev = el.value;
    });
  }

  function commitValue(el, val) {
    if (val !== undefined && val !== null) el.value = String(val);
    syncSelectOptions(el);
    if (el.tagName === 'INPUT') el.defaultValue = el.value;
    el.dataset.prev = el.value;
  }

  function revertValue(el, fallback) {
    const prev = fallback !== undefined ? String(fallback ?? '') : (el.dataset.prev !== undefined ? el.dataset.prev : (el.defaultValue || ''));
    el.value = prev;
    syncSelectOptions(el);
    el.dataset.prev = el.value;
  }

  function cellText(td) {
    const sel = td.querySelector('select');
    if (sel) return sel.selectedOptions.length ? sel.selectedOptions[0].text : '';
    const inp = td.querySelector('input');
    if (inp) return inp.value;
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
    const sel = tr.querySelector('select[data-field="status"]');
    return sel ? sel.value : '';
  }

  function rowVisa(tr) {
    const sel = tr.querySelector('select[data-field="visa_type"]');
    return sel ? sel.value : '';
  }

  function rowDelay(tr) {
    const tag = tr.querySelector('[data-out="delay"] .tag');
    if (!tag) return '';
    if (tag.classList.contains('delay-red')) return 'red';
    if (tag.classList.contains('delay-orange')) return 'orange';
    return '';
  }

  function rowAssignedId(tr) {
    const sel = tr.querySelector('select[data-field="assigned_user_id"]');
    return sel ? sel.value : '';
  }

  function rowAssignedName(tr) {
    const sel = tr.querySelector('select[data-field="assigned_user_id"]');
    if (!sel || !sel.selectedOptions.length) return 'Без отговорник';
    return sel.selectedOptions[0].text.replace(/\s*\(неактивен\)$/, '').trim() || 'Без отговорник';
  }

  function rowEmployer(tr) {
    const td = tr.querySelector('td[data-col="employer"]');
    return td ? td.textContent.trim() : '';
  }

  function rowContact(tr) {
    const inp = tr.querySelector('input[data-field="contact"]');
    return inp ? inp.value.trim() : '';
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
    const inp = tr.querySelector('input[data-field="' + sortCol + '"]');
    if (inp) return isoDate(inp.value);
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
    const sel = td.querySelector('select');
    if (sel) {
      if (!sel.value) return '';
      return sel.selectedOptions.length ? sel.selectedOptions[0].text.trim() : '';
    }
    const inp = td.querySelector('input');
    if (inp) return inp.value.trim();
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

  return {
    cellText: cellText,
    copyCellText: copyCellText,
    rowText: rowText,
    apply: apply,
    regroup: regroup,
    remember: remember,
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
