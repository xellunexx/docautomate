"""Round 3, kit (KIT-PDF-1, KIT-PDF-4): no test opens a real mail connection unless it opts in, and one that
tries fails even when the program swallows the refusal, while a test's own fake sending through mailer.deliver stays
green; every environment variable the program reads is covered by the conftest scrub rule (REV-KIT-1, REV-KIT-2)."""
import ast
import os
import smtplib
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PROBE = "KIT_SMTP_PROBE"


def test_smtp_refuses_without_opt_in(_no_real_smtp):
    with pytest.raises(RuntimeError, match="allow_smtp"):
        smtplib.SMTP("127.0.0.1", 9, timeout=1)
    with pytest.raises(RuntimeError, match="allow_smtp"):
        smtplib.SMTP_SSL("127.0.0.1", 9, timeout=1)
    assert _no_real_smtp == [("127.0.0.1", 9), ("127.0.0.1", 9)]
    _no_real_smtp.clear()  # both were expected here; the guard's teardown check is tested below


@pytest.mark.allow_smtp
def test_smtp_opt_in_gets_the_real_classes():
    assert isinstance(smtplib.SMTP, type) and isinstance(smtplib.SMTP_SSL, type)


def test_a_local_fake_replaces_the_guard(app, monkeypatch, _no_real_smtp):
    """The documented way to test sending: a test installs its own fake over the guard. The program's real send
    path (mailer.deliver with a mailbox saved in the settings) reaches the fake, the message goes out, nothing is
    recorded as a refused attempt, so the guard's teardown check stays green."""
    from docautomate import mailer
    from docautomate.db import connect
    opened = []

    class FakeSMTP:
        def __init__(self, host, port, **kw):
            opened.append((host, port))
            self.sent = []

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def login(self, user, password):
            opened.append(("login", user))

        def send_message(self, msg):
            opened.append(("sent", msg["To"]))

    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)
    conn = connect(Path(app.config["DATABASE"]))
    try:
        for k, v in {"smtp_host": "fake.example.invalid", "smtp_port": "465", "smtp_user": "u@example.invalid",
                     "mail_from": "a@example.invalid"}.items():
            conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES (?,?)", (k, v))
        conn.commit()
        ok, error = mailer.deliver(conn, ["b@example.invalid"], "s", "<p>x</p>", kind="kit", period="p")
        logged = conn.execute("SELECT ok FROM mail_log WHERE kind='kit'").fetchall()
    finally:
        conn.close()
    assert (ok, error) == (True, "")
    assert opened == [("fake.example.invalid", 465), ("login", "u@example.invalid"), ("sent", "b@example.invalid")]
    assert [r[0] for r in logged] == [1]
    assert _no_real_smtp == []


