"""Pay, invoice and margin arithmetic for leasing (lane L2 contract, written by L1 on the operator's note).

Pure functions and frozen dataclasses: standard library only, Decimal in and out (a float is refused with a
clear error), no database, no Flask, no clock, no global state. No Bulgarian rate, coefficient or threshold is
built in: every rate is a parameter the admin enters (docs/lease-calc.md, "values to confirm with the
accountant"). Rates are fractions: 0.20 means 20 %.

Order of operations and rounding (docs/lease-calc.md §3): every money line is rounded once, half up, to the
`rounding` step (default 0.01); every total is the sum of rounded lines; nothing is rounded twice.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Iterable, Mapping

HOUR_TYPES = ("regular", "overtime", "night", "holiday")
DEDUCTION_KINDS = ("accommodation", "transport", "advance", "other")
COST_KINDS = ("accommodation", "transport", "other")      # costs Staff Management may carry and recover
CENT = Decimal("0.01")
ZERO = Decimal("0")


class CalcError(ValueError):
    """Wrong input (a float, a negative amount, an unknown kind, settings that do not allow the run)."""


def dec(value, name: str = "стойност") -> Decimal:
    """Decimal from Decimal, int or text ('3.20' or '3,20'). Float and bool are refused: binary floats cannot
    hold 3.20 exactly, so money from a float would be wrong by fractions of a cent."""
    if isinstance(value, bool) or isinstance(value, float):
        raise CalcError(f"{name}: дробно число (float) не се приема – подайте Decimal или текст")
    if isinstance(value, Decimal):
        d = value
    elif isinstance(value, int):
        d = Decimal(value)
    elif isinstance(value, str):
        try:
            d = Decimal(value.strip().replace(" ", "").replace(",", "."))
        except InvalidOperation as exc:
            raise CalcError(f"{name}: „{value}“ не е число") from exc
    else:
        raise CalcError(f"{name}: неподдържан вид {type(value).__name__}")
    if not d.is_finite():
        raise CalcError(f"{name}: невалидно число")
    return d


def _opt(value, name):
    return None if value is None or (isinstance(value, str) and not value.strip()) else dec(value, name)


def round_money(value: Decimal, step: Decimal = CENT) -> Decimal:
    """Half up to the step (0.01 by default): 2.345 -> 2.35, -2.345 -> -2.35.

    An amount too large to hold in cents (Decimal's 28 digits) or a step of 0 is a CalcError, the same refusal as
    every other wrong input, so a page shows it instead of failing (battery S3-03)."""
    if not step or step <= 0:
        raise CalcError("Закръгляне: стъпката трябва да е над 0")
    try:
        return (value / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step
    except InvalidOperation as exc:
        raise CalcError(f"Сумата {value} е твърде голяма за изчисление – проверете ставките и сумите") from exc


# ---------------------------------------------------------------- settings

@dataclass(frozen=True)
class PayrollSettings:
    pay_coefficients: Mapping[str, Decimal]               # hour type -> multiplier of the hourly rate; regular 1
    employee_contribution_rate: Decimal | None = None     # worker's share of social and health insurance
    employer_contribution_rate: Decimal | None = None     # Staff Management's share
    income_tax_rate: Decimal | None = None
    min_insurable_income: Decimal | None = None           # per month; contributions are at least on this base
    max_insurable_income: Decimal | None = None           # per month; contributions are at most on this base
    rounding: Decimal = CENT

    @staticmethod
    def build(pay_coefficients: Mapping[str, object], employee_contribution_rate=None, employer_contribution_rate=None,
              income_tax_rate=None, min_insurable_income=None, max_insurable_income=None,
              rounding=CENT) -> "PayrollSettings":
        """From text or Decimal values (as stored in the settings); empty text means not set."""
        coefs = {str(k): dec(v, f"коефициент „{k}“") for k, v in pay_coefficients.items()
                 if v is not None and str(v).strip() != ""}
        return PayrollSettings(
            pay_coefficients=coefs,
            employee_contribution_rate=_opt(employee_contribution_rate, "осигуровки за сметка на работника"),
            employer_contribution_rate=_opt(employer_contribution_rate, "осигуровки за сметка на работодателя"),
            income_tax_rate=_opt(income_tax_rate, "данък"),
            min_insurable_income=_opt(min_insurable_income, "минимален осигурителен доход"),
            max_insurable_income=_opt(max_insurable_income, "максимален осигурителен доход"),
            rounding=dec(rounding, "закръгляне"))


def validate_settings(settings: PayrollSettings, hour_types: Iterable[str] = ("regular",)) -> list[str]:
    """What stops a payroll run, in plain words (empty list = the settings are complete)."""
    problems = []
    rates = [("employee_contribution_rate", "Осигуровки за сметка на работника"),
             ("employer_contribution_rate", "Осигуровки за сметка на работодателя"),
             ("income_tax_rate", "Данък върху доходите")]
    for attr, label in rates:
        v = getattr(settings, attr)
        if v is None:
            problems.append(f"{label}: не е въведена ставка")
        elif not (ZERO <= v < 1):
            problems.append(f"{label}: ставката е дроб от 0 до 1 (напр. 0,10 за 10 %), а е {v}")
    coefs = settings.pay_coefficients
    if coefs.get("regular") != Decimal(1):
        problems.append("Коефициент за редовни часове: трябва да е 1")
    for t in hour_types:
        c = coefs.get(t)
        if c is None:
            problems.append(f"Коефициент за „{t}“: не е въведен")
        elif c <= 0:
            problems.append(f"Коефициент за „{t}“: трябва да е над 0")
    lo, hi = settings.min_insurable_income, settings.max_insurable_income
    for v, label in ((lo, "Минимален осигурителен доход"), (hi, "Максимален осигурителен доход")):
        if v is not None and v < 0:
            problems.append(f"{label}: не може да е отрицателен")
    if lo is not None and hi is not None and lo > hi:
        problems.append("Минималният осигурителен доход е над максималния")
    if settings.rounding <= 0:
        problems.append("Закръгляне: стъпката трябва да е над 0")
    return problems


# ---------------------------------------------------------------- payslip

@dataclass(frozen=True)
class Deduction:
    kind: str          # accommodation | transport | advance | other
    label: str
    amount: Decimal


@dataclass(frozen=True)
class PayLine:
    hour_type: str
    hours: Decimal
    rate: Decimal          # hourly rate × coefficient
    amount: Decimal        # rounded once


@dataclass(frozen=True)
class Payslip:
    lines: tuple[PayLine, ...]
    hours_total: Decimal
    gross: Decimal
    insurable_base: Decimal
    employee_contributions: Decimal
    taxable_base: Decimal
    tax: Decimal
    net_before_deductions: Decimal
    deductions: tuple[Deduction, ...]      # the amounts actually taken (each at most what was left)
    deductions_total: Decimal
    net: Decimal                           # never below zero
    shortfall: Decimal                     # deductions that did not fit into the pay; carried by the caller
    employer_contributions: Decimal
    total_cost: Decimal                    # gross + employer contributions


def _check_kind(kind: str) -> str:
    if kind not in DEDUCTION_KINDS:
        raise CalcError(f"Удръжка: непознат вид „{kind}“ (квартира, транспорт, аванс, друго)")
    return kind


def payslip(hours_by_type: Mapping[str, object], hourly_rate, deductions: Iterable[Deduction],
            settings: PayrollSettings, *, more: Iterable[tuple] = ()) -> Payslip:
    """The month of one worker. `more`: (hour_type, hours, hourly_rate) for hours at another rate in the same
    month (the worker changed assignment); they join the same gross, so the insurable limits and the tax apply
    once per month.

    1. line per hour type = round(hours × rate × coefficient); gross = sum of lines;
    2. insurable base = gross, raised to the minimum and cut to the maximum insurable income when set (no base
       when gross is 0);
    3. employee contributions = round(base × employee rate); taxable base = gross − employee contributions;
    4. tax = round(taxable base × tax rate); net before deductions = gross − employee contributions − tax;
    5. deductions in the given order, each at most what is left; what does not fit is the shortfall;
    6. employer contributions = round(base × employer rate); total cost = gross + employer contributions.
    """
    rate = dec(hourly_rate, "часова ставка")
    parts = [(t, h, rate) for t, h in hours_by_type.items()] + [tuple(x) for x in more]
    used = []
    for t, h, r in parts:
        h = dec(h, f"часове „{t}“")
        if h < 0:
            raise CalcError(f"Часове „{t}“: не може да са отрицателни")
        if dec(r, "часова ставка") < 0:
            raise CalcError("Часова ставка: не може да е отрицателна")
        if h != 0:
            used.append(t)
    problems = validate_settings(settings, used)
    if problems:
        raise CalcError("; ".join(problems))
    step = settings.rounding
    lines, hours_total = [], ZERO
    for t, h, r in parts:
        h = dec(h, f"часове „{t}“")
        if h == 0:
            continue
        r = dec(r, "часова ставка") * settings.pay_coefficients[t]
        lines.append(PayLine(t, h, r, round_money(h * r, step)))
        hours_total += h
    gross = sum((ln.amount for ln in lines), ZERO)
    base = gross
    if gross > 0 and settings.min_insurable_income is not None:
        base = max(base, settings.min_insurable_income)
    if settings.max_insurable_income is not None:
        base = min(base, settings.max_insurable_income)
    ee = round_money(base * settings.employee_contribution_rate, step)
    taxable = max(gross - ee, ZERO)
    tax = round_money(taxable * settings.income_tax_rate, step)
    before = gross - ee - tax
    left, taken, short = max(before, ZERO), [], ZERO
    for dd in deductions:
        amount = dec(dd.amount, f"удръжка „{dd.label}“")
        if amount < 0:
            raise CalcError(f"Удръжка „{dd.label}“: не може да е отрицателна")
        _check_kind(dd.kind)
        amount = round_money(amount, step)
        part = min(amount, left)
        left -= part
        short += amount - part
        taken.append(Deduction(dd.kind, dd.label, part))
    taken_total = sum((x.amount for x in taken), ZERO)
    er = round_money(base * settings.employer_contribution_rate, step)
    return Payslip(lines=tuple(lines), hours_total=hours_total, gross=gross, insurable_base=base,
                   employee_contributions=ee, taxable_base=taxable, tax=tax, net_before_deductions=before,
                   deductions=tuple(taken), deductions_total=taken_total, net=max(before, ZERO) - taken_total,
                   shortfall=short, employer_contributions=er, total_cost=gross + er)


# ---------------------------------------------------------------- invoice

@dataclass(frozen=True)
class InvoiceLineIn:
    worker: str
    position: str
    hour_type: str
    hours: object
    billing_rate: object = None              # agreed rate for this hour type; None = not agreed
    regular_rate: object = None              # the position's regular rate, for the fallback
    billing_coefficient: object = None       # fallback multiplier for this hour type; None = 1


@dataclass(frozen=True)
class InvoiceLine:
    worker: str
    position: str
    hour_type: str
    hours: Decimal
    rate: Decimal
    amount: Decimal
    fallback: bool                           # rate = regular rate × coefficient (no agreed rate for the type)


@dataclass(frozen=True)
class Invoice:
    lines: tuple[InvoiceLine, ...]
    net: Decimal
    vat_rate: Decimal
    vat: Decimal
    gross: Decimal
    hours_total: Decimal
    hours_by_type: Mapping[str, Decimal]
    hours_by_worker: Mapping[str, Mapping[str, Decimal]]     # the annex: worker -> hour type -> hours
    fallback_lines: tuple[int, ...] = field(default_factory=tuple)


def invoice(lines: Iterable[InvoiceLineIn], vat_rate, rounding: Decimal = CENT) -> Invoice:
    """Each line = round(hours × rate); net = sum of lines; VAT = round(net × VAT rate); gross = net + VAT."""
    vat_rate = dec(vat_rate, "ДДС")
    rounding = dec(rounding, "закръгляне")
    if rounding <= 0:
        raise CalcError("Закръгляне: стъпката трябва да е над 0")
    if not (ZERO <= vat_rate < 1):
        raise CalcError(f"ДДС: ставката е дроб от 0 до 1 (напр. 0,20), а е {vat_rate}")
    out, fallbacks = [], []
    by_type: dict[str, Decimal] = {}
    by_worker: dict[str, dict[str, Decimal]] = {}
    for i, ln in enumerate(lines):
        hours = dec(ln.hours, f"часове на {ln.worker}")
        if hours < 0:
            raise CalcError(f"Часове на {ln.worker}: не може да са отрицателни")
        rate = _opt(ln.billing_rate, f"ставка за {ln.position}")
        fallback = False
        if rate is None:
            regular = _opt(ln.regular_rate, f"редовна ставка за {ln.position}")
            if regular is None:
                raise CalcError(f"{ln.position}, „{ln.hour_type}“: няма ставка за фактуриране")
            coef = _opt(ln.billing_coefficient, f"коефициент за „{ln.hour_type}“")
            rate = regular * (coef if coef is not None else Decimal(1))
            fallback = True
            fallbacks.append(i)
        if rate < 0:
            raise CalcError(f"Ставка за {ln.position}: не може да е отрицателна")
        out.append(InvoiceLine(ln.worker, ln.position, ln.hour_type, hours, rate,
                               round_money(hours * rate, rounding), fallback))
        by_type[ln.hour_type] = by_type.get(ln.hour_type, ZERO) + hours
        w = by_worker.setdefault(ln.worker, {})
        w[ln.hour_type] = w.get(ln.hour_type, ZERO) + hours
    net = sum((x.amount for x in out), ZERO)
    vat = round_money(net * vat_rate, rounding)
    return Invoice(lines=tuple(out), net=net, vat_rate=vat_rate, vat=vat, gross=net + vat,
                   hours_total=sum(by_type.values(), ZERO), hours_by_type=by_type, hours_by_worker=by_worker,
                   fallback_lines=tuple(fallbacks))


# ---------------------------------------------------------------- margin

@dataclass(frozen=True)
class Margin:
    invoice_net: Decimal
    gross_pay: Decimal
    employer_contributions: Decimal
    extra_costs: Mapping[str, Decimal]       # carried by Staff Management, per kind
    recovered: Mapping[str, Decimal]         # of those, taken back from the workers' pay (deductions)
    net_extra_costs: Decimal                 # extra costs − recovered
    margin: Decimal


def margin(invoice_net, payslips: Iterable[Payslip], extra_costs: Mapping[str, object] | None = None) -> Margin:
    """invoice net − gross pay − employer contributions − (extra costs − what the workers paid back).

    A deduction recovered from the worker is not counted as a cost: gross pay already counts the whole pay as
    Staff Management's cost, and a deduction of the same kind as a carried cost (accommodation, transport,
    other) offsets that cost, at most up to it. Advances are pay paid early, never a cost."""
    net = dec(invoice_net, "фактура без ДДС")
    slips = list(payslips)
    costs = {}
    for k, v in (extra_costs or {}).items():
        if k not in COST_KINDS:
            raise CalcError(f"Разход: непознат вид „{k}“ (квартира, транспорт, друго)")
        amount = dec(v, f"разход „{k}“")
        if amount < 0:
            raise CalcError(f"Разход „{k}“: не може да е отрицателен")
        costs[k] = amount
    taken: dict[str, Decimal] = {}
    for s in slips:
        for dd in s.deductions:
            if dd.kind in COST_KINDS:
                taken[dd.kind] = taken.get(dd.kind, ZERO) + dd.amount
    recovered = {k: min(costs[k], taken.get(k, ZERO)) for k in costs}
    gross = sum((s.gross for s in slips), ZERO)
    er = sum((s.employer_contributions for s in slips), ZERO)
    extra = sum(costs.values(), ZERO) - sum(recovered.values(), ZERO)
    return Margin(invoice_net=net, gross_pay=gross, employer_contributions=er, extra_costs=costs,
                  recovered=recovered, net_extra_costs=extra, margin=net - gross - er - extra)


# ---------------------------------------------------------------- helpers for the screens (totals, sharing a cost)

def total(values: Iterable[object]) -> Decimal:
    """Sum of money or hours (already rounded lines); floats refused like everywhere else."""
    return sum((dec(v, "сума") for v in values), ZERO)


def apportion(amount, weights: Iterable[object], step: Decimal = CENT) -> list[Decimal]:
    """Split a rounded amount by weights (e.g. a worker's month cost over the employers by the gross earned at
    each): each share rounded to the step, the remainder steps given to the largest fractions, so the shares
    always add up to the amount exactly. All weights zero: equal shares."""
    amount = dec(amount, "сума")
    ws = [dec(w, "тегло") for w in weights]
    if not ws:
        return []
    if any(w < 0 for w in ws):
        raise CalcError("Тегло: не може да е отрицателно")
    if sum(ws, ZERO) == 0:
        ws = [Decimal(1)] * len(ws)
    whole = sum(ws, ZERO)
    units = (amount / step).to_integral_value(rounding=ROUND_HALF_UP)
    raw = [units * w / whole for w in ws]
    base = [r.to_integral_value(rounding="ROUND_FLOOR") for r in raw]
    left = int(units - sum(base, ZERO))            # floor never overshoots, so 0 <= left < len(ws)
    for i in sorted(range(len(ws)), key=lambda i: (raw[i] - base[i]), reverse=True)[:left]:
        base[i] += 1
    return [b * step for b in base]


def percent(value) -> Decimal | None:
    """A rate typed as a percent in the settings ('13,78') -> the fraction lease_calc works with (0.1378);
    empty -> None (not set)."""
    d = _opt(value, "процент")
    return None if d is None else d / 100


def as_percent(rate) -> Decimal:
    """0.2 -> 20 (for showing a stored fraction as a percent)."""
    return (dec(rate, "ставка") * 100).normalize()
