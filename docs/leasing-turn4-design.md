# Leasing, turn 4 — design for the operator (Part C)

Design only: **nothing in this file is built.** Written 2026-12-04 on top of `6ce302c` (branch `sm/leasing`).
Each item says what the client's spec and mockups say, what is built, the proposal, every table, page, PDF,
report and notice it touches, what happens to data already in the base, the tests it needs, the files outside
lane L1's list, and the questions — in plain Bulgarian for the office, each with the default that is built if the
answer is „по подразбиране“.

Sources: the spec is `sm-expansion/leasing-sources/spec-technical-assignment.txt` (quoted with its section
numbers), the mockups are `sm-expansion/leasing-sources/mockup-<n>-*.txt`. Counts marked „PC copy“ were measured
read-only on `demo-data/stafconsult-copy.db` (the PC's copy of the Staff Management base, 48 workers) on
2026-12-04; the live base was not looked at.

| Item | From | Subject | Files outside L1's list |
|---|---|---|---|
| C1 | Q13 | Cancelling an invoice | none |
| C2 | Q2 | The reservation: the hold, and probation then open-ended | none |
| C3 | Q6 | Every document expiry date in the base | yes — the main program's worker tables |
| C4 | Q8 (B1) | Statutory values the program cannot hold as one number | none |
| C5 | Q5 (B2) | Who pays the contributions while a worker is leased | none (a setting) |
| C6 | Q16 (B3) | Sex, citizenship and position empty in the Staff Management base | yes, for one of the two ways |
| C7 | Q1 (B4) | The Cyrillic name on three portal pages, the PDFs and the mails | none |
| C8 | Q4 | Which documents stages mean „free / can be reserved“ | none |

---

## C1. Cancelling an invoice (Q13)

**His words:** „нужен е. да се интегрира премислено със всички последствия и отразяване по всички бази данни“.

**Spec and mockups.** Spec 5.4: „системата генерира проформа, администраторът я одобрява, след това се издава
фактура с ДДС“; „Към фактурата се прилага приложение с часовете по работник“; „Издаването на данъчна фактура може
да остане в счетоводната програма: тогава системата подава данните за нея“. Spec 2: every action, „издадена
фактура“ included, goes to the journal: who, when, what. Spec 5.2: a confirmed hours report „се заключва и се
променя само от администратор, с причина в журнала“. Mockup 7 shows the statuses Проформа / Неплатена / Платена —
no cancellation. Neither says how an invoice is cancelled.

**What is built.**
- Statuses `proforma` → `approved` → `issued` (`lease_pay.INVOICE_STATUSES`); `cancelled` („Анулирана“) exists in
  the table's CHECK but **no code sets it**.
- A pro forma is made again from the hours while it is a pro forma (`make_proforma`). Approval (`approve`) checks
  that the employer confirmed the month and that hours and rates did not change since the pro forma, then freezes
  the hours behind it in `a3_invoice_hours` (the annex is built from them).
- From approval on, the month's hours do not change on any route (`lease_ops.invoiced_month`, checked in
  `check_hours` under the write lock of `6e082e4`).
- „Издаване“ records the tax invoice made in the accounting program: number, issue date, due date
  (`record_tax_invoice`); with the setting „Номера на фактурите от програмата“ on, the program numbers it.
- Payments are recorded against an issued invoice (`a3_payment`).
- Already prepared for cancellation: one live invoice per employer and month among the not-cancelled
  (`ux_a3_invoice_period … WHERE status<>'cancelled'`); a number can never be stored twice, cancelled rows included
  (`ux_a3_invoice_number`); the lists, the „unpaid“ report, the margin report and the portal leave cancelled
  invoices out (`invoices`, `unpaid`, `margin_report`, `lease_portal._my_invoice` → 404).
- Payslips are worked out from the hours when the page opens; nothing about a paid or exported payroll is stored.
- Users are either administrators (`is_super`) or not; the leasing pages are open to every signed-in user.

