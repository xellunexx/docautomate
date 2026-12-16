# Leasing Carousel — design prototypes (brief shared by all three concepts)

Design-only. Nothing here is product code; `app/`-side files (`docautomate/`) are never touched.
Product context: the client portal of Стаф Консулт, where employers in Bulgaria browse, compare and
reserve available foreign workers, one at a time or as a team. Today's pages:
`docautomate/templates/lease_portal_workers.html` (grid of cards / table with multi-reserve),
`lease_portal_worker.html` (profile + reserve form), `_lease_portal_reserve_fields.html`, `static/lease.css`.

## Files

```
design-prototypes/leasing-carousel/
  shared/data.js       window.LEASE — sample data in the portal's exact shape + filter/sort copied from home()
  shared/fonts.css     Golos Text, inlined (works from file://). Link it: <link rel="stylesheet" href="../shared/fonts.css">
  shared/switcher.js   keys 1–3 switch concepts. Include it last: <script src="../shared/switcher.js"></script>
  c1-swiss/index.html      Concept 1
  c2-runway/index.html     Concept 2
  c3-filmstrip/index.html  Concept 3
  index.html               switcher shell (iframe), written by the lead
```

Each concept is ONE self-contained `index.html` (inline `<style>` and `<script>`), loading only
`../shared/fonts.css`, `../shared/data.js`, `../shared/switcher.js`. No CDNs, no frameworks, no images
from the web. Must work opened from `file://` and from a local http server.

## Data contract (read shared/data.js first)

`LEASE.cards[]` keys: id, name, initials, born ("роден 12.03.1991"), profession, country, status_key
(free | preparing | planned | working | reserved), status_label (the truth to print, e.g.
"На работа до 17.12.2026", "Резервиран до 16.12.2026", "Подготовка документи · пристига ~20.01.2027"),
reservable, preliminary, free_from (ISO or null), arrival, docs_valid_to ("09.2027"), photo (always
false here → monogram), cv, experience, languages, in_bg_since ("05.2025"), history[] (work before
Bulgaria: position_title, employer_name, location, start_date, end_date), rating (number|null),
rating_count, employers_rated, previous[] (work in Bulgaria: who, position, period, stars|null,
comment, hours), soon.

