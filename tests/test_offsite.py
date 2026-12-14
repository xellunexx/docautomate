"""Off-server backup: scripts/offsite.py (server half) + scripts/offsite_pull.py (PC half), run end to end
locally - the "server" is a temporary app folder and the PC half starts the server half as a subprocess."""
import importlib.util
import io
import json
import os
import sqlite3
import sys
import tarfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pull = _load("offsite_pull")
server = _load("offsite")


def _db(path: Path, rows=3, wal=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    if wal:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE IF NOT EXISTS candidate (id INTEGER PRIMARY KEY, name TEXT)")
    con.executemany("INSERT INTO candidate (name) VALUES (?)", [(f"Работник {i}",) for i in range(rows)])
    con.commit()
    return con


@pytest.fixture()
def site(tmp_path, monkeypatch):
    app = tmp_path / "server-app"
    w = lambda rel, data=b"x": ((app / rel).parent.mkdir(parents=True, exist_ok=True), (app / rel).write_bytes(data))
    w("data/attachments/12/паспорт скан.pdf", b"%PDF passport")
    w("data/generated/case 1/Договор.docx", b"docx")
    w("data/.secret_key", b"k" * 64)
    w("data/thumbs/12.jpg", b"thumb")
    w("data/code-backups/code-before.tgz", b"old code")
    w("data/app-run.log", b"log")
    w("data/backup-before-x.db", b"old db")
    w("data-stafconsult/lease/videos/v1.mp4", b"\0" * 5000)
    w("data-stafconsult/templates/t.docx", b"tpl")
    _db(app / "data/docautomate.db", 5).close()
    _db(app / "data-stafconsult/docautomate.db", 2).close()
    keep_open = _db(app / "data/erp/erp.db", 4, wal=True)  # rows still only in the -wal file
    monkeypatch.setenv("DOCAUTOMATE_APP_DIR", str(app))
    dest = tmp_path / "pc-copy"
    remote = json.dumps([sys.executable, str(ROOT / "scripts" / "offsite.py")])
    yield app, dest, ["--dest", str(dest), "--remote-cmd", remote]
    keep_open.close()


def test_first_pull_copies_the_data_and_checked_databases(site):
    app, dest, argv = site
    assert pull.main(argv) == 0
    files = sorted(p.relative_to(dest / "files").as_posix() for p in (dest / "files").rglob("*") if p.is_file())
    assert files == ["data-stafconsult/lease/videos/v1.mp4", "data-stafconsult/templates/t.docx", "data/.secret_key",
                     "data/attachments/12/паспорт скан.pdf", "data/generated/case 1/Договор.docx"]
    (snap,) = [p for p in (dest / "db").iterdir()]
    names = sorted(p.name for p in snap.iterdir())
    assert names == ["SHA256SUMS", "docautomate-main.db", "docautomate-stafconsult.db", "docautomate-synchro-erp.db",
                     "meta.json"]
    con = sqlite3.connect(snap / "docautomate-synchro-erp.db")
    assert con.execute("SELECT count(*) FROM candidate").fetchone()[0] == 4  # the WAL rows are in the copy
    con.close()
    src = app / "data/attachments/12/паспорт скан.pdf"
    got = dest / "files/data/attachments/12/паспорт скан.pdf"
    assert got.read_bytes() == src.read_bytes() and int(got.stat().st_mtime) == int(src.stat().st_mtime)
    last = json.loads((dest / "LAST_OK.json").read_text(encoding="utf-8"))
    assert last["files"]["fetched"] == 5 and last["files"]["on_server"] == 5
    assert "OK databases=" in (dest / "offsite.log").read_text(encoding="utf-8")
    assert not (dest / ".running").exists()


def test_next_pull_fetches_only_new_or_changed_and_keeps_what_the_server_deleted(site):
    app, dest, argv = site
    assert pull.main(argv) == 0
    assert pull.main(argv) == 0
    again = json.loads((dest / "LAST_OK.json").read_text(encoding="utf-8"))["files"]
    assert again["fetched"] == 0 and again["already_here"] == 5
    changed = app / "data-stafconsult/templates/t.docx"
    changed.write_bytes(b"template v2, longer")
    (app / "data/attachments/13").mkdir()
    (app / "data/attachments/13/нов.jpg").write_bytes(b"jpg")
    (app / "data/generated/case 1/Договор.docx").unlink()
    assert pull.main(argv) == 0
    third = json.loads((dest / "LAST_OK.json").read_text(encoding="utf-8"))["files"]
    assert third["fetched"] == 2 and third["on_server"] == 5
    assert (dest / "files/data-stafconsult/templates/t.docx").read_bytes() == b"template v2, longer"
    assert (dest / "files/data/generated/case 1/Договор.docx").exists()  # deleted on the server, kept here
    assert len(list((dest / "db").iterdir())) >= 1


def test_server_refuses_paths_outside_the_backup(site):
    for bad in ["../etc/passwd", "data/../../x", "data/thumbs/1.jpg", "data/docautomate.db", "other/x", "/data/x",
                "data/erp/erp.db-wal"]:
        assert not server.wanted(bad), bad
    assert server.wanted("data/attachments/1/a.pdf")
    proc = pull._run(pull.remote_argv(pull.argparse.Namespace(remote_cmd=site[2][3], host=""), "files"), b"")
    proc.stdin.write(json.dumps(["../secret"]).encode())
    proc.stdin.close()
    proc.stdout.read()
    with pytest.raises(pull.PullError, match="refused"):
        pull._finish(proc, "file copy")


def test_a_copy_that_does_not_match_its_checksum_is_refused_and_nothing_is_kept(tmp_path):
    fake = tmp_path / "fake_server.py"
    fake.write_text(
        "import io,sys,tarfile,sqlite3,tempfile,os\n"
        "d=tempfile.mkdtemp(); p=os.path.join(d,'docautomate-main.db')\n"
        "c=sqlite3.connect(p); c.execute('create table t(x)'); c.commit(); c.close()\n"
        "open(os.path.join(d,'SHA256SUMS'),'w').write('0'*64+'  docautomate-main.db\\n')\n"
        "open(os.path.join(d,'meta.json'),'w').write('{\"databases\": {\"docautomate-main.db\": {}}}')\n"
        "t=tarfile.open(fileobj=sys.stdout.buffer,mode='w|')\n"
        "[t.add(os.path.join(d,n),arcname=n) for n in ('docautomate-main.db','SHA256SUMS','meta.json')]\n"
        "t.close()\n", encoding="utf-8")
    dest = tmp_path / "pc"
    rc = pull.main(["--dest", str(dest), "--remote-cmd", json.dumps([sys.executable, str(fake)])])
    assert rc == 1
    assert list((dest / "db").iterdir()) == []
    assert "differs from the server's checksum" in (dest / "offsite.log").read_text(encoding="utf-8")
    assert not (dest / "LAST_OK.json").exists()


def test_a_failing_server_stops_the_run(tmp_path):
    fake = tmp_path / "fail.py"
    fake.write_text("import sys; print('boom', file=sys.stderr); sys.exit(3)\n", encoding="utf-8")
    dest = tmp_path / "pc"
    assert pull.main(["--dest", str(dest), "--remote-cmd", json.dumps([sys.executable, str(fake)])]) == 1
    assert "exit 3" in (dest / "offsite.log").read_text(encoding="utf-8")


_CHATTY_SERVER = r'''
import io, json, sys, tarfile
sub = sys.argv[1]
if sub == "manifest":
    print(json.dumps({"p": "data/a.bin", "s": 3000, "m": 1700000000}))
    sys.exit(0)
asked = json.loads(sys.stdin.read())
sys.stderr.write("note " * 60000)  # ~300 KB of messages before any data: more than any pipe holds
sys.stderr.flush()
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode="w") as t:
    for rel in asked:
        info = tarfile.TarInfo(rel); info.size = 3000; info.mtime = 1700000000
        t.addfile(info, io.BytesIO(b"z" * 3000))
sys.stdout.buffer.write(buf.getvalue() + b"\0" * 300_000)  # what follows the end-of-archive marker
sys.stdout.flush()
'''


def test_a_server_that_writes_a_lot_after_the_archive_or_to_stderr_does_not_hang_the_pull(tmp_path):
    """Measured on the first real pull (2026-12-14): the PC stopped reading the archive at its end marker and
    waited for the server's messages, while ssh still held the archive's trailing blocks - both sides waited
    for ever. Both pipes must be drained whatever the server sends."""
    import threading
    fake = tmp_path / "chatty.py"
    fake.write_text(_CHATTY_SERVER, encoding="utf-8")
    args = pull.argparse.Namespace(remote_cmd=json.dumps([sys.executable, str(fake)]), host="")
    out = {}
    th = threading.Thread(target=lambda: out.update(r=pull.pull_files(args, tmp_path / "pc")), daemon=True)
    th.start()
    th.join(60)
    assert not th.is_alive(), "pull_files hung on the server's pipes"
    assert out["r"]["fetched"] == 1
    assert (tmp_path / "pc/files/data/a.bin").read_bytes() == b"z" * 3000


def test_a_lock_left_by_a_dead_run_is_taken_over_but_a_living_one_is_respected(site):
    import subprocess
    app, dest, argv = site
    dest.mkdir(parents=True)
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (dest / ".running").write_text(str(dead.pid), encoding="ascii")
    assert pull.main(argv) == 0  # measured 2026-12-14: a killed run's lock blocked the next one for 6 hours
    assert "stale" in (dest / "offsite.log").read_text(encoding="utf-8")
    assert not (dest / ".running").exists()
    living = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        (dest / ".running").write_text(str(living.pid), encoding="ascii")
        assert pull.main(argv) == 3
    finally:
        living.kill()
        living.wait()


def test_old_database_copies_are_pruned_but_the_newest_are_kept(tmp_path):
    root = tmp_path / "db"
    root.mkdir()
    old = time.time() - 90 * 86400
    for i in range(10):
        p = root / f"2026010{i}-000000Z"
        p.mkdir()
        os.utime(p, (old, old))
    (root / "x.part").mkdir()
    pull._prune(pull.argparse.Namespace(keep_days=30, keep_min=7), root)
    assert sorted(p.name for p in root.iterdir()) == [f"2026010{i}-000000Z" for i in range(3, 10)]


def test_the_path_check_on_the_pc_refuses_escapes():
    for bad in ["../x", "/abs", "a/../b", "C:/x", "a\\b", ""]:
        with pytest.raises(pull.PullError):
            pull._safe_rel(bad)
