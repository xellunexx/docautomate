(function () {
  "use strict";
  var form = document.querySelector("[data-intake-form]");
  if (!form) return;

  // 1. Dynamic repeatable '+' employers (Section 4)
  var jobsWrap = form.querySelector("[data-jobs-list]");
  var addBtn = form.querySelector("[data-add-job]");
  var tpl = form.querySelector("[data-job-tpl]");
  if (jobsWrap && addBtn && tpl) {
    var syncIndexes = function () {
      var cards = jobsWrap.querySelectorAll("[data-job-card]");
      cards.forEach(function (card, idx) {
        var num = card.querySelector("[data-job-num]");
        if (num) num.textContent = "#" + (idx + 1);
        var chk = card.querySelector("input[name='job_still']");
        if (chk) chk.value = String(idx);
        var rm = card.querySelector("[data-remove-job]");
        if (rm) rm.hidden = cards.length <= 1;
      });
    };
    addBtn.addEventListener("click", function () {
      var frag = tpl.content.cloneNode(true);
      jobsWrap.appendChild(frag);
      syncIndexes();
    });
    jobsWrap.addEventListener("click", function (ev) {
      var btn = ev.target.closest("[data-remove-job]");
      if (!btn) return;
      var card = btn.closest("[data-job-card]");
      if (card && jobsWrap.querySelectorAll("[data-job-card]").length > 1) {
        card.remove();
        syncIndexes();
      }
    });
    syncIndexes();
  }

  // 2. Highlight/filter Section 6 skills dynamically based on selected Section 1 positions
  var posBoxes = Array.prototype.slice.call(form.querySelectorAll("input[name='positions']"));
  var skillGroups = Array.prototype.slice.call(form.querySelectorAll("[data-skill-pos]"));
  var syncSkills = function () {
    var picked = new Set(posBoxes.filter(function (b) { return b.checked; }).map(function (b) { return b.value; }));
    skillGroups.forEach(function (grp) {
      var pos = grp.getAttribute("data-skill-pos");
      grp.classList.toggle("is-relevant", picked.size === 0 || picked.has(pos));
      grp.hidden = picked.size > 0 && !picked.has(pos);
    });
  };
  posBoxes.forEach(function (b) { b.addEventListener("change", syncSkills); });
  syncSkills();

  // 3. Conditional Driving Licence front/back uploads when Yes is selected
  var licRadios = Array.prototype.slice.call(form.querySelectorAll("input[name='driving_licence']"));
  var licWrap = form.querySelector("[data-licence-upload]");
  var syncLicence = function () {
    if (!licWrap) return;
    var yes = licRadios.some(function (r) { return r.checked && r.value === "yes"; });
    licWrap.hidden = !yes;
    var inputs = licWrap.querySelectorAll("input");
    inputs.forEach(function (inp) { inp.disabled = !yes; });
  };
  licRadios.forEach(function (r) { r.addEventListener("change", syncLicence); });
  syncLicence();

  // 4. Section 3 Courses: Yes/No + repeatable '+' course/certificate cards
  var crsRadios = Array.prototype.slice.call(form.querySelectorAll("input[name='has_courses']"));
  var crsWrap = form.querySelector("[data-courses-wrap]");
  var crsList = form.querySelector("[data-courses-list]");
  var addCrsBtn = form.querySelector("[data-add-course]");
  var crsTpl = form.querySelector("[data-course-tpl]");
  var syncCourses = function () {
    if (!crsWrap) return;
    var yes = crsRadios.some(function (r) { return r.checked && r.value === "yes"; });
    crsWrap.hidden = !yes;
    crsWrap.querySelectorAll("input, button").forEach(function (el) {
      el.disabled = !yes;
    });
    if (crsList) {
      var cards = crsList.querySelectorAll("[data-course-card]");
      cards.forEach(function (card, idx) {
        var num = card.querySelector("[data-course-num]");
        if (num) num.textContent = "#" + (idx + 1);
        var rm = card.querySelector("[data-remove-course]");
        if (rm) rm.hidden = cards.length <= 1;
      });
    }
  };
  if (crsList && addCrsBtn && crsTpl) {
    addCrsBtn.addEventListener("click", function () {
      var yes = form.querySelector("input[name='has_courses'][value='yes']");
      // the first '+' answers Yes and opens the card that is already there
      if (yes.checked) crsList.appendChild(crsTpl.content.cloneNode(true));
      yes.checked = true;
      syncCourses();
    });
    crsList.addEventListener("click", function (ev) {
      var btn = ev.target.closest("[data-remove-course]");
      if (!btn) return;
      var card = btn.closest("[data-course-card]");
      if (card && crsList.querySelectorAll("[data-course-card]").length > 1) {
        card.remove();
        syncCourses();
      }
    });
  }
  crsRadios.forEach(function (r) { r.addEventListener("change", syncCourses); });
  syncCourses();

  // Section 3 Education: '+' adds one more school, Remove deletes it
  var eduList = form.querySelector("[data-edu-list]");
  form.querySelector("[data-add-edu]").addEventListener("click", function () {
    eduList.appendChild(form.querySelector("[data-edu-tpl]").content.cloneNode(true));
  });
  eduList.addEventListener("click", function (ev) {
    var btn = ev.target.closest("[data-remove-edu]");
    if (btn) btn.closest("[data-edu-card]").remove();
  });

  // 5. Block years after current maxYear (2026) on Education & Work experience
  var maxYear = parseInt(form.getAttribute("data-max-year") || String(new Date().getFullYear()), 10);
  function parseYm(raw) {
    var s = (raw || "").trim();
    if (!s) return { empty: true };
    var m = s.match(/^(\d{4})$/);
    if (m) return { y: parseInt(m[1], 10), m: 0 };
    m = s.match(/^(\d{1,2})[./-](\d{4})$/);
    if (m) return { m: parseInt(m[1], 10), y: parseInt(m[2], 10) };
    m = s.match(/^(\d{4})[./-](\d{1,2})$/);
    if (m) return { y: parseInt(m[1], 10), m: parseInt(m[2], 10) };
    return { bad: true };
  }
  function checkYearInput(inp) {
    if (!inp || inp.disabled) { if (inp) inp.setCustomValidity(""); return true; }
    var v = parseYm(inp.value);
    if (v.empty) { inp.setCustomValidity(""); return true; }
    if (v.bad || (v.m && (v.m < 1 || v.m > 12))) {
      inp.setCustomValidity("Use YYYY or MM/YYYY format.");
      return false;
    }
    if (v.y < 1950 || v.y > maxYear) {
      inp.setCustomValidity("Year cannot be after " + maxYear + ".");
      return false;
    }
    inp.setCustomValidity("");
    return true;
  }
  function checkAllDates() {
    var ok = true;
    form.querySelectorAll("[data-year-field]").forEach(function (inp) {
      if (!checkYearInput(inp)) ok = false;
    });
    form.querySelectorAll("[data-job-card]").forEach(function (card) {
      var frEl = card.querySelector("input[name='job_from']");
      var toEl = card.querySelector("input[name='job_to']");
      var stEl = card.querySelector("input[name='job_still']");
      if (stEl && stEl.checked) { if (toEl) toEl.setCustomValidity(""); return; }
      if (!checkYearInput(frEl) || !checkYearInput(toEl)) return;
      var fr = parseYm(frEl ? frEl.value : ""), to = parseYm(toEl ? toEl.value : "");
      if (!fr.empty && !to.empty && toEl) {
        var fKey = fr.y * 100 + (fr.m || 1), tKey = to.y * 100 + (to.m || 12);
        if (fKey > tKey) {
          toEl.setCustomValidity("'To' date cannot be earlier than 'From' date.");
          ok = false;
        }
      }
    });
    return ok;
  }
  form.addEventListener("input", function (ev) {
    if (ev.target && ev.target.hasAttribute("data-year-field")) checkAllDates();
  });
  form.addEventListener("change", function (ev) {
    if (ev.target && ev.target.name === "job_still") checkAllDates();
  });
  form.addEventListener("submit", function (ev) {
    if (!checkAllDates()) {
      ev.preventDefault();
      form.reportValidity();
    }
  });
})();