**Proposal: two actions, one for each stage.**

1. **„Върни за корекция“ on an approved invoice that is not issued yet** (no tax invoice exists): status back to
   `proforma`, its frozen hours deleted, the month's hours open again for the office (with a reason, as confirmed
   hours already require), journal line with the reason. Then the office corrects the hours and makes the pro
   forma again. Nothing to undo in the accounting program.
2. **„Анулирай“ on an issued invoice**: status `cancelled`; number, dates, lines and frozen hours kept for ever;
   new fields: who and when, the reason (required) and the accounting program's correction document (e.g. a
   credit note number — free text). The month's hours open again for the office (with a reason). A new pro forma
   for the same month can be made at once; it points to the cancelled one („замества № …“), gets a new number from
   the accounting program, and the old number is never given again (the unique index; the program's own counter
   never goes back).

**Every consequence, and how it is handled**

| Where | What happens | Built now / new |
|---|---|---|
| `a3_invoice` | status, who, when, reason, correction document, link to the replaced invoice | new columns: `cancelled_at`, `cancelled_by`, `cancel_reason`, `correction_doc`, `replaces_id` (ADD COLUMN; existing rows keep empty values) |
| `a3_invoice_line`, `a3_invoice_hours` | kept as they were on the cancelled invoice; „Върни за корекция“ deletes the frozen hours of an approved one | the delete is new |
| the month's hours (`a3_hours`) | open again for the office only, each change with a reason in the journal; the employer's confirmed periods stay locked for the employer | `invoiced_month` already ignores cancelled invoices; the reason rule exists |
| employer's confirmation (`a3_hours_period`) | stays confirmed (spec 5.2: the administrator changes a confirmed report, with a reason) — question C1.5 | no change |
| the invoice number | stays on the cancelled row; never reused | unique index exists; own numbering counter never decremented |
| payments (`a3_payment`) | an invoice with a recorded payment is not cancelled until the office decides what happens to the money — question C1.3 | new refusal |
| payroll | not touched by the cancellation; an hours correction changes that month's payslips, which may already be paid and exported. New: the CSV/Excel export records the month, date, user and totals (`a3_payroll_export`); the payroll page warns when today's totals differ from the exported ones — question C1.8 | new table and warning |
| margin report | the cancelled invoice drops out; the new pro forma counts at once (Q10 default: pro formas count) | exists |
| „Неплатени и просрочени“ report and the staff notices | the cancelled invoice drops out | exists |
| employer portal „Фактури“ | the cancelled invoice stays in the list as „Анулирана“, outside „За плащане“; its PDFs still open, marked „АНУЛИРАНА“; the new one shows „замества № …“ — question C1.6 | new (now: 404) |
| PDFs (invoice data and hours annex) | the staff and portal copies of a cancelled invoice carry „АНУЛИРАНА“ and the reason; the replacement carries „Замества фактура № …“ | new |
| mail to the employer | „Фактура № … за <месец> е анулирана. Причина: … Ще получите нова фактура.“, through the existing outbox (`lease_notify.send_later`, once per invoice) — question C1.7 | new mail template |
| journal (`audit_log`) | „фактура <месец>: Издадена → Анулирана, причина …“, and each hours correction with its reason | the journal exists |
| two people at once | both actions run as one writer (`_one_writer`, BEGIN IMMEDIATE) with a conditional UPDATE (`WHERE status='issued'`), like the approval; the second gets „Фактурата вече е анулирана“. An hours save racing a cancellation takes the same lock (`6e082e4`): before it, the month is still invoiced and the save is refused; after it, the save goes through with a reason | lock exists; the two actions are new |
| deleting | an invoice is never deleted; assignments with invoice lines stay undeletable (trigger `a3_keep_worked_assignment`) | exists |

**Tax invoice and pro forma.** The pro forma lives only in this program. The tax invoice is made in the accounting
program; „Анулирай“ only records that it was corrected there. How the correction is done in law (a credit note or
an annulment) was not read in this turn and is the accountant's decision — question C1.2.

