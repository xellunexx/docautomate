"""Word template checking, filling and PDF conversion."""
from __future__ import annotations

import inspect
import json
import logging
import os
import platform
import re
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import functools

import jinja2
from jinja2 import nodes
from jinja2.compiler import CodeGenerator
from jinja2.runtime import LoopContext
from jinja2.utils import _PassArg
from jinja2.sandbox import SandboxedEnvironment, SecurityError
from docxtpl import DocxTemplate

from .context import PLACEHOLDERS, sample_context
from .pdf_overlay import PDFIUM_LOCK

log = logging.getLogger(__name__)

TOP_LEVEL = {"candidate", "employer", "position", "case", "today", "agency"}
_XML_PARTS = ("word/document.xml", "word/header", "word/footer")


# Size limits for what an uploaded template may build while it is filled (the sandbox stops code execution,
# these stop a tiny template from asking for gigabytes: {{ 'A' * 10**9 }}, a range of millions, ...).
MAX_VALUE = 1_000_000       # characters (or items, nested ones counted too) of one text or list a template builds
MAX_RANGE = 10_000          # items of one range()
MAX_OUTPUT = 20_000_000     # characters of one filled Word part (a real document.xml is well under 2 MB)
MAX_POWER = 10_000          # largest exponent of ** on numbers
MAX_INT_BITS = 100_000      # largest whole number * and ** may make (~30 000 digits)
MAX_LOOP = 100_000          # items all {% for %} loops of one fill may take together (a real template: hundreds)
# Every fill the app runs (the upload test fill and the generation fill) is done in a child process: it is
# stopped after CHECK_TIMEOUT seconds, and on Linux it may use at most CHECK_MEMORY bytes more than the child
# needs to start. This bounds what the limits above miss; the web process only waits (see _run_child) and
# takes back at most MAX_ERROR_TEXT characters of the fill's error (cut in the child; a result file over
# MAX_RESULT_BYTES is not read) and the last _STDERR_TAIL bytes of its output.
CHECK_TIMEOUT = 20
CHECK_MEMORY = 1 << 30
MAX_ERROR_TEXT = 2000
MAX_RESULT_BYTES = 64_000       # the capped text JSON-escaped (\U0001xxxx: 12 bytes a character) fits
_STDERR_TAIL = 2000
# At most FILL_CHILDREN fill children run at once in this process (waitress serves 4 requests at a time and
# every upload check / generated document starts one); a fill that gets no slot within FILL_SLOT_WAIT seconds
# (by then a running child has finished or been stopped, unless others took the slot first) is answered
# "busy, try again" instead of queuing without end.
FILL_CHILDREN = 2
FILL_SLOT_WAIT = CHECK_TIMEOUT
_FILL_SLOTS = threading.BoundedSemaphore(FILL_CHILDREN)
# Inside the child, the sandbox also stops a fill after FILL_TIMEOUT seconds with a clear message: it looks at
# the clock at every loop step, call, operator, filter and output chunk (not inside one C call). A real fill: < 1 s.
FILL_TIMEOUT = 20
# Words a template may not use: they make bytes, which no document needs ('x'.encode(), (5).to_bytes(n)).
_REFUSED_ATTRS = frozenset({"encode", "to_bytes"})


class TemplateLimitError(SecurityError):
    """A template asked for more than the limits above; the message is shown to the user as it is."""


def _too_big(what: str) -> TemplateLimitError:
    return TemplateLimitError(f"Бланката прави твърде {what} – вероятно грешка в поле или цикъл на бланката. "
                              "Поправете бланката в Word и я качете отново.")


def _size(value, budget: int = MAX_VALUE + 1) -> int:
    """Rough size of a value in characters/items, nested lists and dicts counted too. Stops counting once it
    passes budget (also on a list that holds itself)."""
    total, stack = 0, [value]
    while stack and total <= budget:
        v = stack.pop()
        if isinstance(v, (str, bytes, bytearray)):
            total += len(v)
        elif isinstance(v, bool) or v is None:
            total += 1
        elif isinstance(v, int):
            total += v.bit_length() * 30103 // 100000 + 1      # decimal digits
        elif isinstance(v, float):
            total += 24
        elif isinstance(v, dict):
            total += len(v)
            stack.extend(v.keys())
            stack.extend(v.values())
        elif isinstance(v, (list, tuple, set, frozenset)):
            total += len(v)
            stack.extend(v)
        else:
            total += 1
    return total


def _check(estimate: int) -> None:
    if estimate > MAX_VALUE:
        raise _too_big(f"дълъг текст или списък (над {MAX_VALUE:,} знака)".replace(",", " "))


def _collect_lazy(value, tick=None):
    """A lazy iterable (the output of map/select/reversed, a generator) as a list, collected item by item
    under MAX_VALUE, so what a filter or method does with it (join, list, extend, ...) can be checked before
    the work. Anything else is returned as it is; a loop's own `loop` object is left alone."""
    if not isinstance(value, Iterator) or isinstance(value, LoopContext):
        return value
    out, total = [], 0
    for item in value:
        if tick is not None:
            tick()
        total += 1 + _size(item, MAX_VALUE + 1 - total)
        _check(total)
        out.append(item)
    return out


def _collect_args(args, kwargs, tick=None):
    return (tuple(_collect_lazy(a, tick) for a in args),
            {k: _collect_lazy(v, tick) for k, v in kwargs.items()})


_PCT_SPEC = re.compile(r"%(?:\([^)]*\))?[-#0 +]*(\d*)(?:\.(\d*))?")
# Python's format spec: [[fill]align][sign][z][#][0][width][grouping][.precision][type]; the fill may be a digit
_BRACE_SPEC = re.compile(r"(?:.?[<>=^])?[-+ ]?z?#?0?(\d*)[,_]?(?:\.(\d*))?", re.S)


