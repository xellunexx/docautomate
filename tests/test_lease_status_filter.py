"""Item 3: В модула „Преотдаване“ се показват всички работници със статус различен от „Нов“ или „Отказ“."""
from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401


def test_leasing_shows_all_statuses_except_nov_and_otkaz(lapp, staff):  # noqa: F811
    ns = seed(lapp)
    conn = db(lapp)
    w = "INSERT INTO candidate (name_lat, name_cyr, gender, status, employer_id) VALUES (?,?,?,?,?)"
    c_nov = conn.execute(w, ("Nov Worker", "Нов Работник", "M", "Нов", ns.eor)).lastrowid
    c_otkaz = conn.execute(w, ("Otkaz Worker", "Отказ Работник", "M", "Отказ", ns.eor)).lastrowid
    c_mig = conn.execute(w, ("Migracia Worker", "Миграция Работник", "M", "Подаден Миграция", ns.eor)).lastrowid
    c_fired = conn.execute(w, ("Fired Worker", "Уволнен Работник", "M", "Уволнен", ns.eor)).lastrowid
    c_left = conn.execute(w, ("Left Worker", "Избягал Работник", "M", "Избягал", ns.eor)).lastrowid
    conn.commit()
    conn.close()

    office_html = staff.get("/leasing/workers").get_data(as_text=True)
    assert "Nov Worker" not in office_html
    assert "Otkaz Worker" not in office_html
    assert "Migracia Worker" in office_html
    assert "Fired Worker" in office_html
    assert "Left Worker" in office_html

    a = portal(lapp, ns.ta)
    portal_html = a.get("/naem/").get_data(as_text=True)
    assert "Nov Worker" not in portal_html
    assert "Otkaz Worker" not in portal_html
    assert "Migracia Worker" in portal_html
    assert "Fired Worker" in portal_html
    assert "Left Worker" in portal_html
    assert a.get(f"/naem/rabotnik/{c_nov}").status_code == 404
    assert a.get(f"/naem/rabotnik/{c_otkaz}").status_code == 404
    assert a.get(f"/naem/rabotnik/{c_mig}").status_code == 200


def test_stale_sm_nov_case_does_not_hide_progressed_worker(lapp, staff):  # noqa: F811
    ns = seed(lapp)
    conn = db(lapp)
    # the leasing test app is a Стаф Консултинг database, which holds no Стаф Мениджмънт type of its own
    ct = conn.execute("INSERT INTO case_type (name, residence_period, pipeline_family) VALUES"
                      " ('СМ вид', '3 години', 'sm')").lastrowid
    w = "INSERT INTO candidate (name_lat, name_cyr, gender, status, employer_id) VALUES (?,?,?,?,?)"
    c_prog = conn.execute(w, ("StaleCase Progressed", "Стар Случай", "M", "Подаден Миграция", ns.eor)).lastrowid
    case_prog = conn.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id) VALUES (?,?,?)',
                             (c_prog, ns.eor, ct)).lastrowid
    conn.execute("INSERT INTO a1_case_progress (case_id, status) VALUES (?, 'Нов')", (case_prog,))

    c_rej = conn.execute(w, ("StaleCase Rejected", "Отказан Случай", "M", "Подаден Миграция", ns.eor)).lastrowid
    case_rej = conn.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id) VALUES (?,?,?)',
                            (c_rej, ns.eor, ct)).lastrowid
    conn.execute("INSERT INTO a1_case_progress (case_id, status) VALUES (?, 'Отказ')", (case_rej,))
    conn.commit()
    conn.close()

    office_html = staff.get("/leasing/workers").get_data(as_text=True)
    assert "StaleCase Progressed" in office_html
    assert "StaleCase Rejected" not in office_html

    a = portal(lapp, ns.ta)
    assert a.get(f"/naem/rabotnik/{c_prog}").status_code == 200
    assert a.get(f"/naem/rabotnik/{c_rej}").status_code == 404
