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
# The detector parses the source (ast), so a read is found whatever its layout: os.environ / os.getenv (and the bytes
# twins environb / getenvb) through the module, an alias of it (import os as _os, sys.modules["os"]) or an inline
# __import__("os"), environ / getenv imported from os (by name or *) or bound to another name (an assignment or a
# parameter default), a copy of environ (os.environ.copy()), a get / pop / setdefault call (the name is the first
# argument or key=), a subscript, an in / not in test, and parameter annotations. Alias tracking ignores statement
# order, so it fails loudly where order could matter: an alias whose name is bound more than once in its scope, sits
# in a class body or is declared global / nonlocal is reported, and so is the os module used as a value
# (getattr(os, ...)). The scan reads one file at a time, so an alias bound at module scope (another module can import
# it) is reported too, except the plain `import os`. A use of environ it cannot name (iteration, .items(), passing it
# on) is reported, so nothing reads past the check. Quiet: a copy handed as env= to a subprocess / asyncio process call
# (subprocess.run([...], env=os.environ.copy())), which reads no name.
_ENV_METHODS = frozenset({"get", "pop", "setdefault", "__getitem__", "__contains__"})
_PASS_ON = frozenset({"copy"})  # makes a copy, followed as the environment itself
_KINDS = {"environ": "environ", "environb": "environ", "getenv": "getenv", "getenvb": "getenv"}
_TRACKED = frozenset({"os", "environ", "getenv"})


