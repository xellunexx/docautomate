"""Item 2: Email worker intake questionnaire (all 7 sections) -> office@staffconsulting-bg.com + branded CV PDF."""
import io
import json
import re
from pathlib import Path

from flask import render_template
from PIL import Image

from docautomate import lease_intake
from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401


def _fake_jpg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 140), (200, 40, 60)).save(buf, "JPEG")
    return buf.getvalue()


def test_intake_full_submission_cv_generation_privacy_and_office_approve(lapp, staff, monkeypatch):  # noqa: F811
    ns = seed(lapp)
    conn = db(lapp)
    iid, tok = lease_intake.create_invite(conn, candidate_id=None, email="worker@example.com", created_by="Admin")
    conn.commit()
    conn.close()

    sent_emails = []
    monkeypatch.setattr(
        "docautomate.lease_notify.send_later",
        lambda subj, tpl, to, kind, ref, on_result=None, attachments=None, **ctx: (
            sent_emails.append({"subj": subj, "to": to, "attachments": attachments or [], "ctx": ctx}) or True
        ),
    )

    pub = lapp.test_client()
    r_get = pub.get(f"/intake/{tok}")
    assert r_get.status_code == 200
    html_get = r_get.get_data(as_text=True)
    csrf = re.search(r'name="csrf" value="([^"]+)"', html_get).group(1)
    assert "What monthly salary do you expect (EUR, net)?" in html_get
    assert "+ Add another employer" in html_get
    # 19.12.2026: the client's positions and skill lists; the home address is no longer asked
    for gone in ("Cook", "Steel fixer", "Electrician", "Plumber", "Welder", "Painter", "Forklift operator", "Driver"):
        assert f'name="positions" value="{gone}"' not in html_get
    assert 'name="home_address"' not in html_get
    assert "Running an industrial dishwasher: loading, choosing the right cycle" in html_get
    assert 'data-skill-pos="General worker"' not in html_get and 'data-skill-pos="Other"' not in html_get

    # Submit all 7 sections including 2 repeatable '+' employers, driving licence photo, 2 recommendation PDFs
    pdf_doc = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    r_post = pub.post(
        f"/intake/{tok}",
        data={
            "csrf": csrf,
            "positions": ["Kitchen helper", "Dishwasher"],
            "salary_eur_net": "9876",
            "overtime_weekends": "yes",
            "first_name": "Suman",
            "surname": "Thapa",
            "date_of_birth": "15.05.1995",
            "gender": "Male",
            "nationality": "Nepal",
            "height_cm": "173",
            "weight_kg": "68",
            "shoe_size": "42",
            "clothing_size": "M",
            "home_address": "Lalitpur Ward 9 SecretStreet",  # an old form or a hand-made post: not stored
            "whatsapp": "+9779800001234",
            "email": "suman.private@example.com",
            "passport_photo": (io.BytesIO(_fake_jpg()), "passport.jpg"),
            "highest_education": ["Vocational training", "", "Secondary school"],
            "school_name": ["Kathmandu Culinary Academy", "", "Lalitpur High School"],
            "year_finished": ["2016", "", "2012"],
            "has_courses": "yes",
            "course_desc": ["Food Hygiene Level 2", "HACCP Safety"],
            "course_cert_file": [(io.BytesIO(pdf_doc), "hygiene.pdf")],
            "job_title": ["Line Cook", "Kitchen Assistant"],
            "job_company": ["Everest Grill", "Himalaya Bistro"],
            "job_country": ["Qatar", "Nepal"],
            "job_from": ["01/2021", "03/2018"],
            "job_to": ["", "12/2020"],
            "job_still": ["0"],
            "job_duties": ["Hot station & prep", "Chopping & inventory"],
            "visa_refused_eu": "no",
            "matched_skills": ["Washing, peeling, cutting and chopping vegetables, fruit and meat", "Dishwashing by hand and by machine"],
            "other_skills": "Tandoor oven",
            "english_level": "Good",
            "hindi_level": "Fluent",
            "other_languages": "Nepali (Native)",
            "driving_licence": "yes",
            "driving_category": "B",
            "licence_front": (io.BytesIO(_fake_jpg()), "licence_front.jpg"),
            "licence_back": (io.BytesIO(_fake_jpg()), "licence_back.jpg"),
            "healthy_fit": "yes",
            "bio": "Dedicated cook with 6 years of commercial kitchen experience.",
            "recommendations": [
                (io.BytesIO(pdf_doc), "rec1.pdf"),
                (io.BytesIO(_fake_jpg()), "rec2.jpg"),
            ],
            "confirm_agreed": "1",
            "media_consent": "1",
        },
        content_type="multipart/form-data",
    )
    assert r_post.status_code == 200
    assert "Application Received" in r_post.get_data(as_text=True)

    # Routed automatically to office@staffconsulting-bg.com with CV PDF attached
    assert len(sent_emails) == 1
    assert sent_emails[0]["to"] == ["office@staffconsulting-bg.com"]
    assert len(sent_emails[0]["attachments"]) == 1
    cv_name, cv_bytes, cv_mime = sent_emails[0]["attachments"][0]
    assert cv_mime == "application/pdf" and cv_bytes.startswith(b"%PDF-")

    # Inspect CV PDF bytes with ReportLab uncompressed check / strings check:
    # Verify Sections 2,3,4,6,7 content present and private/salary details EXCLUDED from employer CV
    conn = db(lapp)
    row = conn.execute("SELECT * FROM a3_worker_intake WHERE id=?", (iid,)).fetchone()
    assert row["status"] == "submitted" and row["generated_cv_file"]
    assert "home_address" not in json.loads(row["answers_json"])["personal"]
    edu = json.loads(row["answers_json"])["education"]
    assert (edu["highest_education"], edu["school_name"], edu["year_finished"]) == ("Vocational training", "Kathmandu Culinary Academy", "2016")
    assert edu["more_education"] == [{"highest_education": "Secondary school", "school_name": "Lalitpur High School", "year_finished": "2012"}]
    with lapp.test_request_context():
        assert "Lalitpur High School" in render_template("lease_mail_intake.html", **sent_emails[0]["ctx"])
    assert "Application Received" in pub.get(f"/intake/{tok}").get_data(as_text=True)   # one person's link closes
    files = conn.execute("SELECT kind FROM a3_worker_intake_file WHERE intake_id=?", (iid,)).fetchall()
    kinds = sorted(f[0] for f in files)
    assert kinds == ["certificate", "licence_back", "licence_front", "photo", "recommendation", "recommendation"]

    # Decompress ReportLab page streams ([/ASCII85Decode /FlateDecode]) + /ToUnicode CMaps
    import base64
    import zlib
    cmaps: list[dict[str, str]] = []
    page_ops: list[str] = []
    for part in cv_bytes.split(b"endstream")[:-1]:
        si = part.rfind(b"stream")
        if si < 0:
            continue
        body = part[si + 6:].lstrip(b"\r\n")
        dec = ""
        for fn in (
            lambda b: zlib.decompress(base64.a85decode(b.strip(), adobe=True)).decode("latin1", errors="ignore"),
            lambda b: zlib.decompress(b).decode("latin1", errors="ignore"),
            lambda b: b.decode("latin1", errors="ignore"),
        ):
            try:
                dec = fn(body)
                break
            except Exception:
                pass
        if "begincmap" in dec:
            m_map: dict[str, str] = {}
            for cid, uni in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", dec):
                if len(cid) == len(uni):
                    m_map[cid.upper()] = chr(int(uni, 16))
            for block in re.findall(r"beginbfrange(.*?)endbfrange", dec, re.S):
                for s1, s2, st in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
                    a, b, c0 = int(s1, 16), int(s2, 16), int(st, 16)
                    for k in range(a, b + 1):
                        m_map[f"{k:04X}"] = chr(c0 + (k - a))
            cmaps.append(m_map)
        elif "Tj" in dec or "TJ" in dec:
            page_ops.append(dec)

    decoded_words: list[str] = []
    merged_cmap = {k: v for m in cmaps for k, v in m.items()}
    for ops in page_ops:
        for hx in re.findall(r"<([0-9A-Fa-f]{2,})>", ops):
            # Try 1-byte (2-hex) and 2-byte (4-hex) lookup across font cmaps
            for step in (2, 4):
                if len(hx) % step == 0:
                    chars = []
                    for i in range(0, len(hx), step):
                        tok = hx[i:i + step].upper()
                        for cm in cmaps:
                            if tok in cm:
                                chars.append(cm[tok])
                                break
                        else:
                            if tok in merged_cmap:
                                chars.append(merged_cmap[tok])
                    if chars:
                        decoded_words.append("".join(chars))
        for lit in re.findall(r"\(((?:\\.|[^()\\])*)\)\s*Tj", ops):
            decoded_words.append(lit.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\"))
    pdf_txt = " ".join(decoded_words)
    assert "9876" not in pdf_txt
    assert "+9779800001234" not in pdf_txt
    assert "SecretStreet" not in pdf_txt
    assert "Kathmandu Culinary Academy" in pdf_txt and "Lalitpur High School" in pdf_txt
    assert "Everest Grill" in pdf_txt
    assert "Himalaya Bistro" in pdf_txt
    assert "Tandoor oven" in pdf_txt
    assert "Confirmed true" in pdf_txt
    conn.close()

    # Office views dossier (includes private salary + all files) and approves into candidate + a3_worker
    dossier = staff.get(f"/leasing/intake/{iid}")
    assert dossier.status_code == 200
    assert "9876" in dossier.get_data(as_text=True) and "Lalitpur High School" in dossier.get_data(as_text=True)
    # skills contain commas, so the office page separates them with "; "
    assert "Washing, peeling, cutting and chopping vegetables, fruit and meat; Dishwashing by hand and by machine" in dossier.get_data(as_text=True)

    app_res = staff.post(f"/leasing/intake/{iid}/approve")
    assert app_res.status_code == 302
    new_cid = int(app_res.headers["Location"].rstrip("/").split("/")[-1])

    conn = db(lapp)
    w_row = conn.execute("SELECT * FROM a3_worker WHERE candidate_id=?", (new_cid,)).fetchone()
    assert w_row["cv_file"] and w_row["photo_file"] and w_row["media_consent_at"]
    hist = conn.execute("SELECT employer_name FROM a2_employment_history WHERE candidate_id=?", (new_cid,)).fetchall()
    assert {h[0] for h in hist} == {"Everest Grill", "Himalaya Bistro"}
    conn.close()

    # Approved worker immediately visible with CV & photo in employer portal!
    a = portal(lapp, ns.ta)
    assert a.get(f"/naem/rabotnik/{new_cid}/cv").status_code == 200
    assert a.get(f"/naem/rabotnik/{new_cid}/snimka").status_code == 200


def test_gateway_relays_intake_to_stafconsult(tmp_path, monkeypatch):
    """When gateway (Staff Consulting) has STAFCONSULT_URL, /intake/* proxies unconditionally without portal cookie."""
    from flask import Response
    from docautomate import portal as portal_mod
    from docautomate.app import create_app

    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "docautomate")
    monkeypatch.setenv("STAFCONSULT_URL", "http://127.0.0.1:5001")
    monkeypatch.setenv("DOCAUTOMATE_NO_AIRTABLE", "1")
    monkeypatch.setenv("DOCAUTOMATE_NO_MAILER", "1")

    recorded = []

    def fake_proxy(upstream_base=None, **kw):
        recorded.append((upstream_base, kw))
        return Response("proxied intake ok", status=200)

    monkeypatch.setattr(portal_mod, "proxy", fake_proxy)
    gw = create_app(data_dir=tmp_path / "gw", testing=True)
    client = gw.test_client()
    r = client.get("/intake/test-token-123")
    assert r.status_code == 200
    assert r.get_data(as_text=True) == "proxied intake ok"
    assert len(recorded) == 1
    assert recorded[0][0] == "http://127.0.0.1:5001"
    assert recorded[0][1]["req_cookies"] == set()
    assert recorded[0][1]["set_cookies"] == set()


