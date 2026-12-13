"""Sign-in return address (front-door rule, part 5): "next" is followed only when it is a path on this site;
anything else goes to the home page, and no value can make the sign-in fail."""
import shutil
import urllib.parse

import pytest

from conftest import make_user
from docautomate.app import create_app

TAB, NL, BACK = chr(9), chr(10), chr(92)
# the cases of the lane's scripts/next_measure.py: value -> where the browser must be sent
CASES = [
    ("/candidates", "/candidates"),
    ("//evil.example", "/"),
    ("/" + TAB + "/evil.example", "/"),
    ("/" + BACK + "evil.example", "/"),
    ("https://evil.example", "/"),
    ("/" + NL + "/evil.example", "/"),
    ("/ /evil.example", "/%20/evil.example"),    # a space: odd, but it stays on this site
]


@pytest.fixture(scope="module")
def app(tmp_path_factory, _seed_data_dir):
    target = tmp_path_factory.mktemp("next") / "data"
    shutil.copytree(_seed_data_dir, target)
    a = create_app(data_dir=target, testing=True)
    make_user(a, "t", "Т", is_super=True)
    return a


def _sign_in(app, nxt):
    return app.test_client().post("/login?next=" + urllib.parse.quote(nxt, safe=""),
                                  data={"username": "t", "password": "parola-123", "next": nxt})


@pytest.mark.parametrize("nxt,where", CASES, ids=[repr(v) for v, _ in CASES])
def test_sign_in_return_address_stays_on_this_site(app, nxt, where):
    r = _sign_in(app, nxt)
    assert r.status_code == 302
    assert r.headers["Location"] == where


def test_no_control_character_or_backslash_leads_anywhere_but_home(app):
    odd = [chr(n) for n in range(0x20)] + [chr(0x7F), BACK]
    for ch in odd:
        for nxt in ("/" + ch + "/evil.example", "/candidates" + ch, ch + "/candidates"):
            r = _sign_in(app, nxt)
            assert (r.status_code, r.headers.get("Location")) == (302, "/"), repr(nxt)