def _key(expr):
    """("name", NAME) for a literal name, ("prefix", PREFIX) for a literal head joined to something computed
    (+, an f-string, % or .format), ("dynamic", source) for a name with no literal head."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, (str, bytes)):
        return "name", expr.value.decode("latin-1") if isinstance(expr.value, bytes) else expr.value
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


def _name_arg(call):
    """The argument that names the variable: the first positional one, else the keyword key=; None if neither."""
    if call.args:
        return call.args[0]
    return next((k.value for k in call.keywords if k.arg == "key"), None)


class _Scope:
    """What a name means inside one module or function body: the os module, os.environ, os.getenv, or (shadowed
    by a local binding) none of them. Every binding of a name in the scope is collected; a name whose bindings
    disagree means none of them, and if one of them was an alias that alias is listed in `unresolved`."""

    def __init__(self, node, outer, parents):
        self.outer, self.parents, self.local, self.escaped = outer, parents, {}, set()
        self.first, self.unresolved, self.plain_os, done = {}, [], set(), set()
        args = getattr(node, "args", None)
        if args is not None:
            params = args.posonlyargs + args.args + args.kwonlyargs + [a for a in (args.vararg, args.kwarg) if a]
            defaults = [None] * (len(args.posonlyargs + args.args) - len(args.defaults)) + list(args.defaults)
            defaults += list(args.kw_defaults) + [None] * (len(params) - len(defaults) - len(args.kw_defaults))
            for param, default in zip(params, defaults):
                self._add(param.arg, outer.kind(default) if default is not None else None, param.lineno, False)
        body = node.body if isinstance(node.body, list) else [node.body]
        for stmt in body:
            for sub in _walk_scope(stmt):
                self._bind(sub, done)
        for name, kinds in self.local.items():
            tracked = kinds & _TRACKED
            if not tracked:
                continue
            line, in_class = self.first[name]
            if len(kinds) > 1:
                self.unresolved.append((line, f"{name} (bound more than once in its scope)"))
            elif name in self.escaped:
                self.unresolved.append((line, f"{name} (declared global or nonlocal)"))
            elif in_class:
                self.unresolved.append((line, f"{name} (bound in a class body)"))
            elif outer is None and name not in self.plain_os:
                self.unresolved.append((line, f"{name} (bound at module scope; another module can import it)"))

    def _add(self, name, kind, line, in_class):
        self.local.setdefault(name, set()).add(kind)
        if kind in _TRACKED and name not in self.first:
            self.first[name] = (line, in_class)

    def _in_class(self, stmt) -> bool:
        """stmt's nearest enclosing class, function or module is a class: an if / try / with / for block in a class
        body is still the class body."""
        up = self.parents.get(stmt)
        while up is not None and not isinstance(up, (ast.ClassDef, ast.Module) + _FUNCS):
            up = self.parents.get(up)
        return isinstance(up, ast.ClassDef)

    def _bind(self, node, done):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:  # import os as o binds o to os; import os.path as p binds p to os.path
                    self._add(a.asname, "os" if a.name == "os" else None, node.lineno, self._in_class(node))
                else:  # import os / import os.path both bind os
                    head = a.name.split(".")[0]
                    self._add(head, "os" if head == "os" else None, node.lineno, self._in_class(node))
                    if head == "os":
                        self.plain_os.add(head)
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name == "*":
                    if node.module == "os":
                        for name in ("environ", "environb", "getenv", "getenvb"):
                            self._add(name, _KINDS[name], node.lineno, self._in_class(node))
                    continue
                kind = _KINDS.get(a.name) if node.module == "os" else None
                self._add(a.asname or a.name, kind, node.lineno, self._in_class(node))
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            self.escaped.update(node.names)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            self._add(node.name, None, node.lineno, False)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            self._add(node.name, None, node.lineno, False)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            kind = self.kind(node.value)
            for t in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(t, ast.Name):
                    done.add(id(t))
                    self._add(t.id, kind, t.lineno, self._in_class(node))
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load) and id(node) not in done:
            self._add(node.id, None, node.lineno, False)  # for / with / += / del / unpacking targets

    def lookup(self, name):
        if name in self.local and name not in self.escaped:
            kinds = self.local[name]
            return next(iter(kinds)) if len(kinds) == 1 else "ambiguous"
        if self.outer is not None:
            return self.outer.lookup(name)
        return "os" if name == "os" else None  # "os" by convention, even where the import is out of view

    def kind(self, expr):
        """"os" / "environ" / "getenv" when expr is the os module, os.environ (or a copy of it) or os.getenv,
        directly or by alias, else None."""
        if isinstance(expr, ast.Name):
            found = self.lookup(expr.id)
            return found if found in _TRACKED else None
        if self.is_os(expr):
            return "os"
        if isinstance(expr, ast.Attribute) and expr.attr in _KINDS and self.is_os(expr.value):
            return _KINDS[expr.attr]
        if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr in _PASS_ON
                and self.kind(expr.func.value) == "environ"):
            return "environ"
        return None

    def is_os(self, expr) -> bool:
        """expr is the os module: a name bound to it, sys.modules["os"], or an inline __import__("os") /
        import_module("os")."""
        if isinstance(expr, ast.Name):
            return self.lookup(expr.id) == "os"
        if (isinstance(expr, ast.Subscript) and isinstance(expr.slice, ast.Constant) and expr.slice.value == "os"
                and isinstance(expr.value, ast.Attribute) and expr.value.attr == "modules"):
            return True
        if isinstance(expr, ast.Call) and expr.args and isinstance(expr.args[0], ast.Constant):
            func = expr.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            return name in ("__import__", "import_module") and expr.args[0].value == "os"
        return False


_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _walk_scope(node):
    """node and everything under it that belongs to the same scope: a function met on the way is yielded with its
    defaults, decorators and annotations (evaluated here), but its body is its own scope and is not entered."""
    yield node
    if isinstance(node, _FUNCS):
        a = node.args
        outer = [x for x in a.defaults + a.kw_defaults if x]
        if not isinstance(node, ast.Lambda):
            params = a.posonlyargs + a.args + a.kwonlyargs + [p for p in (a.vararg, a.kwarg) if p]
            outer += node.decorator_list + [p.annotation for p in params if p.annotation] + [node.returns] * bool(
                node.returns)
        yield from (d for x in outer for d in _walk_scope(x))
        return
    for child in ast.iter_child_nodes(node):
        yield from _walk_scope(child)


def _env_reads(source: str):
    """(kind, value, line) for every environment read in a source text: ("name", NAME), ("prefix", PREFIX) or
    ("dynamic", expr) as _key gives them, ("unnamed", expr) for a use of environ that names no variable, ("alias",
    what) for an alias the detector cannot follow and ("module", expr) for the os module used as a value. A store
    under a computed name (os.environ[k] = v) and the .env loader's copy-in test (if k not in os.environ: with
    os.environ[k] = ... in its own body; it only avoids overwriting what the shell set) read no switch and are
    skipped."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    yield from _scope_reads(tree, _Scope(tree, None, parents), parents)


