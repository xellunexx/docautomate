"""PC half of the off-server backup: pulls a checked copy of the server's data to this computer.

Run by a scheduled task every night (scripts/offsite_task.ps1 registers it), or by hand:

    python scripts/offsite_pull.py                    # default host and folder
    python scripts/offsite_pull.py --dest D:/backups  # another folder

What it does, in this order; any failure stops the run with a non-zero exit code and keeps every older copy:
1. Databases: asks the server (scripts/offsite.py db) for a consistent copy of each database, checks every
   file against the server's SHA256 sums and runs "PRAGMA integrity_check" here as well, and only then names
   the folder db/<UTC time>. Copies older than --keep-days are removed, but never the newest --keep-min.
2. Files (attachments, scans, generated documents, templates, leasing files): compares the server's list
   (path, size, time) with the files already here and fetches only what is new or changed. Each file is
   written to a temporary name and renamed when it is complete with the expected size. A file deleted on
   the server is NOT deleted here: the copy keeps it.
3. Writes LAST_OK.json (what was copied, when) and appends a line to offsite.log.

Only reads on the server (sudo -u <app user> python scripts/offsite.py ...); nothing there is changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path, PurePosixPath

DEFAULT_HOST = os.environ.get("DOCAUTOMATE_BACKUP_HOST", "azureuser@68.210.226.194")
DEFAULT_DEST = os.environ.get("DOCAUTOMATE_BACKUP_DIR", str(Path.home() / "docautomate-backups"))
REMOTE_APP = "/opt/docautomate/app"
REMOTE_USER = "docautomate"
BATCH_FILES = 400
BATCH_BYTES = 256 * 1024 * 1024


class PullError(Exception):
    pass


def log(dest: Path, msg: str):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with open(dest / "offsite.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def remote_argv(args, sub: str) -> list[str]:
    if args.remote_cmd:  # tests: run the server half locally
        return [*json.loads(args.remote_cmd), sub]
    cmd = f"sudo -n -u {REMOTE_USER} {REMOTE_APP}/.venv/bin/python {REMOTE_APP}/scripts/offsite.py {sub}"
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=30", "-o", "ServerAliveInterval=30", args.host, cmd]


def _run(argv, stdin_bytes: bytes | None = None):
    # CREATE_NO_WINDOW: run from the scheduled task by pythonw, ssh must not open a console window at night
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
    # Both pipes must always be drained, or ssh blocks on the full one and never exits while we wait for
    # it (measured: the first real pull hung for hours). stderr is read all along by a thread; _finish
    # reads whatever stdout still holds after the archive's end marker.
    proc.err_chunks = []
    proc.err_reader = threading.Thread(target=lambda: proc.err_chunks.extend(iter(lambda: proc.stderr.read(65536), b"")),
                                       daemon=True)
    proc.err_reader.start()
    return proc


def _finish(proc, what: str):
    try:
        while proc.stdout.read(1024 * 1024):
            pass
    except (OSError, ValueError):  # already closed (killed after a broken stream)
        pass
    code = proc.wait()
    proc.err_reader.join()
    err = b"".join(proc.err_chunks).decode("utf-8", "replace").strip()
    if code != 0:
        raise PullError(f"{what}: the server side failed (exit {code}): {err[-500:]}")
    return err


def _each_member(proc, what: str):
    """The tar members the server streams; if the stream breaks, the server's own error is the reason given."""
    try:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
            for m in tar:
                yield tar, m
    except tarfile.TarError as e:
        if proc.poll() is None:
            proc.kill()
        _finish(proc, what)  # raises with the server's message when the server failed
        raise PullError(f"{what}: unreadable answer from the server ({e})")


def _safe_rel(name: str) -> PurePosixPath:
    p = PurePosixPath(name)
    if p.is_absolute() or not p.parts or any(x in ("..", "", ".") for x in p.parts) or ":" in name or "\\" in name:
        raise PullError(f"refused a path from the server: {name!r}")
    return p


