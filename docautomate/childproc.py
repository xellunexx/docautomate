"""Bounded child processes: work on untrusted input (an uploaded template's fill, an uploaded picture's decode)
runs in `python -I` children, never in the web process. A child gets a time limit (its whole process tree is
killed when it runs over), on Linux an address-space limit (RLIMIT_AS, set by the child itself at start), and
its output goes to a file of which the parent reads only the tail. Only the standard library is imported here,
so a child that imports this module starts fast."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

PKG_ROOT = Path(__file__).resolve().parent.parent
STDERR_TAIL = 2000


def limit_memory(extra: int) -> None:
    """Linux: this process may use `extra` bytes of address space more than it has now (after start-up).
    Windows has no such limit here; the parent's time limit still holds."""
    try:
        import resource
    except ImportError:
        return
    used = 0
    try:
        with open("/proc/self/statm", encoding="ascii") as f:
            used = int(f.read().split()[0]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    _soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    limit = used + extra
    if hard != resource.RLIM_INFINITY:
        limit = min(limit, hard)
    resource.setrlimit(resource.RLIMIT_AS, (limit, hard))


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill a child and every process it started (soffice -> oosplash -> soffice.bin, a fill or decode child)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)   # its own session: the group id is the launcher's pid
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("could not kill the child's process tree: %s", exc)
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        log.warning("child process %s did not exit after kill", proc.pid)


def run_python(code: str, args: list[str], timeout: float) -> tuple[int | None, str]:
    """Run `python -I -c code PKG_ROOT *args` in its own process group / session, stdin closed, output to a
    file. Returns (exit code, the last STDERR_TAIL bytes of its output); the exit code is None when it ran
    over `timeout` seconds and its whole tree was killed. OSError when it could not start."""
    kw: dict = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True
    cmd = [sys.executable, "-I", "-c", code, str(PKG_ROOT), *args]
    with tempfile.TemporaryFile() as errf:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=errf, stderr=errf, cwd=PKG_ROOT, **kw)
        try:
            code_ = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            return None, ""
        except BaseException:
            kill_tree(proc)
            raise
        errf.seek(max(0, errf.seek(0, os.SEEK_END) - STDERR_TAIL))
        err = errf.read(STDERR_TAIL).decode("utf-8", "replace")
    return code_, err
