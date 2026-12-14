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

  // 3. Conditional Driving Licence photo upload when Yes is selected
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
})();
