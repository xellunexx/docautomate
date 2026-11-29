/* Справки (График): searching the grid.
   A row is matched on what the user SEES in it: the text of plain cells, the value typed in a field
   (Контакт, Входящ номер, the dates) and the chosen option of a list (Статус, Тип виза, Отговорник) -
   not the other options of the list, which every row carries. Group headings stay visible while one of
   their rows matches. */
window.agridSearch = (function () {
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
      const hit = !q || rowText(tr).includes(q);
      tr.classList.toggle('search-miss', !hit);
      if (hit) shown += 1;
    });
    wrap.querySelectorAll('tbody.grp').forEach(function (body) {
      const head = body.querySelector('.grp-head');
      if (head) head.classList.toggle('search-miss', !!q && !body.querySelector('tr[data-id]:not(.search-miss)'));
    });
    return shown;
  }
  return { cellText: cellText, rowText: rowText, apply: apply };
})();