def test_intake_blocks_years_after_current_and_invalid_ranges(lapp):  # noqa: F811
    from datetime import date
    ns_conn = db(lapp)
    iid, tok = lease_intake.create_invite(ns_conn, candidate_id=None, email="v@example.com", created_by="Admin")
    ns_conn.commit()
    ns_conn.close()

    pub = lapp.test_client()
    html = pub.get(f"/intake/{tok}").get_data(as_text=True)
    csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    assert f'data-max-year="{date.today().year}"' in html
    assert 'name="licence_front"' in html and 'name="licence_back"' in html
    assert 'name="has_courses"' in html and 'data-add-course' in html

    bad_year = str(date.today().year + 2)
    r_bad = pub.post(
        f"/intake/{tok}",
        data={
            "csrf": csrf,
            "positions": ["Kitchen helper"],
            "first_name": "Test",
            "surname": "User",
            "school_name": ["A", "B"],
            "year_finished": ["2016", bad_year],
            "job_title": ["Cook"],
            "job_company": ["Kitchen"],
            "job_country": ["Nepal"],
            "job_from": [bad_year],
            "job_to": [str(date.today().year + 3)],
            "confirm_agreed": "1",
        },
        content_type="multipart/form-data",
    )
    assert r_bad.status_code == 200
    body = r_bad.get_data(as_text=True)
    assert f"after {date.today().year}" in body
    assert "Education #2" in body and "Education #1" not in body
    assert f'value="{bad_year}"' in body.split("data-edu-list")[1].split("data-edu-tpl")[0]   # the added row is not lost
    ns_conn = db(lapp)
    assert ns_conn.execute("SELECT status FROM a3_worker_intake WHERE id=?", (iid,)).fetchone()[0] == "pending"
    ns_conn.close()


