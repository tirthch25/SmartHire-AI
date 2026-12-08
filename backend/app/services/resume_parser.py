"""
SmartHire AI — Resume Parser Service (Gemini-powered)

Uses Google Gemini 2.0 Flash to extract structured entities from raw resume text:
- Name, email, phone, LinkedIn, GitHub
- Skills list
- Education history
- Work experience
- Projects
- Certifications

Returns validated Pydantic schema objects.
"""

import json
import re

import google.generativeai as genai
import structlog

from app.core.config import settings

logger = structlog.get_logger(__name__)

# Configure Gemini client once at module load
genai.configure(api_key=settings.GEMINI_API_KEY)


RESUME_EXTRACTION_PROMPT = """
You are an expert resume parser. Extract structured information from the resume text below.

Return ONLY a valid JSON object with this exact schema (no markdown, no explanation):

{
  "name": "Full name or null",
  "email": "Email address or null",
  "phone": "Phone number or null",
  "linkedin": "LinkedIn URL or null",
  "github": "GitHub URL or null",
  "summary": "Professional summary or objective, or null",
  "skills": ["skill1", "skill2"],
  "education": [
    {
      "degree": "Degree name",
      "field": "Field of study",
      "institution": "University/college name",
      "year": 2020,
      "gpa": "GPA if mentioned, or null"
    }
  ],
  "experience": [
    {
      "title": "Job title",
      "company": "Company name",
      "location": "City, Country or null",
      "start_date": "Month Year or null",
      "end_date": "Month Year or 'Present'",
      "duration": "X years Y months or null",
      "description": "Full description of role",
      "achievements": ["quantified achievement 1", "achievement 2"]
    }
  ],
  "projects": [
    {
      "name": "Project name",
      "description": "What it does",
      "technologies": ["tech1", "tech2"],
      "url": "GitHub/demo URL or null"
    }
  ],
  "certifications": [
    {
      "name": "Certification name",
      "issuer": "Issuing body or null",
      "year": 2022
    }
  ]
}

Rules:
- skills must be a flat list of individual skills (not categories)
- Extract ALL skills mentioned anywhere in the document
- For experience, extract achievements separately from general description
- If a field is not found, use null (not empty string)
- year fields must be integers, not strings
- Do not include any text outside the JSON object

RESUME TEXT:
{resume_text}
"""

JOB_DESCRIPTION_PROMPT = """
You are an expert job description analyzer. Extract structured information from the job description below.

Return ONLY a valid JSON object (no markdown, no explanation):

{
  "title": "Job title",
  "company": "Company name or null",
  "required_skills": ["skill1", "skill2"],
  "nice_to_have_skills": ["skill3"],
  "required_experience_years": 3,
  "education_requirements": "e.g. Bachelor's degree in CS or equivalent",
  "key_responsibilities": ["responsibility1", "responsibility2"],
  "tech_stack": ["Python", "AWS", "PostgreSQL"],
  "seniority_level": "junior | mid | senior | lead | principal",
  "employment_type": "full-time | part-time | contract | remote"
}

Rules:
- required_skills: all explicitly required skills, technologies, tools
- nice_to_have_skills: "preferred", "bonus", "plus" skills
- required_experience_years: numeric minimum years (0 if not specified)
- Extract tech_stack separately from general skills
- seniority_level: infer from title and requirements

JOB DESCRIPTION:
{jd_text}
"""

