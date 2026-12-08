"""
SmartHire AI — Job Description API Router

Endpoints:
    POST   /job/create       Save a job description + parse with Gemini
    GET    /job/list         Paginated list of user's jobs
    POST   /job/match        Semantic match score: resume vs job
    GET    /job/skill-gap    Detailed skill gap analysis
    GET    /job/{job_id}     Full job details
    DELETE /job/{job_id}     Delete a job

Route ordering note: static paths (/list, /match, /skill-gap) MUST be
registered before wildcard /{job_id} routes to avoid 422 on UUID parsing.
"""

import asyncio
import uuid
from typing import Optional

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.redis_client import cache_get, cache_set
from app.core.security import get_current_user_id
from app.models.job import Job
from app.models.resume import Resume
from app.schemas.job import (
    JobCreate,
    JobMatchResponse,
    JobResponse,
    JobSuggestionsResponse,
    JobSummary,
    JobUrlImportRequest,
    JobUrlImportResponse,
    PaginatedJobs,
    QuickJobCreate,
    SkillGapResponse,
    SuggestedRole,
)

logger = structlog.get_logger(__name__)

router = APIRouter()


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _get_job_or_404(db: AsyncSession, job_id: str, user_id: str) -> Job:
    result = await db.execute(
        select(Job).where(Job.id == job_id, Job.user_id == user_id)
    )
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


async def _get_resume_or_404(db: AsyncSession, resume_id: str, user_id: str) -> Resume:
    result = await db.execute(
        select(Resume).where(Resume.id == resume_id, Resume.user_id == user_id)
    )
    resume = result.scalar_one_or_none()
    if not resume:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Resume not found")
    return resume


async def _parse_job_in_background(job_id: str, description: str) -> None:
    """Parse job description with Gemini in background (called as BackgroundTask)."""
    try:
        import asyncio  # noqa: F401

        from app.core.database import AsyncSessionFactory
        from app.services.embedding_service import embedding_service
        from app.services.resume_parser import resume_parser

        parsed_data = resume_parser.extract_job_entities(description)

        owner_id = None
        async with AsyncSessionFactory() as session:
            result = await session.execute(select(Job).where(Job.id == job_id))
            job = result.scalar_one_or_none()
            if job:
                owner_id = str(job.user_id)
                job.parsed_data = parsed_data
                job.required_skills = parsed_data.get("required_skills", [])
                await session.commit()

        if not owner_id:
            return

        # Also embed the job description for future similarity searches
        embedding_service.add_job(
            job_id=job_id,
            text=description,
            metadata={"job_id": job_id, "user_id": owner_id},
        )
        logger.info("Background job parsing complete", job_id=job_id)

    except Exception as e:
        logger.error("Background job parsing failed", job_id=job_id, error=str(e))


# ── Endpoints ─────────────────────────────────────────────────────────────────
# IMPORTANT: static/fixed paths BEFORE wildcard /{job_id} routes.

