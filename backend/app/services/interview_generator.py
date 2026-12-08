"""
SmartHire AI — Interview Question Generator Service

Generates role-specific, multi-category interview questions using Gemini 2.0 Flash.

Categories: Technical, Behavioral, Situational, Culture Fit
Difficulty levels: easy, medium, hard

Returns structured list of Question objects.
"""

import json
import re
from datetime import datetime, timezone
from typing import Optional

import google.generativeai as genai
import structlog

from app.core.config import settings

logger = structlog.get_logger(__name__)

genai.configure(api_key=settings.GEMINI_API_KEY)

INTERVIEW_GENERATION_PROMPT = """
You are an expert technical interviewer. Generate interview questions for a candidate applying to:

Job Title: {job_title}
Seniority Level: {seniority_level}
Key Technologies: {tech_stack}
Focus Areas: {focus_areas}
Total Questions: {question_count}

Generate a mix of question categories:
- Technical ({technical_count} questions): coding, system design, technical concepts
- Behavioral ({behavioral_count} questions): past experience, STAR-format scenarios
- Situational ({situational_count} questions): hypothetical role-specific scenarios
- Culture Fit ({culture_count} questions): values, teamwork, growth mindset

Candidate's background:
- Skills: {candidate_skills}
- Experience: {candidate_experience}

Return ONLY a valid JSON array of question objects:
[
  {{
    "id": 1,
    "question": "Full question text?",
    "category": "Technical|Behavioral|Situational|Culture Fit",
    "difficulty": "easy|medium|hard",
    "hints": ["hint 1", "hint 2"],
    "sample_answer": "A brief indication of what a strong answer covers (1-2 sentences)"
  }}
]

Rules:
- Questions must be specific to the role and technologies
- Behavioral questions must use STAR format prompts
- Hard questions should test deep expertise
- Make questions realistic and commonly asked in real interviews
- Return ONLY the JSON array, nothing else
"""

ANSWER_EVALUATION_PROMPT = """
You are an experienced technical & behavioral interviewer coaching a candidate.
Evaluate the candidate's practice answer fairly and constructively.

Question ({category}, {difficulty}):
{question}

Expected Coverage / Reference:
{reference}

Candidate's Answer:
{user_answer}

Return ONLY a valid JSON object (no markdown, no explanation):
{{
  "score": 7.5,
  "star_score": 7.0,
  "clarity_score": 8.0,
  "technical_score": 7.5,
  "strengths": ["Clear strength 1", "Strength 2"],
  "improvements": ["Concrete improvement 1", "Improvement 2"],
  "follow_up_questions": ["Follow-up question 1?", "Follow-up question 2?"]
}}

Rules:
- All scores must be numbers between 0 and 10 (1 decimal precision max).
- strengths: 2-3 specific things the candidate did well.
- improvements: 2-3 specific ways to strengthen STAR structure, metrics, or technical depth.
- follow_up_questions: 1-2 realistic interviewer probing questions based on what they wrote.
"""


