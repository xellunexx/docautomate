"""The worker's card in the employer portal (/naem/rabotnik/<id>, mockup 3) as an interactive page (operator,
2026-12-05: „the card has to be real interactive module, video, data, cv, history“ — on the portal, not the office):
the video plays inside the card, the CV opens inside the card, the photo opens large, work before Bulgaria is newest
first. The portal's security policy opens only for the one video server a card needs; nothing else changes."""
import re
from pathlib import Path

from test_lease_portal import PORTAL_CSP, SECRETS, csp_directives, db, lapp, portal, seed, staff  # noqa: F401  (fixtures)

YT = "https://www.youtube-nocookie.com"


def files_dir(app) -> Path:
    p = Path(app.config["DATA_DIR"]) / "lease"
    p.mkdir(parents=True, exist_ok=True)
    return p


def profile(app, cid, **cols):
    conn = db(app)
    if not conn.execute("SELECT 1 FROM a3_worker WHERE candidate_id=?", (cid,)).fetchone():
        conn.execute("INSERT INTO a3_worker (candidate_id) VALUES (?)", (cid,))
    conn.execute(f"UPDATE a3_worker SET {', '.join(k + '=?' for k in cols)} WHERE candidate_id=?", [*cols.values(), cid])
    conn.commit()
    conn.close()


def card(app, ns, cid=None):
    r = portal(app, ns.ta).get(f"/naem/rabotnik/{cid or ns.ramesh}")
    assert r.status_code == 200
    return r, r.get_data(as_text=True)


# ---------------------------------------------------------------------------------------- video

def test_a_youtube_link_plays_inside_the_card_through_the_privacy_player(lapp, staff):
    ns = seed(lapp)
    for url in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10s", "https://youtu.be/dQw4w9WgXcQ",
                "https://youtube.com/shorts/dQw4w9WgXcQ", "https://m.youtube.com/watch?v=dQw4w9WgXcQ"):
        profile(lapp, ns.ramesh, video_url=url)
        r, html = card(lapp, ns)
        frames = re.findall(r'<iframe[^>]*\ssrc="([^"]+)"', html)
        assert f"{YT}/embed/dQw4w9WgXcQ" in frames, url
        assert 'referrerpolicy="strict-origin-when-cross-origin"' in html, url   # YouTube asks embeds for the origin
        csp = r.headers["Content-Security-Policy"]
        assert f"frame-src 'self' {YT}" in csp and "media-src" not in csp, url


def test_a_video_file_link_plays_in_a_player_and_only_its_server_is_allowed(lapp, staff):
    ns = seed(lapp)
    profile(lapp, ns.ramesh, video_url="https://cdn.example.com/media/ramesh.mp4")
    r, html = card(lapp, ns)
    assert re.search(r'<video[^>]*\scontrols', html)
    assert 'src="https://cdn.example.com/media/ramesh.mp4"' in html and 'type="video/mp4"' in html
    csp = r.headers["Content-Security-Policy"]
    assert "media-src 'self' https://cdn.example.com" in csp and "frame-src" not in csp


def test_any_other_link_stays_a_button_and_the_policy_stays_closed(lapp, staff):
    ns = seed(lapp)
    r, html = card(lapp, ns)                                                    # no video at all
    assert r.headers["Content-Security-Policy"] == PORTAL_CSP
    assert csp_directives(r.headers["Content-Security-Policy"])["script-src"] == ["'self'"]   # no unsafe-inline, eval or nonce
    for url in ("https://vimeo.com/123456", "https://youtu.be/short", "https://www.youtube.com/watch?v=bad id!!!x"):
        profile(lapp, ns.ramesh, video_url=url)
        r, html = card(lapp, ns)
        assert "<iframe" not in html.split("lp-cv")[0] and "<video" not in html, url
        assert re.search(r'<a class="btn small" href="' + re.escape(url.replace("&", "&amp;")) + '"', html), url
        assert r.headers["Content-Security-Policy"] == PORTAL_CSP, url


def test_a_link_that_is_not_https_is_neither_played_nor_linked(lapp, staff):
    """Guard on the card itself: the office form already refuses such addresses, a row written another way does not
    reach the page."""
    ns = seed(lapp)
    for url in ("javascript:alert(1)", "http://cdn.example.com/a.mp4", "https://evil.example.com;script-src *.mp4",
                "https://user:pw@cdn.example.com/a.mp4"):
        profile(lapp, ns.ramesh, video_url=url)
        r, html = card(lapp, ns)
        assert url not in html and "<video" not in html, url
        assert r.headers["Content-Security-Policy"] == PORTAL_CSP, url


# ---------------------------------------------------------------------------------------- CV

