/* Компас Stage 7: per-form dirty tracking, sticky .savebar state, one-click revert,
   and beforeunload unsaved-changes guard (disarmed cleanly on submit). */
(function () {
  'use strict';

  var attached = [];
  var unloadBound = false;

  function isTrackable(el) {
    if (!el || !el.name) return false;
    var tag = (el.tagName || '').toUpperCase();
    if (tag !== 'INPUT' && tag !== 'SELECT' && tag !== 'TEXTAREA') return false;
    if (tag === 'INPUT') {
      var t = (el.type || '').toLowerCase();
      if (t === 'hidden' || t === 'submit' || t === 'button' || t === 'reset' || t === 'image') return false;
    }
    return true;
  }

  function readValue(el) {
    var tag = (el.tagName || '').toUpperCase();
    if (tag === 'INPUT') {
      var t = (el.type || '').toLowerCase();
      if (t === 'checkbox' || t === 'radio') return el.checked ? '1' : '0';
      if (t === 'file') {
        if (el.files && el.files.length) {
          var names = [];
          for (var i = 0; i < el.files.length; i++) {
            names.push(el.files[i].name + ':' + el.files[i].size);
          }
          return names.join('|');
        }
        return el.value || '';
      }
    }
    return el.value == null ? '' : String(el.value);
  }

  function writeValue(el, val) {
    var tag = (el.tagName || '').toUpperCase();
    if (tag === 'INPUT') {
      var t = (el.type || '').toLowerCase();
      if (t === 'checkbox' || t === 'radio') {
        el.checked = val === '1';
        return;
      }
      if (t === 'file') {
        try { el.value = ''; } catch (e) { /* browsers ignore non-empty file assignment */ }
        return;
      }
    }
    el.value = val;
  }

  function collectFields(form) {
    var nodes = form.querySelectorAll('input, select, textarea');
    var out = [];
    for (var i = 0; i < nodes.length; i++) {
      if (isTrackable(nodes[i])) out.push(nodes[i]);
    }
    return out;
  }

  function findEntry(form) {
    for (var i = 0; i < attached.length; i++) {
      if (attached[i].form === form) return attached[i];
    }
    return null;
  }

  function formatStatus(count) {
    if (count <= 0) return 'Записано';
    if (count === 1) return '1 незаписана промяна';
    return count + ' незаписани промени';
  }

  function countDirty(entry) {
    var n = 0;
    for (var i = 0; i < entry.fields.length; i++) {
      var el = entry.fields[i];
      if (readValue(el) !== entry.initial[i]) n++;
    }
    return n;
  }

  function updateBar(entry) {
    var count = countDirty(entry);
    var dirty = count > 0;
    entry.dirtyCount = count;
    if (entry.bar) {
      entry.bar.classList.toggle('is-dirty', dirty);
      entry.bar.dataset.state = dirty ? 'dirty' : 'clean';
      entry.bar.dataset.dirtyCount = String(count);
    }
    if (entry.msg) {
      entry.msg.textContent = formatStatus(count);
    }
    if (entry.revertBtn) {
      entry.revertBtn.disabled = !dirty;
    }
    return count;
  }

  function snapshot(entry) {
    entry.fields = collectFields(entry.form);
    entry.initial = entry.fields.map(readValue);
    entry.submitting = false;
    return updateBar(entry);
  }

  function bindBeforeUnload() {
    if (unloadBound) return;
    unloadBound = true;
    window.addEventListener('beforeunload', function (e) {
      for (var i = 0; i < attached.length; i++) {
        var entry = attached[i];
        if (!entry.submitting && countDirty(entry) > 0) {
          e.preventDefault();
          e.returnValue = '';
          return '';
        }
      }
      return undefined;
    });
  }

  function attach(form) {
    if (!form) return null;
    var existing = findEntry(form);
    if (existing) {
      updateBar(existing);
      return existing;
    }
    var bar = form.querySelector('.savebar');
    var entry = {
      form: form,
      fields: [],
      initial: [],
      bar: bar,
      msg: bar ? bar.querySelector('.savebar-msg') : null,
      revertBtn: bar ? bar.querySelector('.savebar-revert') : null,
      dirtyCount: 0,
      submitting: false
    };
    attached.push(entry);
    snapshot(entry);
    bindBeforeUnload();

    function onEdit() {
      entry.submitting = false;
      updateBar(entry);
    }
    form.addEventListener('input', onEdit);
    form.addEventListener('change', onEdit);
    form.addEventListener('submit', function () {
      entry.submitting = true;
    });

    if (entry.revertBtn) {
      entry.revertBtn.addEventListener('click', function () {
        revert(form);
      });
    }
    return entry;
  }

  function sync(form) {
    var entry = findEntry(form);
    if (!entry) return 0;
    return updateBar(entry);
  }

  function revert(form) {
    var entry = findEntry(form);
    if (!entry) return 0;
    var empEl = form.querySelector('#f-employer_id');
    // Restore employer select first if present, then re-sync dependent lists before restoring dependent selects
    if (empEl) {
      var empIdx = entry.fields.indexOf(empEl);
      if (empIdx >= 0) {
        writeValue(empEl, entry.initial[empIdx]);
        empEl.classList.remove('from-mrz');
        empEl.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }
    for (var i = 0; i < entry.fields.length; i++) {
      var el = entry.fields[i];
      if (el === empEl) continue;
      writeValue(el, entry.initial[i]);
      el.classList.remove('from-mrz');
    }
    entry.submitting = false;
    return updateBar(entry);
  }

  function isDirty(form) {
    if (form) {
      var entry = findEntry(form);
      return entry ? countDirty(entry) > 0 : false;
    }
    for (var i = 0; i < attached.length; i++) {
      if (!attached[i].submitting && countDirty(attached[i]) > 0) return true;
    }
    return false;
  }

  function initAll() {
    var forms = document.querySelectorAll('form[data-savebar-form]');
    for (var i = 0; i < forms.length; i++) {
      attach(forms[i]);
    }
  }

  window.daForm = {
    attach: attach,
    sync: sync,
    revert: revert,
    isDirty: isDirty
  };

  initAll();
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initAll);
  }
})();
