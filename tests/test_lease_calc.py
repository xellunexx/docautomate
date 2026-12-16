"""lease_calc (lane L2 contract): pay, invoice and margin arithmetic. Every rate below is a TEST value, invented
for the arithmetic; none is a Bulgarian statutory value (docs/lease-calc.md, values to confirm)."""
import random
from decimal import Decimal as D

import pytest

from docautomate.lease_calc import (CalcError, Deduction, InvoiceLineIn, PayrollSettings, dec, invoice, margin,
                                    payslip, round_money, validate_settings)


def settings(**kw):
    base = dict(pay_coefficients={"regular": D(1)}, employee_contribution_rate=D(0), employer_contribution_rate=D(0),
                income_tax_rate=D(0))
    base.update(kw)
    return PayrollSettings(**base)


# ---------------------------------------------------------------------------------------- the spec and mockup 7

def test_spec_example_5_5_margin_702_40():
    """168 h at 3.20 pay and 10.00 billing, 240 contributions, 200 accommodation -> 702.40. The spec gives 240 as an
    amount: with gross 537.60 no rate gives exactly 240, so the test reaches it with a minimum insurable income of
    960 and an employer rate of 25 % (both invented, conditional like the example's own numbers)."""
    slip = payslip({"regular": D(168)}, D("3.20"), [],
                   settings(employer_contribution_rate=D("0.25"), min_insurable_income=D(960)))
    assert (slip.gross, slip.net, slip.employer_contributions) == (D("537.60"), D("537.60"), D("240.00"))
    inv = invoice([InvoiceLineIn("Ramesh Kumar", "Готвач", "regular", D(168), D("10.00"))], D(0))
    assert inv.net == D("1680.00")
    m = margin(inv.net, [slip], {"accommodation": D(200)})
    assert m.margin == D("702.40")
    assert (m.gross_pay, m.employer_contributions, m.net_extra_costs) == (D("537.60"), D("240.00"), D("200"))


@pytest.mark.parametrize("hours,net,vat,gross", [(700, "5950.00", "1190.00", "7140.00"),
                                                 (690, "5865.00", "1173.00", "7038.00"),
                                                 (512, "4352.00", "870.40", "5222.40"),
                                                 (344, "2924.00", "584.80", "3508.80")])
def test_mockup_7_rows_at_8_50(hours, net, vat, gross):
    inv = invoice([InvoiceLineIn("всички", "Общ работник", "regular", D(hours), D("8.50"))], D("0.20"))
    assert (inv.net, inv.vat, inv.gross) == (D(net), D(vat), D(gross))
    assert inv.hours_total == D(hours)


# ---------------------------------------------------------------------------------------- payslip

def test_mixed_hour_types_order_of_operations():
    s = settings(pay_coefficients={"regular": D(1), "overtime": D("1.5"), "night": D("1.25")},
                 employee_contribution_rate=D("0.10"), employer_contribution_rate=D("0.20"), income_tax_rate=D("0.10"))
    slip = payslip({"regular": D(160), "overtime": D(10), "night": D(8)}, D("4.00"), [], s)
    assert [(ln.hour_type, ln.rate, ln.amount) for ln in slip.lines] == [
        ("regular", D("4.00"), D("640.00")), ("overtime", D("6.000"), D("60.00")), ("night", D("5.0000"), D("40.00"))]
    assert slip.hours_total == D(178) and slip.gross == D("740.00")
    assert slip.employee_contributions == D("74.00") and slip.taxable_base == D("666.00") and slip.tax == D("66.60")
    assert slip.net == D("599.40") and slip.employer_contributions == D("148.00") and slip.total_cost == D("888.00")


def test_zero_hours_gives_zeros_even_with_a_minimum_insurable_income():
    s = settings(employee_contribution_rate=D("0.1"), employer_contribution_rate=D("0.2"), income_tax_rate=D("0.1"),
                 min_insurable_income=D(1000))
    slip = payslip({"regular": D(0)}, D("4.00"), [], s)
    assert (slip.gross, slip.insurable_base, slip.employee_contributions, slip.tax, slip.net,
            slip.employer_contributions) == (0, 0, 0, 0, 0, 0)
    assert slip.lines == ()


def test_a_deduction_larger_than_the_pay_leaves_net_zero_and_a_shortfall():
    s = settings(employee_contribution_rate=D("0.10"), income_tax_rate=D("0.10"))
    slip = payslip({"regular": D(100)}, D("5.00"), [Deduction("accommodation", "Квартира", D(400)),
                                                    Deduction("advance", "Аванс", D(100))], s)
    # 500.00 gross, 50.00 contributions, 45.00 tax -> 405.00 before deductions
    assert slip.net_before_deductions == D("405.00")
    assert [d.amount for d in slip.deductions] == [D("400.00"), D("5.00")]
    assert slip.net == D(0) and slip.shortfall == D("95.00")