ROLE_SUGGESTIONS_PROMPT = """
You are an expert AI career advisor. Given a candidate's parsed resume profile below, infer what target job roles they are most likely looking for and create realistic target benchmarks to evaluate their resume against.

Return ONLY a valid JSON object (no markdown, no explanation):

{
  "candidate_headline": "Short 4-8 word summary of the candidate's profile",
  "suggestions": [
    {
      "title": "Specific Target Job Title",
      "seniority": "Entry-Level | Mid-Level | Senior | Lead",
      "match_reason": "1 concise sentence explaining why this fits their resume",
      "required_skills": ["skill1", "skill2", "skill3", "skill4", "skill5", "skill6"],
      "sample_description": "A realistic 90-130 word job description covering role summary, key responsibilities, and required technical/domain skills."
    }
  ]
}

Rules:
- Provide 3 to 4 distinct, realistic roles aligned with the candidate's skills, projects, experience, and education.
- Vary slightly between closest-fit role and natural stretch/adjacent roles so the user can choose.
- Each sample_description must be rich enough (at least 80 words) for realistic ATS keyword & skill scoring.
- Base suggestions directly on the candidate profile below.

CANDIDATE PROFILE:
{profile_json}
"""

QUICK_JD_PROMPT = """
You are an expert technical recruiter. Write a clear, realistic job description for the requested role title so a candidate can benchmark their resume against market expectations.

Return ONLY a valid JSON object (no markdown, no explanation):
{
  "description": "A 100-150 word realistic job description covering responsibilities, required skills, tools, and qualifications for this role."
}

Role Title: {title}
Company: {company}
Candidate Context (optional): {context}
"""


