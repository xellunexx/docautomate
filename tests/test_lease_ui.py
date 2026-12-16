"""Small interface fixes the operator asked for on 2026-12-05 (items 1 and 4 of that list).

1. Radio buttons: the program's shared style.css sizes every input like a text field (full width, 38 px high) and
   resets only checkboxes; the leasing pages are the only pages with radio buttons, and lease.css sizes them like
   checkboxes. Measured with headless Chrome at 1400 px (demo-data/radio-*.txt): before 186×38 and 33×38, after 16×16.
4. The invoice and annex PDFs open in a new tab, in the office and in the portal, and are sent to be shown, not saved."""
import re
from pathlib import Path

from test_lease_ops import ym
from test_lease_pay import month_of_work, rates
from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "docautomate" / "static"
TPL = ROOT / "docautomate" / "templates"


def _rule(css: str, selector: str) -> str:
    """The declarations of the first top-level rule whose selector list contains `selector`."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for sel, body in re.findall(r"(?m)^([^{}@\s][^{}]*)\{([^}]*)\}", css):
        if selector in [s.strip() for s in sel.split(",")]:
            return body
    return ""


def test_radio_buttons_are_sized_like_checkboxes_wherever_the_program_has_them():
    lease = (STATIC / "lease.css").read_text(encoding="utf-8")
    body = _rule(lease, "input[type=radio]")
    for decl in ("width: 16px", "height: 16px", "min-height: 0", "padding: 0"):
        assert decl in body, decl
    # every page with a radio button loads lease.css – unless style.css itself learns to size radios
    shared = (STATIC / "style.css").read_text(encoding="utf-8")
    if "height" not in _rule(shared, "input[type=radio]"):
        with_radio = [f.name for f in TPL.glob("*.html") if 'type="radio"' in f.read_text(encoding="utf-8")]
        assert with_radio and all(n.startswith("lease_") for n in with_radio), with_radio


def _pdf_links(html: str) -> list[str]:
    return re.findall(r'<a [^>]*href="[^"]*(?:\.pdf|/pdf\.pdf|/annex\.pdf|chasove\.pdf)"[^>]*>', html)


def test_the_invoice_pdfs_open_in_a_new_tab_in_the_office_and_in_the_portal(lapp, staff):
    ns = seed(lapp)
    rates(lapp)
    _aid, first, _last = month_of_work(lapp, ns)
    r = staff.post("/leasing/invoices/new", data={"client": str(ns.a), "m": ym(first)})
    iid = int(r.headers["Location"].rstrip("/").rsplit("/", 1)[1])
    pages = {"office invoice": staff.get(f"/leasing/invoices/{iid}").get_data(as_text=True),
             "portal": portal(lapp, ns.ta).get("/naem/fakturi").get_data(as_text=True)}
    for where, html in pages.items():
        links = _pdf_links(html)
        assert len(links) >= 2, (where, links)
        for a in links:
            assert 'target="_blank"' in a and 'rel="noopener"' in a, (where, a)
    a = portal(lapp, ns.ta)
    for c, url in ((staff, f"/leasing/invoices/{iid}/pdf.pdf"), (staff, f"/leasing/invoices/{iid}/annex.pdf"),
                   (a, f"/naem/fakturi/{iid}.pdf"), (a, f"/naem/fakturi/{iid}/chasove.pdf")):
        resp = c.get(url)
        assert resp.status_code == 200 and resp.mimetype == "application/pdf", url
        assert "attachment" not in resp.headers.get("Content-Disposition", ""), url


def test_every_leasing_office_page_lights_exactly_one_menu_tab(lapp, staff):
    """The leasing sub-menu (_lease_nav.html) lights its tab by the page's route. A page drawn by a route the menu does
    not know lit nothing (operator's approval, 2026-12-05: the refused pro forma, drawn by invoice_new, and the
    deduction edit page). Every page of the help sweep is checked, so a new route without its tab fails here."""
    from test_lease_help import lease_pages
    problems = []
    for pid, url, html in lease_pages(lapp, staff):
        nav = re.search(r'<nav class="lease-tabs".*?</nav>', html, re.S)
        if not nav:
            continue                                                            # the portal's pages: their own menu
        lit = re.findall(r'data-help="(lease-tab-[a-z]+)" class="on"', nav.group(0))
        if len(lit) != 1:
            problems.append(f"{url} ({pid}): {lit}")
    assert not problems, problems
