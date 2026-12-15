(function () {
  function byId(id) { return document.getElementById(id); }

  function updateCount() {
    var checks = document.querySelectorAll('.comm-row-check');
    var selected = 0;
    for (var i = 0; i < checks.length; i++) {
      if (checks[i].checked && !checks[i].disabled) selected++;
    }
    var badge = byId('comm-selected-count');
    if (badge) badge.textContent = String(selected);
    var btn = byId('comm-send-btn');
    if (btn && btn.dataset.mailReady === '1') {
      btn.disabled = selected === 0;
    }
  }

  function selectedIds() {
    var out = [];
    var checks = document.querySelectorAll('.comm-row-check');
    for (var i = 0; i < checks.length; i++) {
      if (checks[i].checked && !checks[i].disabled) out.push(checks[i].value);
    }
    return out;
  }

  function setAll(val) {
    var checks = document.querySelectorAll('.comm-row-check');
    for (var i = 0; i < checks.length; i++) {
      if (!checks[i].disabled) checks[i].checked = val;
    }
    var master = byId('comm-select-all');
    if (master) master.checked = val;
    updateCount();
  }

  document.addEventListener('DOMContentLoaded', function () {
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
        updateCount();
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