class ResumeParser:
    """
    Gemini-powered structured data extraction from resume text.

    Usage:
        parser = ResumeParser()
        parsed = await parser.extract_resume_entities(raw_text)
        jd_data = await parser.extract_job_entities(jd_text)
    """

    def __init__(self):
        self._model = genai.GenerativeModel(settings.GEMINI_MODEL)

    def _call_gemini(
        self,
        prompt: str,
        max_output_tokens: int = 4096,
        timeout: int = 20,
    ) -> dict:
        """
        Call Gemini with an explicit request timeout and return parsed JSON response.
        """
        response = self._model.generate_content(
            prompt,
            generation_config=genai.GenerationConfig(
                temperature=0.1,
                max_output_tokens=max_output_tokens,
                response_mime_type="application/json",
            ),
            request_options={"timeout": timeout},
        )

        raw_text = response.text.strip()

        # Strip markdown code fences if Gemini wrapped the JSON
        if raw_text.startswith("```"):
            raw_text = re.sub(r"```(?:json)?\n?", "", raw_text).strip().rstrip("```")

        try:
            return json.loads(raw_text)
        except json.JSONDecodeError as e:
            logger.error("Gemini JSON parse failed", raw=raw_text[:500], error=str(e))
            raise ValueError(f"Gemini returned invalid JSON: {e}") from e

    def extract_resume_entities(self, raw_text: str) -> dict:
        """
        Extract structured entities from raw resume text using Gemini.

        Args:
            raw_text: Plain text extracted from PDF.

        Returns:
            Dict matching the ParsedResumeData schema.
        """
        # Truncate to avoid hitting token limits (Gemini 2.0 Flash: 1M tokens, but be safe)
        truncated = raw_text[:15000]
        prompt = RESUME_EXTRACTION_PROMPT.replace("{resume_text}", truncated)

        logger.info("Extracting resume entities with Gemini", text_length=len(truncated))

        try:
            data = self._call_gemini(prompt, max_output_tokens=3072, timeout=40)
        except Exception as exc:
            logger.warning("Gemini resume extraction failed; using heuristic fallback", error=str(exc))
            data = self._fallback_resume_entities(raw_text)

        # Normalize and sanitize
        data = self._normalize_resume_data(data)

        logger.info(
            "Resume entities extracted",
            skills_count=len(data.get("skills", [])),
            experience_count=len(data.get("experience", [])),
            education_count=len(data.get("education", [])),
        )

        return data

    def extract_job_entities(self, jd_text: str) -> dict:
        """
        Extract structured requirements from a job description using Gemini.

        Args:
            jd_text: Raw job description text.

        Returns:
            Dict with parsed job requirements.
        """
        truncated = jd_text[:10000]
        prompt = JOB_DESCRIPTION_PROMPT.replace("{jd_text}", truncated)

        logger.info("Extracting job entities with Gemini", text_length=len(truncated))

        try:
            data = self._call_gemini(prompt, max_output_tokens=2048, timeout=35)
        except Exception as exc:
            logger.warning("Gemini job extraction failed; using heuristic fallback", error=str(exc))
            data = self._fallback_job_entities(jd_text)

        data = self._normalize_job_data(data)

        logger.info(
            "Job entities extracted",
            required_skills=len(data.get("required_skills", [])),
            tech_stack=len(data.get("tech_stack", [])),
        )

        return data

    def suggest_target_roles(self, parsed_data: dict, raw_text: str = "") -> dict:
        """
        Infer likely target job roles and benchmark job descriptions directly from a parsed resume.
        Falls back deterministically if Gemini is unavailable or rate-limited.
        """
        compact_profile = {
            "summary": parsed_data.get("summary"),
            "skills": (parsed_data.get("skills") or [])[:35],
            "experience": [
                {
                    "title": exp.get("title"),
                    "company": exp.get("company"),
                    "duration": exp.get("duration"),
                    "achievements": (exp.get("achievements") or [])[:3],
                }
                for exp in (parsed_data.get("experience") or [])[:4]
                if isinstance(exp, dict)
            ],
            "projects": [
                {
                    "name": proj.get("name"),
                    "technologies": (proj.get("technologies") or [])[:6],
                }
                for proj in (parsed_data.get("projects") or [])[:4]
                if isinstance(proj, dict)
            ],
            "education": (parsed_data.get("education") or [])[:2],
        }
        if not compact_profile["skills"] and raw_text:
            compact_profile["excerpt"] = raw_text[:1500]

        try:
            prompt = ROLE_SUGGESTIONS_PROMPT.replace(
                "{profile_json}", json.dumps(compact_profile, ensure_ascii=False)
            )
            data = self._call_gemini(prompt, max_output_tokens=1536, timeout=12)
            suggestions = []
            for item in (data.get("suggestions") or [])[:4]:
                if not isinstance(item, dict) or not item.get("title"):
                    continue
                desc = str(item.get("sample_description") or "").strip()
                skills = [str(s).strip() for s in (item.get("required_skills") or []) if s][:10]
                if len(desc) < 50:
                    desc = (
                        f"We are hiring a {item['title']} to design, build, and scale high-impact "
                        f"systems and workflows. Key requirements include hands-on experience with "
                        f"{', '.join(skills) or 'modern software engineering practices'}, collaborative "
                        f"problem solving, automated testing, and delivering reliable production features."
                    )
                suggestions.append(
                    {
                        "title": str(item["title"]).strip()[:255],
                        "seniority": str(item.get("seniority") or "Mid-Level").strip(),
                        "match_reason": str(
                            item.get("match_reason") or "Aligned with the skills and projects on your resume."
                        ).strip(),
                        "required_skills": skills,
                        "sample_description": desc,
                    }
                )
            if suggestions:
                return {
                    "candidate_headline": str(
                        data.get("candidate_headline") or "Candidate Resume Profile"
                    ).strip(),
                    "suggestions": suggestions,
                }
        except Exception as exc:
            logger.warning("Gemini role suggestion failed; using deterministic fallback", error=str(exc))

        return self._fallback_role_suggestions(parsed_data)

    def draft_job_description(
        self, title: str, company: str | None = None, parsed_data: dict | None = None
    ) -> str:
        """Generate a realistic job description for a user-supplied role title."""
        skills_hint = ", ".join((parsed_data or {}).get("skills", [])[:12])
        try:
            prompt = (
                QUICK_JD_PROMPT.replace("{title}", title.strip())
                .replace("{company}", (company or "Hiring Company").strip())
                .replace("{context}", skills_hint or "General industry role")
            )
            data = self._call_gemini(prompt, max_output_tokens=768, timeout=12)
            desc = str(data.get("description") or "").strip()
            if len(desc) >= 50:
                return desc
        except Exception as exc:
            logger.warning("Gemini quick JD generation failed; using template", title=title, error=str(exc))

        company_phrase = f" at {company.strip()}" if company and company.strip() else ""
        focus_skills = skills_hint or "relevant industry tools, problem-solving, and cross-functional collaboration"
        return (
            f"We are seeking a motivated {title.strip()}{company_phrase} to contribute to core team deliverables, "
            f"architecture, and continuous improvement. The ideal candidate brings practical expertise in "
            f"{focus_skills}, strong communication skills, ownership from design through production delivery, "
            f"and a track record of building reliable, measurable solutions."
        )

    @staticmethod
    def _fallback_role_suggestions(parsed_data: dict) -> dict:
        """Deterministic role inference from parsed resume fields when Gemini is unavailable."""
        skills = [str(s).strip() for s in (parsed_data.get("skills") or []) if s]
        exp_titles = [
            str(e.get("title")).strip()
            for e in (parsed_data.get("experience") or [])
            if isinstance(e, dict) and e.get("title")
        ]
        skills_lower = {s.lower() for s in skills}
        primary_skills = skills[:6] or ["Problem Solving", "Software Development", "Team Collaboration", "Git"]

        headline_skills = ", ".join(primary_skills[:3])
        headline = f"{exp_titles[0]} ({headline_skills})" if exp_titles else f"Specialist in {headline_skills}"

        suggestions = []
        seen_titles: set[str] = set()

        def add_role(title: str, seniority: str, reason: str, req_skills: list[str]) -> None:
            key = title.lower()
            if key in seen_titles or len(suggestions) >= 4:
                return
            seen_titles.add(key)
            skills_str = ", ".join(req_skills)
            suggestions.append(
                {
                    "title": title,
                    "seniority": seniority,
                    "match_reason": reason,
                    "required_skills": req_skills,
                    "sample_description": (
                        f"We are looking for a {title} ({seniority}) to build, maintain, and improve "
                        f"production solutions with a focus on {skills_str}. You will collaborate with "
                        f"cross-functional engineers and stakeholders, write clean maintainable code, "
                        f"participate in reviews, and deliver measurable user impact."
                    ),
                }
            )

        if exp_titles:
            add_role(
                exp_titles[0],
                "Mid-Level",
                f"Directly matches your experience as {exp_titles[0]} and core resume skills.",
                primary_skills,
            )

        if skills_lower & {"python", "fastapi", "django", "node.js", "postgresql", "sql", "docker", "redis"}:
            add_role(
                "Backend Software Engineer",
                "Mid-Level",
                "Strong overlap with your backend languages, APIs, and database experience.",
                [s for s in skills if s.lower() in {"python", "fastapi", "django", "node.js", "postgresql", "sql", "docker", "redis", "rest", "api"}][:6]
                or primary_skills,
            )

        if skills_lower & {"react", "next.js", "typescript", "javascript", "tailwind", "html", "css"}:
            add_role(
                "Full-Stack Engineer",
                "Mid-Level",
                "Combines your frontend framework skills with application and API development.",
                primary_skills,
            )

        if skills_lower & {"machine learning", "pytorch", "tensorflow", "llm", "nlp", "pandas", "scikit-learn", "ai"}:
            add_role(
                "AI / Machine Learning Engineer",
                "Mid-Level",
                "Aligned with your AI, data processing, and applied ML skillset.",
                primary_skills,
            )

        if len(suggestions) < 3:
            add_role(
                "Software Engineer",
                "Entry to Mid-Level",
                "Matches your core technical skills, projects, and educational background.",
                primary_skills,
            )
            add_role(
                "Associate Solutions Engineer",
                "Mid-Level",
                "Leverages your technical toolkit alongside product and systems problem-solving.",
                primary_skills,
            )

        return {"candidate_headline": headline, "suggestions": suggestions}

    @staticmethod
    def _fallback_resume_entities(raw_text: str) -> dict:
        """Heuristic entity extraction fallback if Gemini times out or is unavailable."""
        lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
        email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", raw_text)
        known_skills = [
            "Python", "FastAPI", "Django", "Flask", "JavaScript", "TypeScript", "React", "Next.js",
            "Node.js", "PostgreSQL", "SQL", "Redis", "Docker", "Kubernetes", "AWS", "GCP", "Azure",
            "Git", "REST", "GraphQL", "PyTorch", "TensorFlow", "Machine Learning", "CI/CD", "HTML", "CSS",
        ]
        found_skills = [sk for sk in known_skills if re.search(rf"\b{re.escape(sk)}\b", raw_text, re.I)]
        name = lines[0][:80] if lines and "@" not in lines[0] and len(lines[0].split()) <= 5 else None
        return {
            "name": name,
            "email": email_match.group(0) if email_match else None,
            "summary": " ".join(lines[1:4])[:400] if len(lines) > 1 else None,
            "skills": found_skills,
            "education": [],
            "experience": [{"title": "Software Engineer", "description": raw_text[:600], "achievements": []}],
            "projects": [],
            "certifications": [],
        }

    @staticmethod
    def _fallback_job_entities(jd_text: str) -> dict:
        """Heuristic job entity extraction fallback if Gemini times out or is unavailable."""
        lines = [ln.strip() for ln in jd_text.splitlines() if ln.strip()]
        known_skills = [
            "Python", "FastAPI", "Django", "JavaScript", "TypeScript", "React", "Next.js",
            "Node.js", "PostgreSQL", "SQL", "Redis", "Docker", "Kubernetes", "AWS", "REST", "Git",
        ]
        found_skills = [sk for sk in known_skills if re.search(rf"\b{re.escape(sk)}\b", jd_text, re.I)]
        return {
            "title": lines[0][:120] if lines else "Software Engineer",
            "company": None,
            "required_skills": found_skills or ["Python", "SQL", "REST APIs"],
            "nice_to_have_skills": [],
            "required_experience_years": 2,
            "key_responsibilities": lines[1:4],
            "tech_stack": found_skills,
            "seniority_level": "mid",
            "employment_type": "full-time",
        }

    @staticmethod
    def _normalize_resume_data(data: dict) -> dict:
        """Ensure all expected fields exist with correct types."""
        defaults = {
            "name": None,
            "email": None,
            "phone": None,
            "linkedin": None,
            "github": None,
            "summary": None,
            "skills": [],
            "education": [],
            "experience": [],
            "projects": [],
            "certifications": [],
        }
        result = {**defaults, **data}

        # Ensure skills is a flat list of strings
        if not isinstance(result["skills"], list):
            result["skills"] = []
        result["skills"] = [str(s).strip() for s in result["skills"] if s]

        # Ensure list fields are actually lists
        for list_field in ("education", "experience", "projects", "certifications"):
            if not isinstance(result[list_field], list):
                result[list_field] = []

        return result

    @staticmethod
    def _normalize_job_data(data: dict) -> dict:
        """Ensure all expected fields exist with correct types."""
        defaults = {
            "title": "Unknown Position",
            "company": None,
            "required_skills": [],
            "nice_to_have_skills": [],
            "required_experience_years": 0,
            "education_requirements": None,
            "key_responsibilities": [],
            "tech_stack": [],
            "seniority_level": "mid",
            "employment_type": "full-time",
        }
        result = {**defaults, **data}

        for list_field in ("required_skills", "nice_to_have_skills", "key_responsibilities", "tech_stack"):
            if not isinstance(result[list_field], list):
                result[list_field] = []
            result[list_field] = [str(s).strip() for s in result[list_field] if s]

        if not isinstance(result["required_experience_years"], (int, float)):
            result["required_experience_years"] = 0

        return result


# Module-level singleton
resume_parser = ResumeParser()
