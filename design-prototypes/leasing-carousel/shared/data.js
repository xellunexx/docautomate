/* Leasing Carousel prototypes: invented sample data in the exact shape the portal renders.
 *
 * Every card carries the keys of lease_workers.PORTAL_FIELDS (portal_cards), plus `soon`, which
 * lease_portal.home() adds. Status labels follow lease_status.status(); periods follow
 * lease_workers._period(); "previous" employers use the default generalised public_label
 * ("Хотел, Слънчев бряг"). Settings use the lease_db defaults: hold_working_days = 2,
 * soon_days = 30, birth_display = date. Filtering and sorting below copy home() line by line,
 * so the prototypes cannot show a combination the real page would not.
 *
 * All people and firms are invented. No real worker data.
 */
(function () {
  "use strict";
  var TODAY = "2026-12-14";

  var P = {
    preview: false, verified: true, brand: "Стаф Консулт", employer: "Бриз Хотелс ЕООД",
    contract: "Л-2026-014", csrf: "proto-csrf-token", until: null, contact: ""
  };

  // lease_reserve.DURATIONS and duration_label()
  var DURATIONS = [["weeks", 1], ["weeks", 2], ["weeks", 3], ["weeks", 4], ["weeks", 6], ["weeks", 8],
    ["months", 1], ["months", 2], ["months", 3], ["months", 4], ["months", 5], ["months", 6], ["months", 9], ["months", 12]];
  function durationLabel(n, unit) {
    if (unit === "weeks") return n === 1 ? n + " седмица" : n + " седмици";
    return n === 1 ? n + " месец" : n + " месеца";
  }

  function card(o) {
    var stars = (o.previous || []).map(function (h) { return h.stars; }).filter(Boolean);
    var base = {
      id: 0, name: "", initials: "", born: "", profession: "", country: "", status_key: "free",
      status_label: "", reservable: true, preliminary: false, free_from: TODAY, arrival: null,
      docs_valid_to: "", photo: false, cv: true, experience: "", languages: "", video_url: "",
      in_bg_since: "", history: [], previous: []
    };
    for (var k in o) base[k] = o[k];
    base.rating = stars.length ? stars.reduce(function (a, b) { return a + b; }, 0) / stars.length : null;
    base.rating_count = stars.length;
    base.employers_rated = new Set((base.previous || []).filter(function (h) { return h.stars; })
      .map(function (h) { return h.who; })).size;
    return base;
  }

  var cards = [
    card({ id: 101, name: "Ramesh Thapa", initials: "RT", born: "роден 12.03.1991", profession: "Готвач",
      country: "Непал", status_key: "free", status_label: "Свободен", docs_valid_to: "09.2027",
      experience: "9 г. в хотелски кухни", languages: "непалски, хинди, английски (добро)", in_bg_since: "05.2025",
      previous: [
        { who: "Хотел, Слънчев бряг", position: "Готвач, топла кухня", period: "05–10.2025", stars: 5,
          comment: "Спокоен под натиск, държи стандарта на линията.", hours: "1124" },
        { who: "Ресторант, София", position: "Готвач", period: "11.2025–09.2026", stars: 5,
          comment: "Пое предястията сам след втората седмица.", hours: "1610" }],
      history: [{ position_title: "Готвач", employer_name: "Hotel Yak & Yeti", location: "Катманду", start_date: "2017", end_date: "2023" },
        { position_title: "Помощник-готвач", employer_name: "Al Bustan Hotel", location: "Доха", start_date: "2015", end_date: "2017" }] }),
    card({ id: 102, name: "Priya Nair", initials: "PN", born: "родена 04.11.1995", profession: "Камериерка",
      country: "Индия", status_key: "free", status_label: "Свободна", docs_valid_to: "06.2027",
      experience: "5 г. в хотели", languages: "малаялам, английски (свободно)", in_bg_since: "04.2026",
      previous: [{ who: "Хотел, Банско", position: "Камериерка", period: "04–11.2026", stars: 4,
        comment: "Бърза и точна, добре с гостите.", hours: "1288" }],
      history: [{ position_title: "Камериерка", employer_name: "Taj Gateway", location: "Кочи", start_date: "2020", end_date: "2025" }] }),
    card({ id: 103, name: "Kasun Perera", initials: "KP", born: "роден 21.07.1988", profession: "Сервитьор",
      country: "Шри Ланка", status_key: "free", status_label: "Свободен", docs_valid_to: "03.2027",
      experience: "11 г. в ресторанти и бар", languages: "синхала, английски (свободно), руски (основно)", in_bg_since: "03.2025",
      previous: [
        { who: "Хотел, Златни пясъци", position: "Сервитьор", period: "05–10.2025", stars: 4, comment: "", hours: "980" },
        { who: "Ресторант, Пловдив", position: "Старши сервитьор", period: "11.2025–08.2026", stars: 5,
          comment: "Гостите го търсят по име.", hours: "1530" },
        { who: "Хотел, Слънчев бряг", position: "Сервитьор", period: "09–11.2026", stars: 4, comment: "", hours: "460" }] }),
    card({ id: 104, name: "Aibek Toktogulov", initials: "AT", born: "роден 02.02.1993", profession: "Заварчик",
      country: "Киргизстан", status_key: "working", status_label: "На работа до 17.12.2026", reservable: true,
      free_from: "2026-12-18", docs_valid_to: "11.2027", experience: "8 г. MIG/MAG и TIG", languages: "киргизки, руски (свободно)",
      in_bg_since: "02.2026",
      previous: [{ who: "Метална конструкция, Русе", position: "Заварчик", period: "от 02.2026", stars: 5,
        comment: "Чист шев, сертификат ISO 9606.", hours: "1702" }] }),
    card({ id: 105, name: "Dilnoza Karimova", initials: "DK", born: "родена 30.08.1997", profession: "Помощник-готвач",
      country: "Узбекистан", status_key: "working", status_label: "На работа до 05.01.2027", reservable: true,
      free_from: "2027-01-06", docs_valid_to: "08.2027", experience: "4 г. в столова и кетъринг", languages: "узбекски, руски (свободно)",
      in_bg_since: "06.2026",
      previous: [{ who: "Кетъринг, София", position: "Помощник-готвач", period: "от 06.2026", stars: 4, comment: "", hours: "1040" }] }),
    card({ id: 106, name: "Anil Gurung", initials: "AG", born: "роден 15.05.1990", profession: "Шофьор кат. C",
      country: "Непал", status_key: "free", status_label: "Свободен", docs_valid_to: "10.2027",
      experience: "10 г. товарни превози", languages: "непалски, английски (добро)", in_bg_since: "09.2025",
      previous: [{ who: "Логистична фирма, Пловдив", position: "Шофьор", period: "09.2025–10.2026", stars: 5,
        comment: "Нито една забележка за година.", hours: "2016" }] }),
    card({ id: 107, name: "Maria Santos", initials: "MS", born: "родена 19.12.1992", profession: "Камериерка",
      country: "Филипини", status_key: "preparing", status_label: "Подготовка документи · пристига ~20.01.2027",
      reservable: true, preliminary: true, arrival: "2027-01-20", cv: true, docs_valid_to: "",
      experience: "6 г. в круизни кораби", languages: "тагалог, английски (свободно)", previous: [],
      history: [{ position_title: "Стюардеса, стаи", employer_name: "Royal Caribbean", location: "в морето", start_date: "2018", end_date: "2024" }] }),
    card({ id: 108, name: "Rohan Shrestha", initials: "RS", born: "роден 08.09.1998", profession: "Общ работник",
      country: "Непал", status_key: "free", status_label: "Свободен", docs_valid_to: "07.2027",
      experience: "3 г. в строителство", languages: "непалски, хинди", in_bg_since: "07.2026", previous: [] }),
    card({ id: 109, name: "Nurlan Abylov", initials: "NA", born: "роден 27.01.1986", profession: "Заварчик",
      country: "Казахстан", status_key: "reserved", status_label: "Резервиран до 16.12.2026", reservable: false,
      free_from: null, docs_valid_to: "12.2027", experience: "14 г. в корабостроене", languages: "казахски, руски (свободно)",
      in_bg_since: "01.2026",
      previous: [{ who: "Корабостроителница, Варна", position: "Заварчик", period: "01–11.2026", stars: 5, comment: "", hours: "1820" }] }),
    card({ id: 110, name: "Sanjay Kumar", initials: "SK", born: "роден 11.06.1994", profession: "Готвач",
      country: "Индия", status_key: "planned", status_label: "Назначен от 05.01.2027 до 30.04.2027", reservable: true,
      docs_valid_to: "05.2027", experience: "7 г. индийска и европейска кухня", languages: "хинди, английски (добро)",
      in_bg_since: "03.2026",
      previous: [{ who: "Хотел, Боровец", position: "Готвач", period: "03–11.2026", stars: 4,
        comment: "Силен в соси и тесто.", hours: "1390" }] }),
    card({ id: 111, name: "Farhod Rakhimov", initials: "FR", born: "роден 03.04.1991", profession: "Общ работник",
      country: "Узбекистан", status_key: "working", status_label: "На работа до 31.12.2026", reservable: true,
      free_from: "2027-01-01", docs_valid_to: "09.2027", experience: "6 г. склад и строеж", languages: "узбекски, руски (добро)",
      in_bg_since: "04.2026",
      previous: [{ who: "Склад, Казанлък", position: "Работник склад", period: "от 04.2026", stars: 3, comment: "", hours: "1460" }] }),
    card({ id: 112, name: "Thilini Fernando", initials: "TF", born: "родена 14.10.1996", profession: "Сервитьор",
      country: "Шри Ланка", status_key: "free", status_label: "Свободна", docs_valid_to: "04.2027",
      experience: "4 г. в хотели", languages: "синхала, английски (свободно)", in_bg_since: "05.2026",
      previous: [{ who: "Хотел, Несебър", position: "Сервитьор", period: "05–10.2026", stars: 5,
        comment: "Първа на смяна, последна си тръгва.", hours: "1010" }] }),
    card({ id: 113, name: "Md Rakib Hasan", initials: "MH", born: "роден 22.02.1999", profession: "Мияч",
      country: "Бангладеш", status_key: "preparing", status_label: "Подготовка документи", reservable: true,
      preliminary: true, arrival: null, docs_valid_to: "", experience: "2 г. в ресторант", languages: "бенгалски, английски (основно)",
      previous: [] }),
    card({ id: 114, name: "Bishnu Rai", initials: "BR", born: "роден 09.12.1989", profession: "Помощник-готвач",
      country: "Непал", status_key: "working", status_label: "На работа до 09.02.2027", reservable: true,
      free_from: "2027-02-10", docs_valid_to: "06.2027", experience: "8 г. в кухни", languages: "непалски, английски (добро)",
      in_bg_since: "11.2025",
      previous: [{ who: "Хотел, Банско", position: "Помощник-готвач", period: "11.2025–04.2026", stars: 4, comment: "", hours: "1080" },
        { who: "Ресторант, Варна", position: "Помощник-готвач", period: "от 05.2026", stars: 5, comment: "Бърз на подготовката.", hours: "1250" }] }),
    card({ id: 115, name: "Gulnara Sadykova", initials: "GS", born: "родена 17.03.1994", profession: "Камериерка",
      country: "Киргизстан", status_key: "working", status_label: "На работа до 23.12.2026", reservable: false,
      free_from: "2026-12-24", docs_valid_to: "10.2027", experience: "5 г. в хотели", languages: "киргизки, руски (свободно)",
      in_bg_since: "05.2026",
      previous: [{ who: "Хотел, Слънчев бряг", position: "Камериерка", period: "от 05.2026", stars: 4, comment: "", hours: "1320" }] }),
    card({ id: 116, name: "Prakash Magar", initials: "PM", born: "роден 05.08.1987", profession: "Шофьор кат. C",
      country: "Непал", status_key: "working", status_label: "На работа до 31.03.2027", reservable: true,
      free_from: "2027-04-01", docs_valid_to: "12.2027", experience: "12 г. международни превози", languages: "непалски, английски (добро)",
      in_bg_since: "08.2025",
      previous: [{ who: "Транспортна фирма, Русе", position: "Шофьор", period: "от 08.2025", stars: 5, comment: "", hours: "2240" }] })
  ];
  // Gulnara: working with a pending hold -> reservable false (lease_status: `free_from is not None and not held`).

  var SOON_DAYS = 30;
  function d(iso) { return iso ? new Date(iso + "T00:00:00") : null; }
  var today = d(TODAY);
  var soonUntil = new Date(today.getTime() + SOON_DAYS * 864e5);
  cards.forEach(function (c) {
    var ff = d(c.free_from);
    c.soon = (c.status_key === "working" || c.status_key === "planned") && ff !== null && today < ff && ff <= soonUntil;
  });

  var counts = {
    free: cards.filter(function (c) { return c.status_key === "free"; }).length,
    soon: cards.filter(function (c) { return c.soon; }).length
  };
  var professions = Array.from(new Set(cards.map(function (c) { return c.profession; }).filter(Boolean)))
    .sort(function (a, b) { return a.localeCompare(b, "bg"); });

  // lease_portal.STATUS_FILTERS with lease_ops.count_phrase(30, "ден", "дни")
  var STATUS_FILTERS = [["", "Всички"], ["free", "Свободни"], ["soon", "Свободни до 30 дни"],
    ["preparing", "Подготовка документи"], ["reserved", "Резервирани"], ["working", "На работа"]];

  /* home(): the filter and sort, copied rule for rule. f = {q, prof, status, by (ISO), rated (bool)} */
  function filter(f) {
    f = f || {};
    var q = (f.q || "").trim().toLowerCase();
    var by = d(f.by || null);
    var shown = cards.filter(function (c) {
      if (q && c.name.toLowerCase().indexOf(q) < 0 && c.profession.toLowerCase().indexOf(q) < 0) return false;
      if (f.prof && c.profession !== f.prof) return false;
      if (f.status === "soon" && !c.soon) return false;
      if (f.status === "working" && c.status_key !== "working" && c.status_key !== "planned") return false;
      if (f.status && f.status !== "soon" && f.status !== "working" && c.status_key !== f.status) return false;
      if (by && (!c.reservable || !c.free_from || d(c.free_from) > by)) return false;
      if (f.rated && !(c.rating && c.rating >= 4)) return false;
      return true;
    });
    var order = { free: 0, preparing: 1, planned: 2, working: 3, reserved: 4 };
    shown.sort(function (a, b) {
      var oa = order[a.status_key] !== undefined ? order[a.status_key] : 9;
      var ob = order[b.status_key] !== undefined ? order[b.status_key] : 9;
      if (oa !== ob) return oa - ob;
      var fa = a.free_from || "9999-12-31", fb = b.free_from || "9999-12-31";
      if (fa !== fb) return fa < fb ? -1 : 1;
      return a.name < b.name ? -1 : a.name > b.name ? 1 : 0;
    });
    return shown;
  }

  /* The card's button text, as lease_portal_workers.html decides it. */
  function reserveLabel(c) {
    if (P.preview) return "";
    if (!c.reservable) return "Зает";
    if (c.preliminary) return "Предварителна резервация";
    if (c.status_key === "working" && c.free_from) return "Резервирай от " + ddmm(c.free_from);
    return "Резервирай";
  }
  function ddmm(iso) { var p = iso.split("-"); return p[2] + "." + p[1]; }
  function bgdate(iso) { var p = iso.split("-"); return p[2] + "." + p[1] + "." + p[0]; }
  /* A short availability line derived from free_from (display only; status_label stays the truth). */
  function availability(c) {
    if (c.status_key === "free") return "Свободен сега";
    if (c.status_key === "preparing") return c.arrival ? "Пристига ~" + ddmm(c.arrival) : "Подготвя документи";
    if (c.status_key === "reserved") return "Зает";
    if (!c.reservable) return "Зает";
    if (c.status_key === "planned") return "Свободен до назначението";
    if (c.free_from) return "Свободен от " + ddmm(c.free_from);
    return "Зает";
  }
  /* '%.1f'|replace('.', ',') */
  function rating(v) { return v ? v.toFixed(1).replace(".", ",") : "–"; }
  /* count_word: 1 -> one, else many */
  function countWord(n, one, many) { return n === 1 ? one : many; }

  window.LEASE = {
    TODAY: TODAY, P: P, hold_days: 2, soon_days: SOON_DAYS, cards: cards, counts: counts,
    professions: professions, status_filters: STATUS_FILTERS, durations: DURATIONS,
    durationLabel: durationLabel, filter: filter, reserveLabel: reserveLabel, availability: availability,
    rating: rating, ddmm: ddmm, bgdate: bgdate, countWord: countWord,
    defaultStart: "2026-12-15"
  };
})();