**Existing data.** No invoice can be cancelled today, so no row changes. The live base's invoices: not looked at.

**Tests (each fails on today's code).** cancel an issued invoice → status, number kept, journal with reason;
refused without a reason, for a pro forma, with a payment recorded, by a non-administrator (if C1.1 stays);
after it, the office changes the month's hours with a reason and the employer still cannot; a new pro forma for the
month, the old number refused for it, own numbering not reused; „замества“ on staff and portal pages; margin and
unpaid without the cancelled one, with the new one; portal list, „За плащане“, PDFs marked, another employer 404;
„Върни за корекция“ deletes the frozen hours and opens the month; the payroll warning after an hours change; the
mail queued once (no real mail, the tests' fake SMTP); the race: a cancellation on a second connection between an
hours save's check and write (as `test_r1_…`), and two cancellations at once.

**Files.** `lease_pay.py`, `lease_db.py` (columns, `a3_payroll_export`), `lease_admin.py`, `lease_portal.py`,
`lease_ops.py`, `lease_help.py`, `lease_notify.py`, templates `lease_invoice.html`, `lease_invoices.html`,
`lease_payroll.html`, `lease_portal_invoices.html`, a new `lease_mail_invoice_cancel.html`, `tests/test_lease_*.py`,
docs. Outside the list: none (`auth.super_required` is used, not changed).

**Въпроси към офиса (C1)**

1. Кой може да анулира фактура? *По подразбиране: само администратор (потребител с пълни права).*
2. Издадената фактура се поправя в счетоводната програма (кредитно известие или анулиране — решава
   счетоводителят). Нашата програма само отбелязва, че е анулирана, с причина и номер на документа за поправка.
   Така ли? *По подразбиране: да.*
3. Ако по фактурата вече има записано плащане — може ли да се анулира? *По подразбиране: не, докато офисът не реши
   какво става с платените пари (връщане или приспадане от следващата фактура).*
4. Одобрена проформа, по която още няма данъчна фактура — да може да се върне за поправка, без анулиране?
   *По подразбиране: да.*
5. След анулиране часовете за месеца се отключват само за офиса, с причина. Трябва ли работодателят да потвърди
   поправените часове отново? *По подразбиране: не (заданието: потвърден отчет се променя от администратор, с
   причина в журнала).*
6. Да вижда ли работодателят анулираната фактура в портала, с надпис „Анулирана“? *По подразбиране: да.*
7. Да получава ли работодателят имейл, когато фактура е анулирана? *По подразбиране: да.*
8. Ако часовете се поправят, след като ведомостта за месеца е изнесена към счетоводството — програмата да
   предупреждава ли на страницата „Ведомост“? *По подразбиране: да, само предупреждение.*

---

## C2. The reservation: the hold, and „probation, then open-ended“ (Q2)

**His words:** „2 дни е лош ПРИМЕР. резервацията е плаваща според нуждите на работодателя, но в 99%% е
изпитатален срок = например 3 месеца + безсрочен след това“.

**Spec and mockups.** Spec 4.4: the employer „избира желана начална дата и брой седмици/месеци“; „Срокът на
резервацията по подразбиране е 2 работни дни и се настройва от администратора“; „Ако никой не потвърди до края на
срока, резервацията изтича“. Mockup 3: „Работникът се пази за вас 5 работни дни“ (mockup 4 says the same in
other words); mockup 4's durations: „6 месеца“, „3 месеца“. Spec 5.1: an assignment has „крайна дата (осигурена работа до)“ and a notice „30 дни преди крайна дата“.
Spec 6, Резервация: „желана начална дата, продължителност, валидна до“.

**Two readings of his words.**
- **(а) The hold** — how long the worker is kept for the employer until the office confirms: „плаваща според
  нуждите на работодателя“ = not a fixed 2 days for everyone.
- **(б) The length of the work** — „в 99% е изпитателен срок = например 3 месеца + безсрочен след това“ = the
  employer takes the worker on probation (e.g. 3 months) and then with no end date.

**What is built.** The hold: one setting, „Срок на резервацията (работни дни)“ = 2, the same for every reservation;
the date is stored per reservation (`a3_reservation.hold_until`). The length: 1, 2, 3, 4, 6, 8 weeks or 1–6, 9, 12
months (`lease_reserve.DURATIONS`); the confirmation form requires an end date (start + length). An assignment with
no end date is already allowed in the base (`a2_assignment.end_date` may be empty) and leasing already shows it as
„На работа“ with no free-from date, not reservable by anyone else (`lease_status`), and „без край“ in the portal —
but no page can create one.

**Proposal (covers both readings).**
- **(а)** The setting stays the default for a new reservation; the office can change „Пази се до“ on any pending
  reservation (a date from today on), journaled; the portal and the expiry use the new date.
- **(б)** A new length in the portal's and the office's form: „Изпитателен срок N месеца, после безсрочно“ (N from a
  new setting, default 3). Stored on the reservation (`open_ended` = 1, the probation as its length). On
  confirmation the assignment gets no end date and a probation end (`a3_assignment.probation_until`). A notice
  `notice_days` before the probation ends („изпитателният срок на … изтича на …“). Ending such an assignment is the
  existing „Прекрати“. Payroll and invoices do not change (they follow the hours).

**Touches.** Tables: `a3_reservation` (+`open_ended`), `a3_assignment` (+`probation_until`), a new setting
`probation_months`; `a2_assignment` unchanged (the empty end date is already allowed). Pages: the portal's worker
page and list (the reservation form), „Моите резервации“, „Работници при нас“ („изпитателен до …“), staff
reservation and assignment pages, the home page notices. Mails: the new-reservation mail and the notice mail.
Help texts. Existing data: `open_ended` = 0 for every reservation already in the base, so nothing changes for them.
Not checked: how the main program's own A2 assignment page shows an assignment with no end date.

**Tests.** a probation reservation from the portal → confirmed → assignment with no end and the probation date;
the worker not reservable by another employer; the notice inside the window; the office changes „Пази се до“ and
the reservation expires on the new date, not the old; old reservations unchanged; the setting changes N.

**Files.** `lease_reserve.py`, `lease_db.py`, `lease_admin.py`, `lease_portal.py`, `lease_ops.py`, `lease_help.py`,
templates `lease_portal_worker.html`, `lease_portal_workers.html`, `lease_portal_reservations.html`,
`lease_portal_at_us.html`, `lease_reservation.html`, `lease_reservations.html`, `lease_assignment.html`,
`lease_home.html`, `lease_mail_reservation.html`, `lease_mail_notice.html`, tests, docs. Outside the list: none.

**Въпроси към офиса (C2)**

1. „2 дни е лош пример“ — за кое става дума: (а) колко дни работникът се пази, докато потвърдим резервацията, или
   (б) за колко време работодателят го взима? *По подразбиране: правим и двете — (а) офисът може да смени „Пази се
   до“ на всяка резервация, а срокът в настройките остава 2 работни дни; (б) нов избор „изпитателен срок, после
   безсрочно“.*
2. Колко месеца е изпитателният срок по подразбиране? *По подразбиране: 3 месеца (настройка).*
3. След изпитателния срок назначението е без крайна дата: в портала работникът е „На работа“ и друг работодател не
   може да го резервира, докато назначението не бъде прекратено. Така ли? *По подразбиране: да.*
4. Известие преди края на изпитателния срок — до кого и колко дни преди? *По подразбиране: до офиса, 30 дни преди
   (като за края на назначение).*
5. Да остане ли и изборът „брой седмици/месеци“ за кратки наемания? *По подразбиране: да, както е сега.*

---

## C3. Every document expiry date in the base (Q6)

**His words:** „базата да показва и пази всички срокове“.

**Spec and mockups.** Spec 3, pulled from the current system: „статус на документите (виза D, разрешение за
работа, ЕРПР) и срокове на валидност“. Spec 5.1: „Известие 30 дни преди … изтичане на виза или разрешение за
работа“. Spec 6, Работник: „срок на виза/разрешение“. Spec 4.3: „Неактивен — Напуснал, изтекли документи и др.“ —
not visible, not reservable. Mockup 3: „Документи: валидни до 09.2027“.

**What the main program keeps today (its worker tables, not leasing's).**

| Document | Column | Typed where | Expiry? |
|---|---|---|---|
| Passport | `candidate.passport_expiry` | the worker form (required field); the passport reader (`/mrz`) fills it | yes |
| Residence (ЕРПР / „Срок на пребиваване“) | `candidate.residence_until`; `a1_case_progress.residence_until` (Staff Management cases) | the schedule / the case stages | yes |
| Work permit | `permit_date` (candidate and case) | the schedule / the case stages | **no** — help: „Датата, на която е получено разрешението от Миграция“ |
| Visa D | `visa_date` (candidate and case) | the schedule / the case stages | **no** — help: „Датата, на която е получена визата“ |

There is no column for the visa's or the work permit's valid-until date. The main program warns on the residence
date only (`reports.py`, `dashboard.html`, `reports.html`, `mail_residence.html`). Leasing reads the residence date
only (`lease_source`): the portal's „Документи: валидни до“ and the leasing notices use it.

**PC copy:** 48 workers, 48 Staff Management case rows: passport expiry 0, residence date 0 (worker and case),
permit date 0, visa date 0, arrival date 0. The live base: not looked at.

**Proposal (a change to the main program's worker tables — outside lane L1; the operator decides who builds it).**
- Two new dates where the Staff Management case stages are kept (`a1_case_progress`) and, if wanted, in the
  Staff Consulting schedule (`candidate`): `visa_until` („Виза D валидна до“) and `work_permit_until`
  („Разрешение за работа валидно до“). `residence_until` stays the ЕРПР / residence term; the passport stays on the
  worker.
- Typed on the case stages page and the schedule; the Excel import accepts the two new columns; help texts.
- The main program's expiry report, dashboard card and mail cover all four dates, each by name.
- Leasing (lane L1, after that): `lease_source` reads the four dates; the portal's „Документи: валидни до“ = the
  earliest; the notices list each document with its own date.
- Existing workers: the dates are typed by the office (the passport reader fills the passport date), or imported
  from an Excel file with the new columns. Nothing is guessed or derived.

**Files outside the list (main program):** `db.py` (two columns, ADD COLUMN), `case_pipeline.py`
(`PROGRESS_FIELDS`), `schedule.py` and `pipeline.py` (if the schedule gets them), `help.py`, `importer.py`,
`sm_import.py`, `reports.py`, `templates/_card.html`, `templates/dashboard.html`, `templates/reports.html`,
`templates/mail_residence.html`, and their tests. Inside: `lease_source.py`, `lease_status.py`, `lease_ops.py`,
`lease_workers.py`, the portal worker templates, tests.

**Tests.** each new date typed, kept and shown; the import fills them; the report and the mail list each document;
leasing shows the earliest in the portal and a notice per document; a worker without dates unchanged.

**Въпроси към офиса (C3)**

1. Кои срокове да пази базата за всеки работник? Предложение: паспорт (има го), виза D валидна до (ново),
   разрешение за работа валидно до (ново), ЕРПР / срок на пребиваване (има го). Още нещо? *По подразбиране: тези
   четири.*
2. Къде да се въвеждат — в етапите на случая (Staff Management) или в профила на работника? *По подразбиране: в
   етапите на случая; паспортът остава в профила.*
3. „Документи: валидни до“ в портала — коя дата да показва? *По подразбиране: най-ранната от сроковете.*
4. Известие преди изтичане — за всеки документ поотделно, 30 дни преди, до офиса? *По подразбиране: да; до
   работодателя — не.*
5. Работник с изтекъл документ — да се скрива ли сам от портала (заданието: „Неактивен — изтекли документи“)?
   *По подразбиране: не сам; офисът получава известие и решава (бутонът „Неактивен“ съществува).*
6. Датите на сегашните работници — кой ги въвежда? *По подразбиране: офисът, ръчно (паспортът — със скенера на
   паспорта) или с Excel файл с новите колони.*

---

## C4. Statutory values the program cannot hold as one number (Q8, after B1)

B1 filled the values that are one number (`docs/lease-calc.md` §4). These were found but not filled; each needs a
decision, some a change to the calculation (`lease_calc.py`, `lease_pay.py`, `lease_db.py`, settings page — all in
the list).

| Value | Law (`docs/lease-calc.md` §4.2–4.3) | Today | Proposal |
|---|---|---|---|
| Minimum insurable income | per qualification group of the profession, applied to the days worked | one monthly number, empty = no minimum | per profession group, prorated by days worked — only after the accountant states the rule |
| Night work | an amount per hour (0,93 € in 2026), not a coefficient | night hours have no coefficient; with such hours the payroll stops and says so | a setting „нощен труд — добавка, € на час“, paid as amount × night hours |
| Overtime on a rest day (+75 %) | КТ чл. 262, ал. 1, т. 2 | one overtime type (1,5) | a fifth hour type, only if needed |
| Overtime on an official holiday | чл. 262 and чл. 264 together — an interpretation | not handled | the accountant's rule first |
| Work-accident rate inside 19,02 % | 0,5 % holds for activity 78 | activity 78 assumed | confirm the main activity |
| Billing coefficients when the contract has no rate | commercial, not law | equal to the pay coefficients (1,5; empty; 2) — an assumption | confirm |
| Part of a month | — | not prorated | the accountant's rule |

**Въпроси към офиса и счетоводителя (C4)**

1. Минималният осигурителен доход зависи от професията и се смята за отработените дни. Програмата има едно число
   за целия месец и затова сега е празно (без минимум). Да го направим ли по професия и за отработените дни?
   *По подразбиране: да, след като счетоводителят потвърди правилото; дотогава — празно.*
2. Нощен труд: законът дава добавка в евро на час (0,93 € за 2026 г.), не коефициент. Да добавим ли такава
   настройка? *По подразбиране: да, 0,93 € на час.*
3. Извънреден труд в почивен ден (+75 %) — нужен ли е отделен вид часове? *По подразбиране: не, докато не потрябва.*
4. Извънреден труд в официален празник — как се смята? *По подразбиране: не се смята отделно, докато
   счетоводителят не каже.*
5. Основната дейност на Staff Management по КИД 78 ли е? От нея зависи вноската за трудова злополука (сега 0,5 %).
   *По подразбиране: 78.*
6. Цена за фактуриране на извънредни и празнични часове, когато договорът не казва друго — същият коефициент като
   за заплатата (1,5 и 2)? *По подразбиране: да.*
7. Осигуровки за непълен месец — пропорционално ли? *По подразбиране: не (както е сега), докато счетоводителят не
   каже.*

---

## C5. Who pays the contributions while a worker is leased (Q5, after B2)

**His words:** „този който плаща осигуровките“. **Built and kept (B2, `bbbefbd`):** the employer of record defaults
to the worker's employer in the base (`candidate.employer_id`), the main employer of the worker's case — the
employer on the labour contract, the insurer that pays (КСО чл. 5, ал. 1; чл. 6, ал. 3). The pages now say
„Работодател по трудов договор (плаща осигуровките)“. **PC copy:** 48 of 48 workers have Уран Логистикс ЕООД, with
the role „Преходен работодател“. The live base: not looked at. No code either way: the setting
„Работодател по трудов договор“ or the confirmation form changes it.

**Въпрос към офиса (C5)**

1. Докато работникът е преотдаден на клиент, Уран Логистикс ЕООД ли остава работодател по трудовия договор и
   плаща осигуровките му? Ако е друга фирма — коя? *По подразбиране: Уран Логистикс ЕООД (както е сега).*

---

## C6. Sex, citizenship and position empty in the Staff Management base (Q16, after B3)

**His words:** „????? на паспорта пише ПОЛ“. **Found (B3, `92e98d5`):** leasing reads exactly the fields the
passport reader fills on the worker form (`candidate.gender`, `candidate.citizenship_id`); a test carries a
passport through `/mrz` to the portal. They are empty because the Staff Management batch import
(`sm_import.import_sm_batch`) has no sex, citizenship or position column, and no passport was read on these
workers. **PC copy:** sex 0 of 48, citizenship 0 of 48, worker position 0 of 48, case position 0 of 48. The live
base: not looked at.

**Where the position should come from.** Leasing shows the leasing profile's „Професия“ (`a3_worker.profession`,
typed on `/leasing/workers/<id>`), else the worker's position in the base (`candidate.position_id`). The position on
the worker's Staff Management case (`"case".position_id`) is not read today. Proposal: profile → worker → newest
case (`lease_source.py`, in the list).

**Two ways to fill sex and citizenship for the workers already in the base.**
- (а) No code: the office reads each worker's passport with the existing passport reader on the worker form (it
  fills sex, citizenship, birth date and passport expiry).
- (б) A main-program change, outside the list: the batch import accepts „Пол“, „Гражданство“, „Позиция“ columns,
  and filling empty fields of workers already in the base (never overwriting a typed value) — `sm_import.py`,
  `importer.py`, their tests.

**Въпроси към офиса (C6)**

1. Пол и гражданство на сегашните работници — как да се попълнят: (а) офисът сканира паспорта на всеки работник в
   профила му (бутонът го има), или (б) Excel файл с колони „Пол“ и „Гражданство“? *По подразбиране: (а), без
   промяна в програмата.*
2. Професията в портала: от профила за преотдаване („Професия“), ако е празна — от позицията на работника в базата,
   ако и тя е празна — от позицията в случая му. Така ли? *По подразбиране: да.*

---

## C7. The Cyrillic name on three portal pages, the PDFs and the mails (Q1, after B4)

**Found (B4, REPORT.md „Personal data in the portal“).** The worker list, the worker page and the reservations
show the Latin name only (`—` if empty). „Работници при нас“, „Часове“, the invoice and annex PDFs and the two
mails to the employer show the Latin name, else the Cyrillic one (`lease_ops.assignments`). The test of forbidden
fields treats the Cyrillic name as never shown. **PC copy:** 0 of 48 workers lack a Latin name, so it does not
happen there. **Proposal:** the portal, the PDFs and the mails use the Latin name only; the office cannot confirm a
reservation for a worker with no Latin name (the form says „впишете името на латиница в базата“), so every leased
worker has one. Files: `lease_ops.py`, `lease_admin.py`, `lease_reserve.py`, tests — all in the list.

**Въпрос към офиса (C7)**

1. Ако работник няма име на латиница, в момента работодателят вижда името му на кирилица в „Работници при нас“,
   в „Часове“, във фактурата и в писмата. Да показваме ли само латиница, а резервация за работник без име на
   латиница да не може да се потвърди, докато не се впише? *По подразбиране: да.*

---

## C8. Which documents stages mean „free / can be reserved“ (Q4, asked again)

**His words:** „свободен/може да се резервира“. They say what „ready“ means; they do not name the stages. **Built:**
the setting „Етапи с готови документи“ (`docs_ready_stages`) = „Пристигане България“, „Работещ“; a worker in those
stages with no assignment is „Свободен“, in any earlier stage „Подготовка документи“ (a preliminary reservation).

**Въпрос към офиса (C8)**

1. Кои етапи от документите означават „свободен, може да се резервира“? Сега: „Пристигане България“ и „Работещ“.
   Да останат ли? *По подразбиране: да (настройка, може да се смени без програмист).*
