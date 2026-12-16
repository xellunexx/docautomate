import csv

from docautomate import importer
from docautomate.db import connect, init_db

HEADER = ["Име", "Име лат", "Дата на раждане", "Номер паспорт", "Държава", "Фирма", "Позиция", "Тип виза",
          "Статус", "Контакт", "Вх.номер", "Дата на входиране"]
ROWS = [
    ["Тестов Тест", "Testov Test", "25/12/1990", "XX0000001", "Узбекистан", "ТЕСТ ЕООД", "Общ работник",
     "3 години", "Нов", "0888000001", "", ""],
    ["Примерна Мария", "Primerna Maria", "1/2/1995", "XX0000002", "Нигеря", "ТЕСТ ЕООД", "Готвач",
     "Удължаване", "Работещ", "", "123", "3/4/2026"],
    ["Без Държава", "", "", "", "Марс", "", "", "", "", "", "", ""],
    ["", "", "", "", "", "", "", "", "", "", "", ""],
]


def _csv(tmp_path, rows=ROWS):
    p = tmp_path / "c.csv"
    with open(p, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerows(rows)
    return p


def _db(tmp_path):
    conn = connect(tmp_path / "t.db")
    init_db(conn)
    return conn


def test_csv_import_and_rerun_is_idempotent(tmp_path):
    conn = _db(tmp_path)
    recs = importer.read_csv(_csv(tmp_path))
    s1 = importer.import_records(conn, recs)
    assert s1.candidates_new == 3 and s1.employers_new == 1 and s1.positions_new == 2 and s1.cases_new == 2
    assert s1.countries_unmatched == {"Марс": 1}
    assert len(s1.skipped) == 1
    row = conn.execute("SELECT * FROM candidate WHERE passport_no='XX0000001'").fetchone()
    assert row["birth_date"] == "1990-12-25"
    nga = conn.execute("SELECT c.name FROM candidate ca JOIN country c ON c.id=ca.citizenship_id"
                       " WHERE passport_no='XX0000002'").fetchone()
    assert nga["name"] == "Нигерия"  # typo alias matched
    ext = conn.execute('SELECT ct.name, c.reg_no, c.reg_date FROM "case" c JOIN case_type ct ON ct.id=c.case_type_id'
                       " JOIN candidate ca ON ca.id=c.candidate_id WHERE ca.passport_no='XX0000002'").fetchone()
    assert ext["name"] == "Удължаване" and ext["reg_no"] == "123" and ext["reg_date"] == "2026-04-03"

    # staff edit in the app must survive a re-import
    conn.execute("UPDATE candidate SET name_lat='Edited' WHERE passport_no='XX0000001'")
    conn.commit()
    s2 = importer.import_records(conn, importer.read_csv(_csv(tmp_path)))
    assert s2.candidates_new == 0 and s2.cases_new == 0 and s2.employers_new == 0
    assert conn.execute("SELECT name_lat FROM candidate WHERE passport_no='XX0000001'").fetchone()[0] == "Edited"
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 3


def test_month_first_dates_detected(tmp_path):
    rows = [["A", "", "12/25/1990", "P1", "", "", "", "", "", "", "", ""],
            ["B", "", "1/2/1995", "P2", "", "", "", "", "", "", "", ""]]
    conn = _db(tmp_path)
    importer.import_records(conn, importer.read_csv(_csv(tmp_path, rows)))
    assert conn.execute("SELECT birth_date FROM candidate WHERE passport_no='P2'").fetchone()[0] == "1995-01-02"


class FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status_code = data, status

    def json(self):
        return self._d

    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, headers, params, timeout):
        self.calls.append(dict(params))
        if "offset" not in params:
            return FakeResp({"records": [{"id": "rec1", "fields": {"Име": "А", "Номер паспорт": "Z1",
                                                                  "Дата на раждане": "1990-01-02"}}],
                             "offset": "o1"})
        return FakeResp({"records": [{"id": "rec2", "fields": {"Име": "Б", "Фирма": "Ф ООД",
                                                              "Тип виза": "3 години"}}]})


def test_airtable_pagination_and_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(importer.time, "sleep", lambda s: None)
    sess = FakeSession()
    recs = importer.fetch_airtable("tok", session=sess)
    assert [r["_id"] for r in recs] == ["rec1", "rec2"] and len(sess.calls) == 2
    conn = _db(tmp_path)
    importer.import_records(conn, recs)
    importer.import_records(conn, recs)  # rerun: matched by Airtable id
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 2
    assert conn.execute('SELECT count(*) FROM "case"').fetchone()[0] == 1
    assert conn.execute("SELECT birth_date FROM candidate WHERE airtable_id='rec1'").fetchone()[0] == "1990-01-02"


