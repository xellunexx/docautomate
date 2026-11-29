"""Browser-side scripts, run in a DOM (jsdom) under Node. Skipped where Node or jsdom is not installed.
JSDOM_FROM may point at any node_modules folder that has jsdom (e.g. another project's)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CANDIDATES = [os.environ.get("JSDOM_FROM", ""), str(HERE.parent / "node_modules"),
              r"C:\lab\oneidiottwoidiots\rel1\erp\frontend\node_modules"]


def _jsdom_root():
    for c in CANDIDATES:
        if c and (Path(c) / "jsdom").is_dir():
            return Path(c)
    return None


needs_node = pytest.mark.skipif(not shutil.which("node") or _jsdom_root() is None, reason="Node or jsdom missing")


def run_js(name):
    root = _jsdom_root()
    env = {**os.environ, "JSDOM_FROM": (root / "package.json").as_uri() if (root / "package.json").exists()
           else (root / "x.js").as_uri()}
    r = subprocess.run(["node", str(HERE / "js" / name)], capture_output=True, text=True, env=env, timeout=60,
                       encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


@needs_node
def test_grid_search_finds_what_the_user_sees():
    assert "all passed" in run_js("grid_search.mjs")


@needs_node
def test_help_panel_tour_and_what_is_this():
    assert "all passed" in run_js("help.mjs")
