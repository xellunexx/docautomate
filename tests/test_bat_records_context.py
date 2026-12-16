"""Battery group „records“: what the documents print.

D6-02 / S8-F7: the „work at the seat“ English rule deleted every separator, so „Шипка 1-3“ and „Шипка 13“ were the
same place, while „град … улица“ and „гр. … ул.“ were not. D6-03: the worker's own place of work came from another
employer than the case's. S8-F10: the housing declaration grouped by the worker profile, not the case.
D6-04 / S8-F4: an empty gender printed „роден/родена“ and nothing reported it. D6-10: the birth-country fallback was
not named in its label."""
from pathlib import Path

from docautomate import context
from docautomate.context import PLACEHOLDERS, _same_address, assemble, build_context, missing_fields
from docautomate.db import connect


def test_same_address_keeps_number_groups_apart_and_reads_abbreviations_one_way():
    assert not _same_address("гр. София, ул. Шипка 1-3", "гр. София, ул. Шипка 13")
    assert not _same_address("бл. 1, вх. 3", "бл. 13")
    assert _same_address("гр. София, ул. „Шипка“ № 1-3", "гр.София, ул. Шипка 1 - 3")
    assert _same_address("град София, улица А 1", "гр. София, ул. А 1")
    assert _same_address("гр. София, ж.к. Изгрев, бл. 5", "град София, жилищен комплекс Изгрев, блок 5")
    assert not _same_address("", "")


def test_a_different_workplace_never_gets_the_seats_english():
    emp = {"address": "гр. София, ул. Шипка 1-3", "address_en": "Sofia, 1-3 Shipka Str."}
    ctx = assemble({"workplace_address": "гр. София, ул. Шипка 13"}, emp, {}, {}, {})
    assert ctx["position"]["workplace_en"] == "gr. Sofia, ul. Shipka 13"
    ctx = assemble({"workplace_address": "град София, улица Шипка 1-3"}, emp, {}, {}, {})
    assert ctx["position"]["workplace_en"] == "Sofia, 1-3 Shipka Str."


def test_missing_gender_is_reported_for_templates_that_print_a_gender_form():
    ctx = assemble({"gender": "", "name_cyr": "Тест"}, {}, {}, {}, {})
    assert missing_fields(ctx, {"candidate.roden", "candidate.name_cyr"}) == ["candidate.gender"]
    assert missing_fields(ctx, {"candidate.name_cyr"}) == []
    ctx_m = assemble({"gender": "M", "name_cyr": "Тест"}, {}, {}, {}, {})
    assert missing_fields(ctx_m, {"candidate.roden", "candidate.en_his"}) == []


def test_the_fallback_of_birth_country_and_issuer_is_named_in_the_label():
    assert "гражданството" in PLACEHOLDERS["candidate.birth_country"][0]
    assert "гражданството" in PLACEHOLDERS["candidate.passport_issued_by"][0]


def _db(app):
    return connect(Path(app.config["DATABASE"]))


def test_the_case_employer_decides_the_place_of_work_and_the_housing_list(app):
    c = _db(app)
    a = c.execute("INSERT INTO employer (name, eik, address) VALUES ('А ЕООД', '200000001', 'гр. Варна, ул. А 1')"
                  ).lastrowid
    b = c.execute("INSERT INTO employer (name, eik, address) VALUES ('Б ЕООД', '200000002', 'гр. Бургас, ул. Б 9')"
                  ).lastrowid
    ct = c.execute("SELECT id, residence_period FROM case_type WHERE pipeline_family<>'sm' AND is_extension=0"
                   " AND residence_period='3 години' LIMIT 1").fetchone()
    # the worker's profile is with employer Б (and Б's site); the case is with А
    w = c.execute("INSERT INTO candidate (name_cyr, employer_id, workplace_address, visa_type, residence_address)"
                  " VALUES ('Работник Един', ?, 'гр. Бургас, ул. Обект Б 9', '3 години', 'гр. Варна, общежитие')",
                  (b,)).lastrowid
    # a housemate of employer А with the case's visa type, and one of employer Б
    c.execute("INSERT INTO candidate (name_cyr, employer_id, visa_type, residence_address)"
              " VALUES ('Съсед А', ?, '3 години', 'гр. Варна, общежитие')", (a,))
    c.execute("INSERT INTO candidate (name_cyr, employer_id, visa_type, residence_address)"
              " VALUES ('Съсед Б', ?, '3 години', 'гр. Варна, общежитие')", (b,))
    case_id = c.execute('INSERT INTO "case" (candidate_id, employer_id, case_type_id) VALUES (?,?,?)',
                        (w, a, ct["id"])).lastrowid
    c.commit()
    ctx = build_context(c, case_id)
    assert ctx["employer"]["name"] == "А ЕООД"
    assert ctx["position"]["workplace"] == "гр. Варна, ул. А 1"          # not employer Б's site
    assert [w["name"] for w in ctx["housing_workers"]] == ["Работник Един", "Съсед А"]
    # the worker's own address still counts when the case is with the worker's employer
    c.execute('UPDATE "case" SET employer_id=? WHERE id=?', (b, case_id))
    c.commit()
    assert build_context(c, case_id)["position"]["workplace"] == "гр. Бургас, ул. Обект Б 9"
    c.close()
    assert context.housing_workers.__doc__


def test_russian_and_ukrainian_letters_are_transliterated_too():
    from docautomate.grammar import translit_bg
    out = translit_bg("Пётр Эдуардович Ыкин, Олексій Їжак Євген Ґудзь")
    assert out == "Pyotr Eduardovich Ykin, Oleksiy Yizhak Yevgen Gudzy"   # ь -> y, as in the Bulgarian table
    assert translit_bg("гр. София") == "gr. Sofia"