@router.post(
    "/create",
    response_model=JobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Save a job description",
)
async def create_job(
    body: JobCreate,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> JobResponse:
    """
    Save a job description and trigger background parsing with Gemini.

    The job is saved immediately with the raw description.
    Gemini entity extraction (required_skills, parsed_data) runs as a background task
    and updates the record within a few seconds.
    """
    job = Job(
        id=uuid.uuid4(),
        user_id=user_id,
        title=body.title,
        company=body.company,
        description=body.description,
    )
    db.add(job)
    await db.flush()
    await db.refresh(job)

    # Parse in background (non-blocking for the request)
    background_tasks.add_task(
        _parse_job_in_background,
        str(job.id),
        body.description,
    )

    from app.services.analytics_service import analytics_service
    await analytics_service.invalidate_user_cache(user_id)

    logger.info("Job created", job_id=str(job.id), title=body.title, user_id=user_id)
    return JobResponse.model_validate(job)


@router.post(
    "/quick-role",
    response_model=JobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a benchmark job directly from a role title",
)
async def create_quick_role(
    body: QuickJobCreate,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> JobResponse:
    """
    Create a saved job benchmark from just a job title (using AI to draft the JD
    using the candidate's resume context when available).
    """
    resume_parsed = None
    if body.resume_id:
        resume = await _get_resume_or_404(db, str(body.resume_id), user_id)
        resume_parsed = resume.parsed_data

    from app.services.resume_parser import resume_parser

    description = await asyncio.to_thread(
        resume_parser.draft_job_description,
        body.title,
        body.company,
        resume_parsed,
    )

    job = Job(
        id=uuid.uuid4(),
        user_id=user_id,
        title=body.title,
        company=body.company,
        description=description,
    )
    db.add(job)
    await db.flush()
    await db.refresh(job)

    background_tasks.add_task(
        _parse_job_in_background,
        str(job.id),
        description,
    )

    from app.services.analytics_service import analytics_service
    await analytics_service.invalidate_user_cache(user_id)

    logger.info("Quick role job created", job_id=str(job.id), title=body.title, user_id=user_id)
    return JobResponse.model_validate(job)


@router.post(
    "/import-url",
    response_model=JobUrlImportResponse,
    summary="Import job title, company, and description from a public job URL",
)
async def import_job_url(
    body: JobUrlImportRequest,
    user_id: str = Depends(get_current_user_id),
) -> JobUrlImportResponse:
    """
    Fetch a public job posting URL cleanly (blocking internal/private networks)
    and return extracted title, company, and description.
    """
    import httpx

    from app.services.job_url_importer import import_job_from_url

    try:
        extracted = await import_job_from_url(body.url)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not connect to that job URL. Please paste the job description instead.",
        ) from exc

    logger.info("Job URL imported", source_url=extracted["source_url"], user_id=user_id)
    return JobUrlImportResponse(**extracted)


@router.get(
    "/suggestions",
    response_model=JobSuggestionsResponse,
    summary="Suggest target job roles inferred from the user's parsed resume",
)
async def get_job_suggestions(
    resume_id: Optional[uuid.UUID] = Query(None, description="Specific parsed resume UUID"),
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> JobSuggestionsResponse:
    """
    Inspect the user's parsed resume and suggest likely target roles
    ("Are you looking for roles like these?") with ready-to-score benchmark descriptions.
    """
    if resume_id:
        resume = await _get_resume_or_404(db, str(resume_id), user_id)
    else:
        latest_res = await db.execute(
            select(Resume)
            .where(Resume.user_id == user_id, Resume.status == "completed")
            .order_by(Resume.created_at.desc())
            .limit(1)
        )
        resume = latest_res.scalar_one_or_none()
        if not resume:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No parsed resume found. Upload and process a resume first.",
            )

    if resume.status != "completed" or not resume.parsed_data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resume is still processing. Please try again in a moment.",
        )

    cache_key = f"job_suggestions:{user_id}:{resume.id}"
    cached = await cache_get(cache_key)
    if isinstance(cached, dict) and cached.get("suggestions"):
        return JobSuggestionsResponse(**cached)

    from app.services.resume_parser import resume_parser

    parsed_data = resume.parsed_data or {}
    inferred_skills = [str(s).strip() for s in (parsed_data.get("skills") or []) if s][:14]

    try:
        generated = await asyncio.wait_for(
            asyncio.to_thread(
                resume_parser.suggest_target_roles,
                parsed_data,
                resume.raw_text or "",
            ),
            timeout=14.0,
        )
    except asyncio.TimeoutError:
        logger.warning("Job suggestion timed out; using deterministic fallback", resume_id=str(resume.id))
        generated = resume_parser._fallback_role_suggestions(parsed_data)

    payload = {
        "resume_id": str(resume.id),
        "resume_filename": resume.filename,
        "candidate_headline": generated.get("candidate_headline", "Candidate Profile"),
        "inferred_skills": inferred_skills,
        "suggestions": [SuggestedRole(**item).model_dump() for item in generated.get("suggestions", [])],
    }

    await cache_set(cache_key, payload, ttl=3600)
    return JobSuggestionsResponse(**payload)


