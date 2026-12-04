"""Small interface fixes the operator asked for on 2026-12-05.

1. Radio buttons: the program's shared style.css sizes every input like a text field (full width, 38 px high) and
   resets only checkboxes; the leasing pages are the only pages with radio buttons, and lease.css sizes them like
   checkboxes. Measured with headless Chrome at 1400 px (demo-data/radio-*.txt): before 186×38 and 33×38, after 16×16."""
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "docautomate" / "static"
TPL = ROOT / "docautomate" / "templates"


def _rule(css: str, selector: str) -> str:
    """The declarations of the first top-level rule whose selector list contains `selector`."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for sel, body in re.findall(r"(?m)^([^{}@\s][^{}]*)\{([^}]*)\}", css):
        if selector in [s.strip() for s in sel.split(",")]:
            return body
    return ""


def test_radio_buttons_are_sized_like_checkboxes_wherever_the_program_has_them():
    lease = (STATIC / "lease.css").read_text(encoding="utf-8")
    body = _rule(lease, "input[type=radio]")
    for decl in ("width: 16px", "height: 16px", "min-height: 0", "padding: 0"):
        assert decl in body, decl
    # every page with a radio button loads lease.css – unless style.css itself learns to size radios
    shared = (STATIC / "style.css").read_text(encoding="utf-8")
    if "height" not in _rule(shared, "input[type=radio]"):
        with_radio = [f.name for f in TPL.glob("*.html") if 'type="radio"' in f.read_text(encoding="utf-8")]
        assert with_radio and all(n.startswith("lease_") for n in with_radio), with_radio