def test_the_cv_opens_inside_the_card_and_still_downloads(lapp, staff):
    ns = seed(lapp)
    (files_dir(lapp) / "r-cv.pdf").write_bytes(b"%PDF-1.4 test cv")
    profile(lapp, ns.ramesh, cv_file="r-cv.pdf")
    a = portal(lapp, ns.ta)
    html = a.get(f"/naem/rabotnik/{ns.ramesh}").get_data(as_text=True)
    view = f"/naem/rabotnik/{ns.ramesh}/cv/view"
    assert re.search(r'<summary[^>]*data-help="p-cv-view"', html)
    assert re.search(r'<iframe[^>]*\ssrc="' + re.escape(view) + '"', html) and 'loading="lazy"' in html
    r = a.get(view)
    assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data.startswith(b"%PDF")
    assert "attachment" not in r.headers.get("Content-Disposition", "")
    assert r.headers["X-Frame-Options"] == "SAMEORIGIN" and r.headers["Content-Security-Policy"] == "frame-ancestors 'self'"
    d = a.get(f"/naem/rabotnik/{ns.ramesh}/cv")                                 # the download is unchanged
    assert "attachment" in d.headers["Content-Disposition"] and d.headers["X-Frame-Options"] == "DENY"
    assert d.headers["Content-Security-Policy"] == PORTAL_CSP
    assert lapp.test_client().get(view).status_code == 403                     # no portal session
    profile(lapp, ns.ramesh, hidden=1)                                          # a hidden worker answers nobody
    assert a.get(view).status_code == 404


# ---------------------------------------------------------------------------------------- photo, history, data

def test_the_photo_opens_large_on_click(lapp, staff):
    ns = seed(lapp)
    r, html = card(lapp, ns)
    assert 'id="lp-photo"' not in html                                          # initials only: nothing to enlarge
    (files_dir(lapp) / "r.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    profile(lapp, ns.ramesh, photo_file="r.png")
    r, html = card(lapp, ns)
    photo = f"/naem/rabotnik/{ns.ramesh}/snimka"
    assert re.search(r'<a href="#lp-photo"[^>]*data-help="p-photo"[^>]*>\s*<img[^>]*src="' + re.escape(photo), html)
    assert re.search(r'id="lp-photo"[^>]*>\s*<img[^>]*src="' + re.escape(photo), html)


def test_work_before_bulgaria_is_newest_first(lapp, staff):
    ns = seed(lapp)
    conn = db(lapp)
    for employer, s, e in (("Ресторант в Делхи", "2016-06-01", "2019-02-28"), ("Хотел в Джайпур", "2019-03-01", "2025-10-31")):
        conn.execute("INSERT INTO a2_employment_history (candidate_id, employer_name, position_title, start_date, end_date)"
                     " VALUES (?, ?, 'готвач', ?, ?)", (ns.ramesh, employer, s, e))
    conn.commit()
    conn.close()
    _r, html = card(lapp, ns)
    assert html.index("Хотел в Джайпур") < html.index("Ресторант в Делхи")


def test_the_full_card_keeps_every_control_explained_and_every_forbidden_field_out(lapp, staff):
    from docautomate import help as H
    from test_help import INPUT_TYPES_WITH_TITLE, LAYOUT_KEYS, NEEDS_TITLE, Controls
    ns = seed(lapp)
    (files_dir(lapp) / "r.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (files_dir(lapp) / "r-cv.pdf").write_bytes(b"%PDF-1.4 test cv")
    conn = db(lapp)
    conn.execute("INSERT INTO a2_employment_history (candidate_id, employer_name, position_title) VALUES (?, 'Хотел', 'готвач')",
                 (ns.ramesh,))
    conn.commit()
    conn.close()
    problems = []
    for video in ("https://youtu.be/dQw4w9WgXcQ", "https://cdn.example.com/a.webm", "https://vimeo.com/1"):
        profile(lapp, ns.ramesh, photo_file="r.png", cv_file="r-cv.pdf", video_url=video)
        _r, html = card(lapp, ns)
        for name, value in SECRETS.items():
            assert value not in html, name
        known = {c["key"] for c in H.PAGES["lease_portal_worker"]["controls"]} | LAYOUT_KEYS
        p = Controls()
        p.feed(html)
        for it in p.items:
            a, tag = it["a"], it["tag"]
            key = a.get("data-help")
            if key not in known:
                problems.append(f"{video}: <{tag}> data-help={key!r}")
            needs = tag in NEEDS_TITLE or tag == "a" or (tag == "input" and a.get("type") in INPUT_TYPES_WITH_TITLE)
            if needs and not (a.get("title") or "").strip():
                problems.append(f"{video}: <{tag}> {key!r} has no hover text")
    assert not problems, problems
