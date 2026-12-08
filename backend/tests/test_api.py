"""
Integration tests for the SmartHire AI FastAPI application.
Requires running PostgreSQL + Redis (provided by CI services).
"""
from httpx import AsyncClient, ASGITransport


async def test_health_check():
    """The /health endpoint should return 200 with status healthy or degraded."""
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert "status" in body
    assert body["status"] in ("healthy", "degraded")


async def test_api_health_check():
    """The /api/health endpoint should also return 200."""
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/api/health")
    assert response.status_code == 200


async def test_openapi_schema():
    """The OpenAPI schema should be accessible."""
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/api/openapi.json")
    assert response.status_code == 200
    body = response.json()
    assert "openapi" in body
    assert "paths" in body


async def test_auth_required_on_protected_route():
    """Protected routes should return 401/403 without a token."""
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get("/api/v1/resume/list")
    assert response.status_code in (401, 403)


async def test_job_suggestions_and_quick_role_require_auth():
    """New smart job-match and dashboard overview endpoints must reject unauthenticated callers."""
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        sugg = await ac.get("/api/v1/job/suggestions")
        quick = await ac.post("/api/v1/job/quick-role", json={"title": "Backend Engineer"})
        overview = await ac.get("/api/v1/dashboard/overview")
    assert sugg.status_code in (401, 403)
    assert quick.status_code in (401, 403)
    assert overview.status_code in (401, 403)


def test_fallback_role_suggestions_from_parsed_resume():
    """Deterministic role suggestion fallback should infer relevant roles from parsed resume data."""
    from app.services.resume_parser import ResumeParser

    parsed = {
        "skills": ["Python", "FastAPI", "React", "TypeScript", "PostgreSQL", "Docker"],
        "experience": [{"title": "Software Engineer", "company": "Acme"}],
        "projects": [{"name": "SmartHire AI", "technologies": ["Next.js", "FastAPI"]}],
    }
    res = ResumeParser._fallback_role_suggestions(parsed)
    assert res["candidate_headline"]
    assert 3 <= len(res["suggestions"]) <= 4
    for item in res["suggestions"]:
        assert item["title"]
        assert len(item["sample_description"]) >= 50
        assert isinstance(item["required_skills"], list) and len(item["required_skills"]) > 0


def test_draft_job_description_fallback(monkeypatch):
    """Quick JD builder should fall back gracefully to a 50+ char description when Gemini fails."""
    from app.services.resume_parser import ResumeParser

    parser = ResumeParser()

    def boom(_prompt: str) -> dict:
        raise RuntimeError("offline")

    monkeypatch.setattr(parser, "_call_gemini", boom)
    desc = parser.draft_job_description(
        title="Platform Engineer",
        company="CloudCo",
        parsed_data={"skills": ["Kubernetes", "Terraform", "Python"]},
    )
    assert "Platform Engineer" in desc
    assert len(desc) >= 50


async def test_phase1_v2_endpoints_require_auth():
    """Job URL importer and Resume Tailor routes must reject unauthenticated callers."""
    import uuid
    from app.main import app

    rid = str(uuid.uuid4())
    jid = str(uuid.uuid4())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        imp = await ac.post("/api/v1/job/import-url", json={"url": "https://example.com/job"})
        tailor = await ac.post(f"/api/v1/resume/{rid}/tailor", json={"job_id": jid})
        preview = await ac.post(f"/api/v1/resume/{rid}/tailor/preview-score", json={"job_id": jid})
        export = await ac.post(f"/api/v1/resume/{rid}/tailor/export", json={})

    assert imp.status_code in (401, 403)
    assert tailor.status_code in (401, 403)
    assert preview.status_code in (401, 403)
    assert export.status_code in (401, 403)