def test_insurable_income_limits():
    s = settings(employee_contribution_rate=D("0.10"), employer_contribution_rate=D("0.20"),
                 min_insurable_income=D(1000), max_insurable_income=D(2000))
    low = payslip({"regular": D(100)}, D("5.00"), [], s)
    high = payslip({"regular": D(300)}, D("10.00"), [], s)
    assert (low.insurable_base, low.employee_contributions, low.employer_contributions) == (D(1000), D("100.00"), D("200.00"))
    assert (high.insurable_base, high.employee_contributions, high.employer_contributions) == (D(2000), D("200.00"), D("400.00"))
    assert high.taxable_base == D("2800.00")                     # gross − employee contributions, not the base


@pytest.mark.parametrize("value,step,expected", [("2.345", "0.01", "2.35"), ("2.344", "0.01", "2.34"),
                                                 ("-2.345", "0.01", "-2.35"), ("2.125", "0.05", "2.15"),
                                                 ("24.1425", "0.01", "24.14")])
def test_rounding_half_up(value, step, expected):
    assert round_money(D(value), D(step)) == D(expected)


def test_each_line_is_rounded_once_and_totals_are_sums_of_rounded_lines():
    # 7.25 h x 3.33 = 24.1425 -> 24.14 and 7.25 h x 4.995 (overtime 1.5) = 36.21375 -> 36.21; gross 60.35
    s = settings(pay_coefficients={"regular": D(1), "overtime": D("1.5")})
    slip = payslip({"regular": D("7.25"), "overtime": D("7.25")}, D("3.33"), [], s)
    assert [ln.amount for ln in slip.lines] == [D("24.14"), D("36.21")] and slip.gross == D("60.35")
    inv = invoice([InvoiceLineIn("a", "x", "regular", D("0.25"), D("10.01")),
                   InvoiceLineIn("b", "x", "regular", D("0.25"), D("10.01"))], D("0.20"))
    # each line 2.5025 -> 2.50; net 5.00 (not round(5.005) = 5.01); VAT 1.00
    assert [ln.amount for ln in inv.lines] == [D("2.50"), D("2.50")] and inv.net == D("5.00") and inv.vat == D("1.00")


def test_float_is_refused_everywhere():
    with pytest.raises(CalcError, match="float"):
        dec(3.2)
    with pytest.raises(CalcError, match="float"):
        payslip({"regular": D(1)}, 3.2, [], settings())
    with pytest.raises(CalcError, match="float"):
        invoice([InvoiceLineIn("a", "x", "regular", 8.0, D(10))], D("0.2"))
    with pytest.raises(CalcError, match="float"):
        margin(100.0, [], {})
    assert dec("3,20") == D("3.20") and dec(5) == D(5)


def test_incomplete_settings_are_listed_in_plain_words_and_stop_a_payroll():
    empty = PayrollSettings(pay_coefficients={})
    problems = validate_settings(empty, ["regular", "overtime"])
    assert "Осигуровки за сметка на работника: не е въведена ставка" in problems
    assert "Данък върху доходите: не е въведена ставка" in problems
    assert "Коефициент за редовни часове: трябва да е 1" in problems
    assert "Коефициент за „overtime“: не е въведен" in problems
    assert validate_settings(settings(min_insurable_income=D(3), max_insurable_income=D(2))) == [
        "Минималният осигурителен доход е над максималния"]
    assert any("дроб от 0 до 1" in p for p in validate_settings(settings(income_tax_rate=D(10))))
    with pytest.raises(CalcError, match="не е въведена ставка"):
        payslip({"regular": D(8)}, D(4), [], empty)
    with pytest.raises(CalcError, match="overtime"):                # used but no coefficient
        payslip({"regular": D(8), "overtime": D(2)}, D(4), [], settings())
    assert validate_settings(settings()) == []
    built = PayrollSettings.build({"regular": "1", "overtime": ""}, "0,10", "0.20", "0.10", "", None)
    assert built.employee_contribution_rate == D("0.10") and "overtime" not in built.pay_coefficients
    assert built.min_insurable_income is None


# ---------------------------------------------------------------------------------------- invoice