def _copy_in(compare, left, scope, parents) -> bool:
    """compare is the test of `if k not in os.environ:` (alone or one side of an `and`, so the body runs only when
    it holds) and that if's own body stores os.environ[k]."""
    test, branch = compare, parents.get(compare)
    while isinstance(branch, ast.BoolOp) and isinstance(branch.op, ast.And):
        test, branch = branch, parents.get(branch)
    if not (isinstance(branch, ast.If) and branch.test is test and len(compare.ops) == 1
            and isinstance(compare.ops[0], ast.NotIn)):
        return False
    return any(isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Store) and scope.kind(n.value) == "environ"
               and ast.dump(n.slice) == ast.dump(left) for stmt in branch.body for n in _walk_scope(stmt))


def _scope_reads(scope_node, scope, parents):
    for line, what in scope.unresolved:
        yield "alias", what, line
    body = scope_node.body if isinstance(scope_node.body, list) else [scope_node.body]
    nodes = [n for stmt in body for n in _walk_scope(stmt)]  # the body only: defaults were read by the outer scope
    for node in nodes:
        if isinstance(node, _FUNCS):
            yield from _scope_reads(node, _Scope(node, scope, parents), parents)
            continue
        if (not isinstance(node, (ast.Name, ast.Attribute, ast.Call, ast.Subscript))
                or isinstance(getattr(node, "ctx", None), ast.Store)):
            continue
        what = scope.kind(node)
        if what is None:
            continue
        up = parents.get(node)
        if what == "os":
            if not (isinstance(up, ast.Attribute) and up.value is node and up.attr != "__dict__"):
                yield "module", ast.unparse(up if up is not None else node), node.lineno
            continue
        if what == "getenv":
            if isinstance(up, ast.Call) and up.func is node:
                arg = _name_arg(up)
                yield ("unnamed", ast.unparse(up), node.lineno) if arg is None else (*_key(arg), node.lineno)
            elif not _binds_alias(node, up):
                yield "unnamed", ast.unparse(up if up is not None else node), node.lineno
            continue
        call = parents.get(up)
        if isinstance(up, ast.Attribute) and up.attr in _ENV_METHODS and isinstance(call, ast.Call) and call.func is up:
            arg = _name_arg(call)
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
                if not (key[0] == "dynamic" and _copy_in(up, left, scope, parents)):
                    yield (*key, left.lineno)
            else:
                yield "unnamed", ast.unparse(up), node.lineno
        elif isinstance(up, ast.Attribute) and up.attr in _PASS_ON and isinstance(call, ast.Call) and call.func is up:
            continue  # the copy is followed as its own node
        elif isinstance(node, ast.Call) and _handed_on(node, up, parents):
            continue
        elif not _binds_alias(node, up):
            yield "unnamed", ast.unparse(up if isinstance(up, ast.Attribute) else node), node.lineno


_PROCESS_MODULES = frozenset({"subprocess", "asyncio"})
_PROCESS_CALLS = frozenset({"run", "Popen", "call", "check_call", "check_output", "create_subprocess_exec",
                            "create_subprocess_shell"})