def test_country_alias_case_insensitive(tmp_path):
    from docautomate.db import find_country
    conn = _db(tmp_path)
    conn.execute("UPDATE country SET aliases='Uzbekistan' WHERE iso3='UZB'")
    assert find_country(conn, "uzbekistan")["iso3"] == "UZB"


def test_latin_only_record_not_duplicated(tmp_path):
    rows = [["", "Example Person", "01.02.1990", "", "", "", "", "", "", "", "", ""]]
    conn = _db(tmp_path)
    # 01.02.1990 alone does not show the order of the dates: it is given (battery 3, RECORDS-4)
    importer.import_records(conn, importer.read_csv(_csv(tmp_path, rows)), date_format="dmy")
    importer.import_records(conn, importer.read_csv(_csv(tmp_path, rows)), date_format="dmy")
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 1


def test_api_import_links_case_from_earlier_csv(tmp_path):
    conn = _db(tmp_path)
    importer.import_records(conn, importer.read_csv(_csv(tmp_path)))
    n_cases = conn.execute('SELECT count(*) FROM "case"').fetchone()[0]
    api = [{"_id": "recX", "Име": "Тестов Тест", "Номер паспорт": "XX0000001", "Фирма": "ТЕСТ ЕООД",
            "Позиция": "Общ работник", "Тип виза": "3 години"}]
    importer.import_records(conn, api)
    assert conn.execute('SELECT count(*) FROM "case"').fetchone()[0] == n_cases
    assert conn.execute('SELECT count(*) FROM "case" WHERE airtable_id=\'recX\'').fetchone()[0] == 1


def test_api_record_for_other_position_is_not_merged(tmp_path):
    conn = _db(tmp_path)
    importer.import_records(conn, importer.read_csv(_csv(tmp_path)))
    n_cases = conn.execute('SELECT count(*) FROM "case"').fetchone()[0]
    api = [{"_id": "recY", "Име": "Тестов Тест", "Номер паспорт": "XX0000001", "Фирма": "ТЕСТ ЕООД",
            "Позиция": "Шофьор", "Тип виза": "3 години"}]
    importer.import_records(conn, api)
    assert conn.execute('SELECT count(*) FROM "case"').fetchone()[0] == n_cases + 1
    assert conn.execute('SELECT count(*) FROM "case" WHERE airtable_id=\'recY\'').fetchone()[0] == 1
    assert conn.execute('SELECT count(*) FROM "case" WHERE airtable_id IS NULL').fetchone()[0] >= 1


def test_linking_fills_empty_case_fields_but_keeps_staff_edits(tmp_path):
    conn = _db(tmp_path)
    importer.import_records(conn, importer.read_csv(_csv(tmp_path)))  # case has status 'Нов', no reg no
    api = [{"_id": "recZ", "Име": "Тестов Тест", "Номер паспорт": "XX0000001", "Фирма": "ТЕСТ ЕООД",
            "Позиция": "Общ работник", "Тип виза": "3 години", "Статус": "Подаден",
            "Вх.номер": "777", "Дата на входиране": "2026-05-06"}]
    importer.import_records(conn, api)
    row = conn.execute('SELECT status, reg_no, reg_date FROM "case" WHERE airtable_id=\'recZ\'').fetchone()
    assert row["reg_no"] == "777" and row["reg_date"] == "2026-05-06"  # empty fields filled
    assert row["status"] == "Нов"  # existing value kept


# ---------------------------------------------------------------- stage A: profile, Справки, matching, report

FULL_HEADER = HEADER + ["Получено разрешение на", "Интервю", "Билет", "Срок"]


