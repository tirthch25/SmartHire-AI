"""
SmartHire AI — PDF Export Service (ReportLab)

Generates professional PDF reports for:
1. ATS Score Reports — includes score breakdown, charts, recommendations
2. Cover Letter PDFs — clean formatted letter

Uploads generated PDFs to private Vercel Blob storage for authenticated API downloads.
"""

import io
from datetime import datetime
from typing import Any, Optional
from xml.sax.saxutils import escape

import structlog
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.core.blob_client import (
    build_cover_letter_key,
    build_report_key,
    generate_presigned_url,
    upload_bytes,
)

logger = structlog.get_logger(__name__)

# ── Color Palette ─────────────────────────────────────────────────────────────
PRIMARY = colors.HexColor("#1a56db")      # Deep blue
SUCCESS = colors.HexColor("#057a55")      # Green (good score)
WARNING = colors.HexColor("#c27803")      # Amber (medium score)
DANGER = colors.HexColor("#c81e1e")       # Red (low score)
MUTED = colors.HexColor("#6b7280")        # Gray
LIGHT_GRAY = colors.HexColor("#f3f4f6")
DARK = colors.HexColor("#111827")


def _score_color(score: float) -> colors.Color:
    """Return a color based on the score value."""
    if score >= 75:
        return SUCCESS
    elif score >= 50:
        return WARNING
    else:
        return DANGER