def test_job_url_importer_blocks_ssrf_and_parses_json_ld():
    """URL importer must reject private/loopback hosts and extract Schema.org JobPosting cleanly."""
    import pytest
    from app.services.job_url_importer import extract_job_from_html, validate_public_http_url

    for bad in (
        "http://127.0.0.1:8000/secret",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "ftp://example.com/job",
        "https://user:pass@example.com/job",
    ):
        with pytest.raises(ValueError):
            validate_public_http_url(bad)

    sample_html = """
    <html>
      <head>
        <title>Ignored Title</title>
        <script type="application/ld+json">
          {
            "@context": "https://schema.org/",
            "@type": "JobPosting",
            "title": "Senior Python Engineer",
            "hiringOrganization": {"@type": "Organization", "name": "Acme Labs"},
            "description": "<p>Build scalable APIs using Python, FastAPI, PostgreSQL, Redis, and Docker across distributed services.</p>"
          }
        </script>
      </head>
      <body>Fallback text</body>
    </html>
    """
    extracted = extract_job_from_html(sample_html, "https://boards.greenhouse.io/acme/jobs/123")
    assert extracted["title"] == "Senior Python Engineer"
    assert extracted["company"] == "Acme Labs"
    assert "FastAPI" in (extracted["description"] or "")


def test_resume_tailor_simulation_and_pdf_export():
    """Tailor simulation should improve/score cleanly and render a valid PDF even with XML chars."""
    from app.services.pdf_export_service import PDFExportService
    from app.services.resume_tailor import ResumeTailorService

    resume_parsed = {
        "name": "Alex & Co",
        "email": "alex@example.com",
        "summary": "Developer building internal scripts.",
        "skills": ["Python", "SQL"],
        "experience": [
            {
                "title": "Software Engineer",
                "company": "R&D Corp",
                "start_date": "2022",
                "end_date": "Present",
                "achievements": ["Maintained backend endpoints"],
            }
        ],
    }
    job_parsed = {
        "title": "Backend Engineer",
        "company": "Acme",
        "required_skills": ["Python", "FastAPI", "PostgreSQL", "Docker"],
        "tech_stack": ["FastAPI", "Redis"],
        "key_responsibilities": ["Build REST APIs and microservices"],
    }

    svc = ResumeTailorService()
    plan = svc._fallback_tailor_plan(resume_parsed, job_parsed, ["FastAPI", "PostgreSQL", "Docker"])
    assert plan["tailored_summary"]
    assert len(plan["bullet_rewrites"]) >= 1

    sim = svc.simulate_tailored_score(
        resume_parsed=resume_parsed,
        resume_text="Developer building internal scripts. Python SQL Software Engineer",
        job_parsed=job_parsed,
        tailored_summary=plan["tailored_summary"],
        accepted_bullets=plan["bullet_rewrites"],
        added_skills=plan["skills_to_highlight"],
    )
    assert sim["projected_score"] >= sim["baseline_score"]
    assert sim["score_delta"] >= 0

    pdf_bytes = PDFExportService().build_tailored_resume_pdf(
        resume_parsed=resume_parsed,
        tailored_summary=plan["tailored_summary"],
        accepted_bullets=plan["bullet_rewrites"],
        added_skills=["FastAPI & Docker"],
    )
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 500


async def test_phase2_v2_endpoints_require_auth():
    """Interview answer evaluator and Application Tracker routes must reject unauthenticated callers."""
    import uuid
    from app.main import app

    sid = str(uuid.uuid4())
    aid = str(uuid.uuid4())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        eval_resp = await ac.post(
            f"/api/v1/interview/{sid}/questions/1/evaluate",
            json={"answer": "I led the API redesign and cut p95 latency by 40%."},
        )
        t_list = await ac.get("/api/v1/tracker/list")
        t_create = await ac.post("/api/v1/tracker/create", json={"role_title": "Engineer"})
        t_patch = await ac.patch(f"/api/v1/tracker/{aid}", json={"stage": "applied"})
        t_del = await ac.delete(f"/api/v1/tracker/{aid}")

    assert eval_resp.status_code in (401, 403)
    assert t_list.status_code in (401, 403)
    assert t_create.status_code in (401, 403)
    assert t_patch.status_code in (401, 403)
    assert t_del.status_code in (401, 403)


def test_interview_answer_evaluator_fallback():
    """Interview answer evaluator should grade answers cleanly even if Gemini fails."""
    from app.services.interview_generator import InterviewGenerator

    res = InterviewGenerator._fallback_evaluation(
        user_answer="I designed and deployed a distributed Redis cache in Python that reduced API latency by 45% across 10k users.",
        category="Technical",
    )
    assert 0 <= res["score"] <= 10
    assert 0 <= res["star_score"] <= 10
    assert 0 <= res["clarity_score"] <= 10
    assert 0 <= res["technical_score"] <= 10
    assert len(res["strengths"]) >= 1
    assert len(res["follow_up_questions"]) >= 1


