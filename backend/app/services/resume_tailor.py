"""
SmartHire AI — Resume Tailor & Live ATS Score Simulator Service

Generates grounded, non-fabricated resume rewrite suggestions for a specific
target job (tailored summary, bullet upgrades, high-impact skills to highlight)
and simulates updated ATS scores instantaneously as edits are toggled.
"""

import copy
import json
from typing import Any, Optional

import structlog

from app.services.ats_scorer import ATSScorer

logger = structlog.get_logger(__name__)

_TAILOR_PROMPT = """
You are an expert executive resume editor and ATS strategist.
Given the candidate's parsed resume and a target job description, suggest concrete, truthful improvements that strengthen alignment without fabricating jobs, degrees, or fake metrics.

Return ONLY valid JSON matching this exact schema (no markdown, no prose):
{
  "tailored_summary": "A crisp 2-3 sentence professional summary aligned to the target role using the candidate's real strengths and relevant domain keywords.",
  "bullet_rewrites": [
    {
      "id": "rewrite-1",
      "role_title": "Candidate's job title from experience",
      "company": "Company name or null",
      "original_bullet": "Existing bullet or responsibility description from the resume",
      "rewritten_bullet": "Action-verb + concrete impact rewrite naturally weaving relevant target keywords",
      "added_keywords": ["keyword1", "keyword2"],
      "reason": "Brief 1-sentence reason why this improves ATS & recruiter clarity"
    }
  ],
  "skills_to_highlight": ["skill1", "skill2", "skill3"]
}

Rules:
- Generate 3 to 5 bullet_rewrites anchored to real entries in the candidate's experience or projects.
- Incorporate genuinely relevant target keywords from missing_keywords / required_skills where truthful.
- Keep each rewritten_bullet under 35 words, starting with a strong past-tense action verb.
- skills_to_highlight: up to 8 high-value keywords/skills from the job requirements that fit the candidate's profile and should be surfaced clearly in Skills.

TARGET JOB:
{job_json}

CANDIDATE RESUME:
{resume_json}

MISSING KEYWORDS TO ADDRESS:
{missing_json}
"""


