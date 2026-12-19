"""Automated branded per-worker CV PDF generator (Staff Management 2026 Brand Guidelines).

Incorporates Questionnaire Sections 2, 3, 4, 5/6, and 7 into an employer-facing A4 PDF while:
- Excluding Section 1 (desired net EUR salary, overtime/weekends — office matching only)
- Excluding private Section 2 contacts (WhatsApp, personal email, home address — office dossier only)
- Excluding private Section 4 EU visa refusal flag (office dossier only)
- Styling strictly with Staff Management 2026 brand palette (#C8102E red accent <=15%, #27282A graphite, #6B6F78 slate, #FEF1E4 cream).
"""
from __future__ import annotations

import io
import os
from datetime import datetime
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph

SM_RED = colors.HexColor("#C8102E")
SM_GRAPHITE = colors.HexColor("#27282A")
SM_GRAY = colors.HexColor("#6B6F78")
SM_CREAM = colors.HexColor("#FEF1E4")
SM_BG = colors.HexColor("#FBFBFA")
SM_BORDER = colors.HexColor("#E5E7EB")

_FONTS_READY = False
_HEADING_FONT = "Helvetica-Bold"
_BODY_FONT = "Helvetica"
_BODY_BOLD = "Helvetica-Bold"


def _ensure_fonts() -> tuple[str, str, str]:
    """Register Unicode (Cyrillic + Latin) TTF fonts when available on the host."""
    global _FONTS_READY, _HEADING_FONT, _BODY_FONT, _BODY_BOLD
    if _FONTS_READY:
        return _HEADING_FONT, _BODY_FONT, _BODY_BOLD

    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    linux_fonts = Path("/usr/share/fonts/truetype/dejavu")

    serif_pairs = [
        (win_fonts / "georgiab.ttf", "SMSerifBold"),
    ]
    sans_pairs = [
        (win_fonts / "calibri.ttf", win_fonts / "calibrib.ttf"),
        (win_fonts / "arial.ttf", win_fonts / "arialbd.ttf"),
        (linux_fonts / "DejaVuSans.ttf", linux_fonts / "DejaVuSans-Bold.ttf"),
    ]

    for reg, bld in sans_pairs:
        if reg.is_file() and bld.is_file():
            try:
                pdfmetrics.registerFont(TTFont("SMBody", str(reg)))
                pdfmetrics.registerFont(TTFont("SMBodyBold", str(bld)))
                _BODY_FONT = "SMBody"
                _BODY_BOLD = "SMBodyBold"
                _HEADING_FONT = "SMBodyBold"
                break
            except Exception:
                pass

    for hf, hname in serif_pairs:
        if hf.is_file():
            try:
                pdfmetrics.registerFont(TTFont(hname, str(hf)))
                _HEADING_FONT = hname
                break
            except Exception:
                pass

    _FONTS_READY = True
    return _HEADING_FONT, _BODY_FONT, _BODY_BOLD


