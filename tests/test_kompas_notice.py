"""Компас, stage 2: feedback (MIGRATION.md, stage 2).

The browser's confirm() is gone from the templates: each form that asked now carries its question in data-confirm
and notice.js asks it in one <dialog>, then sends the same form with the same button. The flash messages stay in the
server's markup (the fallback without the script); with the script they float as toasts. The script runs in
tests/js/kompas_notice.mjs."""
import os
import re
from pathlib import Path

from test_js import needs_node, run_js

from docautomate import help as H

ROOT = Path(__file__).resolve().parent.parent / "docautomate"
TPL = ROOT / "templates"
OWNED = ["base.html", "_macros.html", "candidate.html", "candidates.html", "case_edit.html", "employer.html",
         "worker_profile.html", "position.html"]
# the questions as they were asked before (one per place), now in data-confirm
ASKED = {
    "_macros.html": ["Да изтрия ли този файл? Не може да се върне."],
    "candidates.html": ["Да пусна ли процеса за този работник?"],
    "candidate.html": ["Да пусна ли процеса? Може да смени статуса", "Да изтрия ли работника, неговите случаи"],
    "case_edit.html": ["Да изтрия ли случая завинаги? Работникът и работодателят остават."],
    "employer.html": ["Да изтрия ли работодателя заедно с длъжностите му"],
    "worker_profile.html": ["Да изтрия ли този запис от трудовата история?", "Да изтрия ли това разпределение?"],
}


def test_no_native_confirm_left_in_the_owned_templates():
    for name in OWNED:
        src = (TPL / name).read_text(encoding="utf-8")
        assert "confirm(" not in src, f"{name} still calls the browser's confirm()"


def test_each_question_moved_to_data_confirm_on_the_same_form():
    for name, questions in ASKED.items():
        src = (TPL / name).read_text(encoding="utf-8")
        forms = re.findall(r"<form\b[^>]*>", src)
        for q in questions:
            hit = [f for f in forms if "data-confirm=" in f and q in f]
            assert len(hit) == 1, f"{name}: {q!r} is not on exactly one form's data-confirm"
            assert 'method="post"' in hit[0] and "onsubmit" not in hit[0]
    pos = (TPL / "position.html").read_text(encoding="utf-8")
    assert "await Notice.ask('Вече има написан текст. Да се замени ли с новата чернова?'" in pos


def test_notice_script_is_loaded_and_the_flash_markup_stays(client):
    html = client.get("/").get_data(as_text=True)
    assert '<script src="/static/notice.js"></script>' in html
    base = (TPL / "base.html").read_text(encoding="utf-8")
    assert '<div class="flash {{ cat }}" role="status">{{ m }}</div>' in base
    for key in ("notice-ok", "notice-cancel", "toast-close"):
        assert key in {c["key"] for c in H.LAYOUT}, key


def test_a_confirmed_delete_still_posts_the_same_form(client, app):
    """The server side is unchanged: the form posts to the same action (the dialog only decides whether it is sent)."""
    from docautomate.db import connect
    c = connect(Path(app.config["DATABASE"]))
    c.execute("INSERT INTO candidate (ref_no, name_cyr, name_lat, status) VALUES (5, 'Тест Изтриване', 'Test', 'Нов')")
    c.commit()
    cid = c.execute("SELECT id FROM candidate WHERE ref_no=5").fetchone()[0]
    page = client.get(f"/candidates/{cid}").get_data(as_text=True)
    form = re.search(r'<form method="post" action="/candidates/%d/delete"[^>]*>' % cid, page)
    assert form and "data-confirm=" in form.group(0), "the delete form asks through data-confirm"


@needs_node
def test_dialog_asks_then_sends_the_same_form_and_flashes_become_toasts(tmp_path):
    os.environ["KOMPAS_NOTICE_JS"] = str(ROOT / "static" / "notice.js")
    assert "all passed" in run_js("kompas_notice.mjs")
