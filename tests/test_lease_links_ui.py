"""The link generator, redesigned (docs/leasing.md §11; operator, 2026-12-11: „brought to perfection … in a single
sweep“). One wording of a link's state for every page, built on the one rule `link_usable`; one list of links for
the contract and the client page; the new link handed over with a copy button and a delivery line; the settings
page with fact cards, choice tiles and a worker search. All data is invented."""
import re
from datetime import date, timedelta
from urllib.parse import unquote

from docautomate import lease_portal, lease_status
from test_lease_portal import FakeSMTP, csrf_of, db, lapp, seed, staff  # noqa: F401  (fixtures)

TODAY = date.today()
BG = lease_status.bg


def _row(kind, active, status, until):
    return {"is_preview": 1 if kind == "preview" else 0, "active": active, "contract_status": status,
            "valid_until": until.isoformat() if until else None}


def test_one_state_wording_that_agrees_with_the_one_rule():
    past, future = TODAY - timedelta(days=1), TODAY + timedelta(days=5)
    expected = {
        ("full", 1, "signed", None): ("ok", "Работи"),
        ("full", 1, "signed", future): ("ok", f"Работи до {BG(future)}"),
        ("full", 1, "signed", TODAY): ("ok", f"Работи до {BG(TODAY)}"),
        ("full", 1, "signed", past): ("warn", f"Изтекъл: важеше до {BG(past)}"),
        ("full", 1, "draft", None): ("warn", "Не работи: договорът е „Чернова“"),
        ("full", 1, "terminated", future): ("warn", "Не работи: договорът е „Прекратен“"),
        ("preview", 1, "draft", future): ("ok", f"Работи до {BG(future)}"),
        ("preview", 1, "draft", past): ("warn", f"Изтекъл: важеше до {BG(past)}"),
        ("preview", 1, "draft", None): ("warn", "Не работи: няма дата „Валиден до“"),
        ("preview", 1, "signed", future): ("warn", "Не работи: договорът е „Подписан“"),
    }
    for key, want in expected.items():
        assert lease_portal.link_state(_row(*key), TODAY) == want, key
    for kind in ("full", "preview"):
        for active in (0, 1):
            for status in ("draft", "signed", "terminated"):
                for until in (None, past, TODAY, future):
                    row = _row(kind, active, status, until)
                    tone, text = lease_portal.link_state(row, TODAY)
                    assert (tone == "ok") == lease_portal.link_usable(row, TODAY), (row, text)
                    if not active:
                        assert (tone, text) == ("off", "Спрян")


def _link_of(html):
    return re.search(r"/naem/l/([A-Za-z0-9_-]+)", html).group(1)


def test_the_new_link_is_handed_over_with_copy_delivery_line_and_next_steps(lapp, staff, monkeypatch):  # noqa: F811
    ns = seed(lapp)
    # no mail set up: shown to copy, and „Напиши имейл“ carries the subject and the link
    html = staff.post(f"/leasing/contracts/{ns.ca}/link").get_data(as_text=True)
    token = _link_of(html)
    assert 'data-help="link-copy"' in html and ">Копирай<" in html
    assert "Пощата не е настроена" in html and "Какво следва" in html
    mailto = re.search(r'href="(mailto:[^"]+)"[^>]*data-help="link-mailto"', html).group(1)
    assert mailto.startswith("mailto:a@example.com?subject=")
    assert f"/naem/l/{token}" in unquote(mailto) and "Вашият линк към" in unquote(mailto)
    # renewing says the old one is dead
    lid = db(lapp).execute("SELECT id FROM a3_link WHERE token_tail=?", (token[-6:],)).fetchone()[0]
    assert "Старият линк вече не работи" in staff.post(f"/leasing/links/{lid}/renew").get_data(as_text=True)
    # a client without an e-mail for the portal: to be sent by hand, no mail button
    conn = db(lapp)
    conn.execute("UPDATE a3_client SET contact_email='' WHERE employer_id=?", (ns.a,))
    conn.commit()
    html = staff.post(f"/leasing/contracts/{ns.ca}/link").get_data(as_text=True)
    assert "Клиентът няма имейл за портала" in html and "mailto:" not in html
    # mail set up: sent, no mail button
    from docautomate import mailer
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    FakeSMTP.sent, FakeSMTP.fail = [], False
    conn.execute("UPDATE a3_client SET contact_email='a@example.com' WHERE employer_id=?", (ns.a,))
    for k, v in (("smtp_host", "smtp.example.com"), ("mail_from", "office@example.com")):
        conn.execute("INSERT INTO setting (key, value) VALUES (?,?)", (k, v))
    conn.commit()
    conn.close()
    html = staff.post(f"/leasing/contracts/{ns.ca}/link").get_data(as_text=True)
    assert "Линкът е изпратен на a@example.com" in html and "mailto:" not in html


def test_the_settings_page_shows_facts_tiles_search_and_a_waiting_code(lapp, staff):  # noqa: F811
    ns = seed(lapp)
    c = lapp.test_client()                                    # the employer asks for a code; no mail: staff tell it
    c.get(f"/naem/l/{ns.ta}")
    c.post("/naem/kod/izprati", data={"csrf": csrf_of(c.get("/naem/kod").get_data(as_text=True))})
    conn = db(lapp)
    code = conn.execute("SELECT code_plain FROM a3_portal_code ORDER BY id DESC LIMIT 1").fetchone()[0]
    conn.close()
    html = staff.get(f"/leasing/links/{ns.la}").get_data(as_text=True)
    assert re.search(r'class="lk-code-value[^"]*">' + code + "<", html)
    for label in ("Състояние", "Вижда сега", "Валиден до", "Потвърдени устройства"):
        assert f'<span class="lk-fact-label">{label}</span>' in html, label
    assert '<span class="lk-state ok">' in html and "Работи</span>" in html
    assert len(re.findall(r'<label class="lk-choice', html)) == 3
    assert re.search(r'<input[^>]*type="search"[^>]*data-help="vis-search"', html)
    assert 'class="lk-picked-count"' in html


def test_the_contract_and_client_pages_list_links_with_kind_state_and_reach(lapp, staff):  # noqa: F811
    ns = seed(lapp)
    yesterday = TODAY - timedelta(days=1)
    conn = db(lapp)
    conn.execute("UPDATE a3_link SET valid_until=?, visibility='professions' WHERE id=?", (yesterday.isoformat(), ns.la))
    conn.execute("INSERT INTO a3_link_profession (link_id, profession) VALUES (?, 'Готвач')", (ns.la,))
    conn.commit()
    conn.close()
    for url in (f"/leasing/contracts/{ns.ca}", f"/leasing/clients/{ns.a}"):
        html = staff.get(url).get_data(as_text=True)
        row = re.search(r'<tr class="lk-row".*?</tr>', html, re.S).group(0)
        assert "…AAAAAA" in row and ">Пълен<" in row, url
        assert f"Изтекъл: важеше до {BG(yesterday)}" in row and "активен" not in row, url
        assert "Готвач" in row and 'data-help="link-open"' in row, url
    contract = staff.get(f"/leasing/contracts/{ns.ca}").get_data(as_text=True)
    assert "Ще го изпратим на a@example.com" not in contract                       # no mail set up in tests
    assert "Пощата не е настроена: линкът ще се покаже, за да го пратите сами на a@example.com" in contract