# --- REV-KIT-2: every environment variable the program reads is covered by the conftest scrub rule -------------
# The scrub (tests/conftest.py) is a rule over name families, so a new switch inside a family is covered by itself;
# a switch outside every family (say SMTP_PASSWORD or GMAIL_TOKEN) would reach tests from the shell. This check reads
# every os.environ / os.getenv in docautomate/ and fails for a name the rule does not scrub, unless the name is a kept
# test-kit switch (_KEPT_ENV) or an operating-system variable listed below.
OS_NAMES = frozenset({"WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "TZ"})  # set by Windows / the OS, never a switch
# The detector parses the source (ast), so a read is found whatever its layout: os.environ / os.getenv through the
# module, an alias of it (import os as _os) or an inline __import__("os"), environ / getenv imported from os or bound to another name (an
# assignment or a parameter default), a get / pop / setdefault call, a subscript, and an in / not in test. A use of
# environ it cannot name (iteration, .items(), passing it on) is reported too, so nothing reads past the check.
_ENV_METHODS = frozenset({"get", "pop", "setdefault", "__getitem__", "__contains__"})
_PASS_ON = frozenset({"copy"})  # hands the whole (scrubbed) environment on, e.g. to a child process: reads no name


def _key(expr):
    """("name", NAME) for a literal name, ("prefix", PREFIX) for a literal head joined to something computed
    (+, an f-string, % or .format), ("dynamic", source) for a name with no literal head."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return "name", expr.value
    head = expr
    while isinstance(head, ast.BinOp) and isinstance(head.op, (ast.Add, ast.Mod)):
        head = head.left
    if head is not expr and isinstance(head, ast.Constant) and isinstance(head.value, str):
        return "prefix", head.value.split("%")[0]
    if isinstance(expr, ast.JoinedStr):
        lead = expr.values[0] if expr.values else None
        if all(isinstance(v, ast.Constant) for v in expr.values):
            return "name", "".join(v.value for v in expr.values)
        if isinstance(lead, ast.Constant):
            return "prefix", lead.value
    if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "format"
            and isinstance(expr.func.value, ast.Constant) and isinstance(expr.func.value.value, str)):
        return "prefix", expr.func.value.value.split("{")[0]
    return "dynamic", ast.unparse(expr)


class _Scope:
    """What a name means inside one module or function body: the os module, os.environ, os.getenv, or (shadowed
    by a local binding) none of them."""

    def __init__(self, node, outer):
        self.outer, self.local = outer, {}
        args = getattr(node, "args", None)
        if args is not None:
            params = args.posonlyargs + args.args + args.kwonlyargs + [a for a in (args.vararg, args.kwarg) if a]
            defaults = [None] * (len(args.posonlyargs + args.args) - len(args.defaults)) + list(args.defaults)
            defaults += list(args.kw_defaults) + [None] * (len(params) - len(defaults) - len(args.kw_defaults))
            for param, default in zip(params, defaults):
                self.local[param.arg] = outer.kind(default) if default is not None else None
        body = node.body if isinstance(node.body, list) else [node.body]
        for stmt in body:
            for sub in _walk_scope(stmt):
                self._bind(sub)

    def _bind(self, node):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "os" or a.name.startswith("os."):
                    self.local[a.asname or "os"] = "os"
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            for a in node.names:
                if a.name in ("environ", "getenv"):
                    self.local[a.asname or a.name] = a.name
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if isinstance(t, ast.Name):
                    self.local[t.id] = self.kind(node.value)

    def lookup(self, name):
        if name in self.local:
            return self.local[name]
        if self.outer is not None:
            return self.outer.lookup(name)
        return "os" if name == "os" else None  # "os" by convention, even where the import is out of view

    def kind(self, expr):
        """"environ" / "getenv" when expr is os.environ / os.getenv (directly or by alias), else None."""
        if isinstance(expr, ast.Name):
            found = self.lookup(expr.id)
            return found if found in ("environ", "getenv") else None
        if isinstance(expr, ast.Attribute) and expr.attr in ("environ", "getenv") and self.is_os(expr.value):
            return expr.attr
        return None

    def is_os(self, expr) -> bool:
        """expr is the os module: a name bound to it, or an inline __import__("os") / import_module("os")."""
        if isinstance(expr, ast.Name):
            return self.lookup(expr.id) == "os"
        if isinstance(expr, ast.Call) and expr.args and isinstance(expr.args[0], ast.Constant):
            func = expr.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            return name in ("__import__", "import_module") and expr.args[0].value == "os"
        return False


_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _walk_scope(node):
    """node and everything under it that belongs to the same scope: a function met on the way is yielded with its
    defaults and decorators (evaluated here), but its body is its own scope and is not entered."""
    yield node
    if isinstance(node, _FUNCS):
        yield from (d for a in (node.args.defaults, node.args.kw_defaults) for x in a if x for d in ast.walk(x))
        if not isinstance(node, ast.Lambda):
            yield from (d for x in node.decorator_list for d in ast.walk(x))
        return
    for child in ast.iter_child_nodes(node):
        yield from _walk_scope(child)


def _env_reads(source: str):
    """(kind, value, line) for every environment read in a source text: ("name", NAME), ("prefix", PREFIX) or
    ("dynamic", expr) as _key gives them, and ("unnamed", expr) for a use of environ that names no variable. A store
    under a computed name (os.environ[k] = v) and the copy-in test before it (if k not in os.environ, the .env
    loader: it only avoids overwriting what the shell set) read no switch and are skipped."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    yield from _scope_reads(tree, _Scope(tree, None), parents)


def _scope_reads(scope_node, scope, parents):
    body = scope_node.body if isinstance(scope_node.body, list) else [scope_node.body]
    nodes = [n for stmt in body for n in _walk_scope(stmt)]  # the body only: defaults were read by the outer scope
    stored = {ast.dump(n.slice) for n in nodes
              if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Store) and scope.kind(n.value) == "environ"}
    for node in nodes:
        if isinstance(node, _FUNCS):
            yield from _scope_reads(node, _Scope(node, scope), parents)
            continue
        if not isinstance(node, (ast.Name, ast.Attribute)) or isinstance(getattr(node, "ctx", None), ast.Store):
            continue
        what = scope.kind(node)
        if what is None:
            continue
        up = parents.get(node)
        if what == "getenv":
            if isinstance(up, ast.Call) and up.func is node and (up.args or up.keywords):
                yield (*_key(up.args[0] if up.args else up.keywords[0].value), node.lineno)
            elif not _binds_alias(node, up):
                yield "unnamed", ast.unparse(up if up is not None else node), node.lineno
            continue
        call = parents.get(up)
        if isinstance(up, ast.Attribute) and up.attr in _ENV_METHODS and isinstance(call, ast.Call) and call.func is up:
            arg = call.args[0] if call.args else (call.keywords[0].value if call.keywords else None)
            if arg is None:
                yield "unnamed", ast.unparse(call), node.lineno
            else:
                yield (*_key(arg), arg.lineno)
        elif isinstance(up, ast.Subscript) and up.value is node:
            key = _key(up.slice)
            if not (isinstance(up.ctx, ast.Store) and key[0] == "dynamic"):
                yield (*key, up.slice.lineno)
        elif isinstance(up, ast.Compare) and node in up.comparators:
            i = up.comparators.index(node)
            left = up.left if i == 0 else up.comparators[i - 1]
            if isinstance(up.ops[i], (ast.In, ast.NotIn)):
                key = _key(left)
                if not (key[0] == "dynamic" and ast.dump(left) in stored):
                    yield (*key, left.lineno)
            else:
                yield "unnamed", ast.unparse(up), node.lineno
        elif isinstance(up, ast.Attribute) and up.attr in _PASS_ON and isinstance(call, ast.Call) and call.func is up:
            continue
        elif not _binds_alias(node, up):
            yield "unnamed", ast.unparse(up if isinstance(up, ast.Attribute) else node), node.lineno


def _binds_alias(node, up) -> bool:
    """node is the value of an alias binding (x = os.environ, def f(environ=os.environ), from os import ...)."""
    if isinstance(up, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and up.value is node:
        return all(isinstance(t, ast.Name) for t in (up.targets if isinstance(up, ast.Assign) else [up.target]))
    return isinstance(up, ast.arguments)


def _uncovered(reads, scrubbed, kept) -> list:
    out = []
    for kind, value, where in reads:
        name = value.upper()
        if kind == "name" and not (scrubbed(name) or name in kept or name in OS_NAMES):
            out.append((where, value))
        elif kind == "prefix" and not scrubbed(name + "ANY_NEW_SWITCH"):
            out.append((where, value + "*"))
        elif kind == "dynamic":
            out.append((where, f"<computed name {value}>"))
        elif kind == "unnamed":
            out.append((where, f"<unnamed use of os.environ: {value}>"))
    return out


def _conftest(request):
    for plugin in request.config.pluginmanager.get_plugins():
        if Path(getattr(plugin, "__file__", "") or "").resolve() == ROOT / "tests" / "conftest.py":
            return plugin
    raise AssertionError("tests/conftest.py is not loaded")


def test_the_env_detector_flags_a_switch_outside_the_scrubbed_families(request):
    rule = _conftest(request)
    invented = "\n".join([
        'a = os.environ.get("SMTP_PASSWORD", "")',        # a new switch outside every family
        "b = os.getenv('GMAIL_APP_TOKEN')",
        'c = os.environ["DOCAUTOMATE_NEW_SWITCH"]',        # inside a family: covered
        'd = os.environ.get("MAILBOX_" + key, "")',        # a computed name under an unscrubbed prefix
        'e = os.environ.get("DOCAUTOMATE_" + key, "")',    # a computed name under a scrubbed prefix: covered
        'f = os.environ.get(name)',                        # nothing to check: must be named
        'g = os.environ.get("WINDIR", "")',                # an OS variable
        "os.environ[k] = v",                               # a store (the .env loader), not a read
        'h = os.environ["SMTP_" + key]',                   # a computed name under an unscrubbed prefix
        'i = os.environ.get("ProgramFiles(x86)", "")',     # an OS variable with a bracket in its name
        'j = os.environ.get("MAIL(X)_KEY")',               # a bracketed name outside every family
    ])
    found = _uncovered(_env_reads(invented), rule._scrubbed, rule._KEPT_ENV)
    assert found == [(1, "SMTP_PASSWORD"), (2, "GMAIL_APP_TOKEN"), (4, "MAILBOX_*"), (6, "<computed name name>"),
                     (9, "SMTP_*"), (11, "MAIL(X)_KEY")]


def test_the_env_detector_follows_membership_tests_and_aliases(request):
    """Reads the old text pattern missed: a membership test, os.environ / getenv under another name (assigned,
    imported or a parameter default), a name split over lines or built with an f-string, and an environ use the
    detector cannot name. A WSGI environ, request.environ and the .env loader's copy-in are not the process
    environment's switches and stay quiet."""
    rule = _conftest(request)
    invented = "\n".join([
        "import os",                                                   # 1
        "import os as _o",                                             # 2
        "from os import environ as E, getenv as ge",                   # 3
        'a = "SMTP_HOST" in os.environ',                               # 4  membership
        'b = "GMAIL_USER" not in _o.environ',                          # 5  membership through a module alias
        "env = os.environ",                                            # 6
        'c = env.get("MAILBOX_PW")',                                   # 7  assigned alias
        'd = E["SMTP_USER"]',                                          # 8  imported alias
        'e = ge("SMTP_PORT")',                                         # 9  imported getenv
        "def f(environ=os.environ):",                                  # 10
        '    return environ.get("GMAIL_TOKEN")',                       # 11 parameter-default alias
        "def wsgi(environ, start):",                                   # 12
        '    return environ.get("HTTP_HOST")',                         # 13 a WSGI dict: not the process env
        'g = request.environ.get("REMOTE_ADDR")',                      # 14 not the os module: quiet
        "h = os.environ.get(",                                         # 15
        '    "SMTP_SPLIT")',                                           # 16 a name on the next line
        'i = os.getenv(f"MAIL_{kind}_KEY")',                           # 17 f-string: prefix MAIL_
        'j = os.getenv(f"DOCAUTOMATE_{kind}")',                        # 18 f-string under a scrubbed prefix
        "def load(pairs):",                                            # 19
        "    for k, v in pairs:",                                      # 20
        "        if k not in os.environ:",                             # 21 the .env loader: copy-in, quiet
        "            os.environ[k] = v",                               # 22
        "for k2 in os.environ.items(): pass",                          # 23 a use the detector cannot name
        'z = "TZ" in os.environ',                                      # 24 an OS variable
        'y = "DOCAUTOMATE_X" in os.environ',                           # 25 a scrubbed family
        'def w(x=os.getenv("SMTP_DEFAULT")): pass',                    # 26 a read in a default: counted once
        "q = lambda: os.environ.get('GMAIL_LAMBDA')",                  # 27 a read inside a lambda
        "def once():",                                                 # 28
        "    local_env = os.environ",                                  # 29 an alias local to once()
        '    return os.environ["SMTP_ONCE"]',                          # 30 counted once, in once()'s scope
        'u = local_env.get("NOT_AN_ENV_READ")',                        # 31 the alias does not leak out
        't = __import__("os").environ.get("SMTP_INLINE")',             # 32 os imported inline
        "import importlib",                                            # 33
        "s = importlib.import_module('os').getenv('GMAIL_INLINE')",    # 34
    ])
    found = _uncovered(_env_reads(invented), rule._scrubbed, rule._KEPT_ENV)
    assert found == [(4, "SMTP_HOST"), (5, "GMAIL_USER"), (7, "MAILBOX_PW"), (8, "SMTP_USER"), (9, "SMTP_PORT"),
                     (11, "GMAIL_TOKEN"), (16, "SMTP_SPLIT"), (17, "MAIL_*"),
                     (23, "<unnamed use of os.environ: os.environ.items>"), (26, "SMTP_DEFAULT"),
                     (27, "GMAIL_LAMBDA"), (30, "SMTP_ONCE"), (32, "SMTP_INLINE"), (34, "GMAIL_INLINE")]


def test_every_env_variable_the_program_reads_is_scrubbed(request):
    rule = _conftest(request)
    found, reads = [], 0
    for path in sorted((ROOT / "docautomate").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        hits = list(_env_reads(path.read_text(encoding="utf-8")))
        reads += len(hits)
        found += [(rel, line, what) for line, what in _uncovered(hits, rule._scrubbed, rule._KEPT_ENV)]
    assert reads > 20, reads  # the scan sees the program's reads (a broken pattern would find none and pass)
    assert found == [], ("these environment variables reach tests from the shell: widen _SCRUBBED_PREFIXES / "
                         f"_SCRUBBED_NAMES in tests/conftest.py, or list an OS variable in OS_NAMES: {found}")


@pytest.mark.skipif(os.environ.get(PROBE) != "1", reason="runs only inside test_a_swallowed_smtp_attempt_fails")
def test_probe_mail_sent_with_a_mailbox(app):
    """A mailbox saved in the settings: mailer.deliver catches the refusal and logs a failure, as on a network
    error. The guard must still fail this test."""
    from docautomate import mailer
    from docautomate.db import connect
    conn = connect(Path(app.config["DATABASE"]))
    try:
        for k, v in {"smtp_host": "127.0.0.1", "smtp_port": "9", "mail_from": "a@example.invalid"}.items():
            conn.execute("INSERT OR REPLACE INTO setting (key, value) VALUES (?,?)", (k, v))
        conn.commit()
        ok, _ = mailer.deliver(conn, ["b@example.invalid"], "s", "<p>x</p>", kind="probe", period="p")
    finally:
        conn.close()
    assert ok is False


def test_a_swallowed_smtp_attempt_fails():
    env = {**os.environ, PROBE: "1", "DOCAUTOMATE_NO_PDF_COM": "1"}
    cmd = [sys.executable, "-m", "pytest", "-q", "-n", "0", "-p", "no:randomly", "-p", "no:cacheprovider",
           "tests/test_bat3_kit.py::test_probe_mail_sent_with_a_mailbox"]
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300)
    out = r.stdout + r.stderr
    assert r.returncode != 0 and "tried to open a real SMTP connection" in out, out[-3000:]
