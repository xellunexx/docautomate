# lease_calc — pay, invoice and margin arithmetic (lane L2, built by L1)

Lane L2 did not run. On the operator's note, lane L1 wrote the three L2 files on branch `sm/leasing` exactly
as `leasing-L2-calc.md` asks: `docautomate/lease_calc.py`, `tests/test_lease_calc.py`, this file. The module is
standard library only, `Decimal` in and out (a float is refused), no database, no Flask, no clock, no global
state. An independent review comes before any merge.

## BLOCKED

Nothing.

## CONTRACT CHANGES

None removed or renamed. Added, because the contract needed them to be usable:

- `InvoiceLineIn(worker, position, hour_type, hours, billing_rate=None, regular_rate=None, billing_coefficient=None)`:
  the input line. The contract names worker, position, hour type, hours, billing rate; the fallback rule ("a
  missing billing rate falls back to the regular rate times an optional billing coefficient") needs the
  regular rate and the coefficient on the line too.
- `PayrollSettings.build(...)`: the same settings from stored text („0,10“ or „0.10“; empty = not set).
- `Payslip.net_before_deductions` (gross − employee contributions − tax), `Payslip.insurable_base`,
  `Payslip.lines` (`PayLine`: hour type, hours, rate × coefficient, amount).
- `Margin.recovered` and `Margin.net_extra_costs` (how "a deduction recovered from the worker is not also
  counted as a cost" is applied, below).
- `payslip(..., *, more=())`: optional `(hour_type, hours, hourly_rate)` for hours at another rate in the
  same month (the worker changed assignment). They join the same gross, so the insurable income limits
  and the tax apply once per month; two separate payslips would apply the minimum twice (tested).
- `total(values)` (sum, floats refused) and `apportion(amount, weights)` (a rounded amount split by weights,
  largest remainder, shares always add up exactly): the screens use them so that no money arithmetic
  happens outside this module (margin by employer shares a worker's month cost by the gross earned at each).
- `percent('13,78') -> 0.1378` and `as_percent(0.2) -> 20`: the settings page takes percents.
- `dec(value)`, `round_money(value, step)`, `CalcError`, `DEDUCTION_KINDS`, `COST_KINDS`.

**Rates are fractions:** 0.20 means 20 %. `validate_settings` refuses a rate outside 0 to 1, so 20 typed by
mistake for 20 % is caught.

## 1. The contract as built

| Name | What |
|---|---|
| `HOUR_TYPES` | `regular`, `overtime`, `night`, `holiday` (defaults; every function takes any keys) |
| `PayrollSettings` | `pay_coefficients` per hour type (regular = 1), `employee_contribution_rate`, `employer_contribution_rate`, `income_tax_rate`, optional `min_insurable_income`, `max_insurable_income` (per month), `rounding` (0.01) |
| `validate_settings(settings, hour_types)` | list of problems in plain words (Bulgarian, for the screens); empty = complete |
| `payslip(hours_by_type, hourly_rate, deductions, settings)` | `Payslip`; raises `CalcError` when the settings are incomplete |
| `invoice(lines, vat_rate, rounding=0.01)` | `Invoice` with lines, net, VAT, gross, hours per type and per worker (the annex), the lines that used the fallback |
| `margin(invoice_net, payslips, extra_costs)` | `Margin` with each component |

## 2. Formulas in plain words

**Pay (one worker, one month, one hourly rate):**

1. For each hour type: amount = hours × hourly rate × the type's coefficient, rounded. Gross = sum of the amounts.
2. Insurable base = gross; raised to the minimum insurable income and cut to the maximum, when they are set.
   With no hours there is no base (no contributions on a month without work).
3. Worker's contributions = base × worker's rate, rounded. Taxable base = gross − worker's contributions.
4. Tax = taxable base × tax rate, rounded. Net before deductions = gross − contributions − tax.
5. Deductions (accommodation, transport, advance, other) in the order given, each rounded, each taken at most
   up to what is left. Net never goes below zero; what does not fit is the **shortfall**, returned for the
   caller to carry to the next month or to record.
6. Staff Management's contributions = base × employer rate, rounded. Total cost = gross + those contributions.

**Invoice (one employer, one period):** each line = hours × billing rate, rounded. When the line has no agreed
rate for its hour type, the rate is the position's regular rate × the hour type's billing coefficient (1 when
not given) and the line is marked. Net = sum of the lines. VAT = net × VAT rate, rounded. Gross = net + VAT.

**Margin:** invoice net − gross pay − Staff Management's contributions − (extra costs − recovered). Extra
costs are what Staff Management carries: accommodation, transport, other. A deduction of the same kind taken
from a worker's pay is money that came back, so it lowers that cost, at most to zero for the kind. Advances
are pay paid early, never a cost; they are already inside gross pay.

## 3. Order of operations and rounding points

Every money line is rounded **once**, half up, to the `rounding` step (0.01 by default): each pay line, the
worker's contributions, the tax, each deduction, the employer's contributions, each invoice line, the VAT.
Every total is the **sum of rounded lines**, never a rounded sum: two invoice lines of 2.5025 give 2.50 + 2.50
= 5.00, not round(5.005) = 5.01 (tested). Rates × coefficients are not rounded (6.000 for 4.00 × 1.5).

## 4. Statutory values (turn 4, Q8: „full fetch from the web“)

Fetched on **2026-12-04** from official sources (the acts in the State Gazette or as published by НОИ, НЗОК, МТСП,
ИА ГИТ; pages of НАП and НОИ). They are the values in force on that day. They are the **defaults** behind
„Настройки“ (`lease_db.SETTINGS`, `lease_db.DEFAULT_HOUR_TYPES`): they live in the code only, so a value saved in a
base is never replaced, and every one of them can be changed on the page.

### 4.1 What the program uses by default

| Setting | Default | How it is made up |
|---|---|---|
| `employee_contribution_pct` | 13,78 % | pensions 6,58 + universal pension fund 2,2 + sickness and maternity 1,4 + unemployment 0,4 + health 3,2 |
| `employer_contribution_pct` | 19,02 % | pensions 8,22 + universal pension fund 2,8 + sickness and maternity 2,1 + unemployment 0,6 + work accident 0,5 + health 4,8 (guaranteed receivables fund 0) |
| `income_tax_pct` | 10 % | on gross − the worker's contributions |
| `max_insurable_income` | 2 300,00 euro/month | from 1.08.2026 |
| `min_insurable_income` | empty | not pre-filled, see 4.3 |
| `vat_pct` | 20 % | standard rate |
| overtime: pay / billing coefficient | 1,5 / 1,5 | overtime on a working day, +50 % |
| holiday: pay / billing coefficient | 2 / 2 | work on an official holiday, at least double |
| night: pay / billing coefficient | empty / empty | the law adds an amount per hour, not a coefficient, see 4.3 |

The two totals are the same for a worker born before 1 January 1960 (pensions 11,02 / 8,78, no universal pension
fund) and for one born after 31 December 1959 (pensions 8,22 / 6,58 + universal pension fund 2,8 / 2,2):
11,02 + 2,1 + 0,6 + 0,5 + 4,8 = 19,02 and 8,78 + 1,4 + 0,4 + 3,2 = 13,78. Checked by hand, not by a test.

### 4.2 Every value, its act and its source

| Value | Number | Act and article | Source | In force from | Fetched |
|---|---|---|---|---|---|
| Pensions, born after 31.12.1959 | 14,8 %: employer 8,22, worker 6,58 | КСО чл. 6, ал. 1, т. 2 and т. 4; ал. 3, т. 9 | https://www.nssi.bg/wp-content/uploads/KSO.pdf (НОИ's text, consolidated to ДВ бр. 79/2024); НАП, „Наръчник по задължително социално и здравно осигуряване … 2026“, фиш I.I.7.1 („не са променени от 2018 г.“) | 1.01.2018 | 2026-12-04 |
| Pensions, born before 1.01.1960 | 19,8 %: employer 11,02, worker 8,78 | КСО чл. 6, ал. 1, т. 1 and т. 4; ал. 3, т. 8 | as above | 1.01.2018 | 2026-12-04 |
| Sickness and maternity | 3,5 %: 2,1 / 1,4 (60:40) | КСО чл. 6, ал. 1, т. 5; ал. 3, т. 7 | as above | 1.01.2009 (ratio) | 2026-12-04 |
| Unemployment | 1 %: 0,6 / 0,4 (60:40) | КСО чл. 6, ал. 1, т. 6; ал. 3, т. 7 | as above | 1.01.2009 (ratio) | 2026-12-04 |
| Work accident and occupational disease, activity 78 „Дейности по наемане и предоставяне на работна сила“ | 0,5 %, employer only | КСО чл. 6, ал. 1, т. 7 and ал. 6; Закон за бюджета на ДОО за 2026 г. чл. 14, приложения № 2 and № 2А (row 78) | https://dv.parliament.bg/DVWeb/showMaterialDV.jsp?idMat=244982 (ДВ бр. 68 от 28.07.2026) | 1.01.2026 (0,5 in both annexes) | 2026-12-04 |
| Guaranteed receivables fund | 0 % | Закон за бюджета на ДОО за 2026 г. чл. 15, ал. 1 | https://dv.parliament.bg/DVWeb/showMaterialDV.jsp?idMat=244982 | 1.01.2026 | 2026-12-04 |
| Universal pension fund (born after 31.12.1959) | 5 %: employer 2,8, worker 2,2 | КСО чл. 157, ал. 1, т. 1, б. „в“ and ал. 3 | https://www.nssi.bg/wp-content/uploads/KSO.pdf | 1.01.2016 (split) | 2026-12-04 |
| Health insurance | 8 % | Закон за бюджета на НЗОК за 2026 г. чл. 2 | https://dv.parliament.bg/DVWeb/showMaterialDV.jsp?idMat=244981 (ДВ бр. 68 от 28.07.2026) | 1.01.2026 | 2026-12-04 |
| Health insurance split | 60:40 → 4,8 / 3,2 | ЗЗО чл. 40, ал. 1, т. 1 („2010 г. и следващите години – 60:40“) | НЗОК's text of ЗЗО, https://www.nhif.bg/upload/28199/ (an older consolidation); НЗОК, „Мотиви към проекта на ЗБНЗОК 2026“, https://www.nhif.bg/upload/32132/ („Съотношението … за 2026 г. е 60:40“) | 1.01.2010 | 2026-12-04 |
| Maximum monthly insurable income | 2 300,00 euro (2 111,64 from 1.01 to 31.07.2026) | Закон за бюджета на ДОО за 2026 г. чл. 9, т. 2, б. „в“ (т. 1, б. „в“) | https://dv.parliament.bg/DVWeb/showMaterialDV.jsp?idMat=244982; НАП https://nra.bg/wps/portal/nra/osiguryavane/osiguritelen-dohod-2; НОИ https://www.noi.bg/dohod01082026/ | 1.08.2026 | 2026-12-04 |
| Minimum monthly insurable income, activities 62–82 incl. 78 (row 70 of annex 1А), by qualification group 1 … 9 | 936,00; 826,00; 771,00; 716,00; 620,20; 620,20; 661,00; 661,00; 620,20 euro | Закон за бюджета на ДОО за 2026 г. чл. 9, т. 2, б. „а“, приложение № 1А; КСО чл. 6, ал. 2, т. 3 and ал. 3 | https://dv.parliament.bg/DVWeb/showMaterialDV.jsp?idMat=244982 | 1.08.2026 | 2026-12-04 |
| Minimum monthly wage | 620,20 euro | ПМС № 243 от 13.11.2025 (ДВ бр. 98 от 18.11.2025) | НАП https://nra.bg/wps/portal/nra/actualno/vpisvane_v_registura_na_zaetostta_vuv_vruzka_s_opredelenata_mrz_ot_01.01.2026 | 1.01.2026 | 2026-12-04 |
| Income tax on employment income | 10 % of the month's base = taxable income − the worker's mandatory contributions | ЗДДФЛ чл. 48 (rate), чл. 42 (monthly advance tax on employment income) | НАП https://nra.bg/wps/wcm/connect/agency/site/taxes/danak-vurhu-dohodite-na-fizicheski-lica („Размер на данъка – 10 %“) and НАП's page on advance tax (found by search, its text quoted in the search result) | not checked | 2026-12-04 |
| VAT, standard rate | 20 % | ЗДДС чл. 66 | НАП https://nra.bg/wps/wcm/connect/agency/site/taxes/dds-v-balgariya („Стандартна ставка на данъка – 20% (по чл. 66 от ЗДДС)“) | — | 2026-12-04 |
| Overtime | at least +50 % working day, +75 % rest day, +100 % official holiday, +50 % summarised working time | КТ чл. 262, ал. 1, т. 1–4 | МТСП, https://www.mlsp.government.bg/uploads/37/politiki/trud/zakonodatelstvo/kodeks-na-truda22.pdf (consolidated to ДВ бр. 62/2022; the article's last change shown: ДВ бр. 100/1992) | 1992 | 2026-12-04 |
| Work on an official holiday | at least double the pay, overtime or not | КТ чл. 264 | as above | 1992 | 2026-12-04 |
| Night work (22:00–6:00) | an extra amount per hour of at least 0,15 % of the minimum wage and at least 0,51 euro → 0,93 euro per hour at 620,20 | КТ чл. 261; Наредба за структурата и организацията на работната заплата чл. 8 (изм. ДВ бр. 115 от 30.12.2025) | ИА „Главна инспекция по труда“, the regulation's text (2026-01) at https://www.gli.government.bg/sites/default/files/upload/documents/2026-01/ | 1.01.2026 | 2026-12-04 |

Limits of these sources, said plainly: the НОИ text of КСО is consolidated only to ДВ бр. 79/2024 and the МТСП text
of the Labour Code only to ДВ бр. 62/2022; the later amendments were not read article by article. For КСО the 2026
budget law (§ 6) changes only чл. 6, ал. 5 and adds ал. 5а (civil servants and the judiciary), and НАП's 2026
handbook gives the same rates. НАП's 2026 handbook sheet was read from a copy on kik-info.com (НАП's own page lists
the handbook; its files did not open for this session). The Ministry of Finance site refuses automated fetching, so
its text of ЗДДФЛ and ЗДДС was not opened; НАП's pages were used.

### 4.3 Found but not pre-filled (the program cannot hold them as one number)

- **Minimum insurable income.** The law gives it per qualification group of the worker's profession and applies it
  to the days actually worked; the program has one monthly number and applies it to the whole month. Pre-filling
  620,20 would take contributions on 620,20 from a worker who worked ten days. Empty = no minimum (as before).
  Design question C4 in `docs/leasing-turn4-design.md`.
- **Night work.** An amount per hour (0,93 euro in 2026), not a coefficient over the pay rate. Night hours have no
  default coefficient; with hours of that type and no coefficient the payroll says so and stops (as before). C4.
- **Overtime on a rest day (+75 %).** The program has one overtime type (1,5). A rest-day overtime type does not
  exist; such hours would need their own type. C4.
- **Overtime on an official holiday.** КТ чл. 262 (+100 %) and чл. 264 (double) both apply; how they combine is an
  interpretation (МТСП's answers say four times the pay), not a number in the act. Not applied. C4.
- **Work accident 0,5 %** holds for activity 78. If Staff Management's main registered activity is another, the
  employer total changes (0,4 – 1,1 %). An assumption for the operator.

### 4.4 Changes for 2027 already published

- Закон за бюджета на ДОО за 2026 г. § 6, т. 1 (new КСО чл. 6, ал. 5а, т. 2): from 1.01.2027 a new split for civil
  servants and the judiciary (КСО чл. 4, ал. 1, т. 2, 3, 10). Not leased workers; recorded, not applied.
- The minimum wage for 2027 (660 euro) was found only as a draft decree on strategy.bg and in the press; its
  publication in the State Gazette was **not** verified on 2026-12-04. Not applied.
- The 2027 budget laws (ДОО, НЗОК) were drafts on 2026-12-04; no 2027 rate or income limit is recorded.

### 4.5 Still to confirm with the accountant

| Value | Where | Default now |
|---|---|---|
| Billing coefficients for overtime, night, holiday when the contract has no rate (commercial, not statutory) | `bill_coef` per hour type | equal to the pay coefficient (1,5; empty; 2) — an assumption |
| Staff Management's main economic activity (work accident rate, minimum insurable income row) | `employer_contribution_pct` | activity 78 assumed |
| Are contributions on part of a month prorated? | not modelled | — |
| Rounding: per line to the cent, half up? | `rounding` | 0,01, half up |

## 5. Tests

`python -m pytest tests/test_lease_calc.py`: **23 passed** (2026-12-04). They cover the spec's example
5.5 (margin 702.40), all four rows of mockup 7 at 8.50 per hour (700 h → 5 950.00 / 1 190.00 / 7 140.00, 512 h
→ 4 352.00 / 870.40 / 5 222.40, and 690 h, 344 h), mixed hour types, zero hours, a deduction larger than the
pay, the insurable income limits, rounding edges, floats refused, incomplete settings, the fallback rate, a
property check (300 random invoices: total = sum of lines) and the margin's recovered costs, a month with two pay rates (limits and tax once) and `apportion` (300 random splits add up exactly).

Example 5.5 gives „Осигуровки 240“ as an amount. With gross 537.60 no rate gives exactly 240.00, so the test
reaches it with an invented minimum insurable income of 960 and an employer rate of 25 % — conditional numbers,
like the example's own.

## 6. Not measured

- The statutory values (§ 4) were fetched and written down; none was compared with a payroll made by an
  accountant. The proration of the minimum insurable income, night work as an amount per hour and rest-day overtime
  are not modelled (§ 4.3).
- Proration of contributions for a part of a month, annual tax adjustments, sick leave and paid leave: not
  modelled.