def test_portal_proxy_streams_206_range_without_full_buffer(tmp_path, monkeypatch):
    """HTTP 206 video Range responses stream via generator rather than buffering full body before headers."""
    import io as pyio
    from urllib.request import _opener as _unused  # noqa: F401
    from docautomate import portal as portal_mod
    from docautomate.app import create_app

    monkeypatch.setenv("DOCAUTOMATE_PORTAL_KEY", "docautomate")
    monkeypatch.setenv("STAFCONSULT_URL", "http://127.0.0.1:5001")
    monkeypatch.setenv("DOCAUTOMATE_NO_AIRTABLE", "1")
    monkeypatch.setenv("DOCAUTOMATE_NO_MAILER", "1")

    class _Hdrs:
        def __init__(self, pairs):
            self._pairs = pairs
            self._d = {k.lower(): v for k, v in pairs}

        def items(self):
            return list(self._pairs)

        def get(self, k, default=None):
            return self._d.get(k.lower(), default)

        def get_all(self, k):
            return [v for kk, v in self._pairs if kk.lower() == k.lower()]

    class _FakeUp:
        status = 206
        code = 206
        def __init__(self):
            self.headers = _Hdrs([
                ("Content-Type", "video/mp4"),
                ("Content-Length", "10"),
                ("Content-Range", "bytes 0-9/100"),
                ("Accept-Ranges", "bytes"),
            ])
            self._buf = pyio.BytesIO(b"0123456789")
            self.closed = False

        def read(self, n=-1):
            if n == -1:
                raise AssertionError("Must not call full upstream.read() on streaming video 206!")
            return self._buf.read(n)

        def close(self):
            self.closed = True

    fake_up = _FakeUp()
    monkeypatch.setattr(portal_mod._opener, "open", lambda req, timeout=60: fake_up)

    gw = create_app(data_dir=tmp_path / "gw", testing=True)
    res = gw.test_client().get("/naem/rabotnik/2/video", headers={"Range": "bytes=0-9"})
    assert res.status_code == 206
    assert res.data == b"0123456789"
    assert res.headers.get("Content-Range") == "bytes 0-9/100"
    assert fake_up.closed is True