async def test_phase3_v2_endpoints_require_auth():
    """Tailored DOCX export and cover letter SSE stream must reject unauthenticated callers."""
    import uuid
    from app.main import app

    rid = str(uuid.uuid4())
    jid = str(uuid.uuid4())
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        docx_resp = await ac.post(f"/api/v1/resume/{rid}/tailor/export-docx", json={})
        stream_resp = await ac.post(
            "/api/v1/cover-letter/stream",
            json={"resume_id": rid, "job_id": jid, "tone": "professional"},
        )

    assert docx_resp.status_code in (401, 403)
    assert stream_resp.status_code in (401, 403)


def test_tailored_docx_export_and_docx_roundtrip_parse():
    """Tailored DOCX generator should output valid Word bytes that parse_document recovers."""
    import pytest

    pytest.importorskip("docx")
    from app.services.pdf_export_service import PDFExportService
    from app.services.pdf_parser import PDFParser

    resume_parsed = {
        "name": "Jordan Lee",
        "email": "jordan@example.com",
        "summary": "Backend engineer focused on distributed systems.",
        "skills": ["Python", "FastAPI", "PostgreSQL", "Docker"],
        "experience": [
            {
                "title": "Software Engineer",
                "company": "CloudScale",
                "start_date": "2023",
                "end_date": "Present",
                "achievements": ["Built async FastAPI pipelines handling 5k req/s"],
            }
        ],
    }

    docx_bytes = PDFExportService().build_tailored_resume_docx(
        resume_parsed=resume_parsed,
        tailored_summary="Senior Python & FastAPI Engineer specializing in resilient APIs.",
        added_skills=["Redis", "Kubernetes"],
    )
    assert docx_bytes.startswith(b"PK")

    parsed = PDFParser().parse_document(docx_bytes, "jordan-tailored.docx")
    assert "Jordan Lee" in parsed.raw_text
    assert "Kubernetes" in parsed.raw_text
    assert parsed.word_count >= 15


def test_cover_letter_stream_tokens_fallback(monkeypatch):
    """SSE stream generator should emit fallback chunks gracefully when Gemini fails."""
    from app.services.cover_letter_generator import CoverLetterGenerator

    gen = CoverLetterGenerator()

    def fail_stream(*_args, **_kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(gen._model, "generate_content", fail_stream)
    chunks = list(
        gen.stream_tokens(
            resume_parsed={"name": "Jordan Lee", "skills": ["Python"]},
            job_parsed={"title": "Backend Engineer", "company": "Acme"},
        )
    )
    joined = "".join(chunks)
    assert len(chunks) >= 2
    assert "Jordan Lee" in joined
    assert "Backend Engineer" in joined


def test_task_runner_falls_back_when_redis_unavailable(monkeypatch):
    """dispatch_background_task must schedule local fallback cleanly if Celery/Redis raises."""
    from fastapi import BackgroundTasks
    from app.core import task_runner

    class BrokenTask:
        name = "broken"

        @staticmethod
        def delay(*_args, **_kwargs):
            raise RuntimeError("max requests limit exceeded")

    def sample_runner(val: str, progress_cb=None, task_id=None):
        progress_cb(50, f"Working on {val}")
        return {"ok": True, "val": val, "task_id": task_id}

    monkeypatch.setattr("app.core.redis_client._redis_client", object())
    monkeypatch.setattr(task_runner, "_broker_unhealthy_until", 0.0)
    bg = BackgroundTasks()
    tid = task_runner.dispatch_background_task(
        celery_task=BrokenTask(),
        local_runner=sample_runner,
        background_tasks=bg,
        args=("resume-123",),
    )
    assert tid
    assert len(bg.tasks) == 1
    bg.tasks[0].func(*bg.tasks[0].args, **bg.tasks[0].kwargs)

    status = task_runner.get_task_status_response(tid, celery_app=None)
    assert status.state == "SUCCESS"
    assert status.progress == 100
    assert status.result == {"ok": True, "val": "resume-123", "task_id": tid}
