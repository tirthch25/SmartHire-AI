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
