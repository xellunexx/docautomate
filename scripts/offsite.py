"""Server half of the off-server backup (the PC half is scripts/offsite_pull.py).

Runs on the server as the app's own user, started over SSH by the PC that keeps the copy:

    python scripts/offsite.py db        -> a tar on stdout: a consistent copy of every database + SHA256SUMS
    python scripts/offsite.py manifest  -> one JSON line per data file: {"p": path, "s": size, "m": mtime}
    python scripts/offsite.py files     -> reads a JSON list of paths on stdin, writes a tar of them on stdout

Only reads. A database is copied with SQLite's own backup (a consistent copy even while the app writes),
opened read-only, and the copy must pass "PRAGMA integrity_check" before it is sent; any failure ends with a
non-zero exit code and a message on stderr, so the PC never keeps a half copy as good.

What is copied: the folders in ROOTS, except what can be rebuilt or is not data (thumbnails, old code
archives, logs) and the live database files themselves (a raw copy of a database being written can be
corrupt; the "db" command sends the consistent copy instead).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path

APP = Path(os.environ.get("DOCAUTOMATE_APP_DIR") or Path(__file__).resolve().parents[1])
ROOTS = ("data", "data-stafconsult")
# databases: name in the backup -> path under APP (missing ones are skipped and reported)
DATABASES = {
    "docautomate-main.db": "data/docautomate.db",
    "docautomate-stafconsult.db": "data-stafconsult/docautomate.db",
    "docautomate-synchro-erp.db": "data/erp/erp.db",
}
SKIP_DIRS = {"thumbs", "code-backups", "__pycache__"}
SKIP_SUFFIXES = (".db", ".db-wal", ".db-shm", ".db-journal", "-wal", "-shm", "-journal", ".log", ".err.log")


def _err(msg: str, code: int = 2):
    print(f"offsite: {msg}", file=sys.stderr)
    sys.exit(code)


def wanted(rel: str) -> bool:
    """True for a data file that belongs in the copy (rel uses '/' and starts with one of ROOTS)."""
    parts = rel.split("/")
    if not parts or parts[0] not in ROOTS or ".." in parts or any(p in ("", ".") for p in parts):
        return False
    if any(p in SKIP_DIRS for p in parts[1:-1]):
        return False
    return not parts[-1].lower().endswith(SKIP_SUFFIXES)


def manifest(out=sys.stdout):
    n = 0
    for root in ROOTS:
        base = APP / root
        if not base.is_dir():
            continue
        for dp, dn, fn in os.walk(base):
            dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
            for f in sorted(fn):
                full = Path(dp) / f
                rel = full.relative_to(APP).as_posix()
                if not wanted(rel) or full.is_symlink():
                    continue
                st = full.stat()
                out.write(json.dumps({"p": rel, "s": st.st_size, "m": int(st.st_mtime)}, ensure_ascii=False) + "\n")
                n += 1
    out.flush()
    print(f"offsite: manifest {n} files", file=sys.stderr)


def _tar_out():
    return tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT)


def files(inp=None):
    paths = json.load(inp or sys.stdin)
    if not isinstance(paths, list):
        _err("files: expected a JSON list of paths")
    bad = [p for p in paths if not isinstance(p, str) or not wanted(p)]
    if bad:
        _err(f"files: refused {len(bad)} path(s) outside the backup, e.g. {bad[0]!r}")
    sent = 0
    with _tar_out() as tar:
        for rel in paths:
            full = APP / rel
            if full.is_symlink() or not full.is_file():
                print(f"offsite: gone since the manifest: {rel}", file=sys.stderr)
                continue
            tar.add(str(full), arcname=rel, recursive=False)
            sent += 1
    sys.stdout.buffer.flush()
    print(f"offsite: sent {sent} of {len(paths)} files", file=sys.stderr)


def _snapshot(src: Path, dst: Path) -> dict:
    con = sqlite3.connect(f"{src.as_uri()}?mode=ro", uri=True, timeout=60)
    try:
        out = sqlite3.connect(dst)
        try:
            con.backup(out)
        finally:
            out.close()
    finally:
        con.close()
    chk = sqlite3.connect(dst)
    try:
        ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
        tables = chk.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    finally:
        chk.close()
    if ok != "ok":
        _err(f"db: {src} copy failed integrity_check: {ok}", 3)
    if tables == 0:
        _err(f"db: {src} copy has no tables", 3)
    return {"tables": tables, "bytes": dst.stat().st_size}


def db():
    meta = {"made_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "databases": {}, "missing": []}
    with tempfile.TemporaryDirectory(prefix="docautomate-offsite-") as tmp:
        os.chmod(tmp, 0o700)
        sums = []
        for name, rel in DATABASES.items():
            src = APP / rel
            if not src.is_file():
                meta["missing"].append(rel)
                continue
            dst = Path(tmp) / name
            meta["databases"][name] = {"from": rel, **_snapshot(src, dst)}
            sums.append(f"{hashlib.sha256(dst.read_bytes()).hexdigest()}  {name}")
        if not meta["databases"]:
            _err("db: no database found", 3)
        (Path(tmp) / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
        (Path(tmp) / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        with _tar_out() as tar:
            for name in [*meta["databases"], "SHA256SUMS", "meta.json"]:
                tar.add(str(Path(tmp) / name), arcname=name, recursive=False)
        sys.stdout.buffer.flush()
    print(f"offsite: db {len(meta['databases'])} copies, missing {meta['missing']}", file=sys.stderr)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    if cmd == "db":
        db()
    elif cmd == "manifest":
        manifest()
    elif cmd == "files":
        files(io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8"))
    else:
        _err("usage: offsite.py db | manifest | files")


if __name__ == "__main__":
    main(sys.argv)
