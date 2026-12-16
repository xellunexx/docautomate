"""Staff Management 2026 Brand Guidelines compliance & voice check on employer portal."""
from pathlib import Path
from test_lease_portal import lapp, portal, seed  # noqa: F401

STATIC_DIR = Path(__file__).resolve().parent.parent / "docautomate" / "static"
TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "docautomate" / "templates"

FORBIDDEN_PHRASES = (
    "работници под наем",
    "работна ръка",
    "евтин персонал",
    "внос на евтини работници",
    "100% гаранция",
)


def test_brand_assets_tokens_and_forbidden_copy(lapp):  # noqa: F811
    ns = seed(lapp)
    css = (STATIC_DIR / "brand-sm.css").read_text(encoding="utf-8")
    assert "#C8102E" in css and "#27282A" in css and "#FEF1E4" in css and "#FBFBFA" in css
    for svg_name in ("staff-management-light.svg", "staff-management-dark.svg", "staff-management-white.svg"):
        svg = (STATIC_DIR / "brand" / svg_name).read_text(encoding="utf-8")
        assert "<svg" in svg and "MANAGEMENT" in svg

    a = portal(lapp, ns.ta)
    res = a.get("/naem/")
    assert res.status_code == 200
    html = res.get_data(as_text=True)
    assert "brand-sm.css" in html
    assert "staff-management-light.svg" in html
    assert "Staff Management е част от Staff Consulting" in html
    assert "font-src 'self'" in res.headers["Content-Security-Policy"]

    low_all = "\n".join(
        p.read_text(encoding="utf-8").lower()
        for p in TEMPLATES_DIR.glob("lease_portal*.html")
    )
    for bad in FORBIDDEN_PHRASES:
        assert bad not in low_all, f"Forbidden brand phrase found: {bad}"
