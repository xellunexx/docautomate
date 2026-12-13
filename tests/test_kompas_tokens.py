"""Компас, stage 0: the design tokens sit at the top of static/style.css (MIGRATION.md, „Tokens“).

One set carries both programs (data-brand) and both themes (data-theme); today's names stay as aliases for one
release so the rules that use them keep working; type stays at 15 px; focus ring, reduced motion and the page
cross-fade are there. Light is the default: dark only with data-theme="dark"."""
import re
from pathlib import Path

CSS = (Path(__file__).resolve().parent.parent / "docautomate" / "static" / "style.css").read_text(encoding="utf-8")

# Компас's light values (design-2027/a/tokens.css), with the type scale stepped from today's 15 px
LIGHT = {
    "--brand-docautomate": "#2f45c8", "--brand-stafconsult": "#0f766e", "--accent": "var(--brand-docautomate)",
    "--on-accent": "#ffffff", "--ground": "#eef1f6", "--surface": "#ffffff", "--surface-2": "#f6f8fb",
    "--ink": "#141b2d", "--ink-2": "#3a4457", "--muted": "#5a6477", "--faint": "#687286", "--line": "#d8dee7",
    "--line-soft": "#e8ecf2", "--late": "#a64b00", "--late-bg": "#fdf0e1", "--red": "#b4232b", "--red-bg": "#fceaea",
    "--ok": "#12704a", "--ok-bg": "#e2f3ea", "--ph-prep": "#4f5f86", "--ph-mig": "#6b3fc0", "--ph-visa": "#8a5300",
    "--ph-live": "#12704a", "--r-ctl": "8px", "--r-panel": "12px", "--r-float": "14px", "--r-pill": "999px",
    "--d-fast": "150ms", "--d-mid": "200ms", "--d-slow": "240ms", "--s1": "4px", "--s4": "16px", "--s10": "40px",
    "--rail-w": "236px", "--rail-w-min": "64px", "--top-h": "56px", "--sheet-w": "480px", "--row-h": "44px",
    "--t-md": "15px",
}
DARK = {"--brand-docautomate": "#8d9cff", "--brand-stafconsult": "#3cc4b1", "--ground": "#0d1220",
        "--surface": "#151c2c", "--ink": "#e8ecf4", "--muted": "#9aa4b7", "--line": "#29334a", "--late": "#f5a35a",
        "--red": "#ff8a8a"}
# today's names -> what replaces them (MIGRATION token table)
ALIASES = {"--canvas": "var(--ground)", "--sunken": "var(--surface-2)", "--accent-hover": "var(--accent-strong)",
           "--accent-ink": "var(--on-accent)", "--warn": "var(--late)", "--warn-bg": "var(--late-bg)",
           "--err": "var(--red)", "--err-bg": "var(--red-bg)", "--r-sm": "var(--r-ctl)", "--r": "var(--r-panel)",
           "--r-lg": "var(--r-float)", "--side-w": "var(--rail-w)"}


def _block(selector):
    m = re.search(re.escape(selector) + r"\s*\{(.*?)\n\}", CSS, re.S)
    assert m, f"no {selector} block in style.css"
    return dict(re.findall(r"(--[\w-]+):\s*([^;]+);", m.group(1)))


def test_kompas_tokens_open_the_stylesheet_in_light():
    assert CSS.index(":root") < CSS.index("body {") and CSS.index(":root") < CSS.index("header"), "tokens first"
    root = _block(":root")
    for k, v in LIGHT.items():
        assert root.get(k, "").strip() == v, f"{k}: {root.get(k)!r} != {v!r}"


def test_old_token_names_stay_as_aliases_for_one_release():
    root = _block(":root")
    for k, v in ALIASES.items():
        assert root.get(k, "").strip() == v, f"{k}: {root.get(k)!r} != {v!r}"
    # names still used by the rules keep a value (no rule may point at a name that is gone)
    used = set(re.findall(r"var\((--[\w-]+)\)", CSS))      # var(--x, fallback) carries its own value
    defined = set(re.findall(r"(--[\w-]+)\s*:", CSS))
    assert not used - defined, f"var() without a definition: {sorted(used - defined)}"


def test_each_program_has_its_accent_and_dark_is_only_on_request():
    sm = _block('[data-brand="stafconsult"]')
    assert sm["--accent"].strip() == "var(--brand-stafconsult)"
    dark = _block('[data-theme="dark"]')
    for k, v in DARK.items():
        assert dark.get(k, "").strip() == v, f"dark {k}: {dark.get(k)!r} != {v!r}"
    assert "prefers-color-scheme: dark" not in CSS     # light by default, not following the computer


def test_body_type_focus_ring_reduced_motion_and_page_cross_fade():
    assert re.search(r"body\s*\{[^}]*font-size:\s*var\(--t-md\)", CSS, re.S), "body text at --t-md (15 px)"
    assert re.search(r":focus-visible\s*\{[^}]*outline:\s*2px solid var\(--accent\)", CSS, re.S)
    assert re.search(r"@view-transition\s*\{\s*navigation:\s*auto;\s*\}", CSS)
    rm = CSS[CSS.index("prefers-reduced-motion: reduce"):]
    assert re.search(r"@view-transition\s*\{\s*navigation:\s*none;\s*\}", rm[:800]), "no cross-fade when motion is reduced"
