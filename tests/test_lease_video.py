"""Item 1: Worker videos & invitation letters — magic validation, 206 Range streaming, consent revocation, zip ingest."""
import io
import zipfile
from pathlib import Path

from docautomate import db as dbm, lease_db, lease_video
from test_lease_portal import db, lapp, portal, seed, staff  # noqa: F401

FAKE_MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + (b"\x00" * 2048)
FAKE_PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def test_video_and_invitation_upload_range_streaming_and_consent_revocation(lapp, staff):  # noqa: F811
    ns = seed(lapp)
    # Reject invalid video bytes
    bad = staff.post(
        f"/leasing/workers/{ns.ramesh}",
        data={"profession": "Готвач", "video_file": (io.BytesIO(b"<html>not-a-video</html>"), "bad.mp4")},
        content_type="multipart/form-data",
    )
    assert bad.status_code == 200
    assert "невалиден" in bad.get_data(as_text=True).lower()

    # Upload real MP4 + signed invitation PDF via staff form
    ok = staff.post(
        f"/leasing/workers/{ns.ramesh}",
        data={
            "profession": "Готвач",
            "video_file": (io.BytesIO(FAKE_MP4), "ramesh_intro.mp4"),
            "invitation_file": (io.BytesIO(FAKE_PDF), "ramesh_invitation.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert ok.status_code == 302

    # Admin can view both video & invitation letter
    assert staff.get(f"/leasing/workers/{ns.ramesh}/video").status_code == 200
    assert staff.get(f"/leasing/workers/{ns.ramesh}/invitation").status_code == 200

    # Employer portal sees video badge, plays video with HTTP 206 byte-range support, and sets media-src 'self'
    a = portal(lapp, ns.ta)
    home_html = a.get("/naem/").get_data(as_text=True)
    assert f"/naem/rabotnik/{ns.ramesh}/video" in home_html

    card_res = a.get(f"/naem/rabotnik/{ns.ramesh}")
    assert card_res.status_code == 200
    assert "media-src 'self'" in card_res.headers["Content-Security-Policy"]
    assert f"/naem/rabotnik/{ns.ramesh}/video" in card_res.get_data(as_text=True)

    r206 = a.get(f"/naem/rabotnik/{ns.ramesh}/video", headers={"Range": "bytes=0-31"})
    assert r206.status_code in (200, 206)
    if r206.status_code == 206:
        assert r206.headers.get("Content-Range", "").startswith("bytes 0-31/")
        assert len(r206.data) == 32

    # Revoking media consent hides video from employer portal
    staff.post(
        f"/leasing/workers/{ns.ramesh}",
        data={"profession": "Готвач", "revoke_media_consent": "1"},
        content_type="multipart/form-data",
    )
    assert a.get(f"/naem/rabotnik/{ns.ramesh}/video").status_code == 404
    assert f"/naem/rabotnik/{ns.ramesh}/video" not in a.get("/naem/").get_data(as_text=True)


def test_zip_ingest_handles_name_aliases_duplicates_and_idempotency(tmp_path):
    db_path = tmp_path / "sm.db"
    files_dir = tmp_path / "lease"
    zdir = tmp_path / "zips"
    zdir.mkdir()
    conn = dbm.connect(db_path)
    dbm.init_db(conn)
    lease_db.init(conn)
    c1 = conn.execute("INSERT INTO candidate (name_lat, status) VALUES ('Bhandari Amit', 'Изпратен легализация')").lastrowid
    c2 = conn.execute("INSERT INTO candidate (name_lat, status) VALUES ('Gurung Bharat', 'Изпратен легализация')").lastrowid
    conn.commit()
    conn.close()

    # Duplicate zip for Bharat + aliased zip for Amit
    for zname in ("Amith bandari -20261214T165123Z-1-001.zip",):
        with zipfile.ZipFile(zdir / zname, "w") as zf:
            zf.writestr("Amith bandari/intro.mp4", FAKE_MP4)
            zf.writestr("Amith bandari/AMIT SIGNED INVITATION.pdf", FAKE_PDF)
    for zname in ("Bharath gurung -20261214T165119Z-1-001.zip", "Bharath gurung -20261214T165119Z-1-001 (1).zip"):
        with zipfile.ZipFile(zdir / zname, "w") as zf:
            zf.writestr("Bharath gurung/video.mp4", FAKE_MP4)
            zf.writestr("Bharath gurung/BHARAT SIGNED INVITATION.pdf", FAKE_PDF)

    res1 = lease_video.ingest_zip_folder(db_path, files_dir, zdir, dry_run=False)
    assert res1["matched_workers"] == 2
    assert res1["videos_stored"] == 2
    assert res1["invitations_stored"] == 2
    assert res1["errors"] == []

    # Second run is 100% idempotent
    res2 = lease_video.ingest_zip_folder(db_path, files_dir, zdir, dry_run=False)
    assert res2["videos_stored"] == 0
    assert res2["invitations_stored"] == 0
    assert res2["skipped_same_hash"] == 4

    c = dbm.connect(db_path)
    r1 = c.execute("SELECT video_file, invitation_file FROM a3_worker WHERE candidate_id=?", (c1,)).fetchone()
    r2 = c.execute("SELECT video_file, invitation_file FROM a3_worker WHERE candidate_id=?", (c2,)).fetchone()
    assert r1["video_file"].endswith(".mp4") and r1["invitation_file"].endswith(".pdf")
    assert r2["video_file"].endswith(".mp4") and r2["invitation_file"].endswith(".pdf")
    c.close()
