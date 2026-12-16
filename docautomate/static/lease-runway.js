/* The employer portal's „Работници“ page, view „Карти“: the runway.
 *
 * The server renders the whole page (cards, filters as a GET form, links to the profile). This script only adds:
 * the podium physics (perspective neighbours, drag with momentum, keys), instant filtering, the „Избран екип“
 * tray, the side dossier and one reservation panel (the same POST /rezervacia as the profile page).
 * The filter repeats lease_portal._matches() rule for rule. When the page arrived already filtered (`partial`),
 * the script cannot widen it, so a filter change submits the form as before.
 * No inline script (the portal's CSP is script-src 'self'); data comes from <script type="application/json">.
 */
(function () {
  "use strict";
  var root = document.querySelector("[data-rw]");
  var dataEl = document.getElementById("lp-rw-data");
  if (!root || !dataEl) return;
  document.documentElement.classList.add("lp-js");

  var D = JSON.parse(dataEl.textContent || "{}");
  var cards = {};
  (D.cards || []).forEach(function (c) { cards[c.id] = c; });
  var RM = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function $(s, el) { return (el || root).querySelector(s); }
  function $$(s, el) { return Array.prototype.slice.call((el || root).querySelectorAll(s)); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = text;
    return e;
  }
  function pad2(n) { return (n < 10 ? "0" : "") + n; }
  function rating(v) { return v ? v.toFixed(1).replace(".", ",") : ""; }

  var stage = $("[data-rw-stage]"), track = $("[data-rw-track]"), echo = $("[data-rw-echo]");
  var form = $("[data-rw-filters]"), ticksEl = $("[data-rw-ticks]"), posEl = $("[data-rw-pos]");
  var cells = $$("[data-rw-cell]", track);
  var active = cells.length ? +cells[0].getAttribute("data-id") : null;

  /* ------------------------------------------------------------------ geometry */
  function shown() { return cells.filter(function (c) { return !c.hidden; }); }
  function centreOf(c) { return c.offsetLeft + c.offsetWidth / 2; }
  function nearest() {
    var mid = track.scrollLeft + track.clientWidth / 2, best = null, bd = Infinity;
    shown().forEach(function (c) { var d = Math.abs(centreOf(c) - mid); if (d < bd) { bd = d; best = c; } });
    return best;
  }
  function go(cell, instant) {
    if (!cell) return;
    track.scrollTo({ left: centreOf(cell) - track.clientWidth / 2, behavior: instant || RM ? "auto" : "smooth" });
  }
  function step(dir) {
    var list = shown(), i = list.findIndex(function (c) { return +c.getAttribute("data-id") === active; });
    var next = list[Math.max(0, Math.min(list.length - 1, (i < 0 ? 0 : i) + dir))];
    go(next);
    return next;
  }

  var raf = 0;
  function paint() {
    raf = 0;
    var list = shown(), mid = track.scrollLeft + track.clientWidth / 2;
    var unit = (list[0] ? list[0].offsetWidth : 480) + parseFloat(getComputedStyle(track).columnGap || 28);
    list.forEach(function (c) {
      var d = (centreOf(c) - mid) / unit, a = Math.min(Math.abs(d), 2.2);
      if (RM) { c.style.transform = ""; c.style.opacity = ""; return; }
      c.style.transform = "perspective(1400px) rotateY(" + (-Math.max(-1.6, Math.min(1.6, d)) * 11).toFixed(2) +
        "deg) scale(" + (1 - Math.min(a, 1.4) * 0.1).toFixed(3) + ")";
      c.style.opacity = (1 - Math.min(a, 1.8) * 0.28).toFixed(3);
    });
    var n = nearest();
    if (n && +n.getAttribute("data-id") !== active) setActive(n);
    else if (n) syncRuler();
  }
  function schedule() { if (!raf) raf = requestAnimationFrame(paint); }

  function setActive(cell) {
    active = +cell.getAttribute("data-id");
    cells.forEach(function (c) { c.classList.toggle("is-active", c === cell); });
    var name = cards[active] ? cards[active].name : "";
    if (echo && echo.textContent !== name) {
      if (RM) echo.textContent = name;
      else {
        echo.classList.add("out");
        clearTimeout(setActive.t);
        setActive.t = setTimeout(function () { echo.textContent = name; echo.classList.remove("out"); }, 160);
      }
    }
    syncRuler();
    if (typeof fitSoon === "function") fitSoon();
  }

  function buildRuler() {
    if (!ticksEl) return;
    ticksEl.textContent = "";
    var list = shown();
    ticksEl.style.setProperty("--n", list.length);
    list.forEach(function (c) {
      var t = el("i");
      t.setAttribute("data-id", c.getAttribute("data-id"));
      t.addEventListener("click", function () { go(c); });
      ticksEl.appendChild(t);
    });
    syncRuler();
  }
  function syncRuler() {
    var list = shown(), i = list.findIndex(function (c) { return +c.getAttribute("data-id") === active; });
    if (ticksEl) $$("i", ticksEl).forEach(function (t, k) {
      t.classList.toggle("is-active", k === i);
      t.classList.toggle("is-near", Math.abs(k - i) === 1);
    });
    if (posEl) posEl.textContent = list.length ? pad2(i + 1) + " / " + pad2(list.length) : "";
    var prev = $('[data-rw-nav="prev"]'), next = $('[data-rw-nav="next"]');
    if (prev) prev.setAttribute("aria-disabled", String(i <= 0));
    if (next) next.setAttribute("aria-disabled", String(i >= list.length - 1));
  }

  /* the stage fills the rest of the first screen, never less than the active card needs */
  var fitT = 0;
  function fit() {
    if (!stage || !cells.length) return;
    var a = cells.filter(function (c) { return c.classList.contains("is-active") && !c.hidden; })[0];
    var rulerH = parseFloat(getComputedStyle(stage).getPropertyValue("--rulerH")) || 46;
    var need = (a ? a.offsetHeight : 0) + rulerH + 24;
    var avail = window.innerHeight - (stage.getBoundingClientRect().top + window.scrollY) - 8;
    var h = Math.max(need, Math.min(690, Math.max(avail, 460)));
    var cur = parseFloat(stage.style.getPropertyValue("--stageH")) || 0;
    if (Math.abs(h - cur) > 2) stage.style.setProperty("--stageH", Math.round(h) + "px");
  }
  function fitSoon() { clearTimeout(fitT); fitT = setTimeout(function () { fit(); schedule(); clearTray(); }, 360); }

  track.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("resize", function () { fit(); schedule(); });
  $$("[data-rw-nav]").forEach(function (b) {
    b.addEventListener("click", function () { step(b.getAttribute("data-rw-nav") === "next" ? 1 : -1); });
  });

  /* keys: arrows move, Enter opens the dossier, Esc closes the top layer */
  track.addEventListener("keydown", function (e) {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault(); step(e.key === "ArrowRight" ? 1 : -1);
    } else if (e.key === "Enter" && e.target === track && active !== null) {
      e.preventDefault(); openDossier(active);
    }
  });

  /* mouse drag with momentum; touch and trackpads use the native scroll */
  var drag = null, glideRaf = 0, suppressClick = false;
  function stopGlide() { cancelAnimationFrame(glideRaf); glideRaf = 0; }
  track.addEventListener("pointerdown", function (e) {
    if (e.pointerType !== "mouse" || e.button !== 0) return;
    stopGlide();
    drag = { x: e.clientX, s: track.scrollLeft, moved: false, lx: e.clientX, lt: performance.now(), v: 0, id: e.pointerId };
  });
  track.addEventListener("pointermove", function (e) {
    if (!drag || e.pointerId !== drag.id) return;
    var dx = e.clientX - drag.x;
    if (!drag.moved && Math.abs(dx) > 6) {
      drag.moved = true; track.classList.add("dragging");
      try { track.setPointerCapture(e.pointerId); } catch (err) { /* capture is optional */ }
    }
    if (!drag.moved) return;
    var now = performance.now(), dt = Math.max(1, now - drag.lt);
    drag.v = 0.8 * ((drag.lx - e.clientX) / dt) + 0.2 * drag.v;
    drag.lx = e.clientX; drag.lt = now;
    track.scrollLeft = drag.s - dx;
  });
  function endDrag(e) {
    if (!drag || (e && e.pointerId !== drag.id)) return;
    var d = drag; drag = null;
    if (!d.moved) return;
    suppressClick = true;
    setTimeout(function () { suppressClick = false; }, 0);
    var v = d.v * 16;
    if (RM || Math.abs(v) < 1) { track.classList.remove("dragging"); go(nearest()); return; }
    (function glide() {
      track.scrollLeft += v; v *= 0.92;
      if (Math.abs(v) > 0.6) glideRaf = requestAnimationFrame(glide);
      else { track.classList.remove("dragging"); go(nearest()); }
    })();
  }
  track.addEventListener("pointerup", endDrag);
  track.addEventListener("pointercancel", endDrag);

  /* a click on a neighbour brings it to the centre instead of following its links */
  track.addEventListener("click", function (e) {
    if (suppressClick) { e.preventDefault(); e.stopPropagation(); return; }
    var cell = e.target.closest("[data-rw-cell]");
    if (!cell) return;
    /* „which card is in the centre“ is read from the geometry now: `active` follows the scroll one frame later */
    if (cell !== nearest()) { e.preventDefault(); go(cell); return; }
    if (+cell.getAttribute("data-id") !== active) setActive(cell);
    var id = active;
    if (e.target.closest("[data-rw-peek]")) { e.preventDefault(); openDossier(id); }
    else if (e.target.closest("[data-rw-reserve]")) { e.preventDefault(); openForm([id]); }
    else if (e.target.closest("[data-rw-team]")) { e.preventDefault(); toggleTeam(id); }
  }, true);

  /* ------------------------------------------------------------------ filters */
  var F = {
    q: $("[data-rw-q]"), status: $("[data-rw-status]"), by: $("[data-rw-by]"), rated: $("[data-rw-rated]"),
    prof: $("[data-rw-prof-input]")
  };
  function state() {
    return { q: (F.q ? F.q.value : "").trim().toLowerCase(), prof: F.prof ? F.prof.value : "",
             status: F.status ? F.status.value : "", by: F.by ? F.by.value : "", rated: !!(F.rated && F.rated.checked) };
  }
  /* lease_portal._matches(), rule for rule */
  function matches(c, f, by) {
    if (f.q && c.name.toLowerCase().indexOf(f.q) < 0 && c.profession.toLowerCase().indexOf(f.q) < 0) return false;
    if (f.prof && c.profession !== f.prof) return false;
    if (f.status === "soon" && !c.soon) return false;
    if (f.status === "working" && c.status_key !== "working" && c.status_key !== "planned") return false;
    if (f.status && f.status !== "soon" && f.status !== "working" && c.status_key !== f.status) return false;
    if (by && (!c.can_start || c.can_start > by)) return false;   /* lease_portal._can_start() */
    if (f.rated && !(c.rating && c.rating >= 4)) return false;
    return true;
  }
  function apply() {
    var f = state();
    if (D.partial) { form.submit(); return; }
    var before = {};
    shown().forEach(function (c) { before[c.getAttribute("data-id")] = true; });
    var n = 0;
    cells.forEach(function (c) {
      var ok = matches(cards[c.getAttribute("data-id")], f, f.by);
      c.hidden = !ok;
      if (ok) {
        n++;
        if (!before[c.getAttribute("data-id")] && !RM) {
          c.classList.remove("entering"); void c.offsetWidth; c.classList.add("entering");
        }
      }
    });
    var shownEl = $("[data-rw-shown]");
    if (shownEl) shownEl.textContent = n;
    stage.classList.toggle("is-empty", n === 0);
    $("[data-rw-empty]").hidden = n !== 0;
    (D.stops || []).forEach(function (s) {
      var a = $('[data-rw-stop="' + s.key + '"]');
      if (!a) return;
      var cnt = 0;
      Object.keys(cards).forEach(function (id) { if (matches(cards[id], f, s.by)) cnt++; });
      a.querySelector("[data-rw-stop-count]").textContent = cnt;
    });
    markStop(f.by);
    $$("[data-rw-prof]").forEach(function (a) { a.setAttribute("aria-current", String(a.getAttribute("data-rw-prof") === f.prof)); });
    buildRuler();
    var first = shown()[0];
    var keep = cells.filter(function (c) { return !c.hidden && +c.getAttribute("data-id") === active; })[0];
    if (keep || first) { setActive(keep || first); go(keep || first, true); }
    schedule();
    syncUrl(f);
  }
  function markStop(by) {
    var scale = $("[data-rw-scale]"), idx = -1;
    (D.stops || []).forEach(function (s, i) { if (idx < 0 && s.by === by) idx = i; });
    if (scale) {
      scale.classList.toggle("is-custom", idx < 0);
      if (idx >= 0) scale.style.setProperty("--i", idx);
    }
    $$("[data-rw-stop]").forEach(function (a, i) { a.setAttribute("aria-current", String(i === idx)); });
  }
  function syncUrl(f) {
    var p = new URLSearchParams();
    if (f.q) p.set("q", f.q);
    if (f.status) p.set("status", f.status);
    if (f.prof) p.set("prof", f.prof);
    if (f.by) p.set("by", f.by);
    if (f.rated) p.set("rated", "4");
    var url = location.pathname + (p.toString() ? "?" + p.toString() : "");
    try { history.replaceState(null, "", url); } catch (err) { /* a sandboxed frame may refuse */ }
    var back = document.querySelector('[data-rw-form] input[name="back"]');
    if (back) back.value = url;
    /* „Карти“ / „Таблица“ keep the filters the page shows now */
    $$("[data-rw-view]").forEach(function (a) {
      var v = new URLSearchParams(p.toString());
      v.set("view", a.getAttribute("data-rw-view"));
      a.setAttribute("href", location.pathname + "?" + v.toString());
    });
  }
  if (form) {
    form.addEventListener("submit", function (e) { if (!D.partial) { e.preventDefault(); apply(); } });
    if (F.q) {
      var qt = 0;
      F.q.addEventListener("input", function () { if (D.partial) return; clearTimeout(qt); qt = setTimeout(apply, 120); });
    }
    [F.status, F.by, F.rated].forEach(function (x) { if (x) x.addEventListener("change", apply); });
    $$("[data-rw-stop]").forEach(function (a) {
      a.addEventListener("click", function (e) {
        if (D.partial) return;
        e.preventDefault(); F.by.value = a.getAttribute("data-by"); apply();
      });
    });
    $$("[data-rw-prof]").forEach(function (a) {
      a.addEventListener("click", function (e) {
        if (D.partial) return;
        e.preventDefault(); F.prof.value = a.getAttribute("data-rw-prof"); apply();
      });
    });
  }
  var reset = $("[data-rw-reset]");
  if (reset) reset.addEventListener("click", function (e) {
    if (D.partial) return;
    e.preventDefault();
    if (F.q) F.q.value = "";
    if (F.status) F.status.value = "";
    if (F.by) F.by.value = "";
    if (F.rated) F.rated.checked = false;
    if (F.prof) F.prof.value = "";
    apply();
  });

  /* ------------------------------------------------------------------ team */
  var TEAM_KEY = "lp-rw-team:" + location.pathname;
  var team = [];
  try { team = JSON.parse(sessionStorage.getItem(TEAM_KEY) || "[]"); } catch (err) { team = []; }
  if (!Array.isArray(team)) team = [];
  /* a member is done only when the server holds him for you (D.mine: your pending reservations); a refused one
     stays in the team, so a refusal never silently empties it */
  var mine = D.mine || [];
  if (team.some(function (m) { return mine.indexOf(m.id) >= 0; })) {
    team = team.filter(function (m) { return mine.indexOf(m.id) < 0; });
    try { sessionStorage.setItem(TEAM_KEY, JSON.stringify(team)); } catch (err) { /* private mode */ }
  }
  var tray = $("[data-rw-tray]");
  function inTeam(id) { return team.some(function (m) { return m.id === id; }); }
  function toggleTeam(id) {
    /* taking a member out needs no card: a team kept in the tab may hold a worker this page no longer shows or
       no longer offers (R3V-LEASING-2); only adding one needs his card */
    if (inTeam(id)) { team = team.filter(function (m) { return m.id !== id; }); saveTeam(); return; }
    var c = cards[id];
    if (!c || !c.reservable || D.preview) return;
    team.push({ id: c.id, name: c.name, initials: c.initials, profession: c.profession, free_from: c.free_from,
                can_start: c.can_start, busy: c.busy || [] });   /* busy: REV-LEASING-2, see busyOf */
    saveTeam();
  }
  function saveTeam() {
    try { sessionStorage.setItem(TEAM_KEY, JSON.stringify(team)); } catch (err) { /* private mode */ }
    renderTeam();
  }
  function renderTeam() {
    cells.forEach(function (c) {
      var on = inTeam(+c.getAttribute("data-id"));
      c.classList.toggle("in-team", on);
      var b = c.querySelector("[data-rw-team]");
      if (b) {
        b.hidden = false;
        b.setAttribute("aria-pressed", String(on));
        b.querySelector(".tl").textContent = on ? "Махни от екипа" : "Добави в екипа";
      }
    });
    var db = document.querySelector("[data-d-team]");
    if (db && openId !== null) setTeamBtn(db, inTeam(openId));
    if (!tray) return;
    tray.hidden = team.length === 0;
    document.body.classList.toggle("lp-rw-has-tray", team.length > 0);
    var minis = $("[data-t-minis]", tray);
    minis.textContent = "";
    team.slice(0, 4).forEach(function (m) { minis.appendChild(el("span", "", m.initials)); });
    if (team.length > 4) minis.appendChild(el("span", "more", "+" + (team.length - 4)));
    $("[data-t-label]", tray).textContent = "Избран екип · " + team.length;
    clearTray();
  }
  /* the tray is fixed at the bottom of the screen: never let it cover the centred card's buttons. The page has
     room below for this while the tray is shown (body.lp-rw-has-tray), so scroll just enough. */
  function clearTray() {
    if (!tray || tray.hidden) return;
    var a = cells.filter(function (c) { return c.classList.contains("is-active") && !c.hidden; })[0];
    var acts = a && a.querySelector(".lp-rw-acts");
    if (!acts) return;
    var trayTop = window.innerHeight - (parseFloat(getComputedStyle(tray).bottom) || 0) - tray.offsetHeight;
    var over = acts.getBoundingClientRect().bottom + 12 - trayTop;   /* the tray's resting place, not mid-animation */
    if (over > 0) window.scrollBy({ top: Math.ceil(over), behavior: RM ? "auto" : "smooth" });
  }
  function setTeamBtn(b, on) {
    b.setAttribute("aria-pressed", String(on));
    b.querySelector(".tl").textContent = on ? "Махни от екипа" : "Добави в екипа";
  }
  if (tray) {
    $("[data-t-clear]", tray).addEventListener("click", function () { team = []; saveTeam(); });
    $("[data-t-reserve]", tray).addEventListener("click", function () {
      openForm(team.map(function (m) { return m.id; }));
    });
  }

  /* ------------------------------------------------------------------ layers: dossier and form */
  var scrim = $("[data-rw-scrim]"), drawer = $("[data-rw-drawer]"), panel = $("[data-rw-form]");
  var openId = null, returnFocus = null;
  function layerOpen(x) { return x && x.getAttribute("data-open") === "true"; }
  function showScrim() { if (scrim) scrim.hidden = !(layerOpen(drawer) || layerOpen(panel)); }
  function open(x) {
    if (!layerOpen(drawer) && !layerOpen(panel)) returnFocus = document.activeElement;
    x.setAttribute("data-open", "true");
    showScrim();
    setTimeout(function () { var f = x.querySelector("[data-rw-close], [data-rw-fclose]"); (f || x).focus(); }, 30);
  }
  function close(x) {
    if (!layerOpen(x)) return;
    x.setAttribute("data-open", "false");
    if (x === drawer) openId = null;
    showScrim();
    if (!layerOpen(drawer) && !layerOpen(panel) && returnFocus && returnFocus.focus) returnFocus.focus();
  }

  function fact(dl, label, value, wide) {
    if (!value) return;
    var d = el("div", wide ? "wide" : "");
    d.appendChild(el("dt", "", label));
    d.appendChild(el("dd", "", value));
    dl.appendChild(d);
  }
  function openDossier(id) {
    var c = cards[id];
    if (!c || !drawer) return;
    openId = id;
    $("[data-d-geo]", drawer).textContent = [c.country, c.born].filter(Boolean).join(" · ");
    $("[data-d-name]", drawer).textContent = c.name;
    $("[data-d-prof]", drawer).textContent = c.profession || "—";
    var body = $("[data-d-body]", drawer);
    body.textContent = "";
    var st = el("p", "lp-rw-stline" + (c.reservable ? "" : " off") + (c.status_key === "free" ? " free" : ""));
    st.appendChild(el("span", "lp-rw-dot"));
    st.appendChild(el("span", "", c.status_label));
    body.appendChild(st);
    body.appendChild(el("p", "lp-rw-stsub", c.avail));
    var s1 = el("div", "lp-rw-sec"), dl = el("dl", "lp-rw-facts");
    s1.appendChild(el("h3", "", "Данни"));
    fact(dl, "Опит", c.experience, true);
    fact(dl, "Езици", c.languages, true);
    fact(dl, c.status_key === "preparing" ? "Пристига" : "В България от",
         c.status_key === "preparing" ? (c.arrival ? "~" + c.arrival : "датата предстои") : c.in_bg_since);
    fact(dl, "Документи до", c.docs_valid_to);
    fact(dl, "Оценка", c.rating ? rating(c.rating) + " · от " + c.employers_rated + " работодател" + (c.employers_rated === 1 ? "" : "и") : "още без оценка");
    s1.appendChild(dl);
    var price = D.prices && D.prices[c.profession];
    if (price) {
      var pr = el("div", "lp-rw-price");
      pr.appendChild(el("span", "", D.preview ? "Цена по оферта" : "Цена по договора"));
      pr.appendChild(el("b", "", price + " евро/час без ДДС"));
      s1.appendChild(pr);
    }
    body.appendChild(s1);
    var s2 = el("div", "lp-rw-sec");
    s2.appendChild(el("h3", "", "Работил в България"));
    if (c.previous && c.previous.length) {
      var ul = el("ul", "lp-rw-tl");
      c.previous.forEach(function (h) {
        var li = el("li");
        li.appendChild(el("div", "per", [h.period, h.hours ? h.hours + " ч." : ""].filter(Boolean).join(" · ")));
        var ti = el("div", "ti", h.who);
        if (h.position) ti.appendChild(el("span", "", " · " + h.position));
        li.appendChild(ti);
        if (h.stars || h.comment) {
          var cm = el("div", "cm");
          if (h.stars) cm.appendChild(el("b", "", h.stars + "/5"));
          if (h.comment) cm.appendChild(document.createTextNode("„" + h.comment + "“"));
          li.appendChild(cm);
        }
        ul.appendChild(li);
      });
      s2.appendChild(ul);
    } else s2.appendChild(el("p", "lp-rw-none", c.first_in_bg ? "Първо назначение в България." : "Няма история за показване." ));
    body.appendChild(s2);
    body.scrollTop = 0;
    var full = $("[data-d-full]", drawer);
    if (full) full.href = c.url;
    var rb = $("[data-d-reserve]", drawer), tb = $("[data-d-team]", drawer);
    if (rb) { rb.hidden = !c.reservable; rb.textContent = c.reserve_label; }
    if (tb) { tb.hidden = !c.reservable; setTeamBtn(tb, inTeam(id)); }
    open(drawer);
  }
  if (drawer) {
    $("[data-rw-close]", drawer).addEventListener("click", function () { close(drawer); });
    var drb = $("[data-d-reserve]", drawer), dtb = $("[data-d-team]", drawer);
    if (drb) drb.addEventListener("click", function () { if (openId !== null) openForm([openId]); });
    if (dtb) dtb.addEventListener("click", function () { if (openId !== null) toggleTeam(openId); });
  }

  /* ---- the form's default period (lease_status.first_fit / free_until / longest_fit, lease_portal.form_defaults):
     dates are "yyyy-mm-dd" strings, compared as text and counted in UTC */
  function isoDay(s) { var p = s.split("-"); return new Date(Date.UTC(+p[0], +p[1] - 1, +p[2])); }
  function isoOf(d) { return d.toISOString().slice(0, 10); }
  function addDays(s, n) { var d = isoDay(s); d.setUTCDate(d.getUTCDate() + n); return isoOf(d); }
  function periodEnd(s, unit, n) {          /* lease_status.end_of_period */
    if (unit === "weeks") return addDays(s, 7 * n - 1);
    var d = isoDay(s), m = d.getUTCMonth() + n, y = d.getUTCFullYear() + Math.floor(m / 12);
    m = m % 12;
    var last = new Date(Date.UTC(y, m + 1, 0));
    if (d.getUTCDate() > last.getUTCDate()) return isoOf(last);
    return addDays(isoOf(new Date(Date.UTC(y, m, d.getUTCDate()))), -1);
  }
  function clashes(busy, a, b) { return busy.filter(function (x) { return x[0] <= b && (!x[1] || x[1] >= a); }); }
  function firstFit(busy, frm) {            /* lease_status.first_fit: the first day with a free week */
    var d = frm;
    for (;;) {
      var c = clashes(busy, d, addDays(d, 6));
      if (!c.length) return d;
      if (c.some(function (x) { return !x[1]; })) return null;
      d = addDays(c.map(function (x) { return x[1]; }).sort().pop(), 1);
    }
  }
  function freeUntil(busy, from) {          /* lease_status.free_until */
    var nxt = busy.filter(function (x) { return !x[1] || x[1] >= from; }).map(function (x) { return x[0]; }).sort();
    return nxt.length ? addDays(nxt[0], -1) : "";
  }
  function bgDay(s) { var p = s.split("-"); return p[2] + "." + p[1] + "." + p[0]; }
  /* a member's bookings and name: from his card, or, when this page does not show him (a filtered page carries only
     the shown cards), from his team entry, which keeps them since he was added (REV-LEASING-2) */
  function member(id) { return team.filter(function (t) { return t.id === id; })[0] || null; }
  function busyOf(id) { var m = cards[id] || member(id); return (m && m.busy) || []; }
  function nameOf(id) { var m = cards[id] || member(id); return (m && m.name) || ""; }
  var USUAL = "months:6";                   /* lease_portal.DEFAULT_DURATION */
  /* the longest period up to the usual one that ends before any of them is booked again, and the lines that say
     who is free until when; no period fits: the usual one stays and the form says so */
  function fitPeriod() {
    var start = panel.querySelector('input[name="start"]'), sel = panel.querySelector('select[name="duration"]');
    var box = panel.querySelector("[data-f-limits]");
    if (!start || !sel || !box || !start.value) return;
    var busy = [], from = start.value;
    formIds.forEach(function (id) { busy = busy.concat(busyOf(id)); });
    var u = USUAL.split(":"), usualEnd = periodEnd(from, u[0], +u[1]), best = null, bestEnd = "";
    Array.prototype.forEach.call(sel.options, function (o) {
      var v = o.value.split(":"), end = periodEnd(from, v[0], +v[1]);
      if (end > usualEnd || clashes(busy, from, end).length) return;
      if (!best || end > bestEnd) { best = o.value; bestEnd = end; }
    });
    /* a duration the employer picked stays; only the one this script set follows the start */
    if (!sel.hasAttribute("data-f-auto") || sel.value === sel.getAttribute("data-f-auto")) {
      sel.value = best || USUAL;
      sel.setAttribute("data-f-auto", sel.value);
    }
    var nofit = box.querySelector("[data-f-nofit]");
    Array.prototype.slice.call(box.querySelectorAll("p:not([data-f-nofit])")).forEach(function (p) { p.remove(); });
    var lines = 0;
    formIds.forEach(function (id) {
      var last = freeUntil(busyOf(id), from), name = nameOf(id);
      if (!last || last >= usualEnd || !name) return;
      box.insertBefore(el("p", "muted small", name + ": " + (last >= from ? "свободен до " + bgDay(last)
                                                               : "зает от " + bgDay(addDays(last, 1)))), nofit);
      lines++;
    });
    if (nofit) nofit.hidden = !!best;
    box.hidden = !lines && !!best;
  }

  /* one reservation form for one worker or the whole team: one `worker` input per person. `rebuild`: the same form
     after „Махни“ — a start the employer typed stays (it is only moved later, never earlier: LEASING-3) */
  var formIds = [];
  function openForm(ids, rebuild) {
    if (!panel || D.preview) return;
    formIds = ids.filter(function (id, i) { return ids.indexOf(id) === i; });
    if (!formIds.length) return;
    var holder = $("[data-f-workers]", panel), list = $("[data-f-members]", panel);
    holder.textContent = ""; list.textContent = "";
    /* the start is the latest day any of them can start (a preparing worker: his arrival), never before the
       server's default (tomorrow, the value the page was rendered with — not one the browser restored), then the
       first day with a free week for all: lease_portal.start_default, so the form as filled in is one the check
       accepts */
    var start = panel.querySelector('input[name="start"]');
    var sel = panel.querySelector('select[name="duration"]');
    var latest = start ? start.defaultValue || "" : "";
    formIds.forEach(function (id) {
      var m = cards[id] || team.filter(function (t) { return t.id === id; })[0] || { id: id, name: "", initials: "", profession: "" };
      var inp = document.createElement("input");
      inp.type = "hidden"; inp.name = "worker"; inp.value = String(id);
      holder.appendChild(inp);
      var can = cards[id] ? cards[id].can_start : (m.can_start !== undefined ? m.can_start : m.free_from);
      if (can && can > latest) latest = can;
      var li = el("li");
      li.appendChild(el("span", "lp-rw-mono", m.initials));
      var mi = el("div", "mi");
      mi.appendChild(el("b", "", m.name));
      mi.appendChild(el("span", "", [m.profession, cards[id] ? cards[id].avail : ""].filter(Boolean).join(" · ")));
      li.appendChild(mi);
      var tpl = panel.querySelector("[data-f-remove-tpl]");
      if (formIds.length > 1 && tpl && tpl.content.firstElementChild) {
        /* the button comes from the page's <template>, with its help key and hover text (the page's help rule) */
        var rm = tpl.content.firstElementChild.cloneNode(true);
        rm.addEventListener("click", function () {
          openForm(formIds.filter(function (x) { return x !== id; }), true);
          if (inTeam(id)) toggleTeam(id);
        });
        li.appendChild(rm);
      }
      list.appendChild(li);
    });
    var one = formIds.length === 1 ? (cards[formIds[0]] || null) : null;
    $("[data-f-title]", panel).textContent = one ? (one.preliminary ? "Предварителна резервация" : "Резервирай " + one.name.split(" ")[0])
      : "Избран екип · " + formIds.length;
    $("[data-f-sub]", panel).textContent = one ? (one.profession || "") : "Една заявка за всички в списъка.";
    $("[data-f-submit]", panel).textContent = formIds.length > 1 ? "Резервирай екипа · " + formIds.length : "Резервирай";
    if (start && latest) {
      var busyAll = [];
      formIds.forEach(function (id) { busyAll = busyAll.concat(busyOf(id)); });
      var auto = firstFit(busyAll, latest) || latest;
      var typed = rebuild && start.value && start.value !== start.getAttribute("data-f-auto");
      if (!typed) { start.value = auto; start.setAttribute("data-f-auto", auto); }
      else if (start.value < latest) start.value = latest;      /* the monotone rule: a typed start only moves later */
    }
    if (sel && !rebuild) sel.removeAttribute("data-f-auto");    /* a fresh form: the period follows the start again */
    fitPeriod();
    open(panel);
    setTimeout(function () { if (start) start.focus(); }, 40);
  }
  if (panel) {
    $("[data-rw-fclose]", panel).addEventListener("click", function () { close(panel); });
    var fStart = panel.querySelector('input[name="start"]');
    if (fStart) fStart.addEventListener("change", fitPeriod);
  }
  if (scrim) scrim.addEventListener("click", function () { close(panel); close(drawer); });
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Escape") return;
    if (layerOpen(panel)) { e.preventDefault(); close(panel); }
    else if (layerOpen(drawer)) { e.preventDefault(); close(drawer); }
  });
  /* keep Tab inside the open layer */
  document.addEventListener("keydown", function (e) {
    if (e.key !== "Tab") return;
    var x = layerOpen(panel) ? panel : layerOpen(drawer) ? drawer : null;
    if (!x) return;
    var f = $$("a[href], button:not([hidden]), input:not([type=hidden]), select, textarea", x)
      .filter(function (n) { return n.offsetParent !== null; });
    if (!f.length) return;
    if (e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
  });

  /* ------------------------------------------------------------------ lazy click-to-play video modal */
  var vmodal = $("[data-rw-vmodal]");
  var vplayer = vmodal ? $("[data-rw-vplayer]", vmodal) : null;
  var vtitle = vmodal ? $("[data-rw-vm-title]", vmodal) : null;
  function clearVideoTracks() {
    if (!vplayer) return;
    $$("track", vplayer).forEach(function (t) { t.remove(); });
  }
  function closeVideoModal() {
    if (!vmodal) return;
    vmodal.hidden = true;
    if (vplayer) { vplayer.pause(); clearVideoTracks(); vplayer.removeAttribute("src"); vplayer.load(); }
  }
  if (vmodal && vplayer) {
    root.addEventListener("click", function (ev) {
      var btn = ev.target.closest("[data-rw-video]");
      if (!btn) return;
      ev.preventDefault();
      var src = btn.getAttribute("data-rw-video");
      if (!src) return;
      if (vtitle) vtitle.textContent = btn.getAttribute("data-rw-video-name") || "Видео представяне";
      clearVideoTracks();
      vplayer.src = src;
      var subs = btn.getAttribute("data-rw-video-subs");
      if (subs) {
        var tr = document.createElement("track");
        tr.kind = "subtitles";
        tr.srclang = "bg";
        tr.label = "Български";
        tr.src = subs;
        tr.default = true;
        vplayer.appendChild(tr);
        var enableBg = function () {
          if (vplayer.textTracks && vplayer.textTracks.length) vplayer.textTracks[0].mode = "showing";
        };
        enableBg();
        vplayer.addEventListener("loadedmetadata", enableBg, { once: true });
      }
      vmodal.hidden = false;
      vplayer.play().catch(function () {});
    });
    var vclose = $("[data-rw-vclose]", vmodal);
    if (vclose) vclose.addEventListener("click", closeVideoModal);
    vmodal.addEventListener("click", function (ev) { if (ev.target === vmodal) closeVideoModal(); });
    document.addEventListener("keydown", function (ev) { if (ev.key === "Escape" && !vmodal.hidden) closeVideoModal(); });
  }

  /* ------------------------------------------------------------------ start */
  renderTeam();
  buildRuler();
  fit();
  if (cells.length) { setActive(cells[0]); go(cells[0], true); }
  schedule();
})();