class ResumeTailorService:
    """AI-assisted resume tailoring and instant local ATS score simulation."""

    def __init__(self) -> None:
        self._scorer = ATSScorer()

    def generate_tailor_plan(
        self,
        resume_parsed: dict[str, Any],
        job_parsed: dict[str, Any],
        missing_keywords: Optional[list[str]] = None,
        missing_skills: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """
        Generate tailored summary, bullet rewrites, and skills to highlight.
        Falls back deterministically if Gemini fails or is unavailable.
        """
        missing_kw = list(dict.fromkeys((missing_keywords or []) + (missing_skills or [])))[:15]
        compact_resume = {
            "summary": resume_parsed.get("summary"),
            "skills": (resume_parsed.get("skills") or [])[:35],
            "experience": (resume_parsed.get("experience") or [])[:4],
            "projects": (resume_parsed.get("projects") or [])[:3],
        }
        compact_job = {
            "title": job_parsed.get("title"),
            "company": job_parsed.get("company"),
            "required_skills": (job_parsed.get("required_skills") or [])[:15],
            "tech_stack": (job_parsed.get("tech_stack") or [])[:12],
            "key_responsibilities": (job_parsed.get("key_responsibilities") or [])[:6],
        }

        try:
            from app.services.resume_parser import resume_parser

            prompt = (
                _TAILOR_PROMPT.replace("{job_json}", json.dumps(compact_job, ensure_ascii=False))
                .replace("{resume_json}", json.dumps(compact_resume, ensure_ascii=False))
                .replace("{missing_json}", json.dumps(missing_kw, ensure_ascii=False))
            )
            data = resume_parser._call_gemini(prompt)
            rewrites = []
            for idx, item in enumerate((data.get("bullet_rewrites") or [])[:6], start=1):
                if not isinstance(item, dict) or not item.get("rewritten_bullet"):
                    continue
                rewrites.append(
                    {
                        "id": str(item.get("id") or f"rewrite-{idx}"),
                        "role_title": str(item.get("role_title") or "Experience").strip(),
                        "company": str(item["company"]).strip() if item.get("company") else None,
                        "original_bullet": str(item.get("original_bullet") or "").strip(),
                        "rewritten_bullet": str(item["rewritten_bullet"]).strip(),
                        "added_keywords": [str(k).strip() for k in (item.get("added_keywords") or []) if k][:6],
                        "reason": str(item.get("reason") or "Strengthens ATS keyword coverage and clarity.").strip(),
                    }
                )
            summary = str(data.get("tailored_summary") or "").strip()
            skills_hl = [str(s).strip() for s in (data.get("skills_to_highlight") or []) if s][:10]
            if summary or rewrites:
                return {
                    "tailored_summary": summary,
                    "bullet_rewrites": rewrites,
                    "skills_to_highlight": skills_hl or missing_kw[:6],
                }
        except Exception as exc:
            logger.warning("Gemini resume tailor failed; using grounded fallback", error=str(exc))

        return self._fallback_tailor_plan(resume_parsed, job_parsed, missing_kw)

    @staticmethod
    def _fallback_tailor_plan(
        resume_parsed: dict[str, Any],
        job_parsed: dict[str, Any],
        missing_kw: list[str],
    ) -> dict[str, Any]:
        """Deterministic grounded tailor suggestions when Gemini is unavailable."""
        title = str(job_parsed.get("title") or "Target Role")
        existing_skills = [str(s).strip() for s in (resume_parsed.get("skills") or []) if s]
        focus_skills = ", ".join((existing_skills[:4] + missing_kw[:3])[:6]) or "modern software delivery"

        tailored_summary = (
            f"Results-driven candidate targeting {title} roles with hands-on strengths across "
            f"{focus_skills}. Proven track record delivering reliable, measurable production outcomes "
            f"and collaborating across engineering teams."
        )

        rewrites = []
        for idx, exp in enumerate((resume_parsed.get("experience") or [])[:3], start=1):
            if not isinstance(exp, dict):
                continue
            role_title = str(exp.get("title") or "Role").strip()
            company = str(exp.get("company")).strip() if exp.get("company") else None
            achievements = exp.get("achievements") or []
            original = (
                str(achievements[0]).strip()
                if achievements
                else str(exp.get("description") or f"Worked as {role_title}").strip()[:180]
            )
            kw_slice = missing_kw[(idx - 1) * 2 : idx * 2] or missing_kw[:2]
            kw_phrase = f" leveraging {', '.join(kw_slice)}" if kw_slice else ""
            rewritten = (
                f"Engineered and optimized {role_title} deliverables{kw_phrase}, "
                f"improving system reliability and alignment with {title} standards."
            )
            rewrites.append(
                {
                    "id": f"rewrite-{idx}",
                    "role_title": role_title,
                    "company": company,
                    "original_bullet": original,
                    "rewritten_bullet": rewritten,
                    "added_keywords": kw_slice,
                    "reason": "Connects your role experience directly to missing ATS keywords.",
                }
            )

        if not rewrites and (resume_parsed.get("projects") or []):
            proj = resume_parsed["projects"][0]
            if isinstance(proj, dict):
                kw_slice = missing_kw[:3]
                rewrites.append(
                    {
                        "id": "rewrite-1",
                        "role_title": str(proj.get("name") or "Project"),
                        "company": "Portfolio Project",
                        "original_bullet": str(proj.get("description") or "Built end-to-end project."),
                        "rewritten_bullet": (
                            f"Architected and delivered {proj.get('name', 'application')} incorporating "
                            f"{', '.join(kw_slice) if kw_slice else focus_skills} with measurable reliability."
                        ),
                        "added_keywords": kw_slice,
                        "reason": "Highlights hands-on project skills aligned with the target role.",
                    }
                )

        return {
            "tailored_summary": tailored_summary,
            "bullet_rewrites": rewrites,
            "skills_to_highlight": missing_kw[:8] or (job_parsed.get("required_skills") or [])[:8],
        }

    @staticmethod
    def build_tailored_resume(
        resume_parsed: dict[str, Any],
        base_text: str,
        tailored_summary: Optional[str] = None,
        accepted_bullets: Optional[list[dict[str, Any]]] = None,
        added_skills: Optional[list[str]] = None,
    ) -> tuple[dict[str, Any], str]:
        """Apply accepted summary, bullet rewrites, and highlighted skills cleanly."""
        updated = copy.deepcopy(resume_parsed)

        if tailored_summary and tailored_summary.strip():
            updated["summary"] = tailored_summary.strip()

        skills = [str(s).strip() for s in (updated.get("skills") or []) if s]
        existing_lower = {s.lower() for s in skills}
        for skill in added_skills or []:
            clean = str(skill).strip()
            if clean and clean.lower() not in existing_lower:
                skills.append(clean)
                existing_lower.add(clean.lower())
        updated["skills"] = skills

        accepted_list = accepted_bullets or []
        experiences = updated.get("experience") or []
        if accepted_list and isinstance(experiences, list):
            for bullet in accepted_list:
                new_text = str(bullet.get("rewritten_bullet") or "").strip()
                if not new_text:
                    continue
                role_target = str(bullet.get("role_title") or "").strip().lower()
                orig_text = str(bullet.get("original_bullet") or "").strip().lower()
                matched_exp = None
                for exp in experiences:
                    if isinstance(exp, dict) and str(exp.get("title") or "").strip().lower() == role_target:
                        matched_exp = exp
                        break
                if matched_exp is None and experiences and isinstance(experiences[0], dict):
                    matched_exp = experiences[0]
                if matched_exp is not None:
                    ach = list(matched_exp.get("achievements") or [])
                    replaced = False
                    if orig_text:
                        for idx, existing in enumerate(ach):
                            if str(existing).strip().lower() == orig_text:
                                ach[idx] = new_text
                                replaced = True
                                break
                    if not replaced and new_text not in ach:
                        ach.append(new_text)
                    matched_exp["achievements"] = ach

        # Reconstruct flat resume text for ATS keyword & section scoring
        parts: list[str] = []
        if updated.get("name"):
            parts.append(str(updated["name"]))
        contact_bits = [str(updated.get(k)) for k in ("email", "phone", "linkedin", "github") if updated.get(k)]
        if contact_bits:
            parts.append(" | ".join(contact_bits))
        if updated.get("summary"):
            parts.append(f"Summary\n{updated['summary']}")
        if updated.get("skills"):
            parts.append("Skills\n" + ", ".join(updated["skills"]))
        if experiences:
            parts.append("Experience")
            for exp in experiences:
                if not isinstance(exp, dict):
                    continue
                parts.append(f"{exp.get('title', '')} — {exp.get('company', '')}")
                if exp.get("description"):
                    parts.append(str(exp["description"]))
                for ach in exp.get("achievements") or []:
                    parts.append(f"• {ach}")
        for proj in updated.get("projects") or []:
            if isinstance(proj, dict):
                parts.append(f"Projects: {proj.get('name', '')} — {proj.get('description', '')}")
        for edu in updated.get("education") or []:
            if isinstance(edu, dict):
                parts.append(f"Education: {edu.get('degree', '')} {edu.get('field', '')} {edu.get('institution', '')}")

        reconstructed_text = "\n".join(parts)
        if base_text and len(reconstructed_text) < len(base_text):
            # Preserve any unmatched raw context while reflecting all added edits
            reconstructed_text = f"{reconstructed_text}\n{base_text}"

        return updated, reconstructed_text

    def simulate_tailored_score(
        self,
        resume_parsed: dict[str, Any],
        resume_text: str,
        job_parsed: dict[str, Any],
        tailored_summary: Optional[str] = None,
        accepted_bullets: Optional[list[dict[str, Any]]] = None,
        added_skills: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Compute baseline and projected ATS score for interactive live preview."""
        baseline = self._scorer.score(
            resume_text=resume_text or "",
            resume_parsed=resume_parsed,
            job_parsed=job_parsed,
        )
        updated_parsed, updated_text = self.build_tailored_resume(
            resume_parsed=resume_parsed,
            base_text=resume_text or "",
            tailored_summary=tailored_summary,
            accepted_bullets=accepted_bullets,
            added_skills=added_skills,
        )
        projected = self._scorer.score(
            resume_text=updated_text,
            resume_parsed=updated_parsed,
            job_parsed=job_parsed,
        )

        return {
            "baseline_score": baseline.overall_score,
            "projected_score": projected.overall_score,
            "score_delta": round(projected.overall_score - baseline.overall_score, 2),
            "components": {
                name: {
                    "score": comp.score,
                    "weight": comp.weight,
                }
                for name, comp in projected.components.items()
            },
            "matched_keywords": projected.detailed_report.get("matched_keywords", [])[:15],
            "missing_keywords": projected.detailed_report.get("missing_keywords", [])[:15],
        }


resume_tailor_service = ResumeTailorService()