def _full_csv(tmp_path, rows):
    p = tmp_path / "full.csv"
    with open(p, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(FULL_HEADER)
        w.writerows(rows)
    return p


def _emp(conn, name):
    return conn.execute("INSERT INTO employer (name) VALUES (?)", (name,)).lastrowid


def test_profile_contact_and_schedule_dates_are_imported(tmp_path):
    conn = _db(tmp_path)
    rows = [["Профил Петров", "Profil Petrov", "25/12/1990", "XX0000010", "Узбекистан", "ТЕСТ ЕООД",
             "Общ работник", "3 години", "Подаден Миграция", "Иван (агент)", "В-77", "28/10/2026",
             "01/11/2026", "15/11/2026", "20/11/2026", "30/11/2029"]]
    importer.import_records(conn, importer.read_csv(_full_csv(tmp_path, rows)))
    r = conn.execute("SELECT ca.*, e.name AS emp, p.title AS pos FROM candidate ca"
                     " LEFT JOIN employer e ON e.id=ca.employer_id LEFT JOIN position p ON p.id=ca.position_id"
                     " WHERE passport_no='XX0000010'").fetchone()
    assert r["emp"] == "ТЕСТ ЕООД" and r["pos"] == "Общ работник" and r["visa_type"] == "3 години"
    assert r["contact"] == "Иван (агент)" and r["phone"] == ""          # Контакт is not a phone number
    assert r["in_no"] == "В-77" and r["filed_date"] == "2026-10-28"
    assert (r["permit_date"], r["visa_interview_date"], r["ticket_date"], r["residence_until"]) == \
        ("2026-11-01", "2026-11-15", "2026-11-20", "2029-11-30")
    assert r["status"] == "Подаден Миграция"
    hist = conn.execute("SELECT new_status, changed_by FROM status_history WHERE candidate_id=?", (r["id"],)).fetchall()
    assert [tuple(h) for h in hist] == [("Подаден Миграция", "импорт Airtable")]
    log = conn.execute("SELECT action, username FROM audit_log WHERE entity='candidate' AND entity_id=?",
                       (r["id"],)).fetchall()
    assert [tuple(x) for x in log] == [("create", "импорт Airtable")]


def test_existing_profile_values_are_kept(tmp_path):
    conn = _db(tmp_path)
    e = _emp(conn, "ДРУГА ЕООД")
    conn.execute("INSERT INTO candidate (name_cyr, passport_no, employer_id, contact, visa_type, filed_date)"
                 " VALUES ('Стар Стаф', 'XX0000011', ?, 'от програмата', 'Удължаване', '2026-01-01')", (e,))
    conn.commit()
    rows = [["Стар Стаф", "", "", "XX0000011", "", "ТЕСТ ЕООД", "Общ работник", "3 години", "Нов",
             "от Airtable", "", "5/5/2026", "", "", "", ""]]
    importer.import_records(conn, importer.read_csv(_full_csv(tmp_path, rows)))
    r = conn.execute("SELECT * FROM candidate WHERE passport_no='XX0000011'").fetchone()
    assert (r["employer_id"], r["contact"], r["visa_type"], r["filed_date"]) == \
        (e, "от програмата", "Удължаване", "2026-01-01")
    assert r["position_id"] is None   # position of another employer is never attached to this profile


def test_names_match_across_case_punctuation_and_alphabet(tmp_path):
    conn = _db(tmp_path)
    promi = _emp(conn, "ALFA OOD")
    conn.execute("INSERT INTO position (employer_id, title) VALUES (?, 'Работник, кухня')", (promi,))
    conn.commit()
    rows = [["Едно Име", "", "", "XX0000012", "", "АЛФА ООД", "Работник кухня", "3 години", "Нов",
             "", "", "", "", "", "", ""]]
    s = importer.import_records(conn, importer.read_csv(_full_csv(tmp_path, rows)))
    assert s.employers_new == 0 and s.positions_new == 0
    r = conn.execute("SELECT employer_id, position_id FROM candidate WHERE passport_no='XX0000012'").fetchone()
    assert r["employer_id"] == promi and r["position_id"] is not None


def test_near_employer_name_is_never_merged_without_a_decision(tmp_path):
    conn = _db(tmp_path)
    green = _emp(conn, "Сиин стар ЕООД")
    conn.commit()
    rows = [["Две Име", "", "", "XX0000013", "", "СИЙН СТАР ЕООД", "Общ работник", "3 години", "Нов",
             "", "", "", "", "", "", ""]]
    recs = importer.read_csv(_full_csv(tmp_path, rows))
    try:
        importer.import_records(conn, recs)
        raise AssertionError("expected ImportNeedsMapping")
    except importer.ImportNeedsMapping as exc:
        assert exc.suggestions == {"СИЙН СТАР ЕООД": [(green, "Сиин стар ЕООД")]}
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 0   # nothing written
    # operator decision: same company
    importer.import_records(conn, recs, mapping={"employers": {"СИЙН СТАР ЕООД": green}})
    assert conn.execute("SELECT employer_id FROM candidate").fetchone()[0] == green
    # operator decision: a different company
    (tmp_path / "b").mkdir()
    conn2 = _db(tmp_path / "b")
    g2 = _emp(conn2, "Сиин стар ЕООД")
    s = importer.import_records(conn2, recs, mapping={"employers": {"СИЙН СТАР ЕООД": "new"}})
    assert s.employers_new == 1 and conn2.execute("SELECT employer_id FROM candidate").fetchone()[0] != g2


def test_dry_run_reports_without_writing(tmp_path):
    conn = _db(tmp_path)
    rows = [["Кирил Тест", "Мixed Latin", "", "АВ1234567", "", "НОВА ЕООД", "Общ работник", "3+3 месеца", "Нов",
             "", "", "", "", "", "", ""]]
    s = importer.import_records(conn, importer.read_csv(_full_csv(tmp_path, rows)), dry_run=True)
    assert s.candidates_new == 1 and s.employers_new == 1
    assert conn.execute("SELECT count(*) FROM candidate").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM employer").fetchone()[0] == 0
    assert len(s.latin_with_cyrillic) == 1 and len(s.passport_with_cyrillic) == 1
    assert s.visa_unknown == {"3+3 месеца": 1}
    assert s.employers_incomplete == ["НОВА ЕООД"]
    text = s.summary()
    assert "3+3 месеца" in text and "кирилица" in text


def test_unknown_visa_type_is_kept_in_notes(tmp_path):
    conn = _db(tmp_path)
    rows = [["Три Плюс", "", "", "XX0000015", "", "", "", "3+3 месеца", "Нов", "", "", "", "", "", "", ""]]
    importer.import_records(conn, importer.read_csv(_full_csv(tmp_path, rows)))
    r = conn.execute("SELECT visa_type, notes FROM candidate").fetchone()
    assert r["visa_type"] == "" and r["notes"] == "Тип виза в Airtable: 3+3 месеца"


def test_profile_only_creates_no_cases(tmp_path):
    conn = _db(tmp_path)
    rows = [["Само Профил", "", "", "XX0000014", "", "ТЕСТ ЕООД", "Общ работник", "3 години", "Нов",
             "", "", "", "", "", "", ""]]
    s = importer.import_records(conn, importer.read_csv(_full_csv(tmp_path, rows)), cases=False)
    assert s.cases_new == 0 and conn.execute('SELECT count(*) FROM "case"').fetchone()[0] == 0
    r = conn.execute("SELECT employer_id, position_id, visa_type FROM candidate").fetchone()
    assert r["employer_id"] and r["position_id"] and r["visa_type"] == "3 години"


def test_column_names_match_despite_dots_spaces_and_case(tmp_path):
    conn = _db(tmp_path)
    p = tmp_path / "t2.csv"
    with open(p, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["Име", "Статус", "Име лат.", " дата на раждане ", "Номер паспорт"])
        w.writerow(["Точка Тестов", "Нов", "Tochka Testov", "6/25/1993", "XX0000016"])
    importer.import_records(conn, importer.read_csv(p))
    r = conn.execute("SELECT name_lat, birth_date FROM candidate").fetchone()
    assert r["name_lat"] == "Tochka Testov" and r["birth_date"] == "1993-06-25"


def test_unknown_status_becomes_new_and_extra_columns_go_to_notes(tmp_path):
    conn = _db(tmp_path)
    p = tmp_path / "t3.csv"
    with open(p, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["Име", "Статус", "Номер паспорт", "Дата апостил", "Invitation letter", "Документи"])
        w.writerow(["Апостил Тестов", "Подаден за апостил", "XX0000017", "11/27/2026",
                    "letter.pdf (https://v5.airtableusercontent.com/x)", ""])
    s = importer.import_records(conn, importer.read_csv(p))
    r = conn.execute("SELECT id, status, notes FROM candidate").fetchone()
    assert r["status"] == "Нов"
    assert r["notes"] == "Статус в Airtable: Подаден за апостил\nДата апостил: 11/27/2026"   # file links are not notes
    assert s.status_unknown == {"Подаден за апостил": 1}
    hist = conn.execute("SELECT new_status FROM status_history WHERE candidate_id=?", (r["id"],)).fetchall()
    assert [h[0] for h in hist] == ["Нов"]


def test_one_new_employer_for_two_spellings_in_one_file(tmp_path):
    conn = _db(tmp_path)
    rows = [["Първи Тест", "", "", "XX0000011", "", "ALFA OOD", "", "", "", "", "", ""],
            ["Втори Тест", "", "", "XX0000012", "", "АЛФА ООД", "", "", "", "", "", ""]]
    s = importer.import_records(conn, importer.read_csv(_csv(tmp_path, rows)))
    assert s.employers_new == 1
    assert conn.execute("SELECT count(DISTINCT employer_id) FROM candidate").fetchone()[0] == 1
