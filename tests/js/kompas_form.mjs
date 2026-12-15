// Компас Stage 7 (Карта на работник): form.js per-form dirty tracking, sticky .savebar state,
// one-click revert (with dependent select sync), MRZ sync, and beforeunload guard. Exit code 0 = all good.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(process.env.JSDOM_FROM || import.meta.url);
const { JSDOM } = require('jsdom');

const formJs = readFileSync(process.env.KOMPAS_FORM_JS, 'utf8');

const HTML = `<!doctype html><html lang="bg"><body>
  <form id="cand-form" data-savebar-form>
    <input id="f-name_lat" name="name_lat" value="IVAN IVANOV">
    <input id="f-passport_no" name="passport_no" value="AA123456">
    <select id="f-employer_id" name="employer_id">
      <option value="1" selected>Фирма 1</option>
      <option value="2">Фирма 2</option>
    </select>
    <select id="f-position_id" name="position_id">
      <option value="10" selected>Готвач</option>
      <option value="20">Сервитьор</option>
    </select>
    <input type="checkbox" id="f-dup" name="passport_dup_ok" value="1">
    <input type="hidden" name="hidden_token" value="keep">
    <div class="savebar" data-state="clean">
      <span class="savebar-msg">Записано</span>
      <div class="savebar-acts">
        <button type="button" class="btn savebar-revert" disabled>Откажи промените</button>
        <button type="submit" class="btn primary">Запиши работника</button>
      </div>
    </div>
  </form>

  <form id="sched-form" data-savebar-form>
    <select id="s-status" name="status">
      <option value="Нов" selected>Нов</option>
      <option value="Подаден Миграция">Подаден Миграция</option>
    </select>
    <input id="s-filed_date" name="filed_date" value="10.05.2026" placeholder="дд.мм.гггг">
    <div class="savebar" data-state="clean">
      <span class="savebar-msg">Записано</span>
      <div class="savebar-acts">
        <button type="button" class="btn savebar-revert" disabled>Откажи промените</button>
        <button type="submit" class="btn primary">Запиши графика</button>
      </div>
    </div>
  </form>
</body></html>`;

const dom = new JSDOM(HTML, { runScripts: 'outside-only', url: 'http://localhost/candidates/1' });
const w = dom.window, d = w.document;
let bad = 0;
function check(name, ok, detail) { if (!ok) { bad++; console.log('FAIL ' + name + (detail ? ': ' + detail : '')); } }

w.eval(formJs);

const candForm = d.getElementById('cand-form');
const schedForm = d.getElementById('sched-form');
const candBar = candForm.querySelector('.savebar');
const candMsg = candForm.querySelector('.savebar-msg');
const candRevert = candForm.querySelector('.savebar-revert');
const schedBar = schedForm.querySelector('.savebar');
const schedMsg = schedForm.querySelector('.savebar-msg');
const schedRevert = schedForm.querySelector('.savebar-revert');

const nameLat = d.getElementById('f-name_lat');
const passNo = d.getElementById('f-passport_no');
const empSel = d.getElementById('f-employer_id');
const posSel = d.getElementById('f-position_id');
const statusSel = d.getElementById('s-status');

// 1. Initial clean state
check('daForm exposed', !!w.daForm && typeof w.daForm.attach === 'function' && typeof w.daForm.sync === 'function'
  && typeof w.daForm.revert === 'function' && typeof w.daForm.isDirty === 'function');
check('cand-form starts clean', !candBar.classList.contains('is-dirty') && candBar.dataset.state === 'clean'
  && candMsg.textContent === 'Записано' && candRevert.disabled === true && !w.daForm.isDirty(candForm));
check('sched-form starts clean', !schedBar.classList.contains('is-dirty') && schedBar.dataset.state === 'clean'
  && schedMsg.textContent === 'Записано' && schedRevert.disabled === true && !w.daForm.isDirty(schedForm));
check('global isDirty false initially', !w.daForm.isDirty());

// 2. Editing one field in cand-form marks only cand-form dirty (1 незаписана промяна)
nameLat.value = 'PETAR PETROV';
nameLat.dispatchEvent(new w.Event('input', { bubbles: true }));
check('cand-form dirty with 1 change', candBar.classList.contains('is-dirty') && candBar.dataset.state === 'dirty'
  && candMsg.textContent === '1 незаписана промяна' && candRevert.disabled === false && w.daForm.isDirty(candForm));
check('sched-form remains clean when cand-form edited', !schedBar.classList.contains('is-dirty')
  && schedMsg.textContent === 'Записано' && schedRevert.disabled === true && !w.daForm.isDirty(schedForm));

// 3. Editing a second field in cand-form updates count to 2 незаписани промени
empSel.value = '2';
empSel.dispatchEvent(new w.Event('change', { bubbles: true }));
check('cand-form dirty with 2 changes', candMsg.textContent === '2 незаписани промени' && candBar.dataset.dirtyCount === '2');

// 4. Editing sched-form is tracked independently
statusSel.value = 'Подаден Миграция';
statusSel.dispatchEvent(new w.Event('change', { bubbles: true }));
check('sched-form dirty independently', schedBar.classList.contains('is-dirty') && schedMsg.textContent === '1 незаписана промяна'
  && w.daForm.isDirty(schedForm));
check('cand-form still has 2 changes', candMsg.textContent === '2 незаписани промени');

// 5. Clicking revert on cand-form restores values, dispatches change on #f-employer_id, clears .from-mrz, and leaves sched-form dirty
let empChangeFired = 0;
empSel.addEventListener('change', function () { empChangeFired++; });
nameLat.classList.add('from-mrz');
posSel.value = '20';
candRevert.click();
check('revert restores cand-form values', nameLat.value === 'IVAN IVANOV' && empSel.value === '1' && posSel.value === '10');
check('revert dispatches change on #f-employer_id', empChangeFired === 1, 'empChangeFired=' + empChangeFired);
check('revert removes .from-mrz highlight', !nameLat.classList.contains('from-mrz'));
check('cand-form clean after revert', !candBar.classList.contains('is-dirty') && candMsg.textContent === 'Записано'
  && candRevert.disabled === true && !w.daForm.isDirty(candForm));
check('sched-form still dirty after cand-form revert', schedBar.classList.contains('is-dirty') && w.daForm.isDirty(schedForm));

// Revert sched-form too
schedRevert.click();
check('sched-form clean after revert', !schedBar.classList.contains('is-dirty') && statusSel.value === 'Нов' && !w.daForm.isDirty());

// 6. Programmatic update (MRZ apply) + daForm.sync marks form dirty
passNo.value = 'ZZ999999';
passNo.classList.add('from-mrz');
const syncedCount = w.daForm.sync(candForm);
check('daForm.sync detects programmatic MRZ change', syncedCount === 1 && candBar.classList.contains('is-dirty')
  && candMsg.textContent === '1 незаписана промяна');

// 7. beforeunload guard warns when dirty, disarms on submit
const evDirty = new w.Event('beforeunload', { cancelable: true });
w.dispatchEvent(evDirty);
check('beforeunload prevents unload when dirty', evDirty.defaultPrevented === true);

candForm.addEventListener('submit', function (e) { e.preventDefault(); });
candForm.dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));
const evAfterSubmit = new w.Event('beforeunload', { cancelable: true });
w.dispatchEvent(evAfterSubmit);
check('beforeunload allows unload after form submit', evAfterSubmit.defaultPrevented === false);

if (bad) { console.log(bad + ' failed'); process.exit(1); }
console.log('all passed');