class InterviewGenerator:
    """
    Gemini-powered interview question generator.

    Usage:
        generator = InterviewGenerator()
        questions = generator.generate(
            resume_parsed=parsed_resume,
            job_parsed=parsed_job,
            focus_areas=["system design", "databases"],
            difficulty="medium",
            question_count=15,
        )
    """

    def __init__(self):
        self._model = genai.GenerativeModel(settings.GEMINI_MODEL)

    def generate(
        self,
        resume_parsed: dict,
        job_parsed: dict,
        focus_areas: Optional[list[str]] = None,
        difficulty: str = "medium",
        question_count: int = 15,
    ) -> list[dict]:
        """
        Generate interview questions tailored to the role and candidate.

        Args:
            resume_parsed: Candidate's parsed resume data.
            job_parsed: Parsed job description data.
            focus_areas: Specific areas to emphasize (optional).
            difficulty: Base difficulty level (easy/medium/hard).
            question_count: Total number of questions to generate.

        Returns:
            List of question dicts matching the Question schema.
        """
        # Compute category distribution
        distribution = self._compute_distribution(question_count, focus_areas)

        # Build candidate context
        skills_summary = ", ".join(resume_parsed.get("skills", [])[:15])
        experience_summary = self._summarize_experience(resume_parsed.get("experience", []))
        tech_stack = ", ".join(job_parsed.get("tech_stack", [])[:10])
        focus_str = ", ".join(focus_areas) if focus_areas else "general role competencies"

        prompt = INTERVIEW_GENERATION_PROMPT.format(
            job_title=job_parsed.get("title", "Software Engineer"),
            seniority_level=job_parsed.get("seniority_level", "mid"),
            tech_stack=tech_stack or "Python, general software development",
            focus_areas=focus_str,
            question_count=question_count,
            technical_count=distribution["Technical"],
            behavioral_count=distribution["Behavioral"],
            situational_count=distribution["Situational"],
            culture_count=distribution["Culture Fit"],
            candidate_skills=skills_summary or "General software development",
            candidate_experience=experience_summary,
        )

        logger.info(
            "Generating interview questions with Gemini",
            job_title=job_parsed.get("title"),
            question_count=question_count,
            difficulty=difficulty,
        )

        try:
            response = self._model.generate_content(
                prompt,
                generation_config=genai.GenerationConfig(
                    temperature=0.6,       # Higher temp for more varied questions
                    max_output_tokens=4096,
                    response_mime_type="application/json",
                ),
                request_options={"timeout": 35},
            )

            raw = response.text.strip()
            if raw.startswith("```"):
                raw = re.sub(r"```(?:json)?\n?", "", raw).strip().rstrip("```")

            questions = json.loads(raw)

            if not isinstance(questions, list):
                raise ValueError("Expected JSON array")

            # Normalize and validate
            questions = self._normalize_questions(questions, question_count)

            logger.info("Interview questions generated", count=len(questions))
            return questions

        except Exception as e:
            logger.error("Interview generation failed", error=str(e))
            # Return a minimal set of fallback questions
            return self._fallback_questions(job_parsed, question_count)

    @staticmethod
    def _compute_distribution(question_count: int, focus_areas: Optional[list]) -> dict:
        """Compute how many questions per category."""
        # Default distribution
        base = {
            "Technical": int(question_count * 0.45),
            "Behavioral": int(question_count * 0.30),
            "Situational": int(question_count * 0.15),
            "Culture Fit": int(question_count * 0.10),
        }
        # Ensure total equals question_count
        total = sum(base.values())
        diff = question_count - total
        base["Technical"] += diff
        return base

    @staticmethod
    def _summarize_experience(experience: list) -> str:
        """Create a brief experience summary string."""
        if not experience:
            return "No prior work experience listed"
        titles = [e.get("title", "") for e in experience[:3] if e.get("title")]
        return f"Previously worked as: {', '.join(titles)}"

    @staticmethod
    def _normalize_questions(questions: list, target_count: int) -> list[dict]:
        """Validate and normalize question objects."""
        valid_categories = {"Technical", "Behavioral", "Situational", "Culture Fit"}
        valid_difficulties = {"easy", "medium", "hard"}

        normalized = []
        for i, q in enumerate(questions[:target_count], start=1):
            if not isinstance(q, dict):
                continue
            normalized.append({
                "id": i,
                "question": str(q.get("question", "")).strip(),
                "category": q.get("category", "Technical") if q.get("category") in valid_categories else "Technical",
                "difficulty": q.get("difficulty", "medium") if q.get("difficulty") in valid_difficulties else "medium",
                "hints": q.get("hints") if isinstance(q.get("hints"), list) else None,
                "sample_answer": q.get("sample_answer") or None,
            })

        return [q for q in normalized if q["question"]]

    @staticmethod
    def _fallback_questions(job_parsed: dict, count: int) -> list[dict]:
        """Generate generic fallback questions if Gemini fails."""
        job_title = job_parsed.get("title", "Software Engineer")
        return [
            {
                "id": 1,
                "question": f"Tell me about your experience relevant to the {job_title} role.",
                "category": "Behavioral",
                "difficulty": "easy",
                "hints": ["Use the STAR method (Situation, Task, Action, Result)"],
                "sample_answer": None,
            },
            {
                "id": 2,
                "question": "Describe a challenging technical problem you solved recently.",
                "category": "Technical",
                "difficulty": "medium",
                "hints": ["Focus on your approach and the technologies used"],
                "sample_answer": None,
            },
            {
                "id": 3,
                "question": "How do you prioritize tasks when working on multiple projects?",
                "category": "Situational",
                "difficulty": "medium",
                "hints": ["Mention specific frameworks or methods you use"],
                "sample_answer": None,
            },
        ][:count]

    def evaluate_answer(
        self,
        question: str,
        category: str,
        difficulty: str,
        user_answer: str,
        hints: Optional[list[str]] = None,
        sample_answer: Optional[str] = None,
    ) -> dict:
        """
        Grade a candidate's practice interview answer via Gemini and return
        scores, strengths, improvements, and follow-up probing questions.
        """
        ref_parts = []
        if sample_answer:
            ref_parts.append(f"Sample outline: {sample_answer}")
        if hints:
            ref_parts.append("Key hints: " + "; ".join(hints))
        reference = "\n".join(ref_parts) or "Evaluate clarity, structure, ownership, and technical accuracy."

        prompt = ANSWER_EVALUATION_PROMPT.format(
            question=question,
            category=category,
            difficulty=difficulty,
            reference=reference,
            user_answer=user_answer[:5000],
        )

        try:
            response = self._model.generate_content(
                prompt,
                generation_config=genai.GenerationConfig(
                    temperature=0.3,
                    max_output_tokens=1500,
                    response_mime_type="application/json",
                ),
                request_options={"timeout": 15},
            )
            raw = response.text.strip()
            if raw.startswith("```"):
                raw = re.sub(r"```(?:json)?\n?", "", raw).strip().rstrip("```")
            data = json.loads(raw)

            def _clamp(val, default=6.5) -> float:
                try:
                    return round(min(max(float(val), 0.0), 10.0), 1)
                except (TypeError, ValueError):
                    return default

            return {
                "score": _clamp(data.get("score"), 6.5),
                "star_score": _clamp(data.get("star_score"), 6.0),
                "clarity_score": _clamp(data.get("clarity_score"), 7.0),
                "technical_score": _clamp(data.get("technical_score"), 6.5),
                "strengths": [str(s).strip() for s in (data.get("strengths") or []) if s][:4],
                "improvements": [str(s).strip() for s in (data.get("improvements") or []) if s][:4],
                "follow_up_questions": [str(s).strip() for s in (data.get("follow_up_questions") or []) if s][:2],
                "evaluated_at": datetime.now(timezone.utc).isoformat(),
            }
        except Exception as exc:
            logger.warning("Gemini answer evaluation failed; using heuristic fallback", error=str(exc))
            return self._fallback_evaluation(user_answer, category)

    @staticmethod
    def _fallback_evaluation(user_answer: str, category: str) -> dict:
        """Deterministic rubric fallback when Gemini is unavailable."""
        words = user_answer.split()
        word_count = len(words)
        has_metrics = bool(re.search(r"\b\d+%|\b\d+x|\b\d+\s*(ms|s|users|requests|hours|days)\b", user_answer, re.I))
        has_action = bool(re.search(r"\b(built|designed|led|improved|reduced|implemented|debugged|deployed|created)\b", user_answer, re.I))

        base = 5.0
        if word_count >= 35:
            base += 1.2
        if word_count >= 75:
            base += 0.8
        if has_action:
            base += 0.9
        if has_metrics:
            base += 1.1

        overall = round(min(base, 9.2), 1)
        strengths = []
        improvements = []

        if has_action:
            strengths.append("Demonstrates active ownership and concrete engineering execution.")
        else:
            improvements.append("Use stronger action verbs explaining your individual decisions and role.")

        if has_metrics:
            strengths.append("Includes measurable impact and concrete outcomes.")
        else:
            improvements.append("Add specific numbers or outcomes (latency saved, scale handled, % improvement).")

        if word_count >= 40:
            strengths.append("Provides enough context to follow your approach.")
        else:
            improvements.append("Expand with Situation -> Task -> Action -> Result details for stronger depth.")

        return {
            "score": overall,
            "star_score": round(min(overall - (0.0 if has_metrics else 0.5), 10.0), 1),
            "clarity_score": round(min(overall + 0.3, 10.0), 1),
            "technical_score": round(min(overall - (0.3 if category == "Technical" and word_count < 45 else 0.0), 10.0), 1),
            "strengths": strengths or ["Directly addresses the core interview prompt."],
            "improvements": improvements or ["Clarify trade-offs considered and lessons learned."],
            "follow_up_questions": [
                "What alternative approach did you consider, and why did you choose this one?",
                "If you had to scale or redo this today, what would you change first?",
            ],
            "evaluated_at": datetime.now(timezone.utc).isoformat(),
        }


# Module-level singleton
interview_generator = InterviewGenerator()
