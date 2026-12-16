"""A returning worker (client, 16.12.2026): № 1314 and № 1345 worked a 3-month season, their contract ended, and they
come back the next year with a new case. Before, the season (status, График dates, Входящ номер, files) lived only on
the worker, so the new case overwrote it and staff deleted the old files by hand. Now „+ Нов случай за работника“
closes the old season into a case first; the worker starts clean with only the passport, the criminal record and
Контакт. Also here: the end status „Приключил договор“ and the search that ignores letter case in Cyrillic too."""
import io
import json
from pathlib import Path

from test_app import _id_from
from test_new_case import TERMS, _setup

SEASON = {"in_no": "РКЗ-10-00-1452", "contact": "+996 553 325 848", "filed_date": "2026-03-13",
          "permit_date": "2026-03-26", "visa_interview_date": "2026-04-06", "arrival_date": "2026-06-08",
          "residence_until": "2026-09-20"}


def _db(app):
    from docautomate.db import connect
    return connect(Path(app.config["DATABASE"]))


def _upload(client, cid, category, name):
    r = client.post(f"/attachments/worker/{cid}/{category}", data={"files": (io.BytesIO(b"%PDF-1.4 x"), name)},
                    content_type="multipart/form-data")
    assert r.status_code == 302


def _returning(client, app):
    """A worker with a finished season that came from Airtable: no case in the program, status Работещ."""
    eid, other, pid, first, cid, ct = _setup(client, app)
    c = _db(app)
    c.execute(f"UPDATE candidate SET {', '.join(f'{k}=?' for k in SEASON)} WHERE id=?", (*SEASON.values(), cid))
    c.commit()
    _upload(client, cid, "passport", "passport.pdf")
    _upload(client, cid, "invitation", "invitation.pdf")
    _upload(client, cid, "permit", "razreshenie.pdf")
    return eid, pid, cid, ct


def test_a_new_case_closes_the_previous_season_into_a_case(client, app):
    eid, pid, cid, ct = _returning(client, app)
    page = client.get(f"/cases/new?candidate_id={cid}").get_data(as_text=True)
    assert 'name="close_season" value="1" checked' in page, "on by default for a new case"
    assert "статус „Работещ“" in page and "2 файла" in page, "the form says what will move"
    r = client.post(f"/cases/new?candidate_id={cid}",
                    data={**TERMS, "case_type_id": str(ct["Виза 3 месеца"]), "close_season": "1"})
    assert r.status_code == 302
    new_id = _id_from(r)
    c = _db(app)
    cases = c.execute('SELECT * FROM "case" WHERE candidate_id=? ORDER BY id', (cid,)).fetchall()
    assert [x["id"] for x in cases][-1] == new_id and len(cases) == 2, "the old season got its own case"
    old = cases[0]
    assert old["season_closed_at"] and old["created_at"] == "2026-03-13", "dated by the season's filing"
    season = json.loads(old["season"])
    assert season["status"] == "Приключил договор" and season["last_status"] == "Работещ"
    assert season["in_no"] == SEASON["in_no"] and season["dates"]["arrival_date"] == "2026-06-08"
    assert (old["employer_id"], old["position_id"], old["case_type_id"]) == (eid, pid, ct["Виза 3 месеца"])
    # the worker starts clean: status Нов, no dates, no Входящ номер; Контакт stays
    w = c.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
    assert w["status"] == "Нов" and w["in_no"] == "" and w["contact"] == SEASON["contact"]
    assert all(w[k] is None for k in SEASON if k.endswith(("_date", "_until")))
    # the files: passport + criminal record stay with the worker, the rest went to the old case
    files = {a["original_name"]: a["case_id"] for a in
             c.execute("SELECT * FROM attachment WHERE owner_type='worker' AND owner_id=?", (cid,))}
    assert files == {"passport.pdf": None, "invitation.pdf": old["id"], "razreshenie.pdf": old["id"]}
    worker_page = client.get(f"/candidates/{cid}").get_data(as_text=True)
    assert "passport.pdf" in worker_page and "invitation.pdf" not in worker_page
    assert "приключен" in worker_page, "the case list marks the closed season"
    old_page = client.get(f"/cases/{old['id']}").get_data(as_text=True)
    assert "Приключен сезон" in old_page and "РКЗ-10-00-1452" in old_page and "invitation.pdf" in old_page
    assert "08.06.2026" in old_page and "Приключил договор" in old_page
    # every change is a person's edit (user_id set), so the Airtable read keeps the cleared fields
    rows = c.execute("SELECT field, user_id FROM audit_log WHERE entity='candidate' AND entity_id=?"
                     " AND field IN ('in_no', 'arrival_date')", (cid,)).fetchall()
    assert {r["field"] for r in rows} == {"in_no", "arrival_date"} and all(r["user_id"] for r in rows)