def test_missing_rate_for_an_hour_type_falls_back_and_says_so():
    inv = invoice([InvoiceLineIn("Ramesh", "Готвач", "regular", D(160), D("10.00")),
                   InvoiceLineIn("Ramesh", "Готвач", "overtime", D(10), None, D("10.00"), D("1.5")),
                   InvoiceLineIn("Ramesh", "Готвач", "night", D(8), D("12.00")),
                   InvoiceLineIn("Sunita", "Камериерка", "holiday", D(8), None, D("8.50"))], D("0.20"))
    assert inv.fallback_lines == (1, 3)
    assert [(ln.rate, ln.amount, ln.fallback) for ln in inv.lines] == [
        (D("10.00"), D("1600.00"), False), (D("15.000"), D("150.00"), True), (D("12.00"), D("96.00"), False),
        (D("8.50"), D("68.00"), True)]
    assert inv.net == D("1914.00") and inv.vat == D("382.80") and inv.gross == D("2296.80")
    assert inv.hours_by_worker == {"Ramesh": {"regular": D(160), "overtime": D(10), "night": D(8)},
                                   "Sunita": {"holiday": D(8)}}
    assert inv.hours_by_type == {"regular": D(160), "overtime": D(10), "night": D(8), "holiday": D(8)}
    with pytest.raises(CalcError, match="няма ставка"):
        invoice([InvoiceLineIn("a", "Готвач", "overtime", D(1), None, None)], D("0.2"))


def test_invoice_total_equals_the_sum_of_its_lines_property():
    rnd = random.Random(20261204)
    for _ in range(300):
        lines = [InvoiceLineIn(f"w{rnd.randint(1, 5)}", "x", rnd.choice(["regular", "overtime", "night"]),
                               D(rnd.randint(0, 2000)) / 4, D(rnd.randint(0, 3000)) / 100) for _ in range(rnd.randint(0, 12))]
        inv = invoice(lines, D(rnd.randint(0, 25)) / 100)
        assert inv.net == sum((ln.amount for ln in inv.lines), D(0))
        assert inv.gross == inv.net + inv.vat
        assert inv.hours_total == sum((h for w in inv.hours_by_worker.values() for h in w.values()), D(0))
        assert all(ln.amount == ln.amount.quantize(D("0.01")) for ln in inv.lines)


# ---------------------------------------------------------------------------------------- margin

def test_a_recovered_deduction_is_not_also_a_cost_and_advances_are_never_costs():
    slip = payslip({"regular": D(100)}, D("5.00"), [Deduction("accommodation", "Квартира", D(150)),
                                                    Deduction("advance", "Аванс", D(50))], settings())
    m = margin(D(1000), [slip], {"accommodation": D(200), "transport": D(30)})
    assert m.recovered == {"accommodation": D(150), "transport": D(0)}
    assert m.net_extra_costs == D(80)                               # 200 − 150 + 30
    assert m.margin == D(1000) - D("500.00") - D(0) - D(80)
    over = payslip({"regular": D(100)}, D("5.00"), [Deduction("transport", "Транспорт", D(90))], settings())
    assert margin(D(1000), [over], {"transport": D(30)}).recovered == {"transport": D(30)}   # never above the cost
    with pytest.raises(CalcError, match="непознат вид"):
        margin(D(1), [], {"advance": D(1)})


def test_a_month_with_two_rates_is_one_payslip_so_limits_and_tax_apply_once():
    s = settings(employee_contribution_rate=D("0.10"), income_tax_rate=D("0.10"), min_insurable_income=D(1000))
    one = payslip({"regular": D(80)}, D("4.00"), [], s, more=[("regular", D(80), D("5.00"))])
    assert [ln.amount for ln in one.lines] == [D("320.00"), D("400.00")] and one.gross == D("720.00")
    assert one.insurable_base == D(1000) and one.employee_contributions == D("100.00")      # the minimum once
    two = [payslip({"regular": D(80)}, rate, [], s) for rate in (D("4.00"), D("5.00"))]
    assert sum(x.employee_contributions for x in two) == D("200.00")                        # twice: wrong
    with pytest.raises(CalcError, match="float"):
        payslip({"regular": D(1)}, D(1), [], s, more=[("regular", 1.5, D(1))])


def test_apportion_keeps_the_sum_exact():
    from docautomate.lease_calc import apportion, total
    assert apportion(D("100.00"), [D(1), D(1), D(1)]) == [D("33.34"), D("33.33"), D("33.33")]
    assert apportion(D("10.00"), [D("537.60"), D(0)]) == [D("10.00"), D("0.00")]
    assert apportion(D("5.00"), [D(0), D(0)]) == [D("2.50"), D("2.50")]
    rnd = random.Random(7)
    for _ in range(300):
        amount = D(rnd.randint(-100000, 100000)) / 100
        ws = [D(rnd.randint(0, 5000)) / 100 for _ in range(rnd.randint(1, 6))]
        parts = apportion(amount, ws)
        assert total(parts) == amount and all(p == p.quantize(D("0.01")) for p in parts)
    assert apportion(D(1), []) == []
    with pytest.raises(CalcError, match="float"):
        total([1.5])


def test_percent_from_the_settings_and_back():
    from docautomate.lease_calc import as_percent, percent
    assert percent("13,78") == D("0.1378") and percent("") is None and percent(None) is None
    assert f"{as_percent(D('0.20')):f}" == "20" and f"{as_percent(D('0.095')):f}" == "9.5"