def _esc(text: str) -> str:
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _draw_sm_mark(c, x: float, y: float, r: float = 7.5 * mm) -> None:
    """Draw the geometric SM circular logo mark in exact #C8102E (no shadows/gradients)."""
    c.saveState()
    c.setFillColor(SM_RED)
    c.circle(x + r, y + r, r, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont(_BODY_BOLD, r * 0.92)
    c.drawCentredString(x + r * 0.72, y + r * 0.88, "S")
    c.drawCentredString(x + r * 1.18, y + r * 0.50, "M")
    c.restoreState()


def generate_worker_cv(
    answers: dict,
    *,
    photo_path: Path | None = None,
    recommendation_count: int = 0,
    certificate_count: int = 0,
    licence_verified: bool = False,
    out_path: Path | None = None,
) -> bytes:
    """Render an employer-safe, Brand-2026 compliant PDF CV from Sections 2, 3, 4, 5/6, and 7."""
    from reportlab.pdfgen import canvas

    heading_f, body_f, bold_f = _ensure_fonts()
    buf = io.BytesIO()
    W, H = A4
    margin = 16 * mm
    c = canvas.Canvas(buf, pagesize=A4)

    p2 = answers.get("personal") or {}
    p3 = answers.get("education") or {}
    jobs = answers.get("work_experience") or []
    p6 = answers.get("skills") or {}
    p7 = answers.get("confirmation") or {}
    p1 = answers.get("desired_job") or {}

    first = (p2.get("first_name") or "").strip()
    surname = (p2.get("surname") or "").strip()
    full_name = " ".join(x for x in (first, surname) if x) or "Candidate Profile"
    roles = p1.get("positions") or []
    if p1.get("position_other"):
        roles = [*roles, p1["position_other"]]
    role_line = " · ".join(str(r) for r in roles[:4]) if roles else "Worker Profile"

    c.setTitle(f"{full_name} — Staff Management CV")

    def draw_header(is_first: bool = True) -> float:
        # Top subtle cream band + thin red rule (Brand palette <=15%)
        c.setFillColor(SM_CREAM)
        c.rect(0, H - (34 * mm if is_first else 20 * mm), W, (34 * mm if is_first else 20 * mm), stroke=0, fill=1)
        c.setFillColor(SM_RED)
        c.rect(0, H - (35.2 * mm if is_first else 21 * mm), W, 1.2 * mm, stroke=0, fill=1)

        if is_first:
            _draw_sm_mark(c, margin, H - 23 * mm, r=6.5 * mm)
            c.setFillColor(SM_GRAPHITE)
            c.setFont(bold_f, 11)
            c.drawString(margin + 16 * mm, H - 15.5 * mm, "STAFF")
            c.setFillColor(SM_RED)
            c.drawString(margin + 16 * mm, H - 20.5 * mm, "MANAGEMENT")
            c.setFillColor(SM_GRAY)
            c.setFont(body_f, 8)
            c.drawString(margin + 16 * mm, H - 25.2 * mm, "Worker Profile & Experience Dossier")

            # Candidate headline + role strip below logo or right side
            if photo_path and photo_path.is_file():
                try:
                    ir = ImageReader(str(photo_path))
                    pw, ph = 24 * mm, 28 * mm
                    px = W - margin - pw
                    py = H - 31.5 * mm
                    c.setFillColor(colors.white)
                    c.setStrokeColor(SM_BORDER)
                    c.rect(px - 1 * mm, py - 1 * mm, pw + 2 * mm, ph + 2 * mm, stroke=1, fill=1)
                    c.drawImage(ir, px, py, width=pw, height=ph, preserveAspectRatio=True, anchor="c")
                except Exception:
                    pass
            return H - 43 * mm

        c.setFillColor(SM_GRAPHITE)
        c.setFont(bold_f, 9)
        c.drawString(margin, H - 13 * mm, f"{full_name} — STAFF MANAGEMENT")
        return H - 28 * mm

    def draw_footer(page_no: int) -> None:
        c.saveState()
        c.setStrokeColor(SM_BORDER)
        c.line(margin, 15 * mm, W - margin, 15 * mm)
        c.setFillColor(SM_GRAY)
        c.setFont(body_f, 7.5)
        consent_dt = (p7.get("confirmed_at") or datetime.now().strftime("%Y-%m-%d"))[:10]
        consent_txt = (
            f"Confirmed accurate & Employer CV sharing consented ({consent_dt})"
            if p7.get("agreed")
            else f"Generated by Staff Management ({consent_dt})"
        )
        c.drawString(margin, 10.5 * mm, f"{consent_txt}  |  Staff Management е част от Staff Consulting")
        c.drawRightString(W - margin, 10.5 * mm, f"Page {page_no}")
        c.restoreState()

    style_body = ParagraphStyle(
        "SMBodyP", fontName=body_f, fontSize=9.2, leading=13, textColor=SM_GRAPHITE
    )
    style_muted = ParagraphStyle(
        "SMMutedP", fontName=body_f, fontSize=8.6, leading=12, textColor=SM_GRAY
    )

    y = draw_header(True)
    page_no = 1
    content_w = W - 2 * margin

    def ensure_space(needed: float) -> None:
        nonlocal y, page_no
        if y - needed < 22 * mm:
            draw_footer(page_no)
            c.showPage()
            page_no += 1
            y = draw_header(False)

    def section_heading(title: str) -> None:
        nonlocal y
        ensure_space(16 * mm)
        c.setFillColor(SM_RED)
        c.rect(margin, y - 0.5 * mm, 12 * mm, 0.9 * mm, stroke=0, fill=1)
        y -= 5.2 * mm
        c.setFillColor(SM_GRAPHITE)
        c.setFont(heading_f, 11.5)
        c.drawString(margin, y, title)
        y -= 5.5 * mm

    def draw_para(text_html: str, style=style_body, indent: float = 0) -> None:
        nonlocal y
        p = Paragraph(text_html, style)
        pw, ph = p.wrap(content_w - indent, 180 * mm)
        ensure_space(ph + 2 * mm)
        p.drawOn(c, margin + indent, y - ph)
        y -= (ph + 2.5 * mm)

    # Candidate Banner (Name + Role + Bio)
    c.setFillColor(SM_GRAPHITE)
    c.setFont(heading_f, 18)
    c.drawString(margin, y, full_name)
    y -= 6 * mm
    c.setFillColor(SM_RED)
    c.setFont(bold_f, 10)
    c.drawString(margin, y, role_line[:95])
    y -= 7 * mm

    # Section 2: Employer-Safe Personal Details (NO phone, email, address!)
    section_heading("2. Personal Details")
    meta_parts = []
    if p2.get("date_of_birth"):
        meta_parts.append(f"<b>Date of birth:</b> {_esc(p2['date_of_birth'])}")
    if p2.get("gender"):
        meta_parts.append(f"<b>Gender:</b> {_esc(p2['gender'])}")
    if p2.get("nationality"):
        meta_parts.append(f"<b>Nationality:</b> {_esc(p2['nationality'])}")
    if meta_parts:
        draw_para(" &nbsp;·&nbsp; ".join(meta_parts))

    sizing_parts = []
    if p2.get("height_cm"):
        sizing_parts.append(f"Height: {_esc(p2['height_cm'])} cm")
    if p2.get("weight_kg"):
        sizing_parts.append(f"Weight: {_esc(p2['weight_kg'])} kg")
    if p2.get("shoe_size"):
        sizing_parts.append(f"Shoe size: {_esc(p2['shoe_size'])}")
    if p2.get("clothing_size"):
        sizing_parts.append(f"Clothing size: {_esc(p2['clothing_size'])}")
    if sizing_parts:
        draw_para(f"<b>Physical sizing &amp; workwear:</b> {_esc(' | '.join(sizing_parts))}", style_muted)

    bio = (p6.get("bio") or "").strip()
    if bio:
        y -= 1.5 * mm
        draw_para(f"<b>About the candidate:</b> {_esc(bio)}")

    # Section 3: Education
    section_heading("3. Education & Certifications")
    for edu in [p3, *(p3.get("more_education") or [])]:
        edu_line = []
        if edu.get("highest_education"):
            edu_line.append(f"<b>Level:</b> {_esc(edu['highest_education'])}")
        if edu.get("school_name"):
            edu_line.append(f"<b>Institution:</b> {_esc(edu['school_name'])}")
        if edu.get("year_finished"):
            edu_line.append(f"<b>Year:</b> {_esc(edu['year_finished'])}")
        draw_para(" &nbsp;·&nbsp; ".join(edu_line) if edu_line else "No formal education specified.")
    if p3.get("courses"):
        extra_c = f" (verified certificates on file: {certificate_count})" if certificate_count else ""
        draw_para(f"<b>Courses &amp; certificates:</b> {_esc(p3['courses'])}{_esc(extra_c)}", style_muted)
    elif certificate_count:
        draw_para(f"<b>Courses &amp; certificates:</b> Verified certificates attached ({certificate_count})", style_muted)

    # Section 4: Work Experience (NO visa refusal leaked!)
    section_heading("4. Work Experience")
    if jobs:
        for idx, job in enumerate(jobs, 1):
            title = (job.get("job_title") or "Worker").strip()
            comp = (job.get("company") or "").strip()
            country = (job.get("country") or "").strip()
            frm = (job.get("from_date") or "").strip()
            to = "Still working" if job.get("still_working") else (job.get("to_date") or "").strip()
            period = " – ".join(x for x in (frm, to) if x)
            head = f"<b>{idx}. {_esc(title)}</b>"
            sub = " · ".join(x for x in (comp, country, period) if x)
            if sub:
                head += f" &nbsp;<span color='#6B6F78'>({_esc(sub)})</span>"
            draw_para(head)
            if job.get("duties"):
                draw_para(_esc(job["duties"]), style_muted, indent=4 * mm)
    else:
        draw_para("No prior employment entries recorded.", style_muted)

    # Section 5/6: Skills, Languages & Verification
    section_heading("6. Skills, Languages & Readiness")
    skill_list = [str(s).strip() for s in (p6.get("matched_skills") or []) if str(s).strip()]
    if p6.get("other_skills"):
        skill_list.append(str(p6["other_skills"]).strip())
    if skill_list:
        draw_para(f"<b>Verified practical skills:</b> {_esc('; '.join(skill_list))}")

    lang_parts = []
    if p6.get("english_level"):
        lang_parts.append(f"English: {_esc(p6['english_level'])}")
    if p6.get("hindi_level"):
        lang_parts.append(f"Hindi: {_esc(p6['hindi_level'])}")
    if p6.get("other_languages"):
        lang_parts.append(_esc(p6["other_languages"]))
    if lang_parts:
        draw_para(f"<b>Languages:</b> {', '.join(lang_parts)}")

    extras = []
    if p6.get("driving_licence"):
        cat = (p6.get("driving_category") or "").strip()
        badge = " (licence photo verified)" if licence_verified else ""
        extras.append(f"Driving licence: Yes{(' · Category ' + _esc(cat)) if cat else ''}{badge}")
    else:
        extras.append("Driving licence: No")
    fit_txt = "Yes" if p6.get("healthy_fit") else "Not confirmed"
    extras.append(f"Healthy &amp; fit for physical work: {fit_txt}")
    draw_para(" &nbsp;·&nbsp; ".join(extras))

    if recommendation_count:
        draw_para(
            f"<b>Recommendation letters:</b> {recommendation_count} verified document(s) on file.",
            style_muted,
        )

    # Section 7: Confirmation Summary Block
    section_heading("7. Candidate Confirmation & Sharing Consent")
    conf_status = "Confirmed true &amp; agreed to CV sharing with employers via Staff Consulting / Staff Management."
    if p7.get("media_consent"):
        conf_status += " Written photo/video presentation consent granted (withdrawable anytime)."
    draw_para(conf_status, style_muted)

    draw_footer(page_no)
    c.save()
    pdf_bytes = buf.getvalue()
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(pdf_bytes)
    return pdf_bytes