def test_a_season_that_already_has_a_case_is_closed_into_that_case(client, app):
    eid, pid, cid, ct = _returning(client, app)
    first_case = _id_from(client.post(f"/cases/new?candidate_id={cid}",
                                      data={**TERMS, "case_type_id": str(ct["Виза 3 месеца"])}))  # box not sent
    c = _db(app)
    c.execute("UPDATE candidate SET status='Отказ', arrival_date='2026-06-08' WHERE id=?", (cid,))
    c.commit()
    second = _id_from(client.post(f"/cases/new?candidate_id={cid}",
                                  data={**TERMS, "case_type_id": str(ct["Виза 3 месеца"]), "close_season": "1"}))
    c = _db(app)
    assert c.execute('SELECT count(*) FROM "case" WHERE candidate_id=?', (cid,)).fetchone()[0] == 2
    old = c.execute('SELECT * FROM "case" WHERE id=?', (first_case,)).fetchone()
    assert json.loads(old["season"])["status"] == "Отказ", "an end status is kept as it is"
    assert c.execute('SELECT season_closed_at FROM "case" WHERE id=?', (second,)).fetchone()[0] is None


def test_without_the_box_a_new_case_keeps_the_old_behaviour(client, app):
    eid, pid, cid, ct = _returning(client, app)
    r = client.post(f"/cases/new?candidate_id={cid}", data={**TERMS, "case_type_id": str(ct["Виза 3 месеца"])})
    assert r.status_code == 302
    c = _db(app)
    assert c.execute('SELECT count(*) FROM "case" WHERE candidate_id=? AND season_closed_at IS NOT NULL',
                     (cid,)).fetchone()[0] == 0
    assert c.execute("SELECT in_no FROM candidate WHERE id=?", (cid,)).fetchone()[0] == SEASON["in_no"]
    assert c.execute("SELECT count(*) FROM attachment WHERE case_id IS NOT NULL").fetchone()[0] == 0


def test_a_first_case_has_nothing_to_close(client, app):
    eid, other, pid, first, cid, ct = _setup(client, app)
    c = _db(app)
    c.execute("UPDATE candidate SET status='Нов' WHERE id=?", (cid,))
    c.commit()
    _upload(client, cid, "passport", "passport.pdf")
    page = client.get(f"/cases/new?candidate_id={cid}").get_data(as_text=True)
    assert "няма какво да се приключва" in page
    client.post(f"/cases/new?candidate_id={cid}",
                data={**TERMS, "case_type_id": str(ct["Виза 3 месеца"]), "close_season": "1"})
    c = _db(app)
    assert c.execute('SELECT count(*) FROM "case" WHERE candidate_id=?', (cid,)).fetchone()[0] == 1


def test_restore_season_rebuilds_a_season_lost_before_the_close_existed(client, app, tmp_path):
    """16.12.2026: the new case had overwritten the season and staff deleted its files by hand. The tool takes the
    season back from a backup into a closed case; the worker's current (new season) values stay; a rerun changes
    nothing."""
    import shutil
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import restore_season
    eid, pid, cid, ct = _returning(client, app)
    db = Path(app.config["DATABASE"])
    c = _db(app)
    c.execute("PRAGMA wal_checkpoint")
    c.close()
    shutil.copy(db, tmp_path / "backup.db")
    files = tmp_path / "files"
    shutil.copytree(db.parent / "attachments", files)
    # what happened live: a new case without the close, then the dates cleared and the files deleted by hand
    client.post(f"/cases/new?candidate_id={cid}", data={**TERMS, "case_type_id": str(ct["Виза 3 месеца"])})
    c = _db(app)
    for a in c.execute("SELECT id FROM attachment WHERE owner_id=? AND category<>'passport'", (cid,)).fetchall():
        assert client.post(f"/attachments/{a['id']}/delete").status_code == 302
    c.execute("UPDATE candidate SET in_no='', arrival_date=NULL WHERE id=?", (cid,))
    c.commit()
    ref = c.execute("SELECT ref_no FROM candidate WHERE id=?", (cid,)).fetchone()[0]
    args = ["--backup-db", str(tmp_path / "backup.db"), "--files-dir", str(files), "--ref", str(ref),
            "--database", str(db)]
    assert restore_season.main(args) == 0                       # dry run
    assert _db(app).execute("SELECT count(*) FROM attachment WHERE case_id IS NOT NULL").fetchone()[0] == 0
    assert restore_season.main(args + ["--apply"]) == 0
    c = _db(app)
    old = c.execute('SELECT * FROM "case" WHERE candidate_id=? AND season_closed_at IS NOT NULL', (cid,)).fetchone()
    s = json.loads(old["season"])
    assert (s["status"], s["last_status"], s["in_no"]) == ("Приключил договор", "Работещ", SEASON["in_no"])
    back = c.execute("SELECT original_name, case_id FROM attachment WHERE owner_id=? AND category<>'passport'",
                     (cid,)).fetchall()
    assert sorted(r["original_name"] for r in back) == ["invitation.pdf", "razreshenie.pdf"]
    assert all(r["case_id"] == old["id"] for r in back)
    assert all((db.parent / "attachments" / r["stored_name"]).exists()
               for r in c.execute("SELECT stored_name FROM attachment"))
    assert c.execute("SELECT in_no, status FROM candidate WHERE id=?", (cid,)).fetchone()[:] == ("", "Нов")
    assert restore_season.main(args + ["--apply"]) == 0         # second run: skipped
    assert _db(app).execute('SELECT count(*) FROM "case" WHERE candidate_id=?', (cid,)).fetchone()[0] == 2