@router.get(
    "/list",
    response_model=PaginatedJobs,
    summary="List user's saved job descriptions",
)
async def list_jobs(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=50),
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> PaginatedJobs:
    """Return a paginated list of the user's saved job descriptions."""
    offset = (page - 1) * page_size

    count_result = await db.execute(
        select(func.count(Job.id)).where(Job.user_id == user_id)
    )
    total = int(count_result.scalar() or 0)

    result = await db.execute(
        select(Job)
        .where(Job.user_id == user_id)
        .order_by(Job.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    jobs = result.scalars().all()

    return PaginatedJobs(
        items=[JobSummary.model_validate(j) for j in jobs],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/match",
    response_model=JobMatchResponse,
    summary="Compute semantic match score between resume and job",
)
async def match_resume_to_job(
    resume_id: uuid.UUID,
    job_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> JobMatchResponse:
    """
    Compute a multi-dimensional match score between a resume and job description.

    Uses:
    - Cosine similarity between embeddings (semantic, 50%)
    - Direct skills overlap (35%)
    - Education match heuristic (15%)

    Returns a breakdown with matched/missing/bonus skills.
    """
    resume = await _get_resume_or_404(db, str(resume_id), user_id)
    job = await _get_job_or_404(db, str(job_id), user_id)

    if not resume.parsed_data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resume must be fully processed before matching. Check resume status.",
        )

    from app.services.embedding_service import embedding_service
    from app.services.job_matcher import job_matcher

    resume_embedding = embedding_service.get_resume_embedding(str(resume_id))
    job_embedding = embedding_service.get_job_embedding(str(job_id))

    # Use parsed data or fall back to raw description
    job_parsed = job.parsed_data or {
        "title": job.title,
        "company": job.company,
        "required_skills": job.required_skills or [],
        "tech_stack": [],
        "nice_to_have_skills": [],
    }

    match_result = job_matcher.match(
        resume_parsed=resume.parsed_data,
        job_parsed=job_parsed,
        resume_embedding=resume_embedding,
        job_embedding=job_embedding,
    )

    return JobMatchResponse(
        resume_id=resume_id,
        job_id=job_id,
        **match_result,
    )


@router.get(
    "/skill-gap",
    response_model=SkillGapResponse,
    summary="Get detailed skill gap analysis",
)
async def get_skill_gap(
    resume_id: uuid.UUID = Query(..., description="Resume UUID"),
    job_id: uuid.UUID = Query(..., description="Job UUID"),
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> SkillGapResponse:
    """
    Detailed skill gap analysis between a resume and job description.

    Returns:
    - Matched, missing (with learning resources), and bonus skills
    - Gap score (0 = perfect, 100 = all missing)
    - AI-generated learning recommendations
    """
    resume = await _get_resume_or_404(db, str(resume_id), user_id)
    job = await _get_job_or_404(db, str(job_id), user_id)

    if not resume.parsed_data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resume must be processed before skill gap analysis",
        )

    from app.services.skill_gap_analyzer import skill_gap_analyzer

    job_parsed = job.parsed_data or {
        "title": job.title,
        "required_skills": job.required_skills or [],
        "tech_stack": [],
        "nice_to_have_skills": [],
        "seniority_level": "mid",
    }

    gap_result = skill_gap_analyzer.analyze(
        resume_parsed=resume.parsed_data,
        job_parsed=job_parsed,
    )

    return SkillGapResponse(
        resume_id=resume_id,
        job_id=job_id,
        matched_skills=gap_result["matched_skills"],
        missing_skills=gap_result["missing_skills"],
        bonus_skills=gap_result["bonus_skills"],
        gap_score=gap_result["gap_score"],
        recommendations=gap_result["recommendations"],
    )


# ── Wildcard /{job_id} routes — must come LAST ────────────────────────────────

@router.get(
    "/{job_id}",
    response_model=JobResponse,
    summary="Get a job description by ID",
)
async def get_job(
    job_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> JobResponse:
    """Retrieve a job description with parsed entities."""
    job = await _get_job_or_404(db, str(job_id), user_id)
    return JobResponse.model_validate(job)


@router.delete(
    "/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a job description",
)
async def delete_job(
    job_id: uuid.UUID,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> None:
    """Delete a saved job description. Also removes its pgvector embedding."""
    job = await _get_job_or_404(db, str(job_id), user_id)

    try:
        from app.services.embedding_service import embedding_service
        embedding_service.delete_job(str(job_id))
    except Exception as e:
        logger.warning("pgvector delete failed for job", job_id=str(job_id), error=str(e))

    await db.delete(job)
    from app.services.analytics_service import analytics_service
    await analytics_service.invalidate_user_cache(user_id)
    logger.info("Job deleted", job_id=str(job_id), user_id=user_id)
