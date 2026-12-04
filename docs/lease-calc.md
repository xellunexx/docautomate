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

## 4. Values to confirm with the accountant

Nothing below is filled in from memory; the program ships them empty and refuses a payroll until they are set.

| Value | Where | Value to use |
|---|---|---|
| Worker's social and health insurance rate | `employee_contribution_rate` | |
| Employer's social and health insurance rate | `employer_contribution_rate` | |
| Income tax rate | `income_tax_rate` | |
| Minimum monthly insurable income (for this activity/position) | `min_insurable_income` | |
| Maximum monthly insurable income | `max_insurable_income` | |
| Overtime pay supplement (coefficient over the regular rate) | `pay_coefficients["overtime"]` | |
| Night work supplement | `pay_coefficients["night"]` | |
| Holiday work supplement | `pay_coefficients["holiday"]` | |
| Are contributions on part of a month (start or end mid-month) prorated? | not modelled | |
| Billing coefficients for overtime, night, holiday when the contract has no rate | `billing_coefficient` per line | |
| VAT rate on the invoices | `invoice(..., vat_rate)` | |
| Rounding: per line to the cent, half up? | `rounding` | |
| Is the tax base gross − worker's contributions (and nothing else)? | step 3 above | |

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

- Any statutory value: none is in the code; the table above is for the accountant.
- Proration of contributions for a part of a month, annual tax adjustments, sick leave and paid leave: not
  modelled.