def test_finished_contract_is_an_end_status():
    from docautomate import insurance, schedule as sched
    assert "Приключил договор" in sched.EXTRA_STATUSES and "Приключил договор" in sched.ALL_STATUSES
    assert "Приключил договор" in insurance.OUT
    assert sched.STATUS_COLOR["Приключил договор"] in sched.AT_PALETTE


def test_search_ignores_letter_case_in_cyrillic(client, app):
    from docautomate.db import unicode_like
    assert unicode_like("%виктори%", "ВИКТОРИ 2017 ООД") == 1
    assert unicode_like("%ВИКТОРИ%", "виктори") == 1 and unicode_like("%x%", "ВИКТОРИ") == 0
    assert unicode_like("a_c", "ABC") == 1 and unicode_like("a\\%", "a%", "\\") == 1 and unicode_like("a\\%", "ab", "\\") == 0
    assert unicode_like(None, "x") is None
    eid, other, pid, first, cid, ct = _setup(client, app)     # employer „ВИКТОРИ ЕООД“, worker „Алимбекова Тест“
    assert "ВИКТОРИ ЕООД" in client.get("/employers?q=виктори").get_data(as_text=True)
    assert "Алимбекова Тест" in client.get("/candidates?q=алимбекова").get_data(as_text=True)


def test_housing_declaration_lists_citizenship_birth_date_and_passport(client, app, tmp_path):
    from docautomate.context import housing_workers
    eid, other, pid, first, cid, ct = _setup(client, app)
    c = _db(app)
    w = c.execute("SELECT * FROM candidate WHERE id=?", (cid,)).fetchone()
    workers = housing_workers(c, w)
    assert workers == [{"name": "Алимбекова Тест/ Alymbekova Test", "grazhdanin": "гражданка",
                        "country": "Киргизка република", "birth_date": "05.06.1990", "passport": "AC0000002"}]
    # filled into the master: her line, her formatting (Times New Roman 12; name, country, passport bold)
    import docx
    from docautomate import render
    from docautomate.app import MASTERS_DIR
    from docautomate.context import sample_context
    ctx = sample_context()
    ctx["housing_workers"] = workers + [dict(workers[0], name="Втори/ Second", birth_date="")]
    out = render.fill_docx(MASTERS_DIR / "deklaracia-zhilishte-chl28.docx", ctx, tmp_path / "d.docx")
    lines = [p for p in docx.Document(str(out)).paragraphs if p.text.startswith("- ")]
    assert [p.text for p in lines] == [
        "- Алимбекова Тест/ Alymbekova Test, гражданка на Киргизка република, дата на раждане 05.06.1990,"
        " номер паспорт AC0000002",
        "- Втори/ Second, гражданка на Киргизка република, номер паспорт AC0000002"]     # no empty part
    for p in lines:
        runs = [r for r in p.runs if r.text]
        assert {(r.font.name, r.font.size.pt) for r in runs} == {("Times New Roman", 12.0)}
        assert [r.text for r in runs if r.bold] == [p.text[2:p.text.index(",")], "Киргизка република", "AC0000002"]


def test_the_90_day_bg_ru_contract_has_no_egn_line_and_no_salary_in_words():
    import docx
    from docautomate.app import MASTERS_DIR
    d = docx.Document(str(MASTERS_DIR / "trudov-dogovor-90-bg-ru.docx"))
    text = "\n".join(c.text for t in d.tables for r in t.rows for c in r.cells)
    assert "ЕГН/ЛНЧ" not in text and "candidate.lnch" not in text and "(______________)" not in text
    assert "г., номер на паспорт {{ candidate.passport_no }}, {{ candidate.grazhdanin }}" in text
    assert "г., номер паспорта {{ candidate.passport_no }}, {{ candidate.ru_grazhdanin }}" in text
    assert "в размер на {{ case.salary }} {{ case.currency }}." in text
    # her copy (16.12.2026): in the BG column the worker's name, birth date, passport number and the workplace bold
    bold = {r.text for p in d.tables[0].columns[0].cells for q in p.paragraphs for r in q.runs if r.bold}
    for tag in ("{{ candidate.names }}", "{{ candidate.birth_date }}", "{{ candidate.passport_no }}",
                "{{ position.workplace }}"):
        assert tag in bold, tag