def _number(text: str) -> int:
    """A width/precision written in a format; one too long to read counts as over every limit."""
    return int(text) if len(text) <= 18 else MAX_VALUE + 1


def _width_of(value) -> int | None:
    """A format width given as an argument: a whole number or a text of digits ('{:>{}}'.format(x, '30'))."""
    if isinstance(value, int) and not isinstance(value, bool):
        return abs(value)
    if isinstance(value, str) and value.strip().isdecimal():      # what int() reads
        return _number(value.strip())
    return None


def _pct_estimate(fmt: str, args, kwargs) -> int:
    """Upper bound of a %-format result: every field may take the largest argument and the largest width
    (the widths written in the format, or a number argument when the width comes from one: %*s)."""
    values = [*args, *kwargs.values()]
    widths = [_number(x) for m in _PCT_SPEC.finditer(fmt) for x in m.groups() if x] or [0]
    star = max((abs(a) for a in values if isinstance(a, int) and not isinstance(a, bool)), default=0) \
        if "*" in fmt else 0                         # %*s takes its width from a whole-number argument only
    largest = max((_size(a) for a in values), default=0)
    return len(fmt) + fmt.count("%") * (largest + max(max(widths), star))


def _brace_estimate(fmt: str, args, kwargs) -> int:
    """Upper bound of a str.format / format_map result, read the way Python reads the format: every field may
    take the largest argument plus its width or precision; a nested {} width is taken from the argument it
    names (a number or a text of digits), or the largest such argument when it cannot be told."""
    values = [*args, *kwargs.values()]
    largest = max((_size(a) for a in values), default=0)
    worst = max((w for w in map(_width_of, values) if w is not None), default=0)
    auto = 0

    def resolve(name: str):
        nonlocal auto
        if name == "":
            auto += 1
            return args[auto - 1] if auto - 1 < len(args) else worst
        if name.isdigit():
            return args[int(name)] if int(name) < len(args) else worst
        if name.isidentifier() and name in kwargs:
            return kwargs[name]
        return worst                                # {0.attr}, {x[1]}, ...: assume the worst

    def nested(m: re.Match) -> str:
        value = resolve(m.group(1).split("!")[0])
        width = _width_of(value)
        return str(width) if width is not None else str(value) if isinstance(value, str) else ""

    total = 0
    try:
        for literal, name, spec, _conv in string.Formatter().parse(fmt):
            total += len(literal)
            if name is None:
                continue
            resolve(name)
            spec = re.sub(r"\{([^{}]*)\}", nested, spec or "")
            m = _BRACE_SPEC.match(spec)
            width = max((_number(x) for x in m.groups() if x), default=0) if m else 0
            total += largest + width
    except ValueError:                               # a broken format: str.format reports it itself
        return len(fmt)
    return total



