"""Turn 4 (the operator's answers to the open questions, 2026-12-04).

B1 (Q8): the Bulgarian statutory values in force on 2026-12-04 are the defaults behind „Настройки“; every value, its
act and article, its source and the date it was fetched are in docs/lease-calc.md. A value typed in an existing
base is never replaced. The other tests in the lane files keep their invented rates (tests/test_lease_pay.py)."""
from decimal import Decimal

from docautomate import lease_calc, lease_db, lease_pay
from test_lease_ops import ym
from test_lease_pay import month_of_work
from test_lease_portal import db, lapp, seed, staff  # noqa: F401  (fixtures)

# docs/lease-calc.md, „Statutory values“: 13,78 = 6,58 + 2,2 + 1,4 + 0,4 + 3,2; 19,02 = 8,22 + 2,8 + 2,1 + 0,6 + 0,5
# + 4,8 (ТЗПБ 0,5 for activity 78); 10 income tax; 2 300 maximum insurable income; 20 VAT
STATUTORY = {"employee_contribution_pct": "13.78", "employer_contribution_pct": "19.02", "income_tax_pct": "10",
             "max_insurable_income": "2300", "vat_pct": "20", "min_insurable_income": ""}


def test_b1_a_new_leasing_base_starts_with_the_statutory_values_in_force_on_2026_12_04(lapp):
    conn = db(lapp)
    s = lease_db.settings(conn)
    assert {k: s[k] for k in STATUTORY} == STATUTORY
    t = {x["key"]: x for x in lease_db.hour_types(conn)}
    assert (t["overtime"]["pay_coef"], t["overtime"]["bill_coef"]) == ("1.5", "1.5")     # КТ чл. 262, ал. 1, т. 1
    assert (t["holiday"]["pay_coef"], t["holiday"]["bill_coef"]) == ("2", "2")           # КТ чл. 264
    assert (t["night"]["pay_coef"], t["night"]["bill_coef"]) == ("", "")   # НСОРЗ чл. 8: an amount, not a coefficient
    ps = lease_pay.payroll_settings(conn)
    conn.close()
    # 200 h × 5,00 = 1 000,00: worker 13,78 % = 137,80; tax 10 % of 862,20 = 86,22; net 775,98; firm 19,02 % = 190,20
    slip = lease_calc.payslip({"regular": Decimal("200")}, Decimal("5.00"), [], ps)
    assert (slip.employee_contributions, slip.tax, slip.net, slip.employer_contributions) == (
        Decimal("137.80"), Decimal("86.22"), Decimal("775.98"), Decimal("190.20"))
    # 3 000,00 gross: contributions only on the maximum 2 300,00 → 316,94 and 437,46; tax 10 % of 2 683,06 = 268,31
    slip = lease_calc.payslip({"regular": Decimal("200")}, Decimal("15.00"), [], ps)
    assert (slip.insurable_base, slip.employee_contributions, slip.employer_contributions, slip.tax, slip.net) == (
        Decimal("2300"), Decimal("316.94"), Decimal("437.46"), Decimal("268.31"), Decimal("2414.75"))


def test_b1_the_payroll_runs_on_a_new_base_without_typing_a_rate(lapp, staff):
    ns = seed(lapp)
    _aid, first, _last = month_of_work(lapp, ns)        # 80 h × 5,00 + 4 h overtime × 7,50 = 430,00
    page = staff.get(f"/leasing/payroll?m={ym(first)}").get_data(as_text=True)
    assert "Ведомостта не може да се смята" not in page
    # worker 13,78 % = 59,25; tax 10 % of 370,75 = 37,08; net 333,67; firm 19,02 % = 81,79
    for v in ("430,00", "59,25", "37,08", "333,67", "81,79"):
        assert v in page, v


def test_b1_a_value_already_typed_in_an_existing_base_is_kept(lapp):
    """Guard: the defaults live in the code, never in the base; a row someone saved wins, an emptied value too."""
    conn = db(lapp)
    conn.execute("INSERT INTO a3_setting (key, value) VALUES ('employee_contribution_pct', '12.5'), ('vat_pct', '')")
    conn.commit()
    s = lease_db.settings(conn)
    assert (s["employee_contribution_pct"], s["vat_pct"]) == ("12.5", "")
    assert conn.execute("SELECT count(*) FROM a3_setting").fetchone()[0] == 2     # nothing else was written
    conn.close()


# ---------------------------------------------------------------------------------------- B2 (Q5): employer of record

def test_b2_the_employer_of_record_is_named_as_the_one_who_pays_the_contributions(lapp, staff):
    """Q5: „този който плаща осигуровките“. The base has no field that says who pays; the default is the worker's
    employer in the base, the main employer of the worker's case, i.e. the employer on the labour contract, who is
    the insurer that pays (КСО чл. 5, ал. 1; чл. 6, ал. 3). The pages say so in those words."""
    from test_help import _in_help_json
    from test_lease_portal import portal, reserve
    ns = seed(lapp)
    a = portal(lapp, ns.ta)
    reserve(a, ns.ramesh)
    conn = db(lapp)
    rid = conn.execute("SELECT id FROM a3_reservation").fetchone()[0]
    conn.close()
    for url, control in (("/leasing/settings", "set:employer_of_record_id"),
                         (f"/leasing/reservations/{rid}", "as:employer_of_record_id")):
        html = staff.get(url).get_data(as_text=True)
        assert "Работодател по трудов договор (плаща осигуровките)" in html, url
        texts = {c["key"]: c["text"] for c in _in_help_json(html)["page"]["controls"]}
        assert "плаща осигуровките" in texts[control], url


# ---------------------------------------------------------------------------------------- B3 (Q16): sex, citizenship

def test_b3_the_sex_and_nationality_read_from_a_passport_reach_leasing(lapp, staff):
    """Q16: „на паспорта пише ПОЛ“. Passport → /mrz (the reader the worker form uses) → the form's fields `gender`
    and `citizenship_id` → leasing, which reads exactly those two (lease_source). Guard: passes before and after; the
    PC copy is empty because the Staff Management batch import has no such columns and no passport was read there
    (docs/leasing-turn4-design.md, C6). The save itself is the worker form's; here it is done by SQL."""
    from docautomate import lease_source
    from test_lease_portal import portal
    from test_mrz import make_mrz
    ns = seed(lapp)
    form = staff.get(f"/candidates/{ns.anil}").get_data(as_text=True)
    assert 'name="gender"' in form and 'name="citizenship_id"' in form
    fields = staff.post("/mrz", data={"mrz_text": make_mrz(surname="KUMAR", given="ANIL", nat="NPL", sex="F")}
                        ).get_json()["fields"]
    conn = db(lapp)
    nepal = conn.execute("SELECT id, name FROM country WHERE iso3='NPL'").fetchone()
    assert (fields["gender"], fields["citizenship_id"]) == ("F", nepal["id"])
    conn.execute("UPDATE candidate SET gender=?, citizenship_id=? WHERE id=?",
                 (fields["gender"], fields["citizenship_id"], ns.anil))
    conn.commit()
    w = lease_source.workers(conn, [ns.anil])[0]
    conn.close()
    assert (w.gender, w.country) == ("F", nepal["name"])
    assert nepal["name"] in portal(lapp, ns.ta).get(f"/naem/rabotnik/{ns.anil}").get_data(as_text=True)