def _handed_on(node, up, parents) -> bool:
    """node (a copy of environ) is the env= of a process call: subprocess.run / Popen / call / check_call /
    check_output, asyncio.create_subprocess_exec / _shell, or a bare Popen / check_* / create_subprocess_* name.
    The child process gets the whole copy and no name is read here. A copy handed to anything else (a helper,
    dict(), a namespace, a positional argument) is not quiet: the reads happen out of view."""
    call = parents.get(up)
    if not (isinstance(up, ast.keyword) and up.arg == "env" and isinstance(call, ast.Call)):
        return False
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr in _PROCESS_CALLS and isinstance(func.value, ast.Name) and func.value.id in _PROCESS_MODULES
    return isinstance(func, ast.Name) and func.id in _PROCESS_CALLS - {"run", "call"}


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
        elif kind == "alias":
            out.append((where, f"<alias not followed: {value}>"))
        elif kind == "module":
            out.append((where, f"<os module used whole: {value}>"))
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
    mod = " (bound at module scope; another module can import it)>"  # R5-KIT-2: these aliases sit at module scope
    assert found == [(2, "<alias not followed: _o" + mod), (3, "<alias not followed: E" + mod),
                     (3, "<alias not followed: ge" + mod), (6, "<alias not followed: env" + mod),
                     (4, "SMTP_HOST"), (5, "GMAIL_USER"), (7, "MAILBOX_PW"), (8, "SMTP_USER"), (9, "SMTP_PORT"),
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


# --- round 5 (R4-KIT-1..5): holes the round-4 detector left ------------------------------------------------------
def _found(request, lines):
    rule = _conftest(request)
    return sorted(_uncovered(_env_reads("\n".join(lines)), rule._scrubbed, rule._KEPT_ENV))


def test_a_copy_of_environ_is_followed(request):
    """R4-KIT-1: os.environ.copy() is the environment again; only handing it as env= to a process call is quiet."""
    assert _found(request, [
        "import os, subprocess",                                      # 1
        "env = os.environ.copy()",                                    # 2 an alias of the copy
        'a = env.get("SMTP_PASSWORD")',                               # 3 read through the copy
        'b = os.environ.copy()["GMAIL_TOKEN"]',                       # 4 read straight off the copy
        'subprocess.run(["x"], env=os.environ.copy())',               # 5 handed on: quiet
        'subprocess.run(["x"], None, os.environ.copy())',             # 6 handed on positionally: reported (R5-KIT-4)
        "c = {**os.environ.copy()}",                                  # 7 spread: names nothing
        'd = env.copy().get("MAILBOX_COPY")',                         # 8 a copy of the copy
        "for k in env: pass",                                         # 9 iterating the copy
        'e = os.environb.get(b"SMTP_BYTES")',                         # 10 the bytes environment
    ]) == [(2, "<alias not followed: env (bound at module scope; another module can import it)>"),
           (3, "SMTP_PASSWORD"), (4, "GMAIL_TOKEN"), (6, "<unnamed use of os.environ: os.environ.copy()>"),
           (7, "<unnamed use of os.environ: os.environ.copy()>"),
           (8, "MAILBOX_COPY"), (9, "<unnamed use of os.environ: env>"), (10, "SMTP_BYTES")]


def test_getenv_keywords_read_the_key_argument(request):
    """R4-KIT-2: the name is the positional argument or the keyword key=, never another keyword."""
    assert _found(request, [
        'a = os.getenv(default="1", key="SMTP_KW")',                  # 1
        'b = os.getenv(default="DOCAUTOMATE_X")',                     # 2 no name: reported, not read as one
        'c = os.environ.get(default="x", key="GMAIL_KW")',            # 3
        'd = os.environ.pop(default="DOCAUTOMATE_Y")',                # 4
    ]) == [(1, "SMTP_KW"), (2, "<unnamed use of os.environ: os.getenv(default='DOCAUTOMATE_X')>"),
           (3, "GMAIL_KW"), (4, "<unnamed use of os.environ: os.environ.pop(default='DOCAUTOMATE_Y')>")]


def test_an_alias_the_detector_cannot_follow_is_reported(request):
    """R4-KIT-3: alias tracking ignores order, so an alias is quiet only when every use of its name is followed: a
    name bound more than once in its scope, an alias in a class body, an alias stored into a global or nonlocal name,
    and the os module used as a value (getattr(os, ...)) are reported; a star import, sys.modules["os"] and
    annotations are followed."""
    assert _found(request, [
        "import os",                                                  # 1
        "import sys",                                                 # 2
        "env = os.environ",                                           # 3 rebound below
        'a = env.get("SMTP_REBOUND")',                                # 4
        "env = {}",                                                   # 5
        "class C:",                                                   # 6
        "    cenv = os.environ",                                      # 7 class attribute
        "    def m(self):",                                           # 8
        '        return self.cenv.get("SMTP_CLS")',                   # 9
        "def setup():",                                               # 10
        "    global G",                                               # 11
        "    G = os.environ",                                         # 12 stored into a global
        'b = G.get("SMTP_GLOBAL")',                                   # 13
        "from os import *",                                           # 14
        'c = environ.get("SMTP_STAR")',                               # 15
        'd = getenv("GMAIL_STAR")',                                   # 16
        'e = getattr(os, "environ").get("SMTP_GETATTR")',             # 17
        'f = sys.modules["os"].environ.get("SMTP_SYSMOD")',           # 18
        'def g(x: os.getenv("SMTP_ANN") = None) -> os.environ.get("SMTP_RET"): pass',  # 19
        "from os import getenv as ge",                                # 20 rebound below
        "ge = print",                                                 # 21
        "def h(e2=os.environ):",                                      # 22 parameter rebound in the body
        "    e2 = {}",                                                # 23
        '    return e2.get("SMTP_PARAM")',                            # 24
    ]) == [(3, "<alias not followed: env (bound more than once in its scope)>"),
           (7, "<alias not followed: cenv (bound in a class body)>"),
           (12, "<alias not followed: G (declared global or nonlocal)>"),
           *[(14, f"<alias not followed: {n} (bound at module scope; another module can import it)>")
             for n in ("environ", "environb", "getenv", "getenvb")],
           (15, "SMTP_STAR"), (16, "GMAIL_STAR"),
           (17, "<os module used whole: getattr(os, 'environ')>"),
           (18, "SMTP_SYSMOD"), (19, "SMTP_ANN"), (19, "SMTP_RET"),
           (20, "<alias not followed: ge (bound more than once in its scope)>"),
           (22, "<alias not followed: e2 (bound more than once in its scope)>")]


def test_the_copy_in_exemption_needs_the_matching_store(request):
    """R4-KIT-4: only `if k not in os.environ:` whose own body stores os.environ[k] is the .env loader's copy-in."""
    assert _found(request, [
        "def load(pairs):",                                           # 1
        "    for k, v in pairs:",                                     # 2
        "        if k not in os.environ:",                            # 3 the loader: quiet
        "            os.environ[k] = v",                              # 4
        "def abuse(k):",                                              # 5
        "    if k in os.environ:",                                    # 6 a switch test, store elsewhere
        "        enable()",                                           # 7
        '    os.environ[k] = "1"',                                    # 8
        "def abuse2(k):",                                             # 9
        "    if k not in os.environ:",                                # 10 the store is not in the branch
        "        enable()",                                           # 11
        '    os.environ[k] = "1"',                                    # 12
        "def abuse3(k):",                                             # 13
        "    flag = k not in os.environ",                             # 14 not an if test
        "    if flag:",                                               # 15
        '        os.environ[k] = "1"',                                # 16
        "def load2(k, v):",                                           # 17
        "    if k and k not in os.environ:",                          # 18 one side of an and: the loader, quiet
        "        os.environ[k] = v",                                  # 19
        "def abuse4(k, v):",                                          # 20
        "    if k or k not in os.environ:",                           # 21 an or: the body runs either way
        "        os.environ[k] = v",                                  # 22
    ]) == [(6, "<computed name k>"), (10, "<computed name k>"), (14, "<computed name k>"), (21, "<computed name k>")]


def test_import_os_path_as_binds_the_path_module(request):
    """R4-KIT-5: import os.path as p binds p to os.path; import os.path binds os."""
    assert _found(request, [
        "import os.path as p",                                        # 1
        'a = p.environ.get("FOO_FALSE")',                             # 2 not the environment
        "import os.path",                                             # 3
        'b = os.environ.get("SMTP_OSPATH")',                          # 4
    ]) == [(4, "SMTP_OSPATH")]


# --- round 6 (R5-KIT-1, 2, 4) ------------------------------------------------------------------------------------
def test_a_class_alias_inside_a_block_of_the_class_body_is_reported(request):
    """R5-KIT-1: an alias is in a class body when its nearest enclosing class / function / module is a class, not
    only when it is a direct child of the class (if / try / with / for blocks in the class body count)."""
    assert _found(request, [
        "import os, sys",                                             # 1
        "class C:",                                                   # 2
        "    try:",                                                   # 3
        "        env = os.environ",                                   # 4 class attribute under try
        "    except Exception:",                                      # 5
        "        pass",                                               # 6
        "    if sys.platform:",                                       # 7
        "        ge = os.getenv",                                     # 8 class attribute under if
        "    with open('x') as fh:",                                  # 9
        "        from os import environ as E2",                       # 10 class attribute under with
        "    for _ in ():",                                           # 11
        "        import os as o2",                                    # 12 class attribute under for
        "    def m(self):",                                           # 13
        '        return self.env.get("SMTP_CLS_TRY")',                # 14
        "def f():",                                                   # 15
        "    if sys.platform:",                                       # 16
        "        local = os.environ",                                 # 17 a function-local alias: followed, quiet
        '    return local.get("SMTP_LOCAL")',                         # 18
    ]) == [(4, "<alias not followed: env (bound in a class body)>"),
           (8, "<alias not followed: ge (bound in a class body)>"),
           (10, "<alias not followed: E2 (bound in a class body)>"),
           (12, "<alias not followed: o2 (bound in a class body)>"),
           (18, "SMTP_LOCAL")]


def test_a_module_scope_alias_is_reported(request):
    """R5-KIT-2: the scan reads one file at a time, so an alias bound at module scope can be imported by another
    module and read there unseen; every tracked alias at module scope is reported, except the plain `import os`
    (and `import os.path`), whose name the detector treats as the os module everywhere."""
    assert _found(request, [
        "import os",                                                  # 1 plain: quiet
        "import os.path",                                             # 2 binds os: quiet
        "import os as _os",                                           # 3
        "from os import environ",                                     # 4
        "from os import getenv as ge",                                # 5
        "ENV = os.environ",                                           # 6
        "COPY = os.environ.copy()",                                   # 7
        "GET = os.getenv",                                            # 8
        "if True:",                                                   # 9
        "    NESTED = os.environ",                                    # 10 still module scope
        "def f():",                                                   # 11
        "    local = os.environ",                                     # 12 function scope: followed, quiet
        '    return local.get("SMTP_FN")',                            # 13
        "import json as _json",                                       # 14 not tracked: quiet
    ]) == [(3, "<alias not followed: _os (bound at module scope; another module can import it)>"),
           (4, "<alias not followed: environ (bound at module scope; another module can import it)>"),
           (5, "<alias not followed: ge (bound at module scope; another module can import it)>"),
           (6, "<alias not followed: ENV (bound at module scope; another module can import it)>"),
           (7, "<alias not followed: COPY (bound at module scope; another module can import it)>"),
           (8, "<alias not followed: GET (bound at module scope; another module can import it)>"),
           (10, "<alias not followed: NESTED (bound at module scope; another module can import it)>"),
           (13, "SMTP_FN")]


def test_a_copy_is_quiet_only_as_the_env_of_a_process_call(request):
    """R5-KIT-4: a copy of environ handed to a call reads no name only when it is the env= of a subprocess /
    asyncio process call; handed to anything else (a helper, dict(), a namespace, positionally) it is reported like
    os.environ itself, since the reads happen where the detector cannot see."""
    assert _found(request, [
        "import os, subprocess, asyncio",                            # 1
        "from subprocess import Popen",                              # 2
        'subprocess.run(["x"], env=os.environ.copy())',              # 3 quiet
        'subprocess.Popen(["x"], env=os.environ.copy())',            # 4 quiet
        'Popen(["x"], env=os.environ.copy())',                       # 5 quiet
        'asyncio.create_subprocess_exec("x", env=os.environ.copy())',  # 6 quiet
        'subprocess.run(["x"], None, os.environ.copy())',            # 7 positional
        "def cfg(e=None, env=None): return (e or env)",              # 8
        "a = cfg(os.environ.copy())",                                # 9 a helper, positional
        "b = cfg(env=os.environ.copy())",                            # 10 a helper, env=
        "c = dict(os.environ.copy())",                               # 11
        "d = SimpleNamespace(e=os.environ.copy())",                  # 12
        "globals().update(os.environ.copy())",                       # 13
        'subprocess.run(["x"], extra=os.environ.copy())',            # 14 a process call, not env=
    ]) == [(7, "<unnamed use of os.environ: os.environ.copy()>"),
           (9, "<unnamed use of os.environ: os.environ.copy()>"),
           (10, "<unnamed use of os.environ: os.environ.copy()>"),
           (11, "<unnamed use of os.environ: os.environ.copy()>"),
           (12, "<unnamed use of os.environ: os.environ.copy()>"),
           (13, "<unnamed use of os.environ: os.environ.copy()>"),
           (14, "<unnamed use of os.environ: os.environ.copy()>")]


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
