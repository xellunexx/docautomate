"""Round trips for the posts that had no test at all (battery D9-06): logout, Консултант, Държави and Видове
случаи (create and save). Each post is followed by a look at the database and at the page."""
from pathlib import Path

from docautomate import forms, pipeline
from docautomate.db import connect


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def test_logout_ends_the_session(client):
    assert client.get("/candidates").status_code == 200
    r = client.post("/logout")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    r = client.get("/candidates")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_agency_constants_are_saved_and_shown(client, app):
    values = {k: f"  стойност {i}  " for i, (k, _, _) in enumerate(forms.AGENCY)}
    r = client.post("/agency", data=values)
    assert r.status_code == 302 and r.headers["Location"].endswith("/agency")
    stored = {row["key"]: row["value"] for row in _db(app).execute("SELECT key, value FROM settings")}
    for i, (k, _, _) in enumerate(forms.AGENCY):
        assert stored[k] == f"стойност {i}", k            # trimmed, every key
    page = client.get("/agency").get_data(as_text=True)
    assert "стойност 0" in page


def test_country_is_created_with_an_upper_case_code_and_then_edited(client, app):
    r = client.post("/countries", data={"name": "Тестландия", "iso3": "zzq"})
    assert r.status_code == 302
    row = _db(app).execute("SELECT * FROM country WHERE name='Тестландия'").fetchone()
    assert row is not None and row["iso3"] == "ZZQ"
    r = client.post("/countries", data={"id": row["id"], "name": "Тестландия Нова", "iso3": "zzq"})
    assert r.status_code == 302
    again = _db(app).execute("SELECT * FROM country WHERE id=?", (row["id"],)).fetchone()
    assert again["name"] == "Тестландия Нова" and again["iso3"] == "ZZQ"
    assert "Тестландия Нова" in client.get("/countries").get_data(as_text=True)


def test_country_without_a_name_is_refused(client, app):
    n = _db(app).execute("SELECT count(*) FROM country").fetchone()[0]
    r = client.post("/countries", data={"name": "", "iso3": "zzw"}, follow_redirects=True)
    assert r.status_code == 200
    assert _db(app).execute("SELECT count(*) FROM country").fetchone()[0] == n


def test_a_created_case_type_belongs_to_this_program_whatever_family_the_form_sends(client, app):
    client.post("/case-types", data={"name": "Вид СМ", "pipeline_family": pipeline.FAMILY_SM, "is_extension": "1"})
    client.post("/case-types", data={"name": "Вид непознат", "pipeline_family": "непознато"})
    n = _db(app).execute("SELECT count(*) FROM case_type").fetchone()[0]
    client.post("/case-types", data={"name": "   ", "pipeline_family": pipeline.FAMILY_SC})   # no name: nothing
    d = _db(app)
    assert d.execute("SELECT count(*) FROM case_type").fetchone()[0] == n
    sm = d.execute("SELECT * FROM case_type WHERE name='Вид СМ'").fetchone()
    assert sm["pipeline_family"] == pipeline.FAMILY_SC and sm["is_extension"] == 1
    other = d.execute("SELECT * FROM case_type WHERE name='Вид непознат'").fetchone()
    assert other["pipeline_family"] == pipeline.FAMILY_SC
    assert "Вид СМ" in client.get("/case-types").get_data(as_text=True)


def test_case_type_save_validates_the_family_and_the_name(client, app):
    client.post("/case-types", data={"name": "За запис", "pipeline_family": pipeline.FAMILY_SM})
    ctid = _db(app).execute("SELECT id FROM case_type WHERE name='За запис'").fetchone()[0]
    r = client.post(f"/case-types/{ctid}", data={"name": "", "legal_ground": " 24и ", "pipeline_family": "непознато"})
    assert r.status_code == 302
    row = _db(app).execute("SELECT * FROM case_type WHERE id=?", (ctid,)).fetchone()
    assert row["name"] == "Без име" and row["legal_ground"] == "24и"
    assert row["pipeline_family"] == pipeline.FAMILY_SC and row["is_extension"] == 0
    assert client.post("/case-types/999999", data={"name": "x"}).status_code == 404