def _precheck(name: str, target, args, kwargs, method: bool = False) -> None:
    """Refuse a string/list operation whose result would pass MAX_VALUE, before it is computed.
    name: the filter or method name; target: the string/list it works on (first argument of a filter)."""
    def arg(i, key, default=None):
        return args[i] if len(args) > i else kwargs.get(key, default)

    if name in ("center", "ljust", "rjust", "zfill"):
        width = arg(0, "width", 80)
        if isinstance(width, int):
            _check(width)
    elif name == "expandtabs" and isinstance(target, str):
        tab = arg(0, "tabsize", 8)
        _check(len(target) + target.count("\t") * (tab if isinstance(tab, int) else 8))
    elif name == "replace" and isinstance(target, str):
        old, new, count = str(arg(0, "old", "")), str(arg(1, "new", "")), arg(2, "count", None)
        hits = target.count(old) if old else len(target) + 1
        if isinstance(count, int) and count >= 0:
            hits = min(hits, count)
        _check(len(target) + hits * max(len(new) - len(old), 0))
    elif name == "indent" and isinstance(target, str):
        width = arg(0, "width", 4)
        _check(len(target) + (target.count("\n") + 1) * (len(width) if isinstance(width, str) else
                                                          width if isinstance(width, int) else 4))
    elif name == "wordwrap" and isinstance(target, str):
        width, wrap = arg(0, "width", 79), arg(2, "wrapstring", None)
        width = width if isinstance(width, int) and width > 0 else 1
        _check(len(target) + (len(target) // width + 1) * (len(wrap) if isinstance(wrap, str) else 2))
    elif name == "join":                    # sep.join(items) or items|join(sep)
        items, sep = (arg(0, "iterable", ()), target) if method else (target, arg(0, "d", ""))
        if isinstance(items, (list, tuple, set, frozenset, dict, str)):
            _check(_size(items) + len(items) * (len(sep) if isinstance(sep, str) else 0))
    elif name == "format" and isinstance(target, str):   # 'x'.format(...) is {}-style, the format filter %-style
        _check((_brace_estimate if method else _pct_estimate)(target, args, kwargs))
    elif name == "format_map" and isinstance(target, str):
        mapping = arg(0, "mapping", {})
        _check(_brace_estimate(target, (), mapping if isinstance(mapping, dict) else {}))
    elif name == "translate" and isinstance(target, str):
        table = arg(0, "table", None)
        if isinstance(table, dict):
            _check(len(target) * max([1] + [_size(v) for v in table.values()]))
    elif name in ("batch", "slice"):        # batch(linecount) / slice(slices): that many lists are made
        count = arg(0, "linecount" if name == "batch" else "slices", 0)
        if isinstance(count, int):
            _check(count)
    elif method and name in ("append", "extend", "insert", "update", "setdefault", "add") and \
            isinstance(target, (list, dict, set)):
        _check(_size(target) + sum(_size(a) for a in [*args, *kwargs.values()]))


_SIZED = (str, bytes, bytearray, list, tuple, dict)       # results checked after a filter or method


def _by_name(sig: inspect.Signature, skip: list[str], args, kwargs):
    """The arguments of a filter call by parameter name (positional ones too), without the first `skip`
    parameters (context/environment and the value), so a check never reads an argument from a wrong position.
    *args stay positional; a call that does not fit the signature is left to the filter to report."""
    try:
        bound = sig.bind_partial(*args, **kwargs).arguments
    except TypeError:
        return args[len(skip):], kwargs
    rest, named = (), {}
    for pname, value in bound.items():
        kind = sig.parameters[pname].kind
        if kind is inspect.Parameter.VAR_POSITIONAL:
            rest = value
        elif kind is inspect.Parameter.VAR_KEYWORD:
            named.update(value)
        elif pname not in skip:
            named[pname] = value
    return rest, named


def _guarded_filter(name: str, func, env: "LimitedSandbox"):
    passes_first = _PassArg.from_obj(func) is not None      # context / eval context / environment comes first
    # The signature of the function that does the work. Jinja's async-aware filters (slice, join, ...) wrap
    # it, and the wrapper alone takes the context argument: then it is not in the signature, `lead` drops it.
    inner = inspect.unwrap(func)
    lead = 1 if passes_first and _PassArg.from_obj(inner) is None else 0
    try:
        sig = inspect.signature(inner)
        skip = list(sig.parameters)[:(2 if passes_first and not lead else 1)]
        if any(sig.parameters[p].kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
               for p in skip):
            sig = None
    except (TypeError, ValueError):
        sig = None

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        env.tick()
        args, kwargs = _collect_args(args, kwargs, env.tick)     # map(...)|join(...): sized before the work
        plain = args[1:] if passes_first else args
        if plain:
            rest, named = _by_name(sig, skip, args[lead:], kwargs) if sig is not None else (plain[1:], kwargs)
            _precheck(name, plain[0], rest, named)
        result = func(*args, **kwargs)
        if isinstance(result, _SIZED):
            _check(_size(result))
        return result
    return wrapper


def _limited_lipsum(n=5, html=True, min=20, max=100):     # noqa: A002 - Jinja's own argument names
    """lipsum() with its size checked first: n paragraphs of up to `max` words (a word: up to ~12 signs)."""
    if isinstance(n, int) and isinstance(max, int):
        _check(n * (max * 12 + 20))
    return jinja2.utils.generate_lorem_ipsum(n=n, html=html, min=min, max=max)


def _limited_range(*args):
    rng = range(*args)
    if len(rng) > MAX_RANGE:
        raise _too_big(f"дълъг цикъл (range над {MAX_RANGE:,} стъпки)".replace(",", " "))
    return rng


class _LimitedCodeGenerator(CodeGenerator):
    def _limited(self, visit, node, frame):
        self.write("environment.limit_value(")
        visit(node, frame)
        self.write(")")

    def visit_Concat(self, node, frame):     # {{ a ~ b }}: the joined text is checked like a + b
        self._limited(super().visit_Concat, node, frame)

    # [a, a, a], (a, a), {'x': a}: checked when built, before a nested value is turned into a long text
    def visit_List(self, node, frame):
        self._limited(super().visit_List, node, frame)

    def visit_Dict(self, node, frame):
        self._limited(super().visit_Dict, node, frame)

    def visit_Tuple(self, node, frame):
        if node.ctx == "load":                # not the names of {% for a, b in ... %} / {% set a, b = ... %}
            self._limited(super().visit_Tuple, node, frame)
        else:
            super().visit_Tuple(node, frame)

    def visit_For(self, node, frame):         # {% for x in it %} -> for x in environment.limit_loop(it)
        iterable = node.iter
        node.iter = nodes.Call(nodes.EnvironmentAttribute("limit_loop"), [iterable], [], None, None,
                               lineno=iterable.lineno)
        try:
            super().visit_For(node, frame)
        finally:
            node.iter = iterable


class LimitedSandbox(SandboxedEnvironment):
    """The sandbox plus limits: *, +, %, ** and ~, string/list filters and methods, list/tuple/dict literals,
    range(), the steps of all loops, whole numbers and the whole filled text; no bytes. Over a limit ->
    TemplateLimitError with a Bulgarian message. One environment fills one document (the loop count is its own)."""
    intercepted_binops = frozenset(["*", "+", "%", "**"])
    code_generator_class = _LimitedCodeGenerator

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.filters = {name: _guarded_filter(name, f, self) for name, f in self.filters.items()}
        self.globals["range"] = _limited_range
        self.globals["lipsum"] = _limited_lipsum
        self.loop_steps = 0
        self.deadline = time.monotonic() + FILL_TIMEOUT       # one environment fills one document

    def tick(self) -> None:
        """Stop a fill that has run longer than FILL_TIMEOUT (checked between steps; one step is bounded by
        the size limits, so it ends soon after)."""
        if time.monotonic() > self.deadline:
            raise TemplateLimitError(
                f"Попълването на бланката продължи твърде дълго (над {FILL_TIMEOUT:g} секунди) и беше спряно – "
                "вероятно много дълъг цикъл в бланката. Поправете бланката в Word и я качете отново.")

    def limit_value(self, value):
        self.tick()
        _check(_size(value))
        return value

    def limit_loop(self, iterable):
        for item in iterable:
            self.tick()
            self.loop_steps += 1
            if self.loop_steps > MAX_LOOP:
                raise _too_big(f"дълъг цикъл (над {MAX_LOOP:,} стъпки общо)".replace(",", " "))
            yield item

    def is_safe_attribute(self, obj, attr, value):
        return attr not in _REFUSED_ATTRS and super().is_safe_attribute(obj, attr, value)

    def unsafe_undefined(self, obj, attribute):
        return self.undefined(f"„{attribute}“ не е позволено в бланка. Поправете бланката в Word и я качете отново.",
                              name=attribute, obj=obj, exc=SecurityError)

    def call_binop(self, context, operator, left, right):
        self.tick()
        sized = (str, bytes, bytearray, list, tuple)
        whole = isinstance(left, int) and isinstance(right, int)
        if operator == "*":
            seq, n = (left, right) if isinstance(left, sized) else (right, left)
            if isinstance(seq, sized) and isinstance(n, int):
                _check(_size(seq) * max(n, 0))
            elif whole and left.bit_length() + right.bit_length() > MAX_INT_BITS:
                raise self._too_big_number()
        elif operator == "+" and isinstance(left, sized) and isinstance(right, sized):
            _check(_size(left) + _size(right))
        elif operator == "%" and isinstance(left, str):
            args = right if isinstance(right, tuple) else (right,)
            _check(_pct_estimate(left, args, right if isinstance(right, dict) else {}))
        elif operator == "**" and isinstance(left, (int, float)) and isinstance(right, (int, float)):
            if abs(right) > MAX_POWER and abs(left) > 1:
                raise _too_big(f"голямо число (степен над {MAX_POWER:,})".replace(",", " "))
            # the size of the result, not only the exponent: (10 ** 10000) ** 1000 has a small exponent each
            if whole and right > 0 and abs(left) > 1 and abs(left).bit_length() * right > MAX_INT_BITS:
                raise self._too_big_number()
        return super().call_binop(context, operator, left, right)

    @staticmethod
    def _too_big_number() -> TemplateLimitError:
        return _too_big(f"голямо число (над {MAX_INT_BITS * 30103 // 100000:,} цифри)".replace(",", " "))

    def call(__self, __context, __obj, *args, **kwargs):  # noqa: N805,B902 - same signature as Jinja's
        __self.tick()
        if isinstance(__obj, LoopContext) and args:            # loop(children) of a recursive loop counts too
            args = (__self.limit_loop(args[0]), *args[1:])
        target = getattr(__obj, "__wrapped__", __obj)          # str.format comes wrapped by the sandbox
        owner = getattr(target, "__self__", None)
        if owner is not None and not isinstance(owner, type) and \
                isinstance(owner, (str, bytes, bytearray, list, dict, set)):
            # 'sep'.join(gen), list.extend(gen): the lazy argument is collected (and sized) before the work
            args, kwargs = _collect_args(args, kwargs, __self.tick)
            _precheck(getattr(target, "__name__", ""), owner, args, kwargs, method=True)
        result = super().call(__context, __obj, *args, **kwargs)
        if isinstance(result, _SIZED):                         # every call: methods, globals, macros
            _check(_size(result))
        return result

    def concat(self, chunks):                                   # the filled text of a template part
        out, total = [], 0
        for chunk in chunks:
            self.tick()
            total += len(chunk)
            if total > MAX_OUTPUT:
                raise _too_big(f"голям документ (над {MAX_OUTPUT // 1_000_000} милиона знака)")
            out.append(chunk)
        return "".join(out)


def _jinja_env() -> jinja2.Environment:
    # Sandboxed: an uploaded template cannot reach Python internals (no code execution). LimitedSandbox
    # bounds what one fill may build, how many loop steps and how long (FILL_TIMEOUT) it may take - generation
    # with the real data included, which may reach branches the sample data never does. These are the first
    # line; the bound is the child process every app fill runs in (time, and on Linux memory), see _run_child.
    # StrictUndefined: a misspelled tag fails loudly instead of printing nothing.
    return LimitedSandbox(undefined=jinja2.StrictUndefined, autoescape=True)


@dataclass
class TemplateCheck:
    ok: bool
    used: set[str] = field(default_factory=set)       # dotted placeholders used
    unknown: list[str] = field(default_factory=list)  # not in PLACEHOLDERS
    errors: list[str] = field(default_factory=list)


def _template_sources(tpl: DocxTemplate) -> list[str]:
    tpl.init_docx()
    out = []
    for part in tpl.docx.part.package.iter_parts():
        name = str(part.partname).lstrip("/")
        if name.startswith(_XML_PARTS) and name.endswith(".xml"):
            out.append(tpl.patch_xml(part.blob.decode("utf-8")))
    return out


def _collect(ast: nodes.Template) -> tuple[set[str], set[str]]:
    """Return (dotted names like 'candidate.name_cyr', bare top-level names)."""
    dotted, bare = set(), set()
    assigned = {n.name for n in ast.find_all(nodes.Name) if n.ctx in ("store", "param")}
    # Jinja's implicit `loop` variable is defined inside {% for %} bodies only
    in_loop = {id(n) for f in ast.find_all(nodes.For) for part in f.body for n in part.find_all(nodes.Name)
               if n.name == "loop"}
    for n in ast.find_all(nodes.Getattr):
        if isinstance(n.node, nodes.Name) and n.node.name in TOP_LEVEL - {"today"}:
            dotted.add(f"{n.node.name}.{n.attr}")
    for n in ast.find_all(nodes.Getitem):
        if isinstance(n.node, nodes.Name) and isinstance(n.arg, nodes.Const) and n.node.name in TOP_LEVEL:
            dotted.add(f"{n.node.name}.{n.arg.value}")
    for n in ast.find_all(nodes.Name):
        if n.ctx == "load" and n.name not in assigned and id(n) not in in_loop:
            bare.add(n.name)
    return dotted, bare


def check_template(path: Path, test_fill: bool = True) -> TemplateCheck:
    """Find every {{ tag }} in a .docx, report unknown or broken ones, and try a test fill (in a child process;
    test_fill=False only for a master shipped with the code, whose placeholders are all that is read)."""
    res = TemplateCheck(ok=False)
    try:
        tpl = DocxTemplate(str(path))
        sources = _template_sources(tpl)
    except Exception as exc:  # not a docx, corrupted zip, …
        res.errors.append(f"Файлът не може да се отвори като Word (.docx): {exc}")
        return res

    env = _jinja_env()
    for src in sources:
        try:
            ast = env.parse(src)
        except jinja2.TemplateSyntaxError as exc:
            res.errors.append(f"Грешно поле или условие около: „{_snippet(src, exc.lineno)}“ – {exc.message}")
            continue
        dotted, bare = _collect(ast)
        res.used |= dotted
        for name in bare - TOP_LEVEL:
            # top-level placeholders without a dot (e.g. housing_workers) are listed in PLACEHOLDERS too
            (res.used.add if name in PLACEHOLDERS else res.unknown.append)(name)
        if "today" in bare:
            res.used.add("today")
    res.unknown += sorted(k for k in res.used if k not in PLACEHOLDERS)
    res.unknown = sorted(set(res.unknown))
    res.used = {k for k in res.used if k in PLACEHOLDERS}

    if test_fill and not res.errors and not res.unknown:
        error = _test_fill(path)
        if error:
            res.errors.append(error)
    res.ok = not res.errors and not res.unknown
    return res


# Every fill outside the code's own tests runs in a child process: the upload test fill (sample data) and the
# generation fill (the real data, which may reach branches the sample data never does). A fill that runs too
# long is stopped (its whole process tree is killed), and on Linux one that asks for too much memory dies
# alone, whatever construct it uses - one C-level filter call included, which the sandbox clock cannot cut
# (sum(start=[]) is O(n^2)). The web process only waits. The job (template, context, output path) is pickled
# by the parent into its own private temporary folder; the child is our own code.
_CHILD_CODE = ("import sys; sys.path.insert(0, sys.argv[1]); "
               "from docautomate.render import _child_main; _child_main(sys.argv[2], sys.argv[3])")
_PKG_ROOT = Path(__file__).resolve().parent.parent
_MSG_TIMEOUT = ("Пробното попълване на бланката продължи твърде дълго (над {:g} секунди) и беше спряно – вероятно "
                "много дълъг цикъл в бланката. Поправете бланката в Word и я качете отново.")
_MSG_MEMORY = ("Бланката иска твърде много памет при пробното попълване – вероятно грешка в поле или цикъл на "
               "бланката. Поправете бланката в Word и я качете отново.")
_MSG_DIED = ("Пробното попълване на бланката спря неочаквано – вероятно бланката иска твърде много памет. "
             "Поправете бланката в Word и я качете отново.")
# The child left no result and did not run out of memory (it could not start, a broken install, ...): the
# template is not to blame, so the user is sent to the administrator; the reason is logged as an error.
_MSG_NOT_RUN = ("Пробното попълване на бланката не можа да се изпълни – проверката не работи. "
                "Обадете се на администратора.")
_MSG_BUSY = ("Сървърът проверява други бланки в момента и пробното попълване не започна. "
             "Опитайте отново след малко.")
# The child's result is bigger than any report it writes (MAX_RESULT_BYTES): it is not read.
_MSG_TOO_LONG = ("Пробното попълване не успя, а съобщението за грешка е твърде дълго, за да бъде показано. "
                 "Поправете бланката в Word и я качете отново.")
_CUT_NOTE = " … (съобщението е съкратено)"
# The same four cases at generation (the real data).
_GEN_TIMEOUT = ("Попълването на бланката продължи твърде дълго (над {:g} секунди) и беше спряно – вероятно "
                "много дълъг цикъл в бланката. Поправете бланката в Word и я качете отново.")
_GEN_MEMORY = ("Бланката иска твърде много памет при попълването – вероятно грешка в поле или цикъл на "
               "бланката. Поправете бланката в Word и я качете отново.")
_GEN_DIED = ("Попълването на бланката спря неочаквано – вероятно бланката иска твърде много памет. "
             "Поправете бланката в Word и я качете отново.")
_GEN_NOT_RUN = ("Попълването на бланката не можа да се изпълни – генерирането не работи. "
                "Обадете се на администратора.")
_GEN_BUSY = ("Сървърът попълва други бланки в момента и тази бланка не беше попълнена. "
             "Опитайте да генерирате отново след малко.")
_GEN_TOO_LONG = ("Попълването на бланката не успя, а съобщението за грешка е твърде дълго, за да бъде показано. "
                 "Поправете бланката в Word и я качете отново.")


class FillError(RuntimeError):
    """A generation fill (fill_docx_bounded) failed; the message is shown to the user as it is."""


def _limit_child_memory() -> None:
    """Linux: the child may use CHECK_MEMORY bytes of address space more than it has now (after start-up).
    Windows has no such limit here; the time limit still holds."""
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
    limit = used + CHECK_MEMORY
    if hard != resource.RLIM_INFINITY:
        limit = min(limit, hard)
    resource.setrlimit(resource.RLIMIT_AS, (limit, hard))


def _cut(text: str) -> str:
    """An error text as the user gets it: at most MAX_ERROR_TEXT characters, a longer one cut with a note."""
    return text if len(text) <= MAX_ERROR_TEXT else text[:MAX_ERROR_TEXT] + _CUT_NOTE


def _child_main(job_path: str, result: str) -> None:
    """Runs in the child: fill the job's template with its context (None: the sample data) into its output
    (None: a throw-away file), write {"error": null | {"kind": "template" | "memory" | "job", "text": ...}}."""
    _limit_child_memory()
    import pickle
    try:
        with open(job_path, "rb") as f:
            job = pickle.load(f)
    except Exception as exc:  # noqa: BLE001 - the job itself is broken: not the template's fault
        error = {"kind": "job", "text": _cut(f"{type(exc).__name__}: {exc}")}
    else:
        try:
            ctx = job["ctx"] if job["ctx"] is not None else sample_context()
            if job["out"]:
                fill_docx(Path(job["template"]), ctx, Path(job["out"]))
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    fill_docx(Path(job["template"]), ctx, Path(tmp) / "test.docx")
            error = None
        except MemoryError:
            error = {"kind": "memory", "text": ""}
        except Exception as exc:  # noqa: BLE001 - every failure is reported to the user
            error = {"kind": "template", "text": _cut(str(exc))}
    Path(result).write_text(json.dumps({"error": error}), encoding="utf-8")


def _run_child(tmp: Path, job: dict, what: str) -> tuple[str, str]:
    """Run one fill job in a child process once one of the FILL_CHILDREN slots is free (see _run_child_now);
    "busy" when none frees within FILL_SLOT_WAIT seconds."""
    if not _FILL_SLOTS.acquire(timeout=FILL_SLOT_WAIT):
        log.warning("%s not started: %d fill children already running for %g s", what, FILL_CHILDREN,
                    FILL_SLOT_WAIT)
        return "busy", ""
    try:
        return _run_child_now(tmp, job, what)
    finally:
        _FILL_SLOTS.release()


def _run_child_now(tmp: Path, job: dict, what: str) -> tuple[str, str]:
    """Run one fill job in a child process (CHECK_TIMEOUT, memory limit on Linux). Returns (outcome, text):
    "ok", "template" (the fill's own error text, at most MAX_ERROR_TEXT characters and a note), "too_long"
    (a result over MAX_RESULT_BYTES, not read), "memory" (MemoryError in the child), "timeout", "died"
    (killed by a signal / memory ran out without a report), "not_run" (the child could not do the job)."""
    import pickle
    job_path, result = tmp / "job.pickle", tmp / "result.json"
    try:
        with open(job_path, "wb") as f:
            pickle.dump(job, f, protocol=pickle.HIGHEST_PROTOCOL)
    except Exception as exc:  # noqa: BLE001 - a context that cannot cross is our bug, not the template's
        log.error("%s could not start: the job cannot be written: %s: %s", what, type(exc).__name__, exc)
        return "not_run", ""
    kw: dict = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True
    cmd = [sys.executable, "-I", "-c", _CHILD_CODE, str(_PKG_ROOT), str(job_path), str(result)]
    with tempfile.TemporaryFile() as errf:
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=errf, stderr=errf, cwd=_PKG_ROOT, **kw)
        except OSError as exc:
            log.error("%s could not start: %s", what, exc)
            return "not_run", ""
        try:
            code = proc.wait(timeout=CHECK_TIMEOUT)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            log.warning("%s stopped after %g s", what, CHECK_TIMEOUT)
            return "timeout", ""
        except BaseException:
            _kill_tree(proc)
            raise
        errf.seek(max(0, errf.seek(0, os.SEEK_END) - _STDERR_TAIL))
        err = errf.read(_STDERR_TAIL).decode("utf-8", "replace")
    try:
        size = result.stat().st_size
    except OSError:
        size = 0
    if size > MAX_RESULT_BYTES:
        log.warning("%s wrote a %d-byte result (over %d): not read", what, size, MAX_RESULT_BYTES)
        return "too_long", ""
    try:
        error = json.loads(result.read_text(encoding="utf-8"))["error"]
    except (OSError, ValueError, KeyError, TypeError):
        # killed by a signal (the OOM killer, an abort when memory ran out) or a MemoryError the child
        # could not report: the template asked for too much; anything else is the fill itself failing
        if code < 0 or "MemoryError" in err:
            log.warning("%s ran out of memory (exit %s): %s", what, code, err)
            return "died", ""
        log.error("%s could not run (exit %s): %s", what, code, err)
        return "not_run", ""
    if error is None:
        if err.strip():
            log.info("%s wrote to stderr: %s", what, err)
        return "ok", ""
    if error.get("kind") == "memory":
        log.warning("%s ran out of memory: %s", what, err)
        return "memory", ""
    if error.get("kind") == "job":
        log.error("%s could not read its job: %s %s", what, error.get("text"), err)
        return "not_run", ""
    return "template", _cut(str(error.get("text") or ""))


def _test_fill(path: Path) -> str | None:
    """Fill `path` with the sample data in a child process. Returns the error to show, or None."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:   # a child that would not die
        job = {"template": str(Path(path).resolve()), "ctx": None, "out": None}
        outcome, text = _run_child(Path(tmp), job, "template test fill")
    return {"ok": None, "template": f"Пробното попълване не успя: {text}", "memory": _MSG_MEMORY,
            "timeout": _MSG_TIMEOUT.format(CHECK_TIMEOUT), "died": _MSG_DIED,
            "not_run": _MSG_NOT_RUN, "busy": _MSG_BUSY, "too_long": _MSG_TOO_LONG}[outcome]


def fill_docx_bounded(template: Path, ctx: dict, out: Path) -> Path:
    """Generation: fill `template` with `ctx` into `out` in a child process (the same bound as the upload
    check). Raises FillError with the message to show; on any failure `out` is not written."""
    out = Path(out)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        part = Path(tmp) / "out.docx"
        job = {"template": str(Path(template).resolve()), "ctx": ctx, "out": str(part)}
        outcome, text = _run_child(Path(tmp), job, f"generation fill of {Path(template).name}")
        if outcome == "ok" and not part.is_file():
            log.error("generation fill of %s reported success without a file", Path(template).name)
            outcome = "not_run"
        if outcome != "ok":
            raise FillError({"template": text, "memory": _GEN_MEMORY, "timeout": _GEN_TIMEOUT.format(CHECK_TIMEOUT),
                             "died": _GEN_DIED, "not_run": _GEN_NOT_RUN, "busy": _GEN_BUSY,
                             "too_long": _GEN_TOO_LONG}[outcome])
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(part, out)
    return out


def _snippet(src: str, lineno: int | None) -> str:
    import re
    text = re.sub(r"<[^>]+>", "", src)
    lines = text.splitlines() or [text]
    line = lines[min(max((lineno or 1) - 1, 0), len(lines) - 1)]
    i = line.find("{")
    return (line[max(i - 20, 0): i + 60] if i >= 0 else line[:80]).strip()


def fill_docx(template: Path, ctx: dict, out: Path) -> Path:
    tpl = DocxTemplate(str(template))
    tpl.render(ctx, jinja_env=_jinja_env(), autoescape=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    tpl.save(str(out))
    return out


# ---------------------------------------------------------------- PDF

class PdfConverterMissing(RuntimeError):
    pass


def find_soffice() -> str | None:
    env = os.environ.get("DOCAUTOMATE_SOFFICE")
    if env and Path(env).exists():
        return env
    for name in ("soffice", "libreoffice"):
        p = shutil.which(name)
        if p:
            return p
    if platform.system() == "Windows":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
            p = Path(base) / "LibreOffice" / "program" / "soffice.exe"
            if p.exists():
                return str(p)
    return None


def _word_available() -> bool:
    if platform.system() != "Windows":
        return False
    try:
        import win32com.client  # noqa: F401  (pywin32)
        import winreg
        # pywin32 alone is not enough: Word must be installed (its COM class registered)
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"))
        return True
    except (ImportError, OSError):
        return False


def converter_name() -> str | None:
    if find_soffice():
        return "LibreOffice"
    if __import__("os").environ.get("DOCAUTOMATE_NO_PDF_COM") != "1" and _word_available():
        return "Microsoft Word"
    return None


FURNITURE_BAND = 0.09   # top and bottom share of the page where headers, footers and page numbers sit
# The only text a page may hold and still count as blank: a page number ("6", "- 6 -", "6/7", "Стр. 6 от 7").
PAGE_NUMBER_ONLY = re.compile(r"^\s*(?:(?:стр\.?|страница|page)\s*)?[-–—\s]*\d+(?:\s*(?:/|от|of)\s*\d+)?[-–—\s]*$",
                              re.IGNORECASE)


def _objects(page):
    """(is_text, (left, bottom, right, top)) for every object on the page; bounds None when unknown."""
    import ctypes
    import pypdfium2.raw as raw
    out = []
    for i in range(raw.FPDFPage_CountObjects(page.raw)):
        obj = raw.FPDFPage_GetObject(page.raw, i)
        lo, b, r, t = (ctypes.c_float() for _ in range(4))
        ok = raw.FPDFPageObj_GetBounds(obj, lo, b, r, t)
        kind = raw.FPDFPageObj_GetType(obj)
        out.append((kind == raw.FPDF_PAGEOBJ_TEXT, kind,
                    (lo.value, b.value, r.value, t.value) if ok else None))
    return out


def _page_is_blank(page, previous=None, number=None) -> bool:
    """Nothing but page furniture, positively identified:
    - text: at most a page number that IS this page's number (a "2026" in the footer is not), and only
      inside the header or footer band;
    - a drawing or image: inside the band AND repeated (same kind, same place) on the previous page (a letterhead
      logo or footer line is on every page; a signature or a stamp is not).
    Anything else keeps the page."""
    textpage = page.get_textpage()
    try:
        text = textpage.get_text_range()
    finally:
        textpage.close()
    if text.strip():
        m = PAGE_NUMBER_ONLY.match(text)
        if not m or number is None or int(re.search(r"\d+", text).group()) != number:
            return False
    _, height = page.get_size()
    top, bottom = height * (1 - FURNITURE_BAND), height * FURNITURE_BAND
    in_band = lambda bx: bx[1] >= top or bx[3] <= bottom
    before = [(k, bx) for is_text, k, bx in (_objects(previous) if previous is not None else [])
              if not is_text and bx]
    for is_text, kind, bx in _objects(page):
        if bx is None or not in_band(bx):
            return False                      # cannot place it, or it sits in the body of the page
        if not is_text and not any(k == kind and all(abs(a - c) <= 1 for a, c in zip(bx, o)) for k, o in before):
            return False                      # a drawing/image that the page before does not repeat
    return True


def trim_trailing_blank_pages(pdf: Path) -> int:
    """Remove empty pages at the END of a PDF. A converter may push the last empty paragraph of a
    document (Word always keeps one after a final table) onto a page of its own when its fonts measure a
    little differently from Word's. Blank pages inside the document are left alone; the first page is
    never removed. Returns how many pages were removed."""
    try:
        import pypdfium2 as pdfium
    except ImportError:          # optional dependency (requirements-ocr.txt): leave the PDF as it is
        return 0
    removed = 0
    with PDFIUM_LOCK:                 # pdfium is not thread-safe (one lock for every caller)
        doc = pdfium.PdfDocument(str(pdf))
        try:
            while len(doc) > 1 and _page_is_blank(doc[len(doc) - 1], doc[len(doc) - 2], len(doc)):
                doc.del_page(len(doc) - 1)
                removed += 1
            if removed:
                tmp = pdf.with_suffix(".trim.pdf")
                doc.save(str(tmp))
        finally:
            doc.close()
    if removed:
        tmp.replace(pdf)
    return removed


def to_pdf(docx_files: list[Path], outdir: Path) -> dict[Path, Path]:
    """Convert .docx files to PDF (see _convert), then drop blank pages a converter adds at the end."""
    result = _convert(docx_files, outdir)
    for pdf in result.values():
        try:
            trim_trailing_blank_pages(pdf)
        except Exception as exc:  # noqa: BLE001 - trimming is cosmetic: keep the converted PDF as it is
            log.warning("could not trim blank pages of %s: %s", pdf.name, exc)
            try:
                pdf.with_suffix(".trim.pdf").unlink(missing_ok=True)
            except OSError as exc2:   # e.g. still locked: a stray temp file must not lose the PDFs
                log.warning("could not remove %s: %s", pdf.with_suffix(".trim.pdf").name, exc2)
    return result


SOFFICE_TIMEOUT = 300   # seconds for one LibreOffice run (all files of a set); then its whole process tree is killed


def pdf_is_readable(pdf: Path) -> bool:
    """A complete PDF: opens and has at least one page (pdfium when installed, else header and end marker)."""
    try:
        if pdf.stat().st_size == 0:
            return False
        with open(pdf, "rb") as fh:
            if fh.read(5) != b"%PDF-":
                return False
            fh.seek(max(0, pdf.stat().st_size - 2048))
            tail = fh.read()
    except OSError:
        return False
    try:
        import pypdfium2 as pdfium
    except ImportError:          # optional dependency: the end-of-file marker is the best check left
        return b"%%EOF" in tail
    try:
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(str(pdf))
            try:
                return len(doc) > 0
            finally:
                doc.close()
    except Exception:  # noqa: BLE001 - pdfium could not open it: not a usable document
        return False


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill a child and every process it started (soffice -> oosplash -> soffice.bin, the template test fill)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)   # its own session: the group id is the launcher's pid
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("could not kill the converter's process tree: %s", exc)
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        log.warning("converter process %s did not exit after kill", proc.pid)


def _run_converter(cmd: list[str], timeout: float) -> tuple[int, str]:
    """Run the converter in its own process group / session. Output goes to a file, not a pipe, so a
    grandchild that keeps the handle cannot make this wait. On timeout the whole tree is killed and
    RuntimeError is raised. Returns (exit code, the end of its error output)."""
    kw: dict = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True
    with tempfile.TemporaryFile() as errf:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=errf, stderr=errf, **kw)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            raise RuntimeError(f"LibreOffice не завърши за {timeout:g} s и беше спрян.") from None
        except BaseException:
            _kill_tree(proc)
            raise
        errf.seek(0)
        err = errf.read()[-500:].decode("utf-8", "replace")
    return code, err


def _convert(docx_files: list[Path], outdir: Path) -> dict[Path, Path]:
    """Convert .docx files to PDF. Returns {docx: pdf} for every file that converted (may be partial;
    the caller reports the missing ones). Raises PdfConverterMissing, or RuntimeError if nothing converted."""
    outdir.mkdir(parents=True, exist_ok=True)
    soffice = find_soffice()
    result: dict[Path, Path] = {}
    if soffice:
        # LibreOffice writes into a scratch folder; a PDF reaches outdir only after it opens as a whole PDF,
        # so a file left half-written by a crashed or killed converter is never taken for a document
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile, \
                tempfile.TemporaryDirectory(dir=outdir, prefix=".convert-", ignore_cleanup_errors=True) as scratch:
            cmd = [soffice, f"-env:UserInstallation={Path(profile).as_uri()}", "--headless",
                   "--convert-to", "pdf", "--outdir", scratch, *map(str, docx_files)]
            code, err = _run_converter(cmd, SOFFICE_TIMEOUT)
            bad = []
            for f in docx_files:
                made = Path(scratch) / (f.stem + ".pdf")
                if not made.exists():
                    continue
                if not pdf_is_readable(made):
                    bad.append(made.name)
                    continue
                pdf = outdir / made.name
                os.replace(made, pdf)
                result[f] = pdf
        if code != 0:
            log.warning("LibreOffice exited with code %s (%d of %d PDF converted): %s",
                        code, len(result), len(docx_files), err)
        if bad:
            log.warning("LibreOffice left unreadable PDFs (discarded): %s", ", ".join(bad))
        if not result:
            raise RuntimeError(f"LibreOffice не създаде нито един PDF (код {code}). {err}")
        return result
    if __import__("os").environ.get("DOCAUTOMATE_NO_PDF_COM") != "1" and _word_available():
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        try:
            for f in docx_files:
                pdf = outdir / (f.stem + ".pdf")
                try:
                    doc = word.Documents.Open(str(f.resolve()), ReadOnly=True)
                    try:
                        doc.SaveAs2(str(pdf.resolve()), FileFormat=17)  # wdFormatPDF
                    finally:
                        doc.Close(False)
                    result[f] = pdf
                except Exception:  # one bad file must not lose the others
                    continue
        finally:
            word.Quit()
        if not result:
            raise RuntimeError("Microsoft Word не създаде нито един PDF.")
        return result
    raise PdfConverterMissing(
        "Няма програма за PDF. Инсталирайте LibreOffice (безплатно) или Microsoft Word с pywin32."
    )