def pull_databases(args, dest: Path) -> dict:
    stamp = time.strftime("%Y%m%d-%H%M%SZ", time.gmtime())
    root = dest / "db"
    root.mkdir(parents=True, exist_ok=True)
    part = root / f"{stamp}.part"
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir()
    try:
        proc = _run(remote_argv(args, "db"))
        for tar, m in _each_member(proc, "database copy"):
            rel = _safe_rel(m.name)
            if len(rel.parts) != 1 or not m.isfile():
                raise PullError(f"unexpected entry in the database copy: {m.name!r}")
            with tar.extractfile(m) as src, open(part / rel.name, "wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
        _finish(proc, "database copy")
        sums = (part / "SHA256SUMS").read_text(encoding="utf-8").split("\n")
        meta = json.loads((part / "meta.json").read_text(encoding="utf-8"))
        checked = {}
        for line in filter(None, sums):
            digest, name = line.split("  ", 1)
            data = (part / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise PullError(f"{name}: the copy differs from the server's checksum")
            con = sqlite3.connect(part / name)
            try:
                ok = con.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                con.close()
            if ok != "ok":
                raise PullError(f"{name}: integrity_check here says {ok!r}")
            checked[name] = len(data)
        if set(checked) != set(meta["databases"]):
            raise PullError(f"checksums cover {sorted(checked)}, the server sent {sorted(meta['databases'])}")
        final, n = root / stamp, 1
        while final.exists():  # two runs in the same second (e.g. by hand right after the scheduled one)
            n += 1
            final = root / f"{stamp}-{n}"
        part.rename(final)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    _prune(args, root)
    return {"folder": str(final), "databases": checked, "missing_on_server": meta.get("missing", [])}


def _prune(args, root: Path):
    done = sorted((p for p in root.iterdir() if p.is_dir() and not p.name.endswith(".part")), key=lambda p: p.name)
    cutoff = time.time() - args.keep_days * 86400
    for p in done[:-args.keep_min] if args.keep_min else done:
        if p.stat().st_mtime < cutoff:
            shutil.rmtree(p, ignore_errors=True)
    for p in root.glob("*.part"):
        shutil.rmtree(p, ignore_errors=True)


def server_manifest(args) -> dict[str, tuple[int, int]]:
    proc = _run(remote_argv(args, "manifest"))
    out = proc.stdout.read().decode("utf-8")
    _finish(proc, "file list")
    files = {}
    for line in filter(None, out.split("\n")):
        e = json.loads(line)
        files[str(_safe_rel(e["p"]))] = (int(e["s"]), int(e["m"]))
    return files


def local_state(files_root: Path, rel: str):
    p = files_root.joinpath(*PurePosixPath(rel).parts)
    try:
        st = p.stat()
    except FileNotFoundError:
        return None
    return (st.st_size, int(st.st_mtime))


def _batches(todo, sizes):
    batch, total = [], 0
    for rel in todo:
        if batch and (len(batch) >= BATCH_FILES or total + sizes[rel] > BATCH_BYTES):
            yield batch
            batch, total = [], 0
        batch.append(rel)
        total += sizes[rel]
    if batch:
        yield batch


def pull_files(args, dest: Path) -> dict:
    files_root = dest / "files"
    files_root.mkdir(parents=True, exist_ok=True)
    remote = server_manifest(args)
    todo = [rel for rel, want in sorted(remote.items()) if local_state(files_root, rel) != want]
    sizes = {rel: remote[rel][0] for rel in todo}
    got = gone = nbytes = 0
    for batch in _batches(todo, sizes):
        asked = set(batch)
        proc = _run(remote_argv(args, "files"), stdin_bytes=b"")
        proc.stdin.write(json.dumps(batch, ensure_ascii=False).encode("utf-8"))
        proc.stdin.close()
        seen = set()
        for tar, m in _each_member(proc, "file copy"):
            rel = str(_safe_rel(m.name))
            if rel not in asked or not m.isfile():
                raise PullError(f"the server sent a file that was not asked for: {m.name!r}")
            target = files_root.joinpath(*PurePosixPath(rel).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".offsite-part")
            with tar.extractfile(m) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
            size = tmp.stat().st_size
            if size != m.size:
                tmp.unlink()
                raise PullError(f"{rel}: incomplete ({size} of {m.size} bytes)")
            os.utime(tmp, (m.mtime, m.mtime))
            os.replace(tmp, target)
            seen.add(rel)
            got += 1
            nbytes += m.size
        err = _finish(proc, "file copy")
        gone += len(asked - seen)
        if asked - seen and "gone since the manifest" not in err:
            raise PullError(f"{len(asked - seen)} file(s) asked for were not sent")
    for tmp in files_root.rglob("*.offsite-part"):
        tmp.unlink()
    return {"on_server": len(remote), "fetched": got, "fetched_bytes": nbytes, "gone_meanwhile": gone,
            "already_here": len(remote) - len(todo)}


def _alive(pid: int) -> bool:
    """Is process `pid` still running? (os.kill(pid, 0) would terminate it on Windows.)"""
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Pull an off-server backup of Docautomate's data")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--dest", default=DEFAULT_DEST)
    ap.add_argument("--keep-days", type=int, default=30)
    ap.add_argument("--keep-min", type=int, default=7)
    ap.add_argument("--remote-cmd", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    lock = dest / ".running"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            holder = int(lock.read_text(encoding="ascii").strip() or 0)
        except (OSError, ValueError):
            holder = 0
        # a run that was killed or crashed leaves its lock behind: only a living holder, within the task's
        # 6-hour limit, keeps the next run out
        if holder and _alive(holder) and time.time() - lock.stat().st_mtime < 6 * 3600:
            log(dest, f"SKIP another pull is running (process {holder})")
            return 3
        log(dest, f"lock of process {holder or '?'} is stale (process gone or older than 6 hours) - taken over")
        lock.unlink()
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    os.write(fd, str(os.getpid()).encode())
    os.close(fd)
    started = time.time()
    try:
        dbs = pull_databases(args, dest)
        fl = pull_files(args, dest)
        result = {"ok_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "seconds": round(time.time() - started),
                  "databases": dbs, "files": fl}
        (dest / "LAST_OK.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        log(dest, f"OK databases={sorted(dbs['databases'])} files: {fl['fetched']} fetched "
                  f"({fl['fetched_bytes'] // 1_000_000} MB), {fl['already_here']} already here, "
                  f"{fl['on_server']} on server; {result['seconds']} s")
        return 0
    except (PullError, OSError, tarfile.TarError, json.JSONDecodeError, sqlite3.Error, ValueError, KeyError) as e:
        log(dest, f"FAILED {type(e).__name__}: {e}")
        return 1
    finally:
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    sys.exit(main())
