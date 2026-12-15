(function () {
  function byId(id) { return document.getElementById(id); }

  var pickedMap = {};

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }

  function rowCheckboxes() {
    return document.querySelectorAll('.comm-row-check');
  }

  function findRowCheck(idStr) {
    var checks = rowCheckboxes();
    for (var i = 0; i < checks.length; i++) {
      if (checks[i].value === idStr) return checks[i];
    }
    return null;
  }

  function updateCount() {
    var seen = {};
    var checks = rowCheckboxes();
    for (var i = 0; i < checks.length; i++) {
      if (checks[i].checked && !checks[i].disabled) seen[checks[i].value] = true;
    }
    Object.keys(pickedMap).forEach(function (k) {
      if (pickedMap[k] && pickedMap[k].valid_email) seen[k] = true;
    });
    var selected = Object.keys(seen).length;
    var badge = byId('comm-selected-count');
    if (badge) badge.textContent = String(selected);
    var btn = byId('comm-send-btn');
    if (btn && btn.dataset.mailReady === '1') {
      btn.disabled = selected === 0;
    }
  }

  function selectedIds() {
    var out = [];
    var seen = {};
    var checks = rowCheckboxes();
    for (var i = 0; i < checks.length; i++) {
      if (checks[i].checked && !checks[i].disabled && !seen[checks[i].value]) {
        seen[checks[i].value] = true;
        out.push(checks[i].value);
      }
    }
    Object.keys(pickedMap).forEach(function (k) {
      if (pickedMap[k] && pickedMap[k].valid_email && !seen[k]) {
        seen[k] = true;
        out.push(k);
      }
    });
    return out;
  }

  function renderPickedTray() {
    var tray = byId('comm-picked-tray');
    if (!tray) return;
    tray.innerHTML = '';
    var keys = Object.keys(pickedMap);
    if (!keys.length) {
      tray.hidden = true;
      updateCount();
      return;
    }
    tray.hidden = false;
    var head = el('div', 'comm-picked-head', 'Избрани от бързото търсене (' + keys.length + '):');
    tray.appendChild(head);
    var list = el('div', 'comm-picked-list');
    keys.forEach(function (k) {
      var item = pickedMap[k];
      var card = el('div', 'comm-picked-card');
      var main = el('div', 'comm-picked-main');

      var top = el('div', 'comm-ac-top');
      var link = el('a', 'comm-ac-name', item.display_name || ('#' + k));
      link.href = item.profile_url || '#';
      link.target = '_blank';
      link.rel = 'noopener';
      top.appendChild(link);
      if (item.name_cyr && item.name_cyr !== item.display_name) {
        top.appendChild(el('span', 'comm-ac-sub', item.name_cyr));
      }
      if (item.ref_no) {
        top.appendChild(el('span', 'comm-ac-sub', '№ ' + item.ref_no));
      }
      if (item.status) {
        top.appendChild(el('span', 'tag', item.status));
      } else if (typeof item.worker_count === 'number') {
        top.appendChild(el('span', 'tag', item.worker_count + ' раб. · ' + (item.case_count || 0) + ' сл.'));
      }
      main.appendChild(top);

      var meta = el('div', 'comm-ac-meta');
      var emailTag = el('span', item.valid_email ? 'comm-ac-email ok' : (item.email ? 'tag warn' : 'comm-ac-email miss'),
        item.valid_email ? item.valid_email : (item.email ? ('невалиден: ' + item.email) : 'няма имейл'));
      meta.appendChild(emailTag);
      var parts = [];
      if (item.country_name) parts.push('Държава: ' + item.country_name);
      if (item.employer_name) parts.push('Работодател: ' + item.employer_name);
      if (item.position_title) parts.push('Длъжност: ' + item.position_title);
      if (item.visa_type) parts.push('Виза: ' + item.visa_type);
      if (item.passport_no) parts.push('Паспорт: ' + item.passport_no);
      if (item.eik) parts.push('ЕИК: ' + item.eik);
      if (item.rep_name) parts.push('МОЛ: ' + item.rep_name);
      if (item.phone) parts.push('Тел: ' + item.phone);
      if (parts.length) meta.appendChild(el('span', '', parts.join(' · ')));
      main.appendChild(meta);

      var rm = el('button', 'comm-picked-rm', '×');
      rm.type = 'button';
      rm.title = 'Премахни от избора';
      rm.setAttribute('aria-label', 'Премахни ' + (item.display_name || k));
      rm.addEventListener('click', function () {
        delete pickedMap[k];
        var chk = findRowCheck(k);
        if (chk) chk.checked = false;
        renderPickedTray();
      });

      card.appendChild(main);
      card.appendChild(rm);
      list.appendChild(card);
    });
    tray.appendChild(list);
    updateCount();
  }

  function setAll(val) {
    var checks = rowCheckboxes();
    for (var i = 0; i < checks.length; i++) {
      if (!checks[i].disabled) checks[i].checked = val;
    }
    var master = byId('comm-select-all');
    if (master) master.checked = val;
    if (!val) {
      pickedMap = {};
      renderPickedTray();
    } else {
      updateCount();
    }
  }

  function initAutocomplete() {
    var wrap = document.querySelector('.comm-ac');
    var input = byId('comm-q');
    var menu = byId('comm-ac-menu');
    if (!wrap || !input || !menu) return;

    var suggestUrl = wrap.dataset.suggestUrl || '/communications/suggest';
    var audience = wrap.dataset.audience || 'workers';
    var items = [];
    var total = 0;
    var activeIdx = -1;
    var timer = null;
    var ctrl = null;

    function closeMenu() {
      menu.hidden = true;
      input.setAttribute('aria-expanded', 'false');
      activeIdx = -1;
    }

    function pickItem(item) {
      var idStr = String(item.id);
      pickedMap[idStr] = item;
      var chk = findRowCheck(idStr);
      if (chk) {
        if (!chk.disabled) chk.checked = true;
        var tr = chk.closest('tr');
        if (tr) {
          tr.classList.remove('comm-row-hit');
          void tr.offsetWidth;
          tr.classList.add('comm-row-hit');
        }
      }
      renderPickedTray();
      input.value = '';
      items = [];
      total = 0;
      closeMenu();
      input.focus();
    }

    function setActive(idx) {
      var nodes = menu.querySelectorAll('.comm-ac-item');
      for (var i = 0; i < nodes.length; i++) {
          nodes[i].classList.toggle('active', i === idx);
      }
      activeIdx = idx;
      if (idx >= 0 && nodes[idx] && nodes[idx].scrollIntoView) {
        nodes[idx].scrollIntoView({ block: 'nearest' });
      }
    }

    function renderMenu(q) {
      menu.innerHTML = '';
      if (!items.length) {
        var empty = el('div', 'comm-ac-empty', 'Няма съвпадения за „' + q + '“');
        menu.appendChild(empty);
        menu.hidden = false;
        input.setAttribute('aria-expanded', 'true');
        return;
      }

      items.forEach(function (item, idx) {
        var rowBtn = el('button', 'comm-ac-item');
        rowBtn.type = 'button';
        rowBtn.setAttribute('role', 'option');

        var top = el('div', 'comm-ac-top');
        top.appendChild(el('span', 'comm-ac-name', item.display_name || ('#' + item.id)));
        if (item.name_cyr && item.name_cyr !== item.display_name) {
          top.appendChild(el('span', 'comm-ac-sub', item.name_cyr));
        }
        if (item.ref_no) {
          top.appendChild(el('span', 'comm-ac-sub', '№ ' + item.ref_no));
        }
        if (item.status) {
          top.appendChild(el('span', 'tag', item.status));
        } else if (typeof item.worker_count === 'number') {
          top.appendChild(el('span', 'tag', item.worker_count + ' раб. · ' + (item.case_count || 0) + ' сл.'));
        }
        rowBtn.appendChild(top);

        var meta = el('div', 'comm-ac-meta');
        var emailBadge = el('span', item.valid_email ? 'comm-ac-email ok' : (item.email ? 'tag warn' : 'comm-ac-email miss'),
          item.valid_email ? item.valid_email : (item.email ? ('невалиден: ' + item.email) : 'няма имейл'));
        meta.appendChild(emailBadge);
        var extras = [];
        if (item.country_name) extras.push(item.country_name);
        if (item.employer_name) extras.push(item.employer_name);
        if (item.visa_type) extras.push(item.visa_type);
        if (item.passport_no) extras.push(item.passport_no);
        if (item.eik) extras.push('ЕИК ' + item.eik);
        if (item.rep_name) extras.push(item.rep_name);
        if (item.phone) extras.push(item.phone);
        if (extras.length) meta.appendChild(el('span', '', extras.join(' · ')));
        rowBtn.appendChild(meta);

        rowBtn.addEventListener('mousedown', function (e) {
          e.preventDefault();
          pickItem(item);
        });
        rowBtn.addEventListener('mousemove', function () {
          if (activeIdx !== idx) setActive(idx);
        });
        menu.appendChild(rowBtn);
      });

      if (total > items.length) {
        menu.appendChild(el('div', 'comm-ac-foot', 'Показани ' + items.length + ' от ' + total + ' съвпадения — допишете за по-точно търсене'));
      }
      menu.hidden = false;
      input.setAttribute('aria-expanded', 'true');
      activeIdx = -1;
    }

    function runSuggest(q) {
      if (ctrl) ctrl.abort();
      if (!q) {
        items = [];
        total = 0;
        closeMenu();
        return;
      }
      ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
      var url = suggestUrl + '?audience=' + encodeURIComponent(audience) + '&q=' + encodeURIComponent(q);
      fetch(url, ctrl ? { signal: ctrl.signal } : {})
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (input.value.trim() !== q) return;
          items = Array.isArray(data.items) ? data.items : [];
          total = data.total || items.length;
          renderMenu(q);
        })
        .catch(function (err) {
          if (err && err.name === 'AbortError') return;
        });
    }

    input.addEventListener('input', function () {
      var q = input.value.trim();
      clearTimeout(timer);
      if (!q) {
        items = [];
        total = 0;
        closeMenu();
        return;
      }
      timer = setTimeout(function () { runSuggest(q); }, 140);
    });

    input.addEventListener('focus', function () {
      var q = input.value.trim();
      if (q && items.length) {
        menu.hidden = false;
        input.setAttribute('aria-expanded', 'true');
      } else if (q) {
        runSuggest(q);
      }
    });

    input.addEventListener('keydown', function (e) {
      if (menu.hidden) return;
      if (e.key === 'ArrowDown') {
        if (!items.length) return;
        e.preventDefault();
        setActive((activeIdx + 1) % items.length);
      } else if (e.key === 'ArrowUp') {
        if (!items.length) return;
        e.preventDefault();
        setActive(activeIdx <= 0 ? items.length - 1 : activeIdx - 1);
      } else if (e.key === 'Enter' && activeIdx >= 0 && items[activeIdx]) {
        e.preventDefault();
        pickItem(items[activeIdx]);
      } else if (e.key === 'Escape') {
        closeMenu();
      }
    });

    document.addEventListener('click', function (e) {
      if (!wrap.contains(e.target)) closeMenu();
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    initAutocomplete();

    var master = byId('comm-select-all');
    if (master) {
      master.addEventListener('change', function () { setAll(master.checked); });
    }
    var pickAll = byId('comm-pick-all');
    if (pickAll) pickAll.addEventListener('click', function () { setAll(true); });
    var pickNone = byId('comm-pick-none');
    if (pickNone) pickNone.addEventListener('click', function () { setAll(false); });

    document.addEventListener('change', function (e) {
      if (e.target && e.target.classList && e.target.classList.contains('comm-row-check')) {
        if (!e.target.checked && pickedMap[e.target.value]) {
          delete pickedMap[e.target.value];
          renderPickedTray();
        } else {
          updateCount();
        }
      }
    });

    var tplSel = byId('comm-template-pick');
    var subjEl = byId('comm-subject');
    var bodyEl = byId('comm-body');
    var tplHidden = byId('comm-template-id');
    if (tplSel && subjEl && bodyEl) {
      tplSel.addEventListener('change', function () {
        var opt = tplSel.options[tplSel.selectedIndex];
        if (!opt || !opt.value) {
          if (tplHidden) tplHidden.value = '';
          return;
        }
        if (tplHidden) tplHidden.value = opt.value;
        if (opt.dataset.subject) subjEl.value = opt.dataset.subject;
        if (opt.dataset.body) bodyEl.value = opt.dataset.body;
      });
    }

    var chips = document.querySelectorAll('.comm-var-chip');
    for (var i = 0; i < chips.length; i++) {
      chips[i].addEventListener('click', function () {
        if (!bodyEl) return;
        var token = this.dataset.token || '';
        var start = bodyEl.selectionStart || 0;
        var end = bodyEl.selectionEnd || 0;
        bodyEl.value = bodyEl.value.slice(0, start) + token + bodyEl.value.slice(end);
        bodyEl.focus();
        bodyEl.selectionStart = bodyEl.selectionEnd = start + token.length;
      });
    }

    var form = byId('comm-send-form');
    if (form) {
      form.addEventListener('submit', function () {
        var container = byId('comm-hidden-ids');
        if (!container) return;
        container.innerHTML = '';
        var ids = selectedIds();
        for (var j = 0; j < ids.length; j++) {
          var inp = document.createElement('input');
          inp.type = 'hidden';
          inp.name = 'recipient_ids';
          inp.value = ids[j];
          container.appendChild(inp);
        }
      });
    }

    var prevBtn = byId('comm-preview-btn');
    var prevBox = byId('comm-preview-box');
    if (prevBtn && prevBox && form) {
      prevBtn.addEventListener('click', function () {
        var fd = new FormData();
        fd.append('audience', form.querySelector('input[name="audience"]').value);
        fd.append('subject', subjEl ? subjEl.value : '');
        fd.append('body', bodyEl ? bodyEl.value : '');
        var forceEl = byId('comm-force-resend');
        if (forceEl && forceEl.checked) fd.append('force_resend', '1');
        var ids = selectedIds();
        for (var k = 0; k < ids.length; k++) fd.append('recipient_ids', ids[k]);

        fetch('/communications/preview', { method: 'POST', body: fd })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            var meta = 'Избрани: ' + data.selected + ' | С валиден имейл: ' + data.sendable;
            if (data.duplicates_24h > 0) {
              meta += ' | Повторни за 24 ч.: ' + data.duplicates_24h;
            }
            byId('comm-preview-meta').textContent = meta;
            byId('comm-preview-subj').textContent = data.subject || '';
            byId('comm-preview-frame').srcdoc = data.html || '';
            prevBox.hidden = false;
          })
          .catch(function () {
            byId('comm-preview-meta').textContent = 'Грешка при зареждане на прегледа.';
            prevBox.hidden = false;
          });
      });
    }

    var editBtns = document.querySelectorAll('.comm-tpl-edit');
    for (var m = 0; m < editBtns.length; m++) {
      editBtns[m].addEventListener('click', function () {
        var idEl = byId('tpl-id');
        var nameEl = byId('tpl-name');
        var audEl = byId('tpl-audience');
        var sEl = byId('tpl-subject');
        var bEl = byId('tpl-body');
        if (idEl) idEl.value = this.dataset.id || '';
        if (nameEl) nameEl.value = this.dataset.name || '';
        if (audEl) audEl.value = this.dataset.audience || 'all';
        if (sEl) sEl.value = this.dataset.subject || '';
        if (bEl) bEl.value = this.dataset.body || '';
        if (nameEl) nameEl.focus();
      });
    }

    var campEl = byId('comm-campaign-live');
    if (campEl) {
      var cid = campEl.dataset.cid;
      var st = campEl.dataset.status;
      if (cid && (st === 'queued' || st === 'sending')) {
        var timer = setInterval(function () {
          fetch('/communications/' + cid + '/status')
            .then(function (r) { return r.json(); })
            .then(function (d) {
              var sNode = byId('comm-live-stats');
              if (sNode) {
                sNode.textContent = 'Изпратени: ' + d.sent + ' / ' + d.total + ' | Неуспешни: ' + d.failed + ' | Пропуснати: ' + d.skipped;
              }
              if (d.status !== 'queued' && d.status !== 'sending') {
                clearInterval(timer);
                location.reload();
              }
            })
            .catch(function () { clearInterval(timer); });
        }, 2500);
      }
    }

    updateCount();
  });
})();