class PDFExportService:
    """
    ReportLab-based PDF report generator.

    Usage:
        svc = PDFExportService()
        url = svc.export_ats_report(analysis_data, user_id)
        url = svc.export_cover_letter(letter_content, user_id, letter_id)
    """

    def export_ats_report(
        self,
        analysis_data: dict,
        user_id: str,
    ) -> tuple[str, str]:
        """
        Generate an ATS score report PDF and upload to private Blob storage.

        Args:
            analysis_data: Full ATS analysis dict (from DB).
            user_id: Owner's user UUID.

        Returns:
            Tuple of (s3_key, presigned_download_url).
        """
        analysis_id = str(analysis_data.get("id", "report"))
        pdf_bytes = self._build_ats_report(analysis_data)

        s3_key = build_report_key(user_id, analysis_id)
        upload_bytes(pdf_bytes, s3_key, content_type="application/pdf")
        download_url = generate_presigned_url(s3_key)

        logger.info("ATS report PDF exported", s3_key=s3_key, user_id=user_id)
        return s3_key, download_url

    def export_cover_letter(
        self,
        content: str,
        user_id: str,
        letter_id: str,
        job_title: Optional[str] = None,
        company: Optional[str] = None,
    ) -> tuple[str, str]:
        """
        Generate a cover letter PDF and upload to private Blob storage.

        Args:
            content: Plain text cover letter.
            user_id: Owner's user UUID.
            letter_id: Cover letter UUID.
            job_title: Optional job title for the header.
            company: Optional company name for the header.

        Returns:
            Tuple of (s3_key, presigned_download_url).
        """
        pdf_bytes = self._build_cover_letter_pdf(content, job_title, company)

        s3_key = build_cover_letter_key(user_id, letter_id)
        upload_bytes(pdf_bytes, s3_key, content_type="application/pdf")
        download_url = generate_presigned_url(s3_key)

        logger.info("Cover letter PDF exported", s3_key=s3_key, user_id=user_id)
        return s3_key, download_url

    # ── ATS Report Builder ────────────────────────────────────────────────────

    def _build_ats_report(self, data: dict) -> bytes:
        """Build the ATS report PDF as bytes."""
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=2 * cm,
            leftMargin=2 * cm,
            topMargin=2 * cm,
            bottomMargin=2 * cm,
        )

        styles = getSampleStyleSheet()
        story = []

        # ── Header ────────────────────────────────────────────
        title_style = ParagraphStyle(
            "Title",
            parent=styles["Heading1"],
            fontSize=20,
            textColor=PRIMARY,
            spaceAfter=4,
        )
        subtitle_style = ParagraphStyle(
            "Subtitle",
            parent=styles["Normal"],
            fontSize=10,
            textColor=MUTED,
            spaceAfter=16,
        )

        story.append(Paragraph("SmartHire AI — ATS Score Report", title_style))
        story.append(
            Paragraph(
                f"Generated: {datetime.now().strftime('%B %d, %Y at %H:%M')}",
                subtitle_style,
            )
        )
        story.append(HRFlowable(width="100%", thickness=1, color=LIGHT_GRAY))
        story.append(Spacer(1, 0.4 * cm))

        # ── Overall Score ─────────────────────────────────────
        overall = data.get("overall_score", 0)
        score_color = _score_color(overall)

        score_style = ParagraphStyle(
            "OverallScore",
            parent=styles["Normal"],
            fontSize=48,
            textColor=score_color,
            alignment=1,  # Center
            spaceAfter=4,
        )
        label_style = ParagraphStyle(
            "ScoreLabel",
            parent=styles["Normal"],
            fontSize=12,
            textColor=MUTED,
            alignment=1,
            spaceAfter=20,
        )

        story.append(Paragraph(f"{overall:.0f}", score_style))
        story.append(Paragraph("Overall ATS Score / 100", label_style))
        story.append(Spacer(1, 0.3 * cm))

        # ── Score Breakdown Table ─────────────────────────────
        section_style = ParagraphStyle(
            "Section",
            parent=styles["Heading2"],
            fontSize=14,
            textColor=DARK,
            spaceBefore=12,
            spaceAfter=8,
        )
        story.append(Paragraph("Score Breakdown", section_style))

        components = data.get("components", {})
        component_labels = {
            "keyword_match": ("Keyword Match", "30%"),
            "formatting": ("Formatting Quality", "15%"),
            "section_completeness": ("Section Completeness", "15%"),
            "skills_match": ("Skills Match", "20%"),
            "experience_relevance": ("Experience Relevance", "20%"),
        }

        table_data = [["Component", "Weight", "Score", "Weighted Score"]]
        for key, (label, weight) in component_labels.items():
            comp = components.get(key, {})
            score = comp.get("score", data.get(f"{key.split('_')[0]}_score", 0))
            weighted = comp.get("weighted", score * float(weight.strip("%")) / 100)
            table_data.append([
                label,
                weight,
                f"{score:.1f}",
                f"{weighted:.1f}",
            ])

        table = Table(table_data, colWidths=[7 * cm, 2.5 * cm, 2.5 * cm, 3 * cm])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), PRIMARY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 10),
            ("ALIGN", (1, 0), (-1, -1), "CENTER"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GRAY]),
            ("FONTSIZE", (0, 1), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e5e7eb")),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ]))
        story.append(table)

        # ── Detailed Report Sections ──────────────────────────
        report = data.get("detailed_report", {})
        body_style = ParagraphStyle(
            "Body",
            parent=styles["Normal"],
            fontSize=9,
            textColor=DARK,
            spaceAfter=4,
            leading=14,
        )

        def add_bullet_section(title: str, items: list, bullet_color=MUTED):
            if not items:
                return
            story.append(Spacer(1, 0.3 * cm))
            story.append(Paragraph(title, section_style))
            for item in items[:10]:
                story.append(Paragraph(f"• {item}", body_style))

        add_bullet_section("Matched Keywords", report.get("matched_keywords", []), SUCCESS)
        add_bullet_section("Missing Keywords", report.get("missing_keywords", []), DANGER)
        add_bullet_section("Missing Sections", report.get("missing_sections", []), WARNING)
        add_bullet_section("Formatting Issues", report.get("formatting_issues", []), WARNING)
        add_bullet_section("Strengths", report.get("strengths", []), SUCCESS)
        add_bullet_section("Recommendations", report.get("recommendations", []), PRIMARY)

        # ── Skills Summary ────────────────────────────────────
        skill_details = report.get("skill_match_details", {})
        if skill_details:
            story.append(Spacer(1, 0.3 * cm))
            story.append(Paragraph("Skills Analysis", section_style))

            skills_data = [["Matched Skills", "Missing Skills"]]
            matched = skill_details.get("matched", [])[:8]
            missing = skill_details.get("missing", [])[:8]
            max_rows = max(len(matched), len(missing), 1)
            for i in range(max_rows):
                skills_data.append([
                    matched[i] if i < len(matched) else "",
                    missing[i] if i < len(missing) else "",
                ])

            skills_table = Table(skills_data, colWidths=[7.5 * cm, 7.5 * cm])
            skills_table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (0, 0), SUCCESS),
                ("BACKGROUND", (1, 0), (1, 0), DANGER),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GRAY]),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e5e7eb")),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ]))
            story.append(skills_table)

        # ── Footer ────────────────────────────────────────────
        story.append(Spacer(1, 0.5 * cm))
        story.append(HRFlowable(width="100%", thickness=0.5, color=LIGHT_GRAY))
        footer_style = ParagraphStyle(
            "Footer",
            parent=styles["Normal"],
            fontSize=8,
            textColor=MUTED,
            alignment=1,
            spaceBefore=8,
        )
        story.append(Paragraph("Generated by SmartHire AI · smarthire-ai.vercel.app", footer_style))

        doc.build(story)
        return buffer.getvalue()

    # ── Cover Letter PDF Builder ──────────────────────────────────────────────

    def _build_cover_letter_pdf(
        self,
        content: str,
        job_title: Optional[str] = None,
        company: Optional[str] = None,
    ) -> bytes:
        """Build a clean cover letter PDF as bytes."""
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=3 * cm,
            leftMargin=3 * cm,
            topMargin=3 * cm,
            bottomMargin=3 * cm,
        )

        styles = getSampleStyleSheet()
        story = []

        # Header
        if job_title or company:
            header_text = " — ".join(filter(None, [job_title, company]))
            story.append(Paragraph(
                header_text,
                ParagraphStyle("Header", parent=styles["Normal"], fontSize=10, textColor=MUTED, spaceAfter=4),
            ))
            story.append(Paragraph(
                datetime.now().strftime("%B %d, %Y"),
                ParagraphStyle("Date", parent=styles["Normal"], fontSize=10, textColor=MUTED, spaceAfter=20),
            ))

        # Body
        body_style = ParagraphStyle(
            "LetterBody",
            parent=styles["Normal"],
            fontSize=11,
            leading=18,
            textColor=DARK,
            spaceAfter=12,
        )

        for paragraph in content.split("\n\n"):
            if paragraph.strip():
                story.append(Paragraph(paragraph.strip(), body_style))

        # Footer
        story.append(Spacer(1, 1 * cm))
        story.append(HRFlowable(width="100%", thickness=0.5, color=LIGHT_GRAY))
        story.append(Paragraph(
            "Generated by SmartHire AI",
            ParagraphStyle("Footer", parent=styles["Normal"], fontSize=8, textColor=MUTED, alignment=2, spaceBefore=8),
        ))

        doc.build(story)
        return buffer.getvalue()

    # ── Tailored Resume PDF Builder ───────────────────────────────────────────

    def build_tailored_resume_pdf(
        self,
        resume_parsed: dict[str, Any],
        tailored_summary: Optional[str] = None,
        accepted_bullets: Optional[list[dict[str, Any]]] = None,
        added_skills: Optional[list[str]] = None,
    ) -> bytes:
        """
        Build a clean, single-column, ATS-safe resume PDF incorporating accepted
        tailoring edits (summary, upgraded bullets, and highlighted skills).
        """
        from app.services.resume_tailor import resume_tailor_service

        updated, _ = resume_tailor_service.build_tailored_resume(
            resume_parsed=resume_parsed,
            base_text="",
            tailored_summary=tailored_summary,
            accepted_bullets=accepted_bullets,
            added_skills=added_skills,
        )

        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=A4,
            rightMargin=1.8 * cm,
            leftMargin=1.8 * cm,
            topMargin=1.6 * cm,
            bottomMargin=1.6 * cm,
        )

        styles = getSampleStyleSheet()
        story: list[Any] = []

        name_style = ParagraphStyle(
            "ResumeName",
            parent=styles["Heading1"],
            fontSize=19,
            textColor=DARK,
            spaceAfter=3,
        )
        contact_style = ParagraphStyle(
            "ResumeContact",
            parent=styles["Normal"],
            fontSize=9,
            textColor=MUTED,
            spaceAfter=10,
        )
        section_style = ParagraphStyle(
            "ResumeSection",
            parent=styles["Heading2"],
            fontSize=11,
            textColor=colors.HexColor("#b45309"),
            spaceBefore=10,
            spaceAfter=4,
        )
        role_style = ParagraphStyle(
            "ResumeRole",
            parent=styles["Normal"],
            fontSize=10,
            leading=14,
            textColor=DARK,
            spaceBefore=4,
            spaceAfter=2,
        )
        body_style = ParagraphStyle(
            "ResumeBody",
            parent=styles["Normal"],
            fontSize=9.5,
            leading=13.5,
            textColor=DARK,
            spaceAfter=3,
        )
        bullet_style = ParagraphStyle(
            "ResumeBullet",
            parent=body_style,
            leftIndent=12,
            spaceAfter=2,
        )

        candidate_name = escape(str(updated.get("name") or "Candidate Resume"))
        story.append(Paragraph(f"<b>{candidate_name}</b>", name_style))

        contact_items = [
            str(updated[k]).strip()
            for k in ("email", "phone", "linkedin", "github")
            if updated.get(k)
        ]
        if contact_items:
            story.append(Paragraph(escape("  ·  ".join(contact_items)), contact_style))

        story.append(HRFlowable(width="100%", thickness=0.8, color=LIGHT_GRAY, spaceAfter=6))

        if updated.get("summary"):
            story.append(Paragraph("<b>PROFESSIONAL SUMMARY</b>", section_style))
            story.append(Paragraph(escape(str(updated["summary"])), body_style))

        if updated.get("skills"):
            story.append(Paragraph("<b>TECHNICAL SKILLS</b>", section_style))
            skills_line = ", ".join(escape(str(s)) for s in updated["skills"][:35])
            story.append(Paragraph(skills_line, body_style))

        experiences = [e for e in (updated.get("experience") or []) if isinstance(e, dict)]
        if experiences:
            story.append(Paragraph("<b>EXPERIENCE</b>", section_style))
            for exp in experiences:
                title = escape(str(exp.get("title") or "Role"))
                company = escape(str(exp.get("company") or ""))
                dates = " – ".join(
                    escape(str(d))
                    for d in (exp.get("start_date"), exp.get("end_date"))
                    if d
                )
                header = f"<b>{title}</b>"
                if company:
                    header += f" — {company}"
                if dates:
                    header += f"  <font color='#6b7280'>({dates})</font>"
                story.append(Paragraph(header, role_style))

                achievements = [str(a).strip() for a in (exp.get("achievements") or []) if str(a).strip()]
                if achievements:
                    for ach in achievements[:6]:
                        story.append(Paragraph(f"• {escape(ach)}", bullet_style))
                elif exp.get("description"):
                    story.append(Paragraph(escape(str(exp["description"])), body_style))

        projects = [p for p in (updated.get("projects") or []) if isinstance(p, dict)]
        if projects:
            story.append(Paragraph("<b>PROJECTS</b>", section_style))
            for proj in projects[:4]:
                pname = escape(str(proj.get("name") or "Project"))
                techs = ", ".join(escape(str(t)) for t in (proj.get("technologies") or [])[:6])
                line = f"<b>{pname}</b>" + (f" ({techs})" if techs else "")
                story.append(Paragraph(line, role_style))
                if proj.get("description"):
                    story.append(Paragraph(escape(str(proj["description"])), bullet_style))

        education = [ed for ed in (updated.get("education") or []) if isinstance(ed, dict)]
        if education:
            story.append(Paragraph("<b>EDUCATION</b>", section_style))
            for ed in education[:3]:
                parts = [
                    str(ed[k]).strip()
                    for k in ("degree", "field", "institution", "year")
                    if ed.get(k)
                ]
                if parts:
                    story.append(Paragraph(escape(" · ".join(parts)), body_style))

        doc.build(story)
        return buffer.getvalue()

    def build_tailored_resume_docx(
        self,
        resume_parsed: dict[str, Any],
        tailored_summary: Optional[str] = None,
        accepted_bullets: Optional[list[dict[str, Any]]] = None,
        added_skills: Optional[list[str]] = None,
    ) -> bytes:
        """
        Build an editable, single-column ATS-safe Microsoft Word (.docx) resume
        incorporating accepted tailoring edits.
        """
        from docx import Document
        from docx.shared import Inches, Pt, RGBColor

        from app.services.resume_tailor import resume_tailor_service

        updated, _ = resume_tailor_service.build_tailored_resume(
            resume_parsed=resume_parsed,
            base_text="",
            tailored_summary=tailored_summary,
            accepted_bullets=accepted_bullets,
            added_skills=added_skills,
        )

        doc = Document()
        for section in doc.sections:
            section.top_margin = Inches(0.65)
            section.bottom_margin = Inches(0.65)
            section.left_margin = Inches(0.7)
            section.right_margin = Inches(0.7)

        name_p = doc.add_paragraph()
        name_p.paragraph_format.space_after = Pt(2)
        name_run = name_p.add_run(str(updated.get("name") or "Candidate Resume"))
        name_run.bold = True
        name_run.font.size = Pt(18)

        contact_items = [
            str(updated[k]).strip()
            for k in ("email", "phone", "linkedin", "github")
            if updated.get(k)
        ]
        if contact_items:
            cp = doc.add_paragraph("  |  ".join(contact_items))
            cp.paragraph_format.space_after = Pt(8)
            for run in cp.runs:
                run.font.size = Pt(9.5)
                run.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)

        def add_heading_bar(title: str) -> None:
            hp = doc.add_paragraph()
            hp.paragraph_format.space_before = Pt(8)
            hp.paragraph_format.space_after = Pt(3)
            hr = hp.add_run(title)
            hr.bold = True
            hr.font.size = Pt(11)
            hr.font.color.rgb = RGBColor(0xB4, 0x53, 0x09)

        if updated.get("summary"):
            add_heading_bar("PROFESSIONAL SUMMARY")
            sp = doc.add_paragraph(str(updated["summary"]))
            sp.paragraph_format.space_after = Pt(4)

        if updated.get("skills"):
            add_heading_bar("TECHNICAL SKILLS")
            skp = doc.add_paragraph(", ".join(str(s) for s in updated["skills"][:35]))
            skp.paragraph_format.space_after = Pt(4)

        experiences = [e for e in (updated.get("experience") or []) if isinstance(e, dict)]
        if experiences:
            add_heading_bar("EXPERIENCE")
            for exp in experiences:
                title = str(exp.get("title") or "Role")
                company = str(exp.get("company") or "")
                dates = " – ".join(str(d) for d in (exp.get("start_date"), exp.get("end_date")) if d)
                rp = doc.add_paragraph()
                rp.paragraph_format.space_before = Pt(4)
                rp.paragraph_format.space_after = Pt(2)
                rr = rp.add_run(f"{title}" + (f" — {company}" if company else ""))
                rr.bold = True
                if dates:
                    dr = rp.add_run(f" ({dates})")
                    dr.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)

                achievements = [str(a).strip() for a in (exp.get("achievements") or []) if str(a).strip()]
                if achievements:
                    for ach in achievements[:6]:
                        bp = doc.add_paragraph(ach, style="List Bullet")
                        bp.paragraph_format.space_after = Pt(1.5)
                elif exp.get("description"):
                    doc.add_paragraph(str(exp["description"]))

        projects = [p for p in (updated.get("projects") or []) if isinstance(p, dict)]
        if projects:
            add_heading_bar("PROJECTS")
            for proj in projects[:4]:
                pname = str(proj.get("name") or "Project")
                techs = ", ".join(str(t) for t in (proj.get("technologies") or [])[:6])
                pp = doc.add_paragraph()
                pp.paragraph_format.space_after = Pt(2)
                pr = pp.add_run(pname + (f" ({techs})" if techs else ""))
                pr.bold = True
                if proj.get("description"):
                    doc.add_paragraph(str(proj["description"]), style="List Bullet")

        education = [ed for ed in (updated.get("education") or []) if isinstance(ed, dict)]
        if education:
            add_heading_bar("EDUCATION")
            for ed in education[:3]:
                parts = [str(ed[k]).strip() for k in ("degree", "field", "institution", "year") if ed.get(k)]
                if parts:
                    doc.add_paragraph(" · ".join(parts))

        out = io.BytesIO()
        doc.save(out)
        return out.getvalue()


# Module-level singleton
pdf_export_service = PDFExportService()