Helpers: `LEASE.filter({q, prof, status, by, rated})` (USE IT — it is the server's rule),
`LEASE.reserveLabel(c)` (exact button text: "Резервирай" / "Резервирай от 18.12" /
"Предварителна резервация" / "Зает"), `LEASE.availability(c)` (short line: "Свободен сега",
"Свободен от 18.12", "Пристига ~20.01", "Зает"…), `LEASE.rating(v)` ("4,5" or "–"),
`LEASE.counts.free/soon`, `LEASE.soon_days` (30), `LEASE.hold_days` (2), `LEASE.professions`,
`LEASE.status_filters` ([value, label] pairs, value "" = all), `LEASE.durations` +
`LEASE.durationLabel(n, unit)`, `LEASE.P` (brand, employer, contract, csrf, preview), `LEASE.defaultStart`.

Business rules that must stay visible and true:
- Only `reservable` cards get a reserve action and can join the team; others show "Зает" (disabled look, no accent).
- `preliminary` → "Предварителна резервация" + note: the worker is still preparing documents; confirmed from arrival day.
- Reservation holds the worker `hold_days` (2) работни дни until Стаф Консулт confirms it.
- `P.preview` (support `?preview=1` in the URL → set `LEASE.P.preview = true` before rendering): no
  reserve buttons, no team tray, a quiet note "Това е преглед: резервация се прави след подписан договор."
- Footer note: "Паспорт, адрес и телефон на работника не се показват на работодателя."
- Rating shown as "4,5" + "от N работодател(и)"; no rating → "още без оценка". previous[:3] on cards; none → "Първо назначение в България".

Progressive enhancement (markup must stay a real portal page):
- Filters live in `<form method="get">` with the real names: `q`, `status`, `prof`, `by` (date), `rated` (value "4").
  JS intercepts input/change and filters instantly (no reload); without JS the form still submits.
- Reservation (single or team) is `<form method="post" action="/rezervacia">` with
  `<input type="hidden" name="csrf" value="{LEASE.P.csrf}">`, one `<input type="hidden" name="worker" value="{id}">`
  per worker, `back`, and the fields of `_lease_portal_reserve_fields.html` with their exact names:
  `start` (date, required, default LEASE.defaultStart), `duration` (select of "weeks:1"…"months:12", "months:6" selected),
  `work_from` (time), `work_to` (time), `note` (textarea, maxlength 500, placeholder "Напр. кухня на хотел, почивни дни").
  In the prototype, submit is intercepted: preventDefault and show a quiet confirmation
  ("Заявката е готова за изпращане — в прототипа не се изпраща.").

## Required interactions (all three concepts)

1. A real horizontal carousel (the main browse surface): CSS scroll-snap, mouse drag-to-scroll with
   inertia/momentum (pointer events; a drag must not trigger a click), touch swipe, wheel/trackpad,
   prev/next buttons, keyboard `←`/`→` move focus card, `Enter` opens the dossier, `Esc` closes dossier/tray/form.
   Active (centred) card gets a subtle focus scale; neighbours peek in at the edges.
2. A subtle breathing "Свободен сега" indicator (small dot/ring). `@media (prefers-reduced-motion: reduce)` → static.
3. Instant live filtering: search, profession, status, rating 4+, "свободен от" date; smooth enter/leave
   transitions; live counters (shown N of total, free now, free within 30 days); empty state
   "Няма работници по тези условия." with a reset link.
4. "Избран екип" live tray: one click adds a reservable worker; floating bottom bar with mini monograms + count;
   remove per person; "Резервирай екипа (N)" opens the team reservation form (same fields, one hidden `worker` per member).
   Adding the same worker twice toggles them off. Non-reservable workers cannot be added.
5. Quick-Peek dossier: clicking a profile opens a side dossier (concept 3: the centre dossier) with experience,
   languages, docs valid until, in Bulgaria since, previous work in Bulgaria as a clean micro-timeline with ratings
   and comments, work before Bulgaria, and a direct single-reserve form. The carousel keeps its scroll position.
   Focus moves into the dossier and returns to the card on close.

## Test hooks (the lead's Playwright check drives all three concepts through these — REQUIRED, exact names)

- `[data-carousel]` the horizontally scrolling element.
- `[data-card][data-id="{id}"]` each worker card; the active one also has class `is-active`.
- `[data-nav="prev"]`, `[data-nav="next"]` carousel buttons.
- `[data-prof="{profession}"]` and `[data-prof=""]` (all) profession filter controls (buttons/radios/links).
- `[data-status="{value}"]` status filter controls, one per LEASE.status_filters value ("" = all).
- `[data-q]` the search input; `[data-rated]` the 4+ checkbox; `[data-by]` the date input.
- `[data-count-shown]` an element whose text contains the number of cards currently shown.
- `[data-peek]` inside a card: opens the dossier for that card.
- `[data-dossier]` the dossier container; when open it has attribute `data-open="true"`; `[data-dossier-name]` inside shows the worker's name.
- `[data-dossier-close]` closes it (concept 3: may be absent if the dossier is always shown).
- `[data-team-add]` inside a card: toggles the worker in the team.
- `[data-tray]` the team tray; `[data-tray-count]` its count text; `[data-tray-reserve]` opens the team form.
- `[data-team-form]` the team reservation `<form>`; visible (and `data-open="true"` on it or its container) when open.
Filtering must hide cards with `display:none`/`hidden` (or remove them) so `:visible` counts are honest.

## Aesthetic constitution — "хапещ, оригинален, лек, свеж, жив"

European-class B2B (Linear × Apple Store × Swiss editorial). NOT a template SaaS table, NOT childish.

Must:
- Light, breathing canvas: warm porcelain/alabaster `#FAF9F6` and `#FFFFFF`; lots of air; fine `1px` architectural
  hairlines instead of heavy grey shadows (a single very soft shadow only on floating layers: tray, dossier).
- Strong typographic contrast with `"Golos Text"`: big display sizes, tight display tracking `-0.03em`,
  `font-variant-numeric: tabular-nums` for every number/date; deep ink `#0B0F17` (+ 2–3 ink greys).
- ONE sharp accent, placed surgically on the key focus and the primary CTA only (not on every chip and link).
- Monograms instead of photos: typographic, monochrome (ink on porcelain or porcelain on ink), elegant —
  no random pastel avatar colours.
- Status shown typographically (weight, small dot, hairline), NOT as coloured pill badges.
- Icons: hand-written inline SVG only, thin line, `stroke-width:1.5`, `fill:none`, `stroke:currentColor`, 16–20px.
- Motion: purposeful, 150–320ms, `cubic-bezier(.2,.8,.2,1)`; everything respects `prefers-reduced-motion`.
- Visible `:focus-visible` rings; real `<button>`s; aria-labels in Bulgarian; contrast ≥ 4.5:1 for text.
- Responsive: 1440×900, 1280×800 and 390×844 all work. Zero horizontal page overflow (only the carousel scrolls
  sideways); on mobile the dossier becomes a bottom sheet / full-screen sheet, tray stays reachable.
- Portal chrome kept (restyled): brand mark "СК" + "Стаф Консулт"; nav: Работници (active), Моите резервации,
  Работници при нас, Отработени часове, Фактури; right: "Бриз Хотелс ЕООД · Договор № Л-2026-014", Помощ, изход.
  On mobile the nav collapses sensibly (no overflow).

Forbidden:
- ZERO emoji or pictographic symbols (no ⚡🔥📦💬⚠️, no ★ ☆ glyphs, no ✓ ✕ characters — draw SVG instead).
- No colourful pills/bubbles, no blue SaaS gradients, no Bootstrap-looking cards, no visual noise, no heavy shadows.
- No anglicisms in copy. Short, natural Bulgarian: "Добави в екипа", "Махни от екипа", "Избран екип",
  "Резервирай екипа", "Профил", "Свободен сега", "Свободни до 30 дни", "само с оценка 4+", "Свободен от", "Търсене".
- No `console.log` noise, no errors.