def test_skill_lists_belong_to_offered_positions_and_never_repeat():
    """A skill text is the checkbox value: a list for a position the form no longer offers would never show, and
    the same text in two lists would tick both boxes when the form comes back with an error."""
    assert set(lease_intake.POSITION_SKILLS) <= set(lease_intake.POSITIONS)
    every = [sk for lst in lease_intake.POSITION_SKILLS.values() for sk in lst]
    assert len(every) == len(set(every))
    assert all(sk == sk.strip() and sk for sk in every)


def test_shared_link_takes_many_questionnaires_until_it_expires(lapp, staff, monkeypatch):  # noqa: F811
    """A link for no worker and no email stays open: every submit is its own questionnaire, the same page sent twice is one."""
    mails = []
    monkeypatch.setattr("docautomate.lease_notify.send_later", lambda subj, tpl, to, kind, ref, **kw: mails.append(ref) or True)
    conn = db(lapp)
    invite, tok = lease_intake.create_invite(conn, created_by="Admin")
    conn.commit()

    def open_form():
        html = lapp.test_client().get(f"/intake/{tok}").get_data(as_text=True)
        return {k: re.search(rf'name="{k}" value="([^"]+)"', html).group(1) for k in ("csrf", "form_id")}

    def send(page, name):
        r = lapp.test_client().post(f"/intake/{tok}", content_type="multipart/form-data", data={
            **page, "positions": ["Waiter"], "first_name": name, "surname": "Thapa", "confirm_agreed": "1",
            "passport_photo": (io.BytesIO(_fake_jpg()), "p.jpg")})
        assert r.status_code == 200 and "Application Received" in r.get_data(as_text=True)

    first = open_form()
    send(first, "Asha")
    send(open_form(), "Bikram")
    send(first, "Asha")                                            # a double click or a refresh of the first page
    send({"csrf": first["csrf"]}, "Chandra")                       # a page opened before the form had form_id

    rows = conn.execute("SELECT * FROM a3_worker_intake WHERE id<>? ORDER BY id", (invite,)).fetchall()
    assert [json.loads(r["answers_json"])["personal"]["first_name"] for r in rows] == ["Asha", "Bikram", "Chandra"]
    assert {r["status"] for r in rows} == {"submitted"} and len({r["generated_cv_file"] for r in rows}) == 3
    assert mails == [f"intake-{r['id']}" for r in rows]
    files = conn.execute("SELECT intake_id, stored_name FROM a3_worker_intake_file ORDER BY intake_id").fetchall()
    assert [f["intake_id"] for f in files] == [r["id"] for r in rows]
    on_disk = {f"intake/{p.name}" for p in (Path(lapp.config["DATA_DIR"]) / "lease" / "intake").iterdir()}
    assert on_disk == {f["stored_name"] for f in files}            # the repeated photo is not left behind

    assert staff.post(f"/leasing/intake/{rows[0]['id']}/approve").status_code == 302
    assert "Общ линк" in staff.get("/leasing/intake").get_data(as_text=True)
    link = conn.execute("SELECT status, answers_json FROM a3_worker_intake WHERE id=?", (invite,)).fetchone()
    assert tuple(link) == ("pending", "{}")
    open_form()                                                    # still the empty form after an approval

    conn.execute("UPDATE a3_worker_intake SET expires_at='2020-01-01 00:00:00' WHERE id=?", (invite,))
    conn.commit()
    conn.close()
    assert lapp.test_client().get(f"/intake/{tok}").status_code == 410
